"""Trésorerie & runway : cash libre, capital immobilisé, budget du prochain achat, objectif.

Lecture du CRM (inventaire, carnet de pièces). Montants en centimes entiers.
Les réglages (capital initial, objectif, réserve) vivent dans une table additive
tresorerie_reglages de crm.sqlite, écrite sous BEGIN IMMEDIATE avec version + empreinte.
Aucun achat, aucun message, aucun appel réseau.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import sqlite3
import time
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

import crm
from fiscalite_resell import FUSEAU, resoudre_taux_urssaf
from recap_reparation import euros_cts, mention_marge_urssaf

CAPITAL_INITIAL_DEFAUT_CTS = 23000  # 230 €
OBJECTIF_DEFAUT_CTS = 100000  # 1 000 €
RESERVE_DEFAUT_CTS = 0
MARGE_CIBLE_INITIALE_CTS = 5500  # 55 € par cycle tant qu'aucune vente réelle n'est close
MONTANT_MAX_CTS = 100_000_000  # 1 000 000 € : au-delà, erreur de saisie
AUCUNE_VENTE = "aucune vente réelle encore enregistrée"

TABLE_REGLAGES = """CREATE TABLE IF NOT EXISTS tresorerie_reglages(
    id INTEGER PRIMARY KEY CHECK (id = 1),
    capital_initial_cts INTEGER NOT NULL,
    objectif_cts INTEGER NOT NULL,
    reserve_securite_cts INTEGER NOT NULL,
    version INTEGER NOT NULL,
    empreinte TEXT NOT NULL,
    updated_at REAL)"""

_CHAMPS_REGLAGES = ("capital_initial_cts", "objectif_cts", "reserve_securite_cts")


def _erreur(message, code):
    exc = ValueError(message)
    exc.code_http = code
    return exc


def empreinte_reglages(reglages):
    contenu = json.dumps({c: int(reglages[c]) for c in _CHAMPS_REGLAGES}, sort_keys=True)
    return hashlib.sha256(contenu.encode("utf-8")).hexdigest()


def _defauts():
    r = dict(
        capital_initial_cts=CAPITAL_INITIAL_DEFAUT_CTS,
        objectif_cts=OBJECTIF_DEFAUT_CTS,
        reserve_securite_cts=RESERVE_DEFAUT_CTS,
        version=0,
    )
    r["empreinte"] = empreinte_reglages(r)
    r["source_reglages"] = "defaut"
    return r


def _lire_reglages_db(db):
    try:
        ligne = db.execute("SELECT * FROM tresorerie_reglages WHERE id=1").fetchone()
    except sqlite3.OperationalError:
        return _defauts()  # table pas encore créée : valeurs par défaut
    if ligne is None:
        return _defauts()
    ligne = dict(ligne)
    r = {c: int(ligne.get(c) or 0) for c in _CHAMPS_REGLAGES}
    r["version"] = int(ligne.get("version") or 0)
    r["empreinte"] = empreinte_reglages(r)
    r["source_reglages"] = "enregistre"
    return r


def lire_reglages(root):
    """Réglages enregistrés, ou défauts (230 € / 1 000 € / 0 €). Lecture seule."""
    chemin = Path(root) / "crm.sqlite"
    if not chemin.is_file():
        return _defauts()
    try:
        with closing(sqlite3.connect(f"file:{chemin.as_posix()}?mode=ro", uri=True, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            return _lire_reglages_db(db)
    except sqlite3.Error:
        return _defauts()


def _montant(valeur, nom, mini=0):
    # type() et non isinstance() : True est un int en Python.
    if type(valeur) is not int or not mini <= valeur <= MONTANT_MAX_CTS:
        raise ValueError(f"{nom} invalide (centimes entiers, de {mini // 100} € à {MONTANT_MAX_CTS // 100} €)")
    return valeur


def enregistrer_reglages(root, data):
    """POST /api/tresorerie/reglages. version + empreinte lues au GET ; 409 si changées."""
    if not isinstance(data, dict):
        raise ValueError("Corps JSON attendu")
    version, attendue = data.get("version"), data.get("empreinte")
    if type(version) is not int or not isinstance(attendue, str):
        raise ValueError("Version et empreinte requises")
    with crm.database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(TABLE_REGLAGES)
        actuel = _lire_reglages_db(db)
        if version != actuel["version"] or attendue != actuel["empreinte"]:
            raise _erreur("Réglages de trésorerie modifiés entre-temps : recharge la page", 409)
        nouveau = {}
        for champ, nom, mini in (
            ("capital_initial_cts", "Capital initial", 0),
            ("objectif_cts", "Objectif", 1),
            ("reserve_securite_cts", "Réserve de sécurité", 0),
        ):
            nouveau[champ] = _montant(data[champ], nom, mini) if champ in data else actuel[champ]
        if not any(c in data for c in _CHAMPS_REGLAGES):
            raise ValueError("Aucun réglage à enregistrer")
        nouveau["version"] = actuel["version"] + 1
        nouveau["empreinte"] = empreinte_reglages(nouveau)
        db.execute(
            """INSERT INTO tresorerie_reglages(id,capital_initial_cts,objectif_cts,reserve_securite_cts,version,empreinte,updated_at)
               VALUES(1,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET
                 capital_initial_cts=excluded.capital_initial_cts, objectif_cts=excluded.objectif_cts,
                 reserve_securite_cts=excluded.reserve_securite_cts, version=excluded.version,
                 empreinte=excluded.empreinte, updated_at=excluded.updated_at""",
            (
                nouveau["capital_initial_cts"], nouveau["objectif_cts"], nouveau["reserve_securite_cts"],
                nouveau["version"], nouveau["empreinte"], time.time(),
            ),
        )
    nouveau["source_reglages"] = "enregistre"
    return dict(ok=True, reglages=nouveau)


def _colonnes(db, table):
    try:
        return {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error:
        return set()


def _charger(root):
    """(deals, pièces par deal) ; listes vides si la base ou la table manque."""
    chemin = Path(root) / "crm.sqlite"
    if not chemin.is_file():
        return [], {}
    with closing(sqlite3.connect(f"file:{chemin.as_posix()}?mode=ro", uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        if not _colonnes(db, "inventaire"):
            return [], {}
        deals = [dict(r) for r in db.execute("SELECT * FROM inventaire ORDER BY id")]
        pieces = {}
        if _colonnes(db, "pieces_posees"):
            for p in db.execute("SELECT * FROM pieces_posees ORDER BY id"):
                pieces.setdefault(p["deal_id"], []).append(dict(p))
    return deals, pieces


def _est_tel(item):
    try:
        import reparation_crm

        return bool(reparation_crm.est_telephone(item))
    except Exception:
        return str(item.get("niche") or "").strip().lower() == "iphone"


def _est_ram(item):
    niche = str(item.get("niche") or "").strip().lower()
    return niche in ("ddr5", "ddr4", "ram", "ram_ddr5") and not _est_tel(item)


def _cout_stock_cts(item, pieces):
    """Argent sorti pour un article : achat + frais + pièces nettes des remboursements reçus."""
    base = int(item.get("prix_achat_cts") or 0) + int(item.get("frais_vinted_cts") or 0)
    if pieces:
        return base + sum(crm.cout_net_cts(p) for p in pieces)
    return base + int(item.get("cout_reparation_cts") or 0)


def _cotisations(vente, taux):
    return int(round(int(vente) * float(taux or 0)))


def _vendu_clos(item):
    return item.get("statut") == "vendu" and item.get("prix_revente_reel_cts") not in (None, "")


def resume_tresorerie(root, cfg=None, maintenant=None):
    """GET /api/tresorerie/resume : bilan en centimes entiers, libellés compris."""
    return _calculer_resume(root, cfg, maintenant, *_charger(root))


def resume_rotation(root, cfg=None, maintenant=None):
    """Le détail des niches et le disponible reposent sur le même inventaire."""
    from rotation_crm import rotation

    deals, carnets = _charger(root)
    resume = _calculer_resume(root, cfg, maintenant, deals, carnets)
    couts = {d["id"]: _cout_stock_cts(d, carnets.get(d["id"])) for d in deals}
    resultat = rotation(deals, resume["genere_at"], couts=couts)
    resultat["tresorerie"] = {cle: resume[cle] for cle in (
        "capital_initial_cts", "reserve_securite_cts", "cash_disponible_cts",
        "cash_en_transit_cts", "immobilise_total_cts", "budget_prochain_achat_cts",
        "nb_vendus_sans_prix", "source_reglages",
    )}
    return resultat


def _calculer_resume(root, cfg, maintenant, deals, carnets):
    maintenant = time.time() if maintenant is None else float(maintenant)
    reglages = lire_reglages(root)
    try:
        taux = float(resoudre_taux_urssaf(root=root, cfg=cfg) or 0)
    except Exception:
        taux = 0.0

    ventes_nettes = encaisse = cotis_total = 0
    atelier = en_vente = ram = sav = depenses_stock = 0
    cash_en_transit = nb_ventes_en_transit = 0
    marges, delais = [], []
    nb_vendus_sans_prix = 0
    for d in deals:
        statut = d.get("statut")
        if statut == "annule":
            continue
        pieces = carnets.get(d["id"], [])
        cout = _cout_stock_cts(d, pieces)
        if statut == "vendu":
            if not _vendu_clos(d):
                nb_vendus_sans_prix += 1
                # Vendu sans prix saisi : montant inconnu, l'article reste compté immobilisé.
                depenses_stock += cout
                en_vente += cout
                continue
            vente = int(d["prix_revente_reel_cts"])
            cotis = _cotisations(vente, taux)
            marge = vente - cout - cotis
            ventes_nettes += marge
            encaisse += vente
            # Vente suivie pas encore encaissée : l'argent est encore chez Vinted/Leboncoin.
            # NULL, vide ou « encaisse » : vente historique, elle reste dans le cash libre.
            if str(d.get("statut_expedition") or "").strip().lower() in ("a_expedier", "en_transit", "livre"):
                cash_en_transit += vente
                nb_ventes_en_transit += 1
            cotis_total += cotis
            marges.append(marge)
            debut, fin = d.get("created_at"), d.get("vendu_at") or d.get("updated_at")
            if debut and fin and float(fin) >= float(debut):
                delais.append((float(fin) - float(debut)) / 86400)
            continue
        depenses_stock += cout
        if _est_ram(d):
            ram += cout
        elif statut == "en_vente":
            en_vente += cout
        else:
            atelier += cout
        for p in pieces:
            if (p.get("etat_sav") or "ok") == "rma_envoye":
                sav += max(0, int(p.get("cout_cts") or 0) - int(p.get("rembourse_cts") or 0))

    capital = reglages["capital_initial_cts"]
    cash = capital + ventes_nettes - depenses_stock - cash_en_transit
    budget = max(0, cash - reglages["reserve_securite_cts"])
    immobilise = atelier + en_vente + ram
    # Le cash en transit reste une valeur possédée : il ne sort pas de la valeur totale.
    valeur = cash + immobilise + cash_en_transit
    objectif = reglages["objectif_cts"]

    nb = len(marges)
    if nb:
        marge_moy = int(round(sum(marges) / nb))
        source = "ventes_reelles"
        s = "s" if nb > 1 else ""
        mention_source = f"basé sur {nb} vente{s} réelle{s}"
    else:
        marge_moy = MARGE_CIBLE_INITIALE_CTS
        source = "estimation_initiale"
        mention_source = f"estimation initiale (55 € / cycle) · {AUCUNE_VENTE}"
    delai_moyen = round(sum(delais) / len(delais), 1) if delais else None

    reste = objectif - valeur
    if reste <= 0:
        cycles = 0
    elif marge_moy > 0:
        cycles = -(-reste // marge_moy)
    else:
        cycles = None  # marge moyenne nulle ou négative : objectif inatteignable à ce rythme
    progression = 0.0 if objectif <= 0 else max(0.0, min(100.0, valeur * 100.0 / objectif))
    jours_estimes = None if cycles is None or delai_moyen is None else round(cycles * delai_moyen, 1)

    return dict(
        ok=True,
        lecture_seule=True,
        capital_initial_cts=capital,
        objectif_cts=objectif,
        reserve_securite_cts=reglages["reserve_securite_cts"],
        version=reglages["version"],
        empreinte=reglages["empreinte"],
        source_reglages=reglages["source_reglages"],
        ventes_nettes_cts=ventes_nettes,
        ventes_encaissees_cts=encaisse,
        cotisations_urssaf_cts=cotis_total,
        depenses_stock_non_vendu_cts=depenses_stock,
        immobilise_atelier_cts=atelier,
        immobilise_en_vente_cts=en_vente,
        immobilise_ram_cts=ram,
        sav_en_attente_cts=sav,
        immobilise_total_cts=immobilise,
        cash_disponible_cts=cash,
        cash_negatif=cash < 0,
        cash_en_transit_cts=cash_en_transit,
        nb_ventes_en_transit=nb_ventes_en_transit,
        budget_prochain_achat_cts=budget,
        valeur_totale_cts=valeur,
        nb_ventes_reelles=nb,
        nb_vendus_sans_prix=nb_vendus_sans_prix,
        marge_moyenne_reelle_cts=marge_moy if nb else None,
        marge_cycle_utilisee_cts=marge_moy,
        delai_moyen_jours=delai_moyen,
        source_projection=source,
        mention_source_projection=mention_source,
        cycles_restants_estimes=cycles,
        jours_restants_estimes=jours_estimes,
        progression_pct=round(progression, 1),
        taux_urssaf=taux,
        mention_marge_urssaf=mention_marge_urssaf(taux),
        libelles=dict(
            cash_disponible=euros_cts(cash),
            budget_prochain_achat=euros_cts(budget),
            immobilise_atelier=euros_cts(atelier),
            immobilise_en_vente=euros_cts(en_vente),
            immobilise_ram=euros_cts(ram),
            sav_en_attente=euros_cts(sav),
            immobilise_total=euros_cts(immobilise),
            ventes_nettes=euros_cts(ventes_nettes),
            valeur_totale=euros_cts(valeur),
            objectif=euros_cts(objectif),
            capital_initial=euros_cts(capital),
            cash_en_transit=euros_cts(cash_en_transit),
        ),
        note_sav="SAV en attente : déjà compté dans le stock, remboursé plus tard par le fournisseur (non ajouté au total).",
        genere_at=maintenant,
    )


def _virgule(v):
    return str(v).replace(".", ",")


def embed_tresorerie(resume):
    """Embed Discord concis de /tresorerie."""
    from style_discord import embed_systeme

    r = resume
    lib = r["libelles"]
    carte = embed_systeme(
        "💶 Trésorerie & prochain achat",
        "Lecture seule : cash libre, budget du prochain achat et progression vers l'objectif.",
        niche="systeme",
    )
    cash = lib["cash_disponible"]
    if r["cash_negatif"]:
        cash += "\n⚠️ Cash négatif : capital initial sous-évalué ou dépenses non saisies."
    carte.add_field(name="Cash libre", value=cash, inline=True)
    carte.add_field(name="Budget max prochain achat", value=lib["budget_prochain_achat"], inline=True)
    if int(r.get("cash_en_transit_cts") or 0) > 0:
        nb_transit = int(r.get("nb_ventes_en_transit") or 0)
        carte.add_field(
            name="En transit",
            value=f"{lib.get('cash_en_transit') or euros_cts(r['cash_en_transit_cts'])} · {nb_transit} vente(s) pas encore encaissée(s) (Vinted/LBC)",
            inline=True,
        )
    carte.add_field(
        name="Capital immobilisé",
        value=(
            f"Total · **{lib['immobilise_total']}**\n"
            f"Atelier {lib['immobilise_atelier']} · En vente {lib['immobilise_en_vente']} · "
            f"RAM {lib['immobilise_ram']} · SAV en attente {lib['sav_en_attente']}"
        ),
        inline=False,
    )
    cycles = r["cycles_restants_estimes"]
    if cycles == 0:
        txt_cycles = "objectif atteint"
    elif cycles is None:
        txt_cycles = "cycles non estimables (marge moyenne nulle ou négative)"
    else:
        s = "s" if cycles > 1 else ""
        txt_cycles = f"≈ {cycles} cycle{s} restant{s}"
    prog = (
        f"**{_virgule(r['progression_pct'])} %** de {lib['objectif']} "
        f"(valeur actuelle {lib['valeur_totale']}) · {txt_cycles}\n{r['mention_source_projection']}"
    )
    if r.get("delai_moyen_jours") is not None:
        prog += f" · délai moyen {_virgule(r['delai_moyen_jours'])} j"
    carte.add_field(name="Progression vers l'objectif", value=prog, inline=False)
    carte.add_field(name="Ventes nettes", value=f"{lib['ventes_nettes']} · {r['mention_marge_urssaf']}", inline=False)
    return carte


def enregistrer_commande_tresorerie(client, owner_getter, root_getter, cfg_getter=None, guild=None):
    """Commande /tresorerie, propriétaire uniquement, lecture seule."""
    import asyncio

    import discord
    from discord import app_commands

    portee = {} if guild is None else {"guild": guild}
    tree = getattr(client, "tree", None)
    if tree is None:
        tree = app_commands.CommandTree(client)
        client.tree = tree
    if tree.get_command("tresorerie", guild=guild) is not None:
        return tree
    from securite_discord import (
        REFUS_PROPRIETAIRE,
        cfg_pour_garde,
        est_proprietaire_discord,
        journal_refus_securite,
    )

    @tree.command(
        name="tresorerie",
        description="Cash libre, budget du prochain achat et progression vers l'objectif",
        **portee,
    )
    @app_commands.default_permissions(administrator=True)
    async def tresorerie(interaction: discord.Interaction):
        owner = owner_getter() if callable(owner_getter) else owner_getter
        cfg = cfg_getter() if callable(cfg_getter) else (cfg_getter or {})
        cfg = dict(cfg or {})
        if not est_proprietaire_discord(interaction.user.id, cfg_pour_garde(cfg, owner)):
            journal_refus_securite(interaction.user.id, "commande_tresorerie")
            await interaction.response.send_message(REFUS_PROPRIETAIRE, ephemeral=True)
            return
        root = root_getter() if callable(root_getter) else root_getter
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            resume = await asyncio.to_thread(resume_tresorerie, root, cfg)
            carte = embed_tresorerie(resume)
        except Exception:
            await interaction.followup.send("Trésorerie indisponible pour le moment.", ephemeral=True)
            return
        await interaction.followup.send(embed=carte, ephemeral=True)

    return tree


COLONNES_LIVRE = (
    "numero_ordre", "date_achat", "categorie", "designation", "plateforme_achat",
    "vendeur_ou_source", "reference_ou_imei", "prix_achat_eur", "cout_pieces_eur",
    "date_vente", "plateforme_vente", "prix_vente_eur", "marge_nette_eur", "statut",
)
_FORMULE = ("=", "+", "-", "@", "\t", "\r")
LIBELLES_STATUT = {
    "achete": "Acheté", "en_transit": "En transit", "recu": "Reçu", "en_reparation": "En réparation",
    "en_vente": "En vente", "vendu": "Vendu", "annule": "Annulé",
}


def cellule_sure(valeur):
    """Texte neutralisé contre l'injection de formule CSV (préfixe apostrophe)."""
    texte = "" if valeur is None else str(valeur)
    texte = texte.replace("\x00", "")
    debut = texte.lstrip(" \n")[:1]
    if texte[:1] in _FORMULE or debut in ("=", "+", "-", "@"):
        return "'" + texte
    return texte


def _jour(ts):
    try:
        return datetime.fromtimestamp(float(ts), FUSEAU).strftime("%d/%m/%Y") if ts else ""
    except (TypeError, ValueError, OSError, OverflowError):
        return ""


def _eur(cts):
    if cts is None or cts == "":
        return ""
    n = int(cts)
    return f"{'-' if n < 0 else ''}{abs(n) // 100},{abs(n) % 100:02d}"


def _plateforme(url):
    u = str(url or "").lower()
    if "vinted." in u:
        return "Vinted"
    if "leboncoin." in u:
        return "Leboncoin"
    return ""


def lignes_livre_police(root, cfg=None):
    try:
        taux = float(resoudre_taux_urssaf(root=root, cfg=cfg) or 0)
    except Exception:
        taux = 0.0
    deals, carnets = _charger(root)
    deals = sorted(deals, key=lambda d: (float(d.get("created_at") or 0), d["id"]))
    lignes = []
    for i, d in enumerate(deals, 1):
        pieces = carnets.get(d["id"], [])
        if pieces:
            cout_pieces = sum(crm.cout_net_cts(p) for p in pieces)
        else:
            cout_pieces = int(d.get("cout_reparation_cts") or 0)
        vendu = _vendu_clos(d)
        marge = None
        if vendu:
            vente = int(d["prix_revente_reel_cts"])
            marge = vente - _cout_stock_cts(d, pieces) - _cotisations(vente, taux)
        niche = str(d.get("niche") or "").lower()
        if _est_tel(d):
            categorie = "Téléphone"
        else:
            categorie = {"ddr5": "RAM DDR5", "ddr4": "RAM DDR4"}.get(niche, niche.upper() or "Autre")
        lignes.append(dict(
            numero_ordre=str(i),
            date_achat=_jour(d.get("created_at")),
            categorie=categorie,
            designation=d.get("titre") or "",
            plateforme_achat=_plateforme(d.get("url")),
            vendeur_ou_source=d.get("vendeur") or "",
            reference_ou_imei=(str(d.get("imei") or "").strip() or f"CRM-{d['id']}"),
            prix_achat_eur=_eur(d.get("prix_achat_cts") or 0),
            cout_pieces_eur=_eur(cout_pieces),
            date_vente=_jour(d.get("vendu_at") or d.get("updated_at")) if d.get("statut") == "vendu" else "",
            plateforme_vente=crm.libelle_plateforme_vente(d.get("plateforme_vente")),
            prix_vente_eur=_eur(d.get("prix_revente_reel_cts")) if vendu else "",
            marge_nette_eur=_eur(marge),
            statut=LIBELLES_STATUT.get(d.get("statut"), d.get("statut") or ""),
        ))
    return lignes


def livre_police_csv(root, cfg=None):
    """CSV UTF-8 avec BOM, séparateur « ; ». Jamais les notes internes."""
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    w.writerow(COLONNES_LIVRE)
    numeriques = {"numero_ordre"}
    for ligne in lignes_livre_police(root, cfg):
        # Montants négatifs commencent par « - » : ce sont nos propres nombres, pas une saisie.
        w.writerow([
            ligne[c] if c in numeriques or (c.endswith("_eur") and _nombre_eur(ligne[c])) else cellule_sure(ligne[c])
            for c in COLONNES_LIVRE
        ])
    return "\ufeff" + buf.getvalue()


def _nombre_eur(texte):
    t = str(texte or "")
    if t.startswith("-"):
        t = t[1:]
    return t == "" or all(ch.isdigit() or ch == "," for ch in t)


def nom_fichier_livre(maintenant=None):
    jour = date.fromtimestamp(time.time() if maintenant is None else float(maintenant)).isoformat()
    return f"livre-police-indicatif-{jour}.csv"
