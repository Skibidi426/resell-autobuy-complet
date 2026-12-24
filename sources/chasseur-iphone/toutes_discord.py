"""Salon « toutes les offres » : tout ce qui sort dans les salons iPhone, PC, RAM et SSD, réuni au même endroit (le même message).

Avec `toutes_brut`, il montre aussi chaque annonce vue, sans tri (jusqu'à 11 000 par jour). Lit la base, ne demande rien à Vinted. Silencieux.
Relu deux fois par ChatGPT (doublons, annonces perdues après une panne, repère jamais enregistré).
"""
from __future__ import annotations

import asyncio
import logging
import re
import time

import discord
from discord import app_commands

from moteur import Base, euros

log = logging.getLogger("chasseur")
RYTHME = 10           # secondes entre deux relevés de la base
MURIR = 45            # une annonce attend 45 s : le temps que le bot la vérifie et dise si c'est une bonne affaire
RETARD = 900          # une annonce peut être écrite dans la base après son heure : on relit les 15 minutes d'avant (la mémoire évite les doublons)
RATTRAPAGE = 7200     # après une panne, on rattrape jusqu'à deux heures : au-delà, l'annonce est vieille et le salon serait noyé
ENTRE_DEUX = 1.1      # Discord accepte cinq messages toutes les cinq secondes dans un salon
VERT, GRIS = 0x2ECC71, 0x95A5A6
# table -> (icône, couleur). L'ordre compte : une alerte RAM est aussi recopiée dans « annonces », on garde la première.
TABLES = {"ram": ("🧠", 0x9B59B6), "ssd": ("💾", 0x3498DB), "pc": ("💻", 0x1ABC9C), "annonces": ("📱", 0x5865F2)}
# Trop de contrefaçons (sa demande du 23/12) : jamais dans ce salon. Un iPhone vendu AVEC des AirPods reste.
CONTREFAITS = re.compile(r"air ?-?pods?\b|\bear ?pods?\b|apple ?-?watch|\bi-?watch\b|\bwatch (?:ultra|se\b|s[ée]ri\w+|s?\d)|\bpencil\b", re.I)
_complets: dict[int, discord.Embed] = {}  # alertes : le message complet déjà fabriqué pour leur salon


def garder(annonce_id: int, embed: discord.Embed):
    """Une bonne affaire arrive ici avec exactement le même message que dans son salon."""
    _complets[annonce_id] = embed
    while len(_complets) > 300:
        _complets.pop(next(iter(_complets)))


def juger(base: Base, annonce_id: int, verdict: str, cout: float):
    """Garde l'avis du bot en base : un redémarrage ne doit pas faire disparaître une bonne offre."""
    with base.cnx() as db:
        db.execute("INSERT OR REPLACE INTO avis VALUES (?,?,?,?)", (annonce_id, time.time(), verdict, cout))


def preparer(base: Base):
    """Mémoire de ce qui est déjà parti : sans elle, un plantage renverrait les dernières minutes."""
    with base.cnx() as db:
        db.execute("CREATE TABLE IF NOT EXISTS toutes_envoyees (id INTEGER PRIMARY KEY, le REAL)")
        db.execute("DELETE FROM toutes_envoyees WHERE le<?", (time.time() - 2 * 86400,))
        db.execute("CREATE TABLE IF NOT EXISTS avis (id INTEGER PRIMARY KEY, le REAL, verdict TEXT, cout REAL)")
        db.execute("DELETE FROM avis WHERE le<?", (time.time() - 30 * 86400,))


def noter(base: Base, annonce_id: int):
    with base.cnx() as db:
        db.execute("INSERT OR IGNORE INTO toutes_envoyees VALUES (?,?)", (annonce_id, time.time()))


def nouvelles(base: Base, depuis: float, jusqua: float) -> list[dict]:
    """Annonces arrivées entre les deux heures, jamais montrées, de la plus ancienne à la plus récente."""
    trouvees: dict[int, dict] = {}
    brut = base.get("toutes_brut")
    with base.cnx() as db:
        presentes = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in TABLES:
            if table not in presentes:
                continue
            # seulement ce que le bot juge vraiment bon (🟢), sous son budget tout compris
            tri = "" if brut else " AND statut='alerte' AND id IN (SELECT id FROM avis WHERE verdict LIKE '🟢%' AND cout<=" + str(float(base.get("budget_ttc") or 1e9)) + ")"
            for r in db.execute(f"SELECT * FROM {table} WHERE vu_le>? AND vu_le<=? AND statut NOT IN ('releve','hors_periode')"
                                " AND id NOT IN (SELECT id FROM toutes_envoyees)" + tri, (depuis, jusqua)):
                if CONTREFAITS.search(r["titre"] or "") and not re.search(r"i ?-?phone", re.sub(CONTREFAITS, "", r["titre"]), re.I):
                    continue
                if r["id"] not in trouvees:
                    trouvees[r["id"]] = {**dict(r), "table": table}
    return sorted(trouvees.values(), key=lambda a: a["vu_le"])


def _propre(texte, longueur: int) -> str:
    """Texte d'un vendeur : aucun lien, aucune mention, aucune mise en forme ne passe."""
    t = re.sub(r"https?://\S+|discord\.gg\S*|www\.\S+", " ", str(texte or ""))
    t = " ".join(re.sub(r"[\[\]<>`*_~|\\@#]", " ", t).split())
    return t[:longueur - 1] + "…" if len(t) > longueur else t


def prix_habituel(base: Base, a: dict) -> float | None:
    """Prix demandé d'habitude pour la même référence. Rien si le bot n'en a pas vu assez."""
    try:
        if a["table"] == "annonces":
            m = base.prix_marche(a["modele"], a["stockage"]) if a.get("modele") and a.get("stockage") and not a.get("abime") else None
        elif not a.get("classe") or a.get("abime"):
            m = None
        else:
            import importlib
            m = importlib.import_module({"ram": "moteur_ram", "ssd": "moteur_ssd", "pc": "moteur_pc"}[a["table"]]).marche(base, a["classe"])
        return m and m["mediane"]
    except Exception:  # un prix manquant ne doit jamais bloquer le salon
        log.debug("Prix habituel", exc_info=True)
        return None


def _nom(a: dict) -> str:
    if a["table"] == "annonces":
        return " ".join(filter(None, [a.get("modele"), f"{a['stockage']} Go" if a.get("stockage") else ""])) if a.get("modele") else ""
    nom = a.get("nom") or ""
    return "" if "?" in nom else nom


def message(base: Base, a: dict) -> discord.Embed:
    """Le même genre de message que dans les autres salons, pour une annonce ordinaire."""
    with base.cnx() as db:
        r = db.execute("SELECT verdict FROM avis WHERE id=?", (a["id"],)).fetchone()
    avis = r[0] if r else ""
    if (complet := _complets.get(a["id"])) is not None:
        e = complet.copy()   # l'original sert encore dans son salon
        e.description = "\n\n".join(filter(None, [avis, e.description]))[:4096] or None
        return e
    icone, couleur = TABLES[a["table"]]
    alerte, titre = a["statut"] == "alerte", _propre(a["titre"], 200) or "Sans titre"
    nom = _propre(_nom(a), 90) or titre[:90]
    prix = euros(a["prix"]) if a["prix"] is not None else "prix ?"
    e = discord.Embed(title=f"{'🔥' if alerte else icone} {nom} · {prix}"[:256], url=f"https://www.vinted.fr/items/{a['id']}", color=VERT if alerte else couleur)
    lignes = ([avis] if avis else []) + ([f"**{titre}**"] if titre[:90] != nom else [])
    if alerte and a.get("marge"):
        lignes.append(f"💰 **Marge potentielle : ~{euros(a['marge'])}**")
    elif a.get("potentiel") is not None:
        lignes.append(f"💰 Marge estimée : ~{euros(a['potentiel'])}")
    if (detail := _propre((a.get("details") or "").split(" | ")[0], 200)):
        lignes.append(f"🔎 {detail}")
    e.description = "\n".join(lignes)[:4000] or None
    if a["prix"] is not None:
        e.add_field(name="💶 Prix", value=f"{prix}\n*{euros(a['total'])} avec la protection*" if a.get("total") else prix)
    if (m := prix_habituel(base, a)):
        ecart = round(100 * (a["prix"] / m - 1)) if a["prix"] else 0
        e.add_field(name="📊 Prix habituel", value=f"~{euros(round(m))}\n*{'+' if ecart > 0 else '−' if ecart < 0 else ''}{abs(ecart)} %*")
    if a.get("etat"):
        e.add_field(name="📦 État", value=_propre(a["etat"], 60) + ("\n⚠️ abîmé, ou accessoire" if a.get("abime") else ""))
    if str(a.get("image") or "").startswith("https://"):
        e.set_image(url=a["image"])
    e.set_footer(text="Marge = estimation. Regarde les photos avant d'acheter.")
    return e


async def boucle_toutes(bot, vue_annonce):
    await bot.wait_until_ready()
    base = bot.base
    await asyncio.to_thread(preparer, base)
    depuis = max(float(base.interne("toutes_depuis") or time.time()), time.time() - RATTRAPAGE)
    base.interne("toutes_depuis", depuis)  # dès le départ : sinon une panne avant le premier envoi ferait perdre des annonces
    while not bot.is_closed():
        await asyncio.sleep(RYTHME)
        if not (salon_id := base.get("toutes_salon")) or not base.get("toutes_actif"):
            depuis = time.time() - MURIR
            continue
        t = time.time() - MURIR
        annonces = await asyncio.to_thread(nouvelles, base, depuis - RETARD, t)
        salon = (bot.get_channel(salon_id) or await bot.fetch_channel(salon_id)) if annonces else None
        for a in annonces:
            e = await asyncio.to_thread(message, base, a)
            try:
                await salon.send(embed=e, view=vue_annonce(a["id"], f"https://www.vinted.fr/items/{a['id']}"), silent=True, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException as err:
                if err.status != 400:   # coupure ou limite de Discord : la boucle est relancée, l'annonce repartira
                    raise
                log.warning("Annonce %s refusée par Discord : %s", a["id"], err)
            await asyncio.to_thread(noter, base, a["id"])  # tout de suite : un seul message peut repartir en double, jamais un paquet
            await asyncio.sleep(ENTRE_DEUX)
        depuis = t
        base.interne("toutes_depuis", t)


def enregistrer_commande_toutes(bot, admin):
    @bot.tree.command(name="budget", description="Ton budget tout compris : « toutes les offres » n'envoie rien au-dessus (admins)")
    @app_commands.describe(ttc="Maximum par achat, protection et port compris, en euros", carte="Ce que ta carte peut payer en ce moment : au-dessus, je te préviens (0 = pas de limite)")
    @admin
    async def budget(interaction: discord.Interaction, ttc: app_commands.Range[int, 5, 5000] | None = None, carte: app_commands.Range[int, 0, 5000] | None = None):
        base = bot.base
        if ttc is not None:
            base.set("budget_ttc", ttc)
        if carte is not None:
            base.set("plafond_achat", carte)
        plafond = base.get("plafond_achat")
        await interaction.response.send_message(f"💶 Budget : **{euros(base.get('budget_ttc'))} tout compris**. Rien au-dessus dans <#{base.get('toutes_salon')}>.\n"
                                                + (f"💳 Ta carte : {euros(plafond)}. Au-dessus, je te préviens dans le message." if plafond else "💳 Pas d'avertissement pour ta carte."), ephemeral=True)

    @bot.tree.command(name="toutes", description="Salon qui réunit les alertes iPhone, PC, RAM et SSD (admins)")
    @app_commands.describe(actif="Non = le salon se tait, la surveillance continue", salon="Où les envoyer", brut="Oui = aussi toutes les annonces ordinaires, sans tri")
    @admin
    async def toutes(interaction: discord.Interaction, actif: bool, salon: discord.TextChannel | None = None, brut: bool | None = None):
        bot.base.set("toutes_actif", actif)
        if brut is not None:
            bot.base.set("toutes_brut", brut)
        if salon:
            bot.base.set("toutes_salon", salon.id)
        ou = bot.base.get("toutes_salon")
        await interaction.response.send_message((f"✅ {'Toutes les annonces, sans tri,' if bot.base.get('toutes_brut') else 'Les alertes iPhone, PC, RAM et SSD'} arrivent dans <#{ou}>." if ou else "❌ Choisis un salon.") if actif else "⏸️ Le salon se tait.", ephemeral=True)
