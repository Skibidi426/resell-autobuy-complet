"""Inventaire des pièces détachées iPhone et capacité de réparation immédiate.

Gère le stock par modèle (iPhone 11 à 15, mini, Pro, Pro Max, Plus) et type
de pièce. Recalcule le prix moyen pondéré (PMP) à chaque entrée, la valeur
immobilisée, les alertes de rupture / stock bas et le nombre de téléphones
réparables dès maintenant. Journal atomique JSON, fuseau Europe/Paris avec
repli Windows sans tzdata. Aucun secret, aucun appel réseau.
"""
from __future__ import annotations

import math
import threading
import uuid
from datetime import datetime
from pathlib import Path

from fichiers import ecrire_json, lire_json
from securite_vinted import FUSEAU

FICHIER_DEFAUT = Path("simulation") / "stock_pieces.json"
SEUIL_ALERTE_DEFAUT = 2

MODELES = (
    "iPhone 11",
    "iPhone 11 Pro",
    "iPhone 11 Pro Max",
    "iPhone 12",
    "iPhone 12 mini",
    "iPhone 12 Pro",
    "iPhone 12 Pro Max",
    "iPhone 13",
    "iPhone 13 mini",
    "iPhone 13 Pro",
    "iPhone 13 Pro Max",
    "iPhone 14",
    "iPhone 14 Plus",
    "iPhone 14 Pro",
    "iPhone 14 Pro Max",
    "iPhone 15",
    "iPhone 15 Plus",
    "iPhone 15 Pro",
    "iPhone 15 Pro Max",
)

TYPES_PIECES = (
    "ecran_oled",
    "ecran_lcd",
    "batterie",
    "vitre_arriere",
    "connecteur_charge",
    "camera",
    "kit_joints",
)

TYPES_MOUVEMENT = ("entree", "sortie_reparation", "ajustement")

# iPhone 11 (hors Pro) : écran LCD d'origine. Les autres modèles gérés : OLED.
_LCD_SEUL = frozenset({"iPhone 11"})

_ALIAS_MODELE = {m.lower(): m for m in MODELES}
_ALIAS_PIECE = {
    "ecran_oled": "ecran_oled",
    "oled": "ecran_oled",
    "ecran oled": "ecran_oled",
    "écran oled": "ecran_oled",
    "ecran_lcd": "ecran_lcd",
    "lcd": "ecran_lcd",
    "ecran lcd": "ecran_lcd",
    "écran lcd": "ecran_lcd",
    "batterie": "batterie",
    "battery": "batterie",
    "vitre_arriere": "vitre_arriere",
    "vitre arriere": "vitre_arriere",
    "vitre arrière": "vitre_arriere",
    "dos": "vitre_arriere",
    "back glass": "vitre_arriere",
    "connecteur_charge": "connecteur_charge",
    "connecteur": "connecteur_charge",
    "charge": "connecteur_charge",
    "lightning": "connecteur_charge",
    "usb-c": "connecteur_charge",
    "camera": "camera",
    "caméra": "camera",
    "kit_joints": "kit_joints",
    "joints": "kit_joints",
    "kit joints": "kit_joints",
    "joint": "kit_joints",
}
_ALIAS_MOUVEMENT = {
    "entree": "entree",
    "entrée": "entree",
    "reassort": "entree",
    "réassort": "entree",
    "in": "entree",
    "sortie_reparation": "sortie_reparation",
    "sortie": "sortie_reparation",
    "reparation": "sortie_reparation",
    "réparation": "sortie_reparation",
    "out": "sortie_reparation",
    "ajustement": "ajustement",
    "inventaire": "ajustement",
    "correction": "ajustement",
}

_VERROU = threading.Lock()


def maintenant_paris(maintenant=None):
    if maintenant is None:
        return datetime.now(FUSEAU)
    if isinstance(maintenant, datetime):
        if maintenant.tzinfo is None:
            return maintenant.replace(tzinfo=FUSEAU)
        return maintenant.astimezone(FUSEAU)
    try:
        ts = float(maintenant)
    except (TypeError, ValueError):
        return datetime.now(FUSEAU)
    if ts > 1e12:
        ts = ts / 1000.0
    return datetime.fromtimestamp(ts, FUSEAU)


def _iso(maintenant=None):
    return maintenant_paris(maintenant).isoformat()


def chemin_stockage(root=None, chemin=None):
    if chemin:
        return Path(chemin)
    if root is None:
        return FICHIER_DEFAUT
    return Path(root) / FICHIER_DEFAUT


def normaliser_modele(valeur):
    texte = " ".join(str(valeur or "").split())
    if not texte:
        raise ValueError("Modèle iPhone requis")
    trouve = _ALIAS_MODELE.get(texte.lower())
    if trouve:
        return trouve
    raise ValueError(
        f"Modèle iPhone inconnu : {valeur!r}. Modèles gérés : " + ", ".join(MODELES)
    )


def normaliser_piece(valeur):
    brut = str(valeur or "").strip().lower().replace("-", "_")
    if brut in TYPES_PIECES:
        return brut
    espace = " ".join(str(valeur or "").strip().lower().replace("_", " ").split())
    if brut in _ALIAS_PIECE:
        return _ALIAS_PIECE[brut]
    if espace in _ALIAS_PIECE:
        return _ALIAS_PIECE[espace]
    raise ValueError(
        f"Type de pièce inconnu : {valeur!r}. Types gérés : " + ", ".join(TYPES_PIECES)
    )


def normaliser_mouvement(valeur):
    brut = str(valeur or "").strip().lower().replace("-", "_").replace(" ", "_")
    if brut in TYPES_MOUVEMENT:
        return brut
    if brut in _ALIAS_MOUVEMENT:
        return _ALIAS_MOUVEMENT[brut]
    raise ValueError(
        "Type de mouvement inconnu (entree / sortie_reparation / ajustement)"
    )


def type_ecran(modele):
    nom = normaliser_modele(modele)
    return "ecran_lcd" if nom in _LCD_SEUL else "ecran_oled"


def pieces_requises(modele):
    """Pièces nécessaires pour remettre un téléphone en état de revente."""
    return (
        type_ecran(modele),
        "batterie",
        "vitre_arriere",
        "connecteur_charge",
        "camera",
        "kit_joints",
    )


def calculer_pmp(quantite_avant, pmp_avant, quantite_entree, prix_unitaire):
    """Prix moyen pondéré après une entrée de réassort."""
    q_avant = max(0, int(quantite_avant or 0))
    q_entree = int(quantite_entree or 0)
    if q_entree <= 0:
        raise ValueError("Quantité d'entrée positive requise")
    prix = float(prix_unitaire)
    if not math.isfinite(prix):
        raise ValueError("Prix unitaire invalide")
    if prix < 0:
        raise ValueError("Prix unitaire négatif")
    if q_avant <= 0:
        return round(prix, 4)
    pmp = float(pmp_avant or 0.0)
    total = q_avant + q_entree
    # Huit décimales : arrondi à quatre, le PMP décalait la valeur du stock d'un
    # centime après une dizaine d'entrées.
    return round((q_avant * pmp + q_entree * prix) / total, 8)


def _vide():
    return {"version": 1, "articles": {}, "mouvements": []}


def _cle(modele, piece):
    return f"{modele}|{piece}"


def _article_vide(modele, piece, seuil=None):
    return dict(
        modele=modele,
        piece=piece,
        quantite=0,
        pmp_eur=0.0,
        seuil_alerte=int(SEUIL_ALERTE_DEFAUT if seuil is None else seuil),
        valeur_eur=0.0,
    )


def charger_stock(root=None, chemin=None, strict=False):
    """Stock enregistré, vide si le fichier est absent ou abîmé.

    ``strict`` (avant une écriture) refuse un fichier abîmé : enregistrer par-dessus
    effacerait tout l'inventaire.
    """
    cible = chemin_stockage(root, chemin)
    if not cible.is_file():
        return _vide()
    try:
        data = lire_json(cible)
    except FileNotFoundError:
        return _vide()
    except (ValueError, TypeError):
        data = None
    if not isinstance(data, dict):
        if strict:
            raise ValueError(
                f"Le fichier {cible.name} est abîmé : rien n'a été enregistré. "
                "Restaure une sauvegarde ou renomme-le."
            )
        return _vide()
    articles = data.get("articles")
    mouvements = data.get("mouvements")
    if not isinstance(articles, dict):
        articles = {}
    if not isinstance(mouvements, list):
        mouvements = []
    return {"version": 1, "articles": articles, "mouvements": mouvements}


def sauver_stock(data, root=None, chemin=None):
    cible = chemin_stockage(root, chemin)
    cible.parent.mkdir(parents=True, exist_ok=True)
    ecrire_json(cible, data, indent=2)
    return cible


def _entier_exact(valeur, nom):
    """Nombre entier : « 2,7 pièces » est refusé, pas ramené à 2 sans le dire."""
    try:
        n = int(valeur)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{nom} invalide") from exc
    if isinstance(valeur, float) and n != valeur:
        raise ValueError(f"{nom} doit être un nombre entier")
    return n


def _entier_positif(valeur, nom="quantite", autorise_zero=False):
    if isinstance(valeur, bool) or valeur in (None, ""):
        raise ValueError(f"{nom} requis")
    n = _entier_exact(valeur, nom)
    if n < 0 or (n == 0 and not autorise_zero):
        raise ValueError(f"{nom} doit être {'>= 0' if autorise_zero else '> 0'}")
    return n


def _prix(valeur, requis=False):
    if valeur in (None, ""):
        if requis:
            raise ValueError("Prix unitaire requis pour une entrée")
        return None
    if isinstance(valeur, bool):
        raise ValueError("Prix unitaire invalide")
    if isinstance(valeur, (int, float)):
        n = float(valeur)
    else:
        texte = "".join(str(valeur).split()).replace("€", "").replace(",", ".")
        try:
            n = float(texte)
        except ValueError as exc:
            raise ValueError("Prix unitaire invalide") from exc
    if not math.isfinite(n):
        raise ValueError("Prix unitaire invalide")
    if n < 0:
        raise ValueError("Prix unitaire négatif")
    return round(n, 4)


def _article_crm(valeur):
    if valeur in (None, ""):
        return None
    try:
        n = int(valeur)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Référence article CRM invalide") from exc
    if n <= 0:
        raise ValueError("Référence article CRM invalide")
    return n


def _fiche_article(brut, modele, piece):
    fiche = _article_vide(modele, piece)
    if isinstance(brut, dict):
        try:
            fiche["quantite"] = max(0, int(brut.get("quantite") or 0))
        except (TypeError, ValueError, OverflowError):
            fiche["quantite"] = 0
        try:
            pmp = float(brut.get("pmp_eur") or 0.0)
            fiche["pmp_eur"] = max(0.0, pmp) if math.isfinite(pmp) else 0.0
        except (TypeError, ValueError):
            fiche["pmp_eur"] = 0.0
        try:
            seuil = brut.get("seuil_alerte")
            fiche["seuil_alerte"] = (
                SEUIL_ALERTE_DEFAUT if seuil in (None, "") else max(0, int(seuil))
            )
        except (TypeError, ValueError, OverflowError):
            fiche["seuil_alerte"] = SEUIL_ALERTE_DEFAUT
    fiche["valeur_eur"] = _valeur_eur(fiche)
    return fiche


def _valeur_eur(fiche):
    """Valeur au centime : le total affiché est la somme exacte des lignes."""
    return round(fiche["quantite"] * float(fiche["pmp_eur"]), 2)


def enregistrer_mouvement(data, root=None, chemin=None, maintenant=None):
    """Applique un mouvement et journalise. Lève ValueError si invalide."""
    if not isinstance(data, dict):
        raise ValueError("Corps JSON attendu")
    type_mvt = normaliser_mouvement(data.get("type") or data.get("mouvement"))
    modele = normaliser_modele(data.get("modele"))
    piece = normaliser_piece(data.get("piece") or data.get("type_piece"))
    article_crm_id = _article_crm(
        data.get("article_crm_id") or data.get("article_id") or data.get("crm_id")
    )
    note = str(data.get("note") or data.get("notes") or "").strip()[:240]
    seuil = data.get("seuil_alerte")
    if seuil not in (None, ""):
        try:
            seuil = max(0, int(seuil))
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("seuil_alerte invalide") from exc
    else:
        seuil = None

    with _VERROU:
        stock = charger_stock(root, chemin, strict=True)
        cle = _cle(modele, piece)
        fiche = _fiche_article(stock["articles"].get(cle), modele, piece)
        if seuil is not None:
            fiche["seuil_alerte"] = seuil
        avant = int(fiche["quantite"])
        pmp_avant = float(fiche["pmp_eur"])
        prix_unitaire = None

        if type_mvt == "entree":
            qte = _entier_positif(data.get("quantite"), "quantite")
            prix_unitaire = _prix(
                data.get("prix_unitaire", data.get("prix")), requis=True
            )
            fiche["pmp_eur"] = calculer_pmp(avant, pmp_avant, qte, prix_unitaire)
            fiche["quantite"] = avant + qte
        elif type_mvt == "sortie_reparation":
            qte = _entier_positif(data.get("quantite"), "quantite")
            if qte > avant:
                raise ValueError(
                    f"Stock insuffisant : {avant} {piece} {modele} disponible(s)"
                )
            fiche["quantite"] = avant - qte
            if fiche["quantite"] == 0:
                fiche["pmp_eur"] = 0.0
        else:
            if "quantite" in data and data.get("quantite") not in (None, ""):
                nouvelle = _entier_positif(
                    data.get("quantite"), "quantite", autorise_zero=True
                )
            elif "delta" in data:
                delta = _entier_exact(data.get("delta"), "delta")
                nouvelle = avant + delta
                if nouvelle < 0:
                    raise ValueError("Ajustement : stock négatif interdit")
            else:
                raise ValueError("Ajustement : quantite ou delta requis")
            prix_opt = _prix(data.get("prix_unitaire", data.get("prix")), requis=False)
            fiche["quantite"] = nouvelle
            if prix_opt is not None:
                fiche["pmp_eur"] = prix_opt
                prix_unitaire = prix_opt
            if fiche["quantite"] == 0:
                fiche["pmp_eur"] = 0.0
            qte = abs(fiche["quantite"] - avant)

        fiche["valeur_eur"] = _valeur_eur(fiche)
        stock["articles"][cle] = fiche
        mouvement = dict(
            id=uuid.uuid4().hex[:12],
            type=type_mvt,
            modele=modele,
            piece=piece,
            quantite=int(qte),
            quantite_avant=avant,
            quantite_apres=int(fiche["quantite"]),
            prix_unitaire=prix_unitaire,
            pmp_avant=round(pmp_avant, 4),
            pmp_apres=round(float(fiche["pmp_eur"]), 4),
            article_crm_id=article_crm_id,
            note=note,
            horodatage=_iso(maintenant),
            fuseau="Europe/Paris",
        )
        stock["mouvements"].append(mouvement)
        if len(stock["mouvements"]) > 2000:
            stock["mouvements"] = stock["mouvements"][-2000:]
        sauver_stock(stock, root, chemin)
    return dict(ok=True, mouvement=mouvement, article=dict(fiche), stock=payload_stock(root, chemin))


def _articles_indexes(stock):
    index = {}
    for cle, brut in (stock.get("articles") or {}).items():
        if not isinstance(brut, dict):
            continue
        try:
            modele = normaliser_modele(brut.get("modele") or str(cle).split("|")[0])
            piece = normaliser_piece(brut.get("piece") or str(cle).split("|")[-1])
        except ValueError:
            continue
        index[_cle(modele, piece)] = _fiche_article(brut, modele, piece)
    return index


def alertes_stock(articles):
    """Rupture (quantité 0 déjà vue) et stock bas (quantite <= seuil)."""
    alertes = []
    for fiche in articles:
        qte = int(fiche.get("quantite") or 0)
        # Un seuil à 0 est un vrai choix : prévenir seulement en cas de rupture.
        seuil = fiche.get("seuil_alerte")
        seuil = SEUIL_ALERTE_DEFAUT if seuil in (None, "") else int(seuil)
        if qte <= 0:
            niveau = "rupture"
        elif qte <= seuil:
            niveau = "stock_bas"
        else:
            continue
        alertes.append(
            dict(
                modele=fiche["modele"],
                piece=fiche["piece"],
                quantite=qte,
                seuil_alerte=seuil,
                niveau=niveau,
                pmp_eur=fiche.get("pmp_eur") or 0.0,
            )
        )
    alertes.sort(key=lambda a: (0 if a["niveau"] == "rupture" else 1, a["modele"], a["piece"]))
    return alertes


def capacite_reparation(articles_index):
    """Combien de téléphones de chaque modèle sont réparables sans recommander."""
    capacites = []
    for modele in MODELES:
        requis = pieces_requises(modele)
        par_piece = {}
        mini = None
        for piece in requis:
            fiche = articles_index.get(_cle(modele, piece))
            qte = int((fiche or {}).get("quantite") or 0)
            par_piece[piece] = qte
            mini = qte if mini is None else min(mini, qte)
        capacites.append(
            dict(
                modele=modele,
                capacite=int(mini or 0),
                pieces=par_piece,
                ecran=type_ecran(modele),
            )
        )
    return capacites


def payload_stock(root=None, chemin=None, cfg=None, query=None):
    """GET /api/pieces/stock — inventaire, PMP, alertes, capacité."""
    cfg = cfg or {}
    query = query or {}
    stock = charger_stock(root, chemin)
    index = _articles_indexes(stock)
    articles = sorted(index.values(), key=lambda a: (a["modele"], a["piece"]))
    filtre = query.get("modele")
    if filtre:
        nom = normaliser_modele(filtre)
        articles = [a for a in articles if a["modele"] == nom]
    valeur = round(sum(float(a.get("valeur_eur") or 0.0) for a in index.values()), 2)
    alertes = alertes_stock(list(index.values()))
    capacites = capacite_reparation(index)
    if filtre:
        nom = normaliser_modele(filtre)
        capacites = [c for c in capacites if c["modele"] == nom]
        alertes = [a for a in alertes if a["modele"] == nom]
    mouvements = list(stock.get("mouvements") or [])
    try:
        limite = int(query.get("limite") or 40)
    except (TypeError, ValueError):
        limite = 40
    limite = max(0, min(limite, 200))
    return dict(
        ok=True,
        dry_run=bool(cfg.get("dry_run", True)),
        source_annonces=str(cfg.get("source_annonces", "dossier")),
        autocop=bool(cfg.get("autocop", False)),
        fuseau="Europe/Paris",
        articles=articles,
        nb_articles=len(articles),
        valeur_immobilisee_eur=valeur,
        alertes=alertes,
        nb_alertes=len(alertes),
        capacite_reparation=capacites,
        mouvements=mouvements[-limite:][::-1],
        modeles=list(MODELES),
        types_pieces=list(TYPES_PIECES),
    )


# Pièce du stock -> défaut dont le prix est dans la grille unique couts_reparation.
_PIECE_VERS_DEFAUT = {
    "ecran_oled": "ecran_casse",
    "ecran_lcd": "ecran_casse",
    "batterie": "batterie_faible",
    "vitre_arriere": "dos_casse",
    "connecteur_charge": "connecteur_charge",
    "camera": "camera_hs",
}

LIBELLES_PIECES = {
    "ecran_oled": "Écran OLED",
    "ecran_lcd": "Écran LCD",
    "batterie": "Batterie",
    "vitre_arriere": "Vitre arrière",
    "connecteur_charge": "Connecteur de charge",
    "camera": "Caméra",
    "kit_joints": "Kit joints",
}


def _prix_unitaire_cts(modele, piece):
    """Prix unitaire de la grille unique, en centimes entiers ; None si inconnu."""
    defaut = _PIECE_VERS_DEFAUT.get(piece)
    if not defaut:
        return None
    try:
        import couts_reparation

        prix = couts_reparation.prix_piece(modele, defaut)
    except Exception:
        return None
    return int(round(float(prix) * 100))


def liste_pieces_a_commander(besoins, root=None, chemin=None):
    """Liste groupée des pièces à commander (R5).

    besoins : itérable de couples (modele, piece) ou de dicts
    {"modele", "piece", "quantite", "telephone"}. Regroupe par (modèle, pièce),
    compare au stock actuel et calcule la quantité nette à commander.

    ``telephones`` dit pour quels deals commander : le stock sert d'abord les besoins sans
    deal, puis les deals les plus anciens. ``sans_telephone`` compte ce qui reste sans deal.
    """
    groupes = {}
    for brut in besoins or []:
        telephone = None
        if isinstance(brut, dict):
            modele, piece, qte = brut.get("modele"), brut.get("piece"), brut.get("quantite", 1)
            telephone = brut.get("telephone")
        else:
            try:
                modele, piece = brut[0], brut[1]
            except (TypeError, IndexError, KeyError):
                continue
            qte = brut[2] if len(brut) > 2 else 1
        try:
            modele = normaliser_modele(modele)
            piece = normaliser_piece(piece)
            qte = int(qte)
        except (TypeError, ValueError):
            continue
        if qte <= 0:
            continue
        cle = (modele, piece)
        groupes.setdefault(cle, []).extend([telephone] * qte)

    index = _articles_indexes(charger_stock(root, chemin))
    lignes = []
    total_cts = 0
    total_a_commander = 0
    for modele, piece in sorted(groupes):
        attente = sorted(groupes[modele, piece], key=lambda t: (t is not None, t or 0))
        besoin = len(attente)
        fiche = index.get(_cle(modele, piece)) or {}
        en_stock = int(fiche.get("quantite") or 0)
        restants = attente[max(0, en_stock):]
        a_commander = len(restants)
        unitaire = _prix_unitaire_cts(modele, piece)
        cout = None if unitaire is None else unitaire * a_commander
        if cout:
            total_cts += cout
        total_a_commander += a_commander
        lignes.append(
            dict(
                modele=modele,
                piece=piece,
                libelle=LIBELLES_PIECES.get(piece, piece),
                besoin=besoin,
                en_stock=en_stock,
                a_commander=a_commander,
                telephones=[t for t in restants if t is not None],
                sans_telephone=sum(t is None for t in restants),
                prix_unitaire_cts=unitaire,
                prix_unitaire_eur=None if unitaire is None else round(unitaire / 100, 2),
                cout_total_cts=cout,
                cout_total_eur=None if cout is None else round(cout / 100, 2),
            )
        )
    return dict(
        lignes=lignes,
        nb_lignes=len(lignes),
        nb_a_commander=total_a_commander,
        cout_total_cts=total_cts,
        cout_total_eur=round(total_cts / 100, 2),
    )
