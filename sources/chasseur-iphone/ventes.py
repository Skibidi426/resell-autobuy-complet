"""
Tracker : ce que deviennent VRAIMENT les annonces déjà vues, pour conseiller un prix de revente basé sur des ventes.

Un prix demandé ne prouve rien : une annonce trop chère reste en ligne pour toujours. Le tracker relit donc des annonces
connues à J+1, J+3 et J+7 : vendue, encore en ligne ou supprimée ? Il commence par les références où il a le moins de données.

Ce qu'il ne sait pas : le prix final si l'acheteur a négocié (Vinted ne le montre pas). Les conseils en tiennent compte (−8 %).
"""
from __future__ import annotations

import random
import re
import statistics
import time
import urllib.error
from dataclasses import dataclass

import pc
import ram
import ssd
import vinted
from analyse import diagnostiquer, faux_prix, pas_un_telephone
from moteur import Base, memo

HEURE, JOUR = 3600, 86400
ETAPES = (20 * HEURE, 3 * JOUR, 7 * JOUR)  # âge de l'annonce à chaque contrôle
AGE_MIN = {"ram": 10 * HEURE, "ssd": 10 * HEURE}  # elles partent en quelques heures : premier contrôle plus tôt
PREMIER_AVIS, FIABLE = 5, 15               # nombre de ventes vues avant d'oser un avis, puis de s'y fier
PART_MIN = 0.3                             # moins de 3 sur 10 qui partent : le prix observé n'est pas « fiable »
FRAICHEUR = 60 * JOUR                      # au-delà, une vente ne dit plus le prix d'aujourd'hui
NEGO = 0.92                                # un article affiché 50 € part souvent un peu en dessous
ENJEU_MIN, ENJEU_MAX = 12.0, 330.0         # sous 12 €, ça ne vaut pas le port ; au-dessus de 330 €, c'est hors budget

# Les références qu'il peut vraiment acheter et revendre (budget ~120 €) : le tracker y passe l'essentiel de son temps
PRIORITES = re.compile(r"^(?:ddr[45] (?:portable|fixe) (?:8|16|32)|(?:nvme|sata) (?:256|512|1000)|iPhone 1[123](?: mini| Pro)? (?:64|128|256) Go)$")
SCHEMA = """
CREATE TABLE IF NOT EXISTS devenir (
    type TEXT, id INTEGER, classe TEXT, titre TEXT, url TEXT, prix REAL, norme REAL,
    vu_le REAL, controles INTEGER DEFAULT 0, dernier REAL, prochain REAL, statut TEXT, fini_le REAL, vendue_au_controle INTEGER,
    PRIMARY KEY (type, id)
);
CREATE INDEX IF NOT EXISTS idx_devenir ON devenir(type, classe, statut);
CREATE INDEX IF NOT EXISTS idx_devenir_prochain ON devenir(statut, prochain);
"""

# type -> (table, colonne qui regroupe les articles comparables, prix comparable, filtre, importance)
SOURCES = {
    "alerte": ("annonces", "'toutes'", "prix", "statut='alerte'", 100.0),  # d'abord nos alertes : partent-elles vraiment ?
    "ram": ("ram", "classe", "norme", "abime=0 AND statut<>'ignore'", 2.5),
    "ssd": ("ssd", "classe", "norme", "abime=0 AND statut<>'ignore'", 2.5),
    "pc": ("pc", "classe", "norme", "abime=0 AND statut<>'ignore'", 1.0),
    "iphone": ("annonces", "modele || ' ' || stockage || ' Go'", "prix", "abime=0 AND statut<>'ignore' AND stockage IS NOT NULL", 0.6),
}


def preparer(base: Base):
    with base.cnx() as db:
        db.executescript(SCHEMA)


def _tables(db) -> set[str]:
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


# ---------------------------------------------------------------------------
# Lire le statut d'une annonce
# ---------------------------------------------------------------------------

Q = r'\\?"'
RE_CACHEE = re.compile(Q + "is_hidden" + Q + ":(true|false)")


def lire_statut(page: str) -> str:
    """vendue · reservee · supprimee (cachée par le vendeur) · en_ligne · inconnu (la page a changé : on ne devine pas)."""
    ferme = vinted.RE_FERME.search(page)
    if not ferme:
        return "inconnu"
    if ferme.group(1) == "true":
        return "vendue"
    if (c := RE_CACHEE.search(page)) and c.group(1) == "true":
        return "supprimee"
    if (r := vinted.RE_RESERVE.search(page)) and r.group(1) == "true":
        return "reservee"
    return "en_ligne"


# ---------------------------------------------------------------------------
# Choisir quoi vérifier : peu de pages, donc les plus utiles d'abord
# ---------------------------------------------------------------------------

def a_controler(base: Base, maintenant: float | None = None, alea=random) -> dict | None:
    """La prochaine annonce à relire. Une fois sur deux une déjà suivie, sinon une nouvelle de la référence la moins connue."""
    t = maintenant or time.time()
    with base.cnx() as db:
        due = db.execute("SELECT * FROM devenir WHERE statut IN ('en_ligne','reservee','inconnu') AND prochain<=? ORDER BY prochain LIMIT 1", (t,)).fetchone()
        nouvelle = _nouvelle(db, t, alea)
    if due and (nouvelle is None or alea.random() < 0.5):
        return dict(due)
    return nouvelle


def _nouvelle(db, t: float, alea) -> dict | None:
    presentes = _tables(db)
    choix = []
    for type_, (table, classe, norme, filtre, poids) in SOURCES.items():
        if table not in presentes:
            continue
        suivies = dict(db.execute("SELECT classe, count(*) FROM devenir WHERE type=? GROUP BY 1", (type_,)).fetchall())
        for c, n, moyen in db.execute(
                f"SELECT {classe} c, count(*), avg({norme}) FROM {table} t WHERE {filtre} AND {norme} IS NOT NULL AND {classe}<>''"
                f" AND vu_le<? AND vu_le>? AND NOT EXISTS (SELECT 1 FROM devenir d WHERE d.type=? AND d.id=t.id) GROUP BY c",
                (t - AGE_MIN.get(type_, ETAPES[0]), t - ETAPES[-1], type_)).fetchall():
            if c and n >= 3 and (type_ == "alerte" or ENJEU_MIN <= moyen <= ENJEU_MAX):  # une référence vue une seule fois n'apprendra rien
                choix.append(((suivies.get(c, 0) + 1) / (poids * (6 if PRIORITES.match(c) else 1) * min(1.0, n / 10)), alea.random(), type_, c, moyen))
    if not choix:
        return None
    _, _, type_, c, moyen = min(choix)
    table, classe, norme, filtre, _ = SOURCES[type_]
    if type_ == "alerte":
        moyen = 100.0  # des objets de toutes sortes : aucun prix à écarter
    lignes = db.execute(
        f"SELECT id, titre, url, prix, {norme} AS norme, vu_le FROM {table} t WHERE {filtre} AND {classe}=? AND vu_le<? AND vu_le>?"
        f" AND {norme} BETWEEN ? AND ? AND NOT EXISTS (SELECT 1 FROM devenir d WHERE d.type=? AND d.id=t.id)",
        (c, t - AGE_MIN.get(type_, ETAPES[0]), t - ETAPES[-1], moyen * (0.3 if type_ != "alerte" else 0), moyen * (2.5 if type_ != "alerte" else 100), type_)).fetchall()
    if not lignes:
        return None
    return {**dict(alea.choice(lignes)), "type": type_, "classe": c, "controles": 0}  # au hasard : pas seulement les moins chères


def noter(base: Base, a: dict, statut: str, maintenant: float | None = None):
    """Enregistre le résultat d'un contrôle et prévoit le suivant."""
    t = maintenant or time.time()
    n = (a.get("controles") or 0) + 1
    prochain, fini = None, None
    if statut in ("vendue", "supprimee"):
        fini = t
    elif statut == "inconnu":  # page illisible : on repasse demain, trois fois au plus, sans bloquer les autres
        prochain = t + JOUR if n < 3 else None
    else:
        reste = [e for e in ETAPES if a["vu_le"] + e > t + JOUR]  # au moins un jour entre deux relectures
        if reste:
            prochain = a["vu_le"] + reste[0]
        elif statut == "reservee":
            prochain = t + JOUR
        else:
            statut, fini = "restee", t  # toujours en ligne après une semaine : trop chère, ou personne n'en veut
    with base.cnx() as db:
        db.execute("INSERT OR REPLACE INTO devenir (type,id,classe,titre,url,prix,norme,vu_le,controles,dernier,prochain,statut,fini_le,vendue_au_controle)"
                   " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (a["type"], a["id"], a["classe"], a["titre"], a["url"], a["prix"], a["norme"], a["vu_le"], n, t, prochain, statut, fini,
                    n if statut == "vendue" else None))


def suivre_niche(base: Base, classe: str, annonces: list[tuple]) -> int:
    """Niche à l'essai : suit des annonces d'un relevé, pour savoir si ça se vend AVANT d'y mettre un euro.

    annonces : (numéro, titre, lien, prix, heure de mise en ligne). « inconnu » jusqu'à la première relecture : elles ne comptent pas avant."""
    with base.cnx() as db:
        return sum(db.execute("INSERT OR IGNORE INTO devenir (type,id,classe,titre,url,prix,norme,vu_le,controles,prochain,statut) VALUES ('niche',?,?,?,?,?,?,?,0,?,'inconnu')",
                              (i, classe, titre, url, prix, prix, depuis, depuis + ETAPES[0])).rowcount for i, titre, url, prix, depuis in annonces)


def meme_article(a: dict, page: str) -> bool:
    """Faux si l'annonce a changé avant la vente (lot, panne, prix fictif) : son prix fausserait celui d'un article ordinaire."""
    try:
        fiche = vinted.lire_fiche(page)
    except vinted.PageEnErreur:
        return True
    if fiche is None:
        return True
    texte, type_ = f"{fiche.titre}\n{fiche.description}", a["type"]
    vide = {"ram": ram.pas_de_la_ram, "ssd": ssd.pas_un_ssd, "pc": pc.pas_un_pc, "iphone": pas_un_telephone}.get(type_)
    if faux_prix(texte) or vide and vide(fiche.titre, fiche.description):  # boîte vide, pièce seule...
        return False
    if type_ == "ram":
        lue, avant, d = ram.lire_ram(fiche.titre, fiche.description), ram.lire_ram(a["titre"]), ram.diagnostiquer_ram(texte)
        return not (d.risques or d.prix_unitaire and lue.nb > 1
                    or any((x := getattr(lue, k)) and (y := getattr(avant, k)) and x != y for k in ("type", "format", "total")))
    if type_ == "ssd":
        lu = ssd.lire_ssd(fiche.titre, fiche.description)
        return not (ssd.diagnostiquer_ssd(texte).risques or lu.classe and lu.classe != a["classe"] or lu.nb != ssd.lire_ssd(a["titre"]).nb)
    if type_ == "pc":
        d = pc.diagnostiquer_pc(texte, pc.lire_specs(fiche.titre, "", fiche.description, a["classe"].startswith("fixe")))
        return not (d.risques or any(cle != "chargeur" for cle, _ in d.reparations))
    if type_ == "iphone":
        d = diagnostiquer(texte)
        return not (d.risques or d.reparations)
    return True  # nos alertes : des appareils cassés, c'est voulu


def dernier_prix(a: dict, page: str) -> dict:
    """Le vendeur a pu baisser son prix avant de vendre : c'est ce dernier prix qui compte, pas celui de la première lecture."""
    try:
        prix = vinted.lire_fiche(page).prix
        rapport = prix / a["prix"]
    except (vinted.PageEnErreur, AttributeError, TypeError, ZeroDivisionError):  # page sans prix lisible : on garde l'ancien
        return a
    if not 0.2 <= rapport <= 3:  # ce n'est plus le même article, ou un faux prix
        return a
    return {**a, "prix": prix, "norme": round(a["norme"] * rapport, 2)}


def un_controle(base: Base) -> tuple[dict, str] | None:
    """Relit une annonce. None s'il n'y a rien à vérifier."""
    a = a_controler(base)
    if a is None:
        return None
    try:
        page = vinted.telecharger(a["url"])
        if vinted.est_un_refus(page):
            raise vinted.BlocageVinted("page de vérification anti-bot")
        statut = lire_statut(page)
        a = dernier_prix(a, page)
        if statut == "vendue" and not meme_article(a, page):
            statut = "supprimee"  # comme une annonce retirée : elle ne prouve rien sur les prix
    except vinted.AnnonceIntrouvable:
        statut = "supprimee"
    except urllib.error.HTTPError:  # panne sur cette page : sans ça, elle resterait la première à relire
        statut = "inconnu"
    noter(base, a, statut)
    return a, statut


# ---------------------------------------------------------------------------
# Ce qu'on en apprend
# ---------------------------------------------------------------------------

@dataclass
class Bilan:
    type: str
    classe: str
    vendues: int
    suivies: int             # vendues + encore en ligne (les supprimées ne prouvent rien)
    rapide: float | None     # quart des ventes les moins chères : part vite
    normal: float | None     # la moitié des ventes se font au-dessus, l'autre en dessous
    haut: float | None
    en_ligne: float | None   # prix médian de celles qui ne partent pas
    vite: float              # part vendue dès le premier contrôle (un jour ou deux)

    @property
    def confiance(self) -> str:
        return "fiable" if self.vendues >= FIABLE and self.part >= PART_MIN else "premier avis" if self.vendues >= PREMIER_AVIS else "pas assez de ventes"

    @property
    def part(self) -> float:
        return self.vendues / self.suivies if self.suivies else 0.0

    @property
    def conseil(self) -> tuple[float, float, float] | None:
        """(prix à afficher, prix à accepter, pire cas) ou None tant qu'il n'y a pas assez de ventes."""
        if self.vendues < PREMIER_AVIS:
            return None
        return round(self.prudent), round(self.prudent * NEGO), round(min(self.rapide, self.prudent) * NEGO)

    @property
    def prudent(self) -> float:
        """Prix affiché des vendues, sans dépasser celui des annonces qui restent : si des moins chères ne partent pas, le prix n'explique pas tout."""
        return min(self.normal, self.en_ligne) if self.en_ligne else self.normal


def _quart(l: list[float], q: float) -> float:
    l = sorted(l)
    p = (len(l) - 1) * q
    bas = int(p)
    return l[bas] + (l[min(bas + 1, len(l) - 1)] - l[bas]) * (p - bas)


@memo
def bilan(base: Base, type_: str, classe: str) -> Bilan:
    with base.cnx() as db:
        lignes = db.execute("SELECT statut, norme, vendue_au_controle FROM devenir WHERE type=? AND classe=? AND statut NOT IN ('supprimee','inconnu')"
                            " AND COALESCE(fini_le, dernier, vu_le)>?", (type_, classe, time.time() - FRAICHEUR)).fetchall()
    v = [r["norme"] for r in lignes if r["statut"] == "vendue"]
    e = [r["norme"] for r in lignes if r["statut"] != "vendue"]
    return Bilan(type_, classe, len(v), len(lignes), _quart(v, 0.25) if v else None, statistics.median(v) if v else None, _quart(v, 0.75) if v else None,
                 statistics.median(e) if e else None, sum(r["vendue_au_controle"] == 1 for r in lignes) / len(lignes) if lignes else 0.0)


def bilans(base: Base, type_: str | None = None) -> list[Bilan]:
    with base.cnx() as db:
        paires = db.execute("SELECT type, classe FROM devenir WHERE statut NOT IN ('supprimee','inconnu')" + (" AND type=?" if type_ else "") + " GROUP BY 1,2",
                            (type_,) if type_ else ()).fetchall()
    return sorted((bilan(base, t, c) for t, c in paires), key=lambda b: (-min(b.vendues, FIABLE), -(b.normal or 0)))


def prix_vendu(base: Base, type_: str, classe: str) -> float | None:
    """Prix de vente prudent, seulement quand il est appuyé sur assez de vraies ventes. Sert à l'estimation des alertes."""
    try:
        b = bilan(base, type_, classe)
    except Exception:  # table pas encore créée (tests, premier lancement)
        return None
    return b.prudent * NEGO if b.confiance == "fiable" else None


def compte(base: Base) -> dict[str, int]:
    with base.cnx() as db:
        return dict(db.execute("SELECT statut, count(*) FROM devenir GROUP BY 1").fetchall())


def nom(type_: str, classe: str) -> str:
    if type_ == "alerte":
        return "alertes du bot"
    if type_ == "ram":
        import moteur_ram
        return moteur_ram.nom_classe(classe)
    if type_ == "pc":
        import moteur_pc
        return moteur_pc.nom_classe(classe)
    if type_ == "ssd":
        import moteur_ssd
        return moteur_ssd.nom_classe(classe)
    return classe
