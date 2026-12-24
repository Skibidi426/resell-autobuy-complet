"""
Radar « à négocier » : les annonces qui dorment, là où les autocops ne vont pas. Le bot calcule l'offre à faire et prépare
le message. Il ne contacte jamais un vendeur : c'est toujours toi qui envoies l'offre.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field

import moteur_pc
import moteur_ram
import moteur_ssd
import nego_suite
import ram
import ssd
import vinted
from analyse import normaliser
from moteur import Base, evaluer, memoriser, reputation

log = logging.getLogger("chasseur")

SCHEMA = """
CREATE TABLE IF NOT EXISTS nego (
  id INTEGER PRIMARY KEY, vu_le REAL NOT NULL, type TEXT, titre TEXT, url TEXT, prix REAL, offre REAL, statut TEXT DEFAULT 'vu', message INTEGER
);
"""
AGE_MIN, AGE_MAX = 3 * 3600, 12 * 86400   # ni trop fraîche (le vendeur attend), ni trop vieille
REMISE_MAX = 0.35                         # au-delà, un vendeur refuse presque toujours
MARGES = {"ram": (15, 0.25), "ssd": (15, 0.25), "iphone": (30, 0.20), "pc": (30, 0.20)}  # marge minimale en €, et en part du prix payé


@dataclass
class Nego:
    id: int
    type: str
    nom: str
    titre: str
    url: str
    image: str
    prix: float
    offre: int            # première offre
    maximum: int          # ne pas dépasser
    valeur: float         # revente, une fois port, réparations et cotisations retirés
    fiche: vinted.Fiche
    notes: list[str] = field(default_factory=list)
    port: float = 4       # pour le recevoir

    def marge(self, prix: float) -> float:
        return round(self.valeur - prix - vinted.frais_protection(prix), 2)

    @property
    def message(self) -> str:
        return texte_offre(self.fiche.titre + " " + self.fiche.description, self.offre)


# -- calcul de l'offre ------------------------------------------------------------

PORTS = {"ram": "ram_port", "ssd": "ssd_port", "iphone": "frais_port", "pc": "pc_port"}


def calculer(valeur: float, prix: float, type_: str, port: float = 0, budget: float = float("inf")) -> tuple[int, int] | None:
    """(offre à faire, prix maximum), ou None si aucune remise réaliste ne suffit.

    budget : tout compris. Le maximum aussi doit y tenir, avec la protection et le port."""
    mini, part = MARGES[type_]
    maximum = min((valeur - mini - 0.70) / 1.05, (valeur / (1 + part) - 0.70) / 1.05, (budget - port - 0.70) / 1.05)
    if maximum < prix * (1 - REMISE_MAX) + 1:
        return None
    maximum = min(maximum, prix)
    offre = max(prix * (1 - REMISE_MAX), min(maximum * 0.92, prix * 0.80))
    return int(offre), int(maximum)


# -- message prêt à copier, dans la langue du vendeur --------------------------------

LANGUES = [
    ("it", r"\b(vendo|perfett\w+|funzionant\w+|usat\w|prezzo|spedizione|condizioni|della|sono|banchi)\b"),
    ("de", r"\b(verkaufe|zustand|gebraucht|versand|funktioniert|und|nicht|ohne|riegel|ich)\b"),
    ("es", r"\b(vendo|funciona\w*|estado|env[íi]o|muy|precio|con|est[áa]n?|m[óo]dulos)\b"),
    ("pt", r"\b(vendo|funciona\w*|estado|envio|muito|pre[çc]o|com|n[ãa]o|mem[óo]rias?)\b"),
    ("nl", r"\b(te koop|werkt|goede|staat|verzending|gebruikt|geheugen|niet|met|een)\b"),
    ("en", r"\b(selling|works?|condition|shipping|used|with|and|the)\b"),
    ("fr", r"\b(vends?|fonctionne\w*|[ée]tat|envoi|avec|tr[èe]s|barr?ett?es?|je|des|pour|lot)\b"),
]


def langue(texte: str) -> str:
    t = normaliser(texte)
    scores = {l: len(set(re.findall(m, t))) for l, m in LANGUES}
    meilleur = max(scores, key=lambda l: (scores[l], l == "fr"))
    return meilleur if scores[meilleur] else "fr"


def texte_offre(annonce: str, offre: int) -> str:
    return nego_suite.texte("ouverture", langue(annonce), offre)


# -- choix des annonces ---------------------------------------------------------------

def valeur_ram(base: Base, r: ram.Ram) -> tuple[float, list[str]] | None:
    """Revente, port et cotisations retirés."""
    est = moteur_ram.estimer(base, r)
    if not est:
        return None
    valeur, notes = est[0], []
    if r.nb >= 3:
        notes.append(f"{est[1][0].upper()}{est[1][1:]} : ça peut prendre plusieurs semaines")
    return valeur - base.get("ram_port") - base.cotisations(valeur), notes


def candidats(base: Base, limite: int) -> list[tuple]:
    """(potentiel, type, id, titre, url, prix), les meilleurs d'abord. Aucune requête ici."""
    with memoriser():
        return _candidats(base, limite)


def _candidats(base: Base, limite: int) -> list[tuple]:
    maintenant, budget, l, tours = time.time(), base.get("nego_budget"), [], set()  # tours : PC fixes, bien plus chers à envoyer
    with base.cnx() as db:
        deja = {r[0] for r in db.execute("SELECT id FROM nego")}
        for r in db.execute("SELECT * FROM ram WHERE (vu_le BETWEEN ? AND ? OR statut='releve') AND classe IS NOT NULL AND statut IN ('vu','releve','analyse','expire')",
                            (maintenant - AGE_MAX, maintenant - AGE_MIN)).fetchall():
            x = ram.lire_ram(r["titre"])
            if r["id"] in deja or x.type < 4 or x.capacite_douteuse or ram.pas_de_la_ram(r["titre"]) or ram.diagnostiquer_ram(r["titre"]).risques:
                continue
            v = valeur_ram(base, x)
            l.append(("ram", r["id"], r["titre"], r["url"], r["prix"], v[0] if v else 0))
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='ssd'").fetchone():
            for r in db.execute("SELECT * FROM ssd WHERE vu_le BETWEEN ? AND ? AND classe IS NOT NULL AND abime=0 AND statut IN ('vu','releve','analyse','expire','hors_periode')",
                                (maintenant - AGE_MAX, maintenant - AGE_MIN)).fetchall():
                s = ssd.lire_ssd(r["titre"])
                est = moteur_ssd.estimer(base, s) if r["id"] not in deja and s.classe and s.gamme > -2 else None  # sans marque écrite, trop de faux SSD
                if est and not est[1].startswith("mon estimation"):
                    l.append(("ssd", r["id"], r["titre"], r["url"], r["prix"], est[0] - base.get("ssd_port") - base.cotisations(est[0])))
        for type_, table in (("iphone", "annonces"), ("pc", "pc")):  # déjà lues, juste un peu trop chères
            for r in db.execute(f"SELECT * FROM {table} WHERE vu_le BETWEEN ? AND ? AND statut='analyse' AND marge IS NOT NULL", (maintenant - AGE_MAX, maintenant - AGE_MIN)).fetchall():
                if r["id"] not in deja and not re.match(r"risques|téléphone bloqué|faux prix|arnaque|vendeur|vendu|plus disponible|réservée", r["details"] or ""):
                    l.append((type_, r["id"], r["titre"], r["url"], r["prix"], r["marge"] + r["total"]))
                    if type_ == "pc" and r["fixe"]:
                        tours.add(r["id"])
    bons = []
    for type_, id_, titre, url, prix, valeur in l:
        c = calculer(valeur, prix, type_, base.get("pc_port_fixe" if id_ in tours else PORTS[type_]), budget) if valeur > 0 else None
        if c:
            gain = valeur - c[0] - vinted.frais_protection(c[0])
            bons.append((gain * (1.5 if type_ in ("ram", "ssd") else 1), type_, id_, titre, url, prix))  # la RAM et les SSD d'abord
    return sorted(bons, reverse=True)[:limite]


def verifier(base: Base, type_: str, id_: int, titre: str, url: str, budget: float | None = None) -> Nego | None:
    """Relit l'annonce : encore en vente, vendeur correct, et offre recalculée avec la description."""
    fiche = vinted.lire_fiche(vinted.telecharger(url or vinted.url_annonce(id_)))
    if not fiche or not fiche.disponible or fiche.reserve or fiche.prix is None or reputation(fiche)[0]:
        return None
    prix, commun = fiche.prix, dict(annonce_id=id_, titre=fiche.titre or titre, url=url, image=fiche.image, prix=fiche.prix,
                                    total=round(fiche.prix + vinted.frais_protection(fiche.prix), 2), etat=fiche.etat, fiche=fiche)
    if type_ == "ram":
        ev = moteur_ram.evaluer_ram(base, **commun)
        if isinstance(ev, str) or ev.exclue or ev.douteuse or ev.ram.capacite_douteuse:
            return None
        v = valeur_ram(base, ev.ram)
        if not v:
            return None
        valeur, notes, nom = v[0], v[1], f"{ev.ram.nom} · {ev.ram.resume()}"
    elif type_ == "ssd":
        ev = moteur_ssd.evaluer_ssd(base, **commun)
        if isinstance(ev, str) or ev.exclue or ev.douteuse or not ev.appris:
            return None
        valeur, nom = ev.valeur - ev.port - ev.social, ev.ssd.nom
        notes = ["Demande une capture CrystalDiskInfo avant de payer"] if ev.ssd.sante is None else [f"Santé annoncée : {ev.ssd.sante} %"]
    else:
        if type_ == "pc":
            with base.cnx() as db:
                connu = db.execute("SELECT fixe FROM pc WHERE id=?", (id_,)).fetchone()
            commun["fixe"] = bool(connu and connu["fixe"])
        ev = (evaluer if type_ == "iphone" else moteur_pc.evaluer_pc)(base, modele_vinted="", **commun)
        if isinstance(ev, str) or ev.exclue or type_ == "pc" and ev.specs.douteuse:  # processeur inconnu : la valeur est devinée
            return None
        valeur, notes = ev.marge + ev.total, [f"{l} ~{c:.0f} €" for l, c in ev.reparations]
        nom = f"{ev.modele} {ev.stockage or '?'} Go" if type_ == "iphone" else f"{ev.specs.nom} · {ev.specs.resume()}"
    port = ev.frais_port if type_ == "iphone" else ev.port
    c = calculer(valeur, prix, type_, port, budget or base.get("nego_budget"))
    if not c:
        return None
    if reputation(fiche)[1]:
        notes.append(reputation(fiche)[1])
    return Nego(id_, type_, nom, fiche.titre or titre, url, fiche.image, prix, c[0], c[1], valeur, fiche, notes, port)


def preparer(base: Base):
    with base.cnx() as db:
        db.executescript(SCHEMA)
    nego_suite.preparer(base)


def passe(base: Base, sur_nego, maximum: int = 6, essais: int = 14) -> int:
    """Cherche les meilleures annonces à négocier. sur_nego(Nego) pour chacune."""
    trouvees = 0
    for _, type_, id_, titre, url, prix in candidats(base, essais):
        if trouvees >= maximum:
            break
        try:
            n = verifier(base, type_, id_, titre, url)
        except vinted.AnnonceIntrouvable:
            n = None
        except Exception as e:  # cette page est illisible : écartée, sinon elle bloquerait chaque passage
            if not vinted.une_seule_annonce(e):
                raise
            log.warning("À négocier : annonce %s illisible (%s)", id_, type(e).__name__)
            n = None
        with base.cnx() as db:
            # OR IGNORE : si tu as cliqué « Négocier » dessus pendant ce passage, c'est ta négociation qui compte.
            db.execute("INSERT OR IGNORE INTO nego (id, vu_le, type, titre, url, prix, offre, statut, maximum, langue) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (id_, time.time(), type_, titre, url, n.prix if n else prix, n.offre if n else None, "ouverte" if n else "ignore",
                        n.maximum if n else None, langue(n.fiche.titre + " " + n.fiche.description) if n else None))
        if n:
            trouvees += 1
            sur_nego(n)
        time.sleep(4)  # rien ne presse : la RAM et les iPhone passent avant
    log.info("Radar à négocier : %d annonces trouvées", trouvees)
    return trouvees


def proposer(base: Base, type_: str, id_: int) -> Nego | None:
    """Négocier une annonce précise, à sa demande (bouton 🤝), jusqu'à son budget tout compris."""
    n = verifier(base, type_, id_, "", vinted.url_annonce(id_), base.get("budget_ttc"))
    if n:
        with base.cnx() as db:
            # Une négociation déjà commencée garde son étape, la dernière offre, sa relance et son message.
            en_cours = db.execute("SELECT 1 FROM nego WHERE id=? AND statut='ouverte' AND etape IN ('envoyee', 'contre', 'dernier')", (id_,)).fetchone()
            db.execute("INSERT INTO nego (id, vu_le, type, titre, url, prix, offre, statut, maximum, langue) VALUES (?, ?, ?, ?, ?, ?, ?, 'ouverte', ?, ?)"
                       " ON CONFLICT(id) DO UPDATE SET vu_le=excluded.vu_le, titre=excluded.titre, url=excluded.url, prix=excluded.prix, maximum=excluded.maximum, langue=excluded.langue" if en_cours else
                       "INSERT OR REPLACE INTO nego (id, vu_le, type, titre, url, prix, offre, statut, maximum, langue) VALUES (?, ?, ?, ?, ?, ?, ?, 'ouverte', ?, ?)",
                       (id_, time.time(), type_, n.titre, n.url, n.prix, n.offre, n.maximum, langue(n.fiche.titre + " " + n.fiche.description)))
    return n


def fermees(base: Base, maximum: int = 10) -> list[tuple[int, int]]:
    """(annonce, message Discord) des propositions déjà vendues ou trop vieilles : leur message est retiré du salon."""
    with base.cnx() as db:
        ouvertes = db.execute("SELECT id, url, vu_le, message FROM nego WHERE statut='ouverte' AND message IS NOT NULL ORDER BY vu_le LIMIT ?", (maximum,)).fetchall()
    finies = []
    for r in ouvertes:
        try:
            f = vinted.lire_fiche(vinted.telecharger(r["url"] or vinted.url_annonce(r["id"])))
        except vinted.AnnonceIntrouvable:
            f = None
        except Exception as e:  # illisible aujourd'hui ne veut pas dire vendue : on ne la retire que si elle est trop vieille
            if not vinted.une_seule_annonce(e):
                raise
            log.warning("À négocier : annonce %s illisible (%s)", r["id"], type(e).__name__)
            if time.time() - r["vu_le"] <= 4 * 86400:
                time.sleep(4)
                continue
            f = None
        if not f or not f.disponible or f.reserve or time.time() - r["vu_le"] > 4 * 86400:
            finies.append((r["id"], r["message"]))
            with base.cnx() as db:
                db.execute("UPDATE nego SET statut='fermee' WHERE id=?", (r["id"],))
        time.sleep(4)
    return finies
