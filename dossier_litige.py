"""Bouclier anti-arnaque Vinted : dossiers de preuve avant expédition.

Enregistre IMEI (Luhn) ou numéro de série, poids, suivi, checklist photo/vidéo,
score de complétude, texte support Vinted et export HTML échappé. Stockage
JSON atomique, fuseau Europe/Paris avec repli Windows sans tzdata.
Aucun secret, aucun appel réseau.
"""
from __future__ import annotations

import html
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path

from fichiers import ecrire_json, lire_json
from securite_vinted import FUSEAU

FICHIER_DEFAUT = Path("simulation") / "dossiers_litige.json"

CATEGORIES = ("iphone", "ram_ddr5", "autre")
STATUTS = ("pret_expedition", "expedie", "litige_ouvert", "clos")
CHECKLIST_CLES = (
    "photo_identifiant",
    "photo_test_fonctionnel",
    "photo_emballage_etiquette",
    "video_fermeture",
)
LIBELLES_PREUVE = {
    "photo_identifiant": "Photo de l'identifiant (IMEI / n° de série)",
    "photo_test_fonctionnel": "Photo ou capture du test fonctionnel",
    "photo_emballage_etiquette": "Photo de l'emballage et de l'étiquette",
    "video_fermeture": "Vidéo de fermeture du colis",
}

# Pondération du score 0–100 : champs d'expédition + 4 preuves.
_POIDS_SCORE = {
    "identifiant": 15,
    "poids": 10,
    "suivi": 10,
    "transporteur": 5,
    "photo_identifiant": 15,
    "photo_test_fonctionnel": 15,
    "photo_emballage_etiquette": 15,
    "video_fermeture": 15,
}

_ALIAS_CATEGORIE = {
    "iphone": "iphone",
    "ios": "iphone",
    "telephone": "iphone",
    "téléphone": "iphone",
    "ram_ddr5": "ram_ddr5",
    "ram": "ram_ddr5",
    "ddr5": "ram_ddr5",
    "ram ddr5": "ram_ddr5",
    "autre": "autre",
    "other": "autre",
}
_ALIAS_STATUT = {
    "pret_expedition": "pret_expedition",
    "pret": "pret_expedition",
    "prêt": "pret_expedition",
    "pret a expedier": "pret_expedition",
    "expedie": "expedie",
    "expédié": "expedie",
    "envoye": "expedie",
    "envoyé": "expedie",
    "litige_ouvert": "litige_ouvert",
    "litige": "litige_ouvert",
    "ouvert": "litige_ouvert",
    "clos": "clos",
    "ferme": "clos",
    "fermé": "clos",
    "resolu": "clos",
    "résolu": "clos",
}

_IMEI_CHIFFRES = re.compile(r"^\d{15}$")
_SERIE_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ /-]{1,62}$")
_SUIVI_OK = re.compile(r"^[A-Z0-9]{6,32}$")
_ID_OK = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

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


def _texte(valeur, maxi=180):
    return " ".join(str(valeur or "").split())[:maxi]


def luhn_valide(numero):
    """True si la chaîne de chiffres satisfait la formule de Luhn."""
    texte = str(numero or "")
    if not texte.isdigit() or not texte:
        return False
    total = 0
    for i, ch in enumerate(reversed(texte)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def valider_imei(valeur):
    """IMEI 15 chiffres, contrôle de Luhn obligatoire."""
    chiffres = re.sub(r"\D", "", str(valeur or ""))
    if not _IMEI_CHIFFRES.fullmatch(chiffres):
        raise ValueError("IMEI : 15 chiffres requis")
    if not luhn_valide(chiffres):
        raise ValueError("IMEI invalide (formule de Luhn)")
    return chiffres


def valider_serie(valeur):
    """Numéro de série / référence barrette RAM, sans caractères d'injection."""
    texte = " ".join(str(valeur or "").split())
    if not texte:
        raise ValueError("Numéro de série / référence requis")
    if any(c in texte for c in "<>\"'`\\;{}[]"):
        raise ValueError("Numéro de série invalide")
    if not _SERIE_OK.fullmatch(texte):
        raise ValueError("Numéro de série / référence invalide")
    return texte


def normaliser_categorie(valeur, defaut="autre"):
    if valeur in (None, ""):
        return defaut
    brut = str(valeur).strip().lower().replace("-", "_")
    brut_espace = " ".join(brut.replace("_", " ").split())
    if brut in _ALIAS_CATEGORIE:
        return _ALIAS_CATEGORIE[brut]
    if brut_espace in _ALIAS_CATEGORIE:
        return _ALIAS_CATEGORIE[brut_espace]
    raise ValueError("Catégorie inconnue (iphone, ram_ddr5, autre)")


def normaliser_statut(valeur, defaut="pret_expedition"):
    if valeur in (None, ""):
        return defaut
    brut = str(valeur).strip().lower().replace("-", "_")
    brut_espace = " ".join(brut.replace("_", " ").split())
    compact = brut.replace(" ", "_")
    if compact in STATUTS:
        return compact
    if brut in _ALIAS_STATUT:
        return _ALIAS_STATUT[brut]
    if brut_espace in _ALIAS_STATUT:
        return _ALIAS_STATUT[brut_espace]
    raise ValueError("Statut dossier inconnu")


def valider_identifiant(categorie, valeur):
    cat = normaliser_categorie(categorie)
    if cat == "iphone":
        return valider_imei(valeur)
    if cat == "ram_ddr5":
        return valider_serie(valeur)
    texte = " ".join(str(valeur or "").split())
    if not texte:
        raise ValueError("Identifiant matériel requis")
    chiffres = re.sub(r"\D", "", texte)
    if _IMEI_CHIFFRES.fullmatch(chiffres) and len(texte) <= 20:
        return valider_imei(texte)
    return valider_serie(texte)


def _poids_grammes(valeur):
    if valeur in (None, ""):
        return None
    try:
        n = int(round(float(str(valeur).replace(",", ".").replace(" ", ""))))
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Poids du colis invalide") from exc
    if n <= 0 or n > 50_000:
        raise ValueError("Poids du colis hors bornes (1–50000 g)")
    return n


def _suivi(valeur):
    if valeur in (None, ""):
        return ""
    texte = str(valeur).strip().upper().replace(" ", "").replace("-", "")
    if not _SUIVI_OK.fullmatch(texte):
        raise ValueError("Numéro de suivi invalide")
    return texte


def _preuve_presente(valeur):
    if valeur in (True, 1, "1", "true", "oui", "ok", "present", "présent"):
        return True
    if isinstance(valeur, dict):
        if valeur.get("present") in (True, 1, "1", "true", "oui"):
            return True
        if valeur.get("ok") in (True, 1, "1", "true", "oui"):
            return True
        if valeur.get("horodatage"):
            return True
    if isinstance(valeur, str) and valeur.strip() and valeur.strip().lower() not in {
        "0",
        "false",
        "non",
        "absent",
    }:
        return True
    return False


def normaliser_checklist(brut, maintenant=None, precedente=None):
    """Checklist des 4 preuves, horodatée Europe/Paris dès qu'une preuve est fournie."""
    brut = brut if isinstance(brut, dict) else {}
    precedente = precedente if isinstance(precedente, dict) else {}
    iso = _iso(maintenant)
    out = {}
    for cle in CHECKLIST_CLES:
        ancien = precedente.get(cle) if isinstance(precedente.get(cle), dict) else {}
        fourni = brut.get(cle, None)
        if fourni is None and cle in precedente:
            present = _preuve_presente(precedente.get(cle))
            horo = ""
            if isinstance(precedente.get(cle), dict):
                horo = str(precedente[cle].get("horodatage") or "")
            elif present:
                horo = iso
            out[cle] = dict(present=bool(present), horodatage=horo if present else "")
            continue
        present = _preuve_presente(fourni) if fourni is not None else _preuve_presente(ancien)
        horo = ""
        if isinstance(fourni, dict) and fourni.get("horodatage"):
            horo = _texte(fourni.get("horodatage"), 40)
        elif present:
            if isinstance(ancien, dict) and ancien.get("horodatage"):
                horo = str(ancien.get("horodatage"))
            else:
                horo = iso
        out[cle] = dict(present=bool(present), horodatage=horo if present else "")
    return out


def score_completude(dossier):
    """Score 0–100 : identifiant, poids, suivi, transporteur et 4 preuves."""
    dossier = dossier or {}
    score = 0
    if str(dossier.get("identifiant_materiel") or "").strip():
        score += _POIDS_SCORE["identifiant"]
    try:
        poids = int(dossier.get("poids_grammes") or 0)
    except (TypeError, ValueError):
        poids = 0
    if poids > 0:
        score += _POIDS_SCORE["poids"]
    if str(dossier.get("numero_suivi") or "").strip():
        score += _POIDS_SCORE["suivi"]
    if str(dossier.get("transporteur") or "").strip():
        score += _POIDS_SCORE["transporteur"]
    checklist = dossier.get("checklist") or {}
    for cle in CHECKLIST_CLES:
        if _preuve_presente(checklist.get(cle)):
            score += _POIDS_SCORE[cle]
    return max(0, min(100, int(score)))


def chemin_stockage(root=None, chemin=None):
    if chemin:
        return Path(chemin)
    if root is None:
        return FICHIER_DEFAUT
    return Path(root) / FICHIER_DEFAUT


def _vide():
    return {"version": 1, "dossiers": []}


class DossierIntrouvable(ValueError):
    code_http = 404


class FichierLitigesIllisible(ValueError):
    code_http = 409


def _stock_pour_ecrire(root, chemin):
    """Stock à fusionner ; un fichier existant mais illisible n'est jamais remplacé."""
    cible = chemin_stockage(root, chemin)
    if cible.is_file() and cible.stat().st_size:
        try:
            data = lire_json(cible)
        except (OSError, ValueError, TypeError) as exc:
            raise FichierLitigesIllisible(cible.name + " illisible, rien n'a été enregistré") from exc
        if not isinstance(data, dict) or not isinstance(data.get("dossiers"), list):
            raise FichierLitigesIllisible(cible.name + " illisible, rien n'a été enregistré")
    try:
        return charger_dossiers(root, chemin)
    except (OSError, ValueError, TypeError) as exc:
        raise FichierLitigesIllisible(cible.name + " illisible, rien n'a été enregistré") from exc


def charger_dossiers(root=None, chemin=None):
    cible = chemin_stockage(root, chemin)
    if not cible.is_file():
        return _vide()
    try:
        data = lire_json(cible)
    except FileNotFoundError:
        return _vide()
    except (OSError, ValueError, TypeError):
        return _vide()
    if not isinstance(data, dict):
        return _vide()
    dossiers = data.get("dossiers")
    if not isinstance(dossiers, list):
        dossiers = []
    propres = [d for d in dossiers if isinstance(d, dict)]
    return {"version": int(data.get("version") or 1), "dossiers": propres}


def sauver_dossiers(data, root=None, chemin=None):
    cible = chemin_stockage(root, chemin)
    cible.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "dossiers": list((data or {}).get("dossiers") or []),
    }
    ecrire_json(cible, payload, indent=2)
    return payload


def _id_dossier(valeur):
    texte = str(valeur or "").strip()
    if not texte:
        return uuid.uuid4().hex[:16]
    if not _ID_OK.fullmatch(texte):
        raise ValueError("Identifiant de dossier invalide")
    return texte


def valider_dossier(data, precedent=None, maintenant=None):
    if not isinstance(data, dict):
        raise ValueError("Dossier litige invalide")
    precedent = precedent if isinstance(precedent, dict) else {}
    fusion = dict(precedent)
    for cle, valeur in data.items():
        if valeur is not None:
            fusion[cle] = valeur
    categorie = normaliser_categorie(
        fusion.get("categorie") or fusion.get("niche") or "autre"
    )
    identifiant = valider_identifiant(
        categorie,
        fusion.get("identifiant_materiel")
        or fusion.get("imei")
        or fusion.get("numero_serie")
        or fusion.get("serial"),
    )
    titre = _texte(fusion.get("titre") or fusion.get("article") or "", 160)
    if not titre:
        raise ValueError("Titre de l'article requis")
    reference = _texte(
        fusion.get("reference_lot") or fusion.get("lot") or fusion.get("article_crm_id") or "",
        64,
    )
    poids = _poids_grammes(
        fusion.get("poids_grammes", fusion.get("poids", fusion.get("poids_g")))
    )
    suivi = _suivi(fusion.get("numero_suivi") or fusion.get("suivi") or "")
    transporteur = _texte(fusion.get("transporteur") or "", 40)
    commande = _texte(
        fusion.get("numero_commande") or fusion.get("commande") or fusion.get("order_id") or "",
        64,
    )
    statut = normaliser_statut(fusion.get("statut"), defaut=precedent.get("statut") or "pret_expedition")
    checklist_src = fusion.get("checklist")
    if not isinstance(checklist_src, dict):
        checklist_src = {cle: fusion.get(cle) for cle in CHECKLIST_CLES if cle in fusion}
    checklist = normaliser_checklist(
        checklist_src, maintenant=maintenant, precedente=precedent.get("checklist")
    )
    maintenant_iso = _iso(maintenant)
    dossier = dict(
        id=_id_dossier(fusion.get("id") or precedent.get("id")),
        reference_lot=reference,
        titre=titre,
        categorie=categorie,
        identifiant_materiel=identifiant,
        type_identifiant="imei" if categorie == "iphone" else "serie",
        poids_grammes=poids,
        numero_suivi=suivi,
        transporteur=transporteur,
        numero_commande=commande,
        checklist=checklist,
        statut=statut,
        notes=_texte(fusion.get("notes") or "", 400),
        cree_at=precedent.get("cree_at") or maintenant_iso,
        maj_at=maintenant_iso,
        fuseau="Europe/Paris",
    )
    dossier["score_completude"] = score_completude(dossier)
    dossier["complet"] = dossier["score_completude"] >= 100
    return dossier


def enregistrer_dossier(data, root=None, chemin=None, maintenant=None):
    """Crée ou met à jour un dossier. Écriture JSON atomique."""
    if not isinstance(data, dict):
        raise ValueError("Corps JSON attendu")
    with _VERROU:
        stock = _stock_pour_ecrire(root, chemin)
        ident = str(data.get("id") or "").strip()
        precedent = None
        if ident:
            for fiche in stock["dossiers"]:
                if str(fiche.get("id")) == ident:
                    precedent = fiche
                    break
        dossier = valider_dossier(data, precedent=precedent, maintenant=maintenant)
        restants = [d for d in stock["dossiers"] if str(d.get("id")) != dossier["id"]]
        restants.append(dossier)
        restants.sort(key=lambda d: str(d.get("maj_at") or ""), reverse=True)
        sauver_dossiers({"dossiers": restants}, root=root, chemin=chemin)
    return dossier


def trouver_dossier(ident, root=None, chemin=None):
    ident = str(ident or "").strip()
    if not ident:
        raise ValueError("Identifiant de dossier requis")
    for fiche in charger_dossiers(root, chemin).get("dossiers") or []:
        if str(fiche.get("id")) == ident:
            return dict(fiche)
    raise DossierIntrouvable("Dossier litige introuvable")


def texte_reponse_vinted(dossier, maintenant=None):
    """Texte professionnel prêt à coller au support Vinted."""
    dossier = dossier or {}
    quand = maintenant_paris(maintenant)
    horo = quand.strftime("%d/%m/%Y %H:%M")
    cat = dossier.get("categorie") or "autre"
    ident_label = "IMEI" if cat == "iphone" else "N° de série / référence"
    lignes = [
        "Bonjour,",
        "",
        "Je vous transmets le dossier de preuves constitué avant expédition "
        "pour la commande concernée. Les éléments ci-dessous ont été relevés "
        "et horodatés (heure de Paris).",
        "",
        f"Numéro de commande : {dossier.get('numero_commande') or 'non renseigné'}",
        f"Référence lot CRM : {dossier.get('reference_lot') or 'non renseignée'}",
        f"Article : {dossier.get('titre') or 'non renseigné'}",
        f"Catégorie : {cat}",
        f"{ident_label} : {dossier.get('identifiant_materiel') or 'non renseigné'}",
        f"Poids exact du colis emballé : {dossier.get('poids_grammes') or 'non renseigné'} g",
        f"Transporteur : {dossier.get('transporteur') or 'non renseigné'}",
        f"Numéro de suivi : {dossier.get('numero_suivi') or 'non renseigné'}",
        f"Statut du dossier : {dossier.get('statut') or 'pret_expedition'}",
        f"Score de complétude des preuves : {int(dossier.get('score_completude') or 0)} %",
        f"Horodatage du présent récapitulatif : {horo} (Europe/Paris)",
        "",
        "Preuves horodatées :",
    ]
    checklist = dossier.get("checklist") or {}
    for cle in CHECKLIST_CLES:
        preuve = checklist.get(cle) if isinstance(checklist.get(cle), dict) else {}
        present = _preuve_presente(checklist.get(cle))
        libelle = LIBELLES_PREUVE[cle]
        if present:
            stamp = preuve.get("horodatage") or dossier.get("maj_at") or horo
            lignes.append(f"- {libelle} : fournie, horodatée {stamp}")
        else:
            lignes.append(f"- {libelle} : non fournie")
    lignes.extend(
        [
            "",
            "L'article expédié correspond à l'identifiant matériel indiqué. "
            "Le poids du colis a été relevé après fermeture. "
            "Je reste à votre disposition pour tout complément.",
            "",
            "Cordialement",
        ]
    )
    return "\n".join(lignes)


def _esc(valeur):
    return html.escape(str(valeur if valeur is not None else ""), quote=True)


def export_html(dossier, maintenant=None):
    """Export HTML autonome, échappement strict anti-XSS, prêt à imprimer / PDF."""
    dossier = dossier or {}
    quand = maintenant_paris(maintenant)
    horo = quand.strftime("%d/%m/%Y %H:%M:%S")
    cat = dossier.get("categorie") or "autre"
    ident_label = "IMEI" if cat == "iphone" else "N° de série / référence"
    lignes_preuve = []
    checklist = dossier.get("checklist") or {}
    for cle in CHECKLIST_CLES:
        preuve = checklist.get(cle) if isinstance(checklist.get(cle), dict) else {}
        present = _preuve_presente(checklist.get(cle))
        etat = "fournie" if present else "manquante"
        stamp = preuve.get("horodatage") or "—"
        lignes_preuve.append(
            "<tr>"
            f"<td>{_esc(LIBELLES_PREUVE[cle])}</td>"
            f"<td>{_esc(etat)}</td>"
            f"<td>{_esc(stamp)}</td>"
            "</tr>"
        )
    texte = texte_reponse_vinted(dossier, maintenant=maintenant)
    return (
        "<!DOCTYPE html>\n"
        '<html lang="fr">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>Dossier litige {_esc(dossier.get('id') or '')}</title>\n"
        "<style>\n"
        "body{font-family:Georgia,serif;margin:24px;color:#111;background:#fff;}\n"
        "h1{font-size:1.4rem;margin:0 0 8px;}\n"
        "table{border-collapse:collapse;width:100%;margin:12px 0;}\n"
        "th,td{border:1px solid #ccc;padding:6px 8px;text-align:left;vertical-align:top;}\n"
        "th{background:#f4f4f4;}\n"
        "pre{white-space:pre-wrap;border:1px solid #ddd;padding:12px;background:#fafafa;}\n"
        ".meta{color:#444;font-size:0.95rem;}\n"
        "@media print{body{margin:12px;} pre{border:none;padding:0;}}\n"
        "</style>\n"
        "</head>\n"
        "<body>\n"
        "<h1>Dossier de preuves Vinted</h1>\n"
        f'<p class="meta">Export du {_esc(horo)} (Europe/Paris) · '
        f"identifiant {_esc(dossier.get('id') or '')}</p>\n"
        "<table>\n"
        "<tbody>\n"
        f"<tr><th>Référence lot CRM</th><td>{_esc(dossier.get('reference_lot') or '')}</td></tr>\n"
        f"<tr><th>Titre</th><td>{_esc(dossier.get('titre') or '')}</td></tr>\n"
        f"<tr><th>Catégorie</th><td>{_esc(cat)}</td></tr>\n"
        f"<tr><th>{_esc(ident_label)}</th><td>{_esc(dossier.get('identifiant_materiel') or '')}</td></tr>\n"
        f"<tr><th>Poids emballé</th><td>{_esc(dossier.get('poids_grammes') or '')} g</td></tr>\n"
        f"<tr><th>Transporteur</th><td>{_esc(dossier.get('transporteur') or '')}</td></tr>\n"
        f"<tr><th>N° de suivi</th><td>{_esc(dossier.get('numero_suivi') or '')}</td></tr>\n"
        f"<tr><th>N° de commande</th><td>{_esc(dossier.get('numero_commande') or '')}</td></tr>\n"
        f"<tr><th>Statut</th><td>{_esc(dossier.get('statut') or '')}</td></tr>\n"
        f"<tr><th>Score de complétude</th><td>{_esc(dossier.get('score_completude') or 0)} %</td></tr>\n"
        f"<tr><th>Créé le</th><td>{_esc(dossier.get('cree_at') or '')}</td></tr>\n"
        f"<tr><th>Mis à jour le</th><td>{_esc(dossier.get('maj_at') or '')}</td></tr>\n"
        "</tbody>\n"
        "</table>\n"
        "<h2>Checklist des preuves</h2>\n"
        "<table>\n"
        "<thead><tr><th>Preuve</th><th>État</th><th>Horodatage</th></tr></thead>\n"
        "<tbody>\n"
        + "\n".join(lignes_preuve)
        + "\n</tbody>\n"
        "</table>\n"
        "<h2>Texte support Vinted</h2>\n"
        f"<pre>{_esc(texte)}</pre>\n"
        "</body>\n"
        "</html>\n"
    )


def enrichir_dossier(dossier, maintenant=None):
    fiche = dict(dossier or {})
    fiche["score_completude"] = score_completude(fiche)
    fiche["complet"] = fiche["score_completude"] >= 100
    fiche["texte_vinted"] = texte_reponse_vinted(fiche, maintenant=maintenant)
    return fiche


def lister_dossiers(root=None, chemin=None, maintenant=None):
    stock = charger_dossiers(root, chemin)
    fiches = [enrichir_dossier(d, maintenant=maintenant) for d in stock.get("dossiers") or []]
    incomplets = [d for d in fiches if int(d.get("score_completude") or 0) < 100]
    litiges = [d for d in fiches if d.get("statut") == "litige_ouvert"]
    compteurs = {s: 0 for s in STATUTS}
    for fiche in fiches:
        statut = fiche.get("statut")
        if statut in compteurs:
            compteurs[statut] += 1
    return dict(
        ok=True,
        dossiers=fiches,
        nb=len(fiches),
        nb_incomplets=len(incomplets),
        nb_litiges_ouverts=len(litiges),
        incomplets=incomplets,
        litiges_ouverts=litiges,
        compteurs=compteurs,
        fuseau="Europe/Paris",
        fichier=str(chemin_stockage(root, chemin)),
    )


def payload_dossiers(root, cfg=None, query=None, chemin=None, maintenant=None):
    cfg = cfg or {}
    payload = lister_dossiers(root, chemin=chemin, maintenant=maintenant)
    payload["dry_run"] = bool(cfg.get("dry_run", True))
    payload["source_annonces"] = str(cfg.get("source_annonces", "dossier"))
    payload["autocop"] = bool(cfg.get("autocop", False))
    return payload


def payload_export_html(root, ident, chemin=None, maintenant=None):
    dossier = trouver_dossier(ident, root=root, chemin=chemin)
    return export_html(dossier, maintenant=maintenant)
