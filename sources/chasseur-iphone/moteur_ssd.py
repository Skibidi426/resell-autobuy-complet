"""
Surveillance des SSD : la catégorie « Dispositifs de stockage internes » de Vinted.
Même base, même rythme prudent (vinted.telecharger) et mêmes boutons que pour la RAM.

Pas d'alerte sur une référence tant que le bot n'a pas vu assez d'annonces pour connaître son prix (APPRIS_MIN).
"""
from __future__ import annotations

import json
import logging
import statistics
import time
import urllib.parse
from dataclasses import dataclass, field

import ssd
import ventes
import vinted
from analyse import FAUX, faux_prix, titre_reserve
from moteur import FICHIER_ALERTES, NOTE_REPUBLIEE, Base, Echecs, euros, memo, prix_actuel, reputation, titre_actuel

log = logging.getLogger("chasseur")

CATEGORIE = "3607-internal-storage-devices"
JOURS_MARCHE = 30
APPRIS_MIN = 12
SCHEMA = """
CREATE TABLE IF NOT EXISTS ssd (
  id INTEGER PRIMARY KEY, vu_le REAL NOT NULL, titre TEXT, url TEXT, image TEXT, prix REAL, total REAL, etat TEXT,
  nom TEXT, classe TEXT, norme REAL, abime INTEGER DEFAULT 0, statut TEXT, potentiel REAL, marge REAL, details TEXT
);
CREATE INDEX IF NOT EXISTS idx_ssd_statut ON ssd(statut);
CREATE INDEX IF NOT EXISTS idx_ssd_classe ON ssd(classe, vu_le);
"""
NOMS = {"nvme": "SSD NVMe", "sata": "SSD SATA", "externe": "SSD externe"}


def nom_classe(c: str) -> str:
    type_, cap = c.split()
    return f"{NOMS.get(type_, type_)} {ssd.nom_capacite(int(cap))}"


def preparer(base: Base):
    with base.cnx() as db:
        db.executescript(SCHEMA)


def url_categorie(prix_min: float, prix_max: float = 0) -> str:
    p = {"order": "newest_first", "price_from": int(prix_min)}
    if prix_max:
        p["price_to"] = int(prix_max)
    return f"{vinted.VINTED}/catalog/{CATEGORIE}?" + urllib.parse.urlencode(p)


def assez_rentable(base: Base, marge: float, paye: float) -> bool:
    return marge >= base.get("ssd_marge") and marge >= paye * base.get("ssd_rentabilite") / 100


# ---------------------------------------------------------------------------
# Valeur
# ---------------------------------------------------------------------------

def norme(prix: float, s: ssd.Ssd) -> float | None:
    """Prix d'UN disque, ramené à une bonne marque en bon état."""
    ajuste, _ = ssd.ajuster(100.0, s)
    return round(prix / s.nb * 100 / ajuste, 2) if s.classe and ajuste > 0 else None


@memo
def marche(base: Base, classe: str) -> dict | None:
    if not classe:
        return None
    with base.cnx() as db:
        l = sorted(x[0] for x in db.execute("SELECT norme FROM ssd WHERE classe=? AND abime=0 AND norme IS NOT NULL AND statut<>'hors_periode' AND vu_le>?", (classe, time.time() - JOURS_MARCHE * 86400)))
    return {"mediane": statistics.median(l), "bas": l[len(l) // 4], "n": len(l)} if l else None


def estimer(base: Base, s: ssd.Ssd) -> tuple[float, str, list[str]] | None:
    """(valeur de revente prudente, d'où elle vient, détails). None si rien ne permet d'estimer."""
    if not s.type or not s.capacite:
        return None
    classe = f"{s.type} {s.capacite}"
    m = marche(base, classe)
    if (vendu := ventes.prix_vendu(base, "ssd", classe)):
        valeur, source = vendu, f"ventes vues de {nom_classe(classe)}"
    elif m and m["n"] >= APPRIS_MIN:  # un acheteur compare avec les moins chers : on se cale sur le bas du marché
        valeur, source = min(m["mediane"] * base.get("ssd_coef"), m["bas"] * 0.9), f"appris sur {m['n']} annonces {nom_classe(classe)}"
    elif (depart := ssd.valeur_base(s)):
        valeur, source = float(depart), "mon estimation, pas encore assez d'annonces"
    else:
        return None
    valeur, detail = ssd.ajuster(valeur, s)
    if s.nb > 1:
        valeur *= s.nb * 0.93
        detail.append(f"{s.nb} disques à revendre un par un, ~{valeur / s.nb:.0f} € pièce")
    return round(valeur, 2), source, detail


# ---------------------------------------------------------------------------
# Évaluation
# ---------------------------------------------------------------------------

@dataclass
class EvaluationSsd:
    annonce_id: int
    titre: str
    url: str
    image: str
    prix: float
    total: float
    etat: str
    port: float
    ssd: ssd.Ssd
    diag: ssd.DiagSsd
    valeur: float
    source: str
    detail: list[str]
    marge: float
    mediane: float | None = None
    fiche: vinted.Fiche | None = None
    exclue: str = ""
    notes: list[str] = field(default_factory=list)
    social: float = 0.0  # cotisations sur la revente

    @property
    def tout_compris(self) -> float:
        return self.total + self.port

    @property
    def appris(self) -> bool:
        return self.source.startswith(("appris sur", "ventes vues"))

    @property
    def douteuse(self) -> bool:
        """Type deviné, ou prix si bas que l'objet n'est sûrement pas ce qu'il dit être : jamais d'ouverture sans clic."""
        return self.ssd.type_deduit or self.total < self.valeur * 0.3

    def calcul_json(self) -> str:
        return json.dumps({"revente": self.valeur, "source": self.source, "total": self.total, "port": self.port, "reparations": [], "cotisations": self.social, "marge": self.marge}, ensure_ascii=False)


def evaluer_ssd(base: Base, *, annonce_id: int, titre: str, url: str, image: str, prix: float, total: float, etat: str, fiche: vinted.Fiche | None) -> EvaluationSsd | str:
    description, vu, titre = fiche.description if fiche else "", titre, titre_actuel(titre, fiche)
    if (raison := ssd.pas_un_ssd(titre, description)):
        return raison
    s = ssd.lire_ssd(titre, description)
    if s.faux:
        return "faux SSD : cette capacité n'existe pas à ce prix"
    if (est := estimer(base, s)) is None:
        return "capacité inconnue : impossible à estimer"
    valeur, source, detail = est
    d, port, m = ssd.diagnostiquer_ssd(f"{titre}\n{description}"), base.get("ssd_port"), marche(base, f"{s.type} {s.capacite}")
    social = base.cotisations(valeur)
    ev = EvaluationSsd(annonce_id, vu, url, image, prix, total, etat, port, s, d, valeur, source, detail, round(valeur - total - port - social, 2),
                       m["mediane"] if m and m["n"] >= 5 else None, fiche, social=social)
    n = ev.notes
    if fiche and base.republiee(annonce_id, vu, prix, fiche.vendeur):
        n.append(NOTE_REPUBLIEE)
    if (avertissement := reputation(fiche)[1]):
        n.append(avertissement)
    if s.type_deduit:
        n.append("NVMe ou SATA pas précisé : j'ai compté le moins cher (SATA), regarde la photo")
    if s.gamme == -2:
        n.append("Marque pas indiquée : regarde l'étiquette")
    if s.sante is None and s.heures is None:
        n.append("Usure inconnue : demande une capture de CrystalDiskInfo (santé en % et heures)")
    elif s.sante is not None and s.sante < 80:
        n.append(f"Disque usé : {s.sante} % de vie restante")
    if total < valeur * 0.45:
        n.append("Prix très bas : exige une capture CrystalDiskInfo, les faux SSD mentent sur leur capacité")

    if faux_prix(f"{titre}\n{description}"):
        ev.exclue = FAUX
    elif (mal_note := reputation(fiche)[0]):
        ev.exclue = mal_note
    elif d.arnaques:
        ev.exclue = "arnaque probable : " + ", ".join(d.arnaques)
    elif d.risques:
        ev.exclue = "risques : " + ", ".join(d.risques)
    elif s.sante is not None and s.sante < 60:
        ev.exclue = f"trop usé ({s.sante} % de vie restante)"
    elif (mot := next((x for x in base.filtres("mot") if x in ssd.normaliser(f"{titre}\n{description}")), None)):
        ev.exclue = f"mot filtré : {mot}"
    elif fiche and fiche.vendeur and fiche.vendeur.lower() in base.filtres("vendeur"):
        ev.exclue = f"vendeur bloqué : {fiche.vendeur}"
    elif fiche and not fiche.disponible:
        ev.exclue = "plus disponible"
    elif fiche and fiche.reserve:
        ev.exclue = "réservée"
    return ev


def verifier_lien_ssd(base: Base, lien: str) -> EvaluationSsd | str:
    id_ = vinted.id_depuis_lien(lien)
    if not id_:
        return "Lien Vinted invalide."
    try:
        fiche = vinted.lire_fiche(vinted.telecharger(vinted.url_annonce(id_)))
    except vinted.AnnonceIntrouvable:
        return "Cette annonce n'existe plus."
    if not fiche or fiche.prix is None:
        return "Impossible de lire cette annonce."
    return evaluer_ssd(base, annonce_id=id_, titre=fiche.titre, url=vinted.url_annonce(id_), image=fiche.image, prix=fiche.prix,
                       total=round(fiche.prix + vinted.frais_protection(fiche.prix), 2), etat=fiche.etat, fiche=fiche)


def journaliser_ssd(ev: EvaluationSsd, chemin=FICHIER_ALERTES):
    f = ev.fiche
    ligne = {"type": "ssd", "heure": time.time(), "id": ev.annonce_id, "titre": ev.titre, "url": ev.url, "modele": ev.ssd.nom, "douteuse": ev.douteuse, "stockage": ev.ssd.capacite,
             "prix": ev.prix, "total": ev.total, "port_estime": ev.port, "etat": ev.etat, "revente": ev.valeur, "source": ev.source, "detail": ev.detail, "marge": ev.marge,
             "reparations": [], "notes": ev.notes, "batterie": None, "mediane": ev.mediane, "description": f.description if f else "", "vendeur": f.vendeur if f else "",
             "avis": f.avis if f else None, "note": f.note if f else None, "ajoute": f.ajoute if f else "", "photos": f.photos if f else [ev.image]}
    with open(chemin, "a", encoding="utf-8") as sortie:
        sortie.write(json.dumps(ligne, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------
# Surveillance
# ---------------------------------------------------------------------------

@dataclass
class ResultatSsd:
    nouvelles: int = 0
    candidats: int = 0
    fiches: int = 0
    alertes: list[EvaluationSsd] = field(default_factory=list)


class ScannerSsd:
    FICHES_MAX = 2

    def __init__(self, base: Base):
        self.base = base
        self.echecs = Echecs(base, "ssd")
        self.eclairs_faits, self.eclairs_finis, self.raison = set(), set(), ""
        preparer(base)

    def enregistrer(self, db, a: vinted.Annonce, candidat_possible: bool = True, statut: str = "vu") -> bool:
        base = self.base
        s, d, hors_sujet = ssd.lire_ssd(a.titre), ssd.diagnostiquer_ssd(a.titre), ssd.pas_un_ssd(a.titre)
        abime, potentiel = int(bool(hors_sujet or s.faux or d.risques or d.arnaques)), None
        if candidat_possible and not abime and (est := estimer(base, s)) and not est[1].startswith("mon estimation"):
            potentiel = round(est[0] - a.total - base.get("ssd_port") - base.cotisations(est[0]), 2)
            if assez_rentable(base, potentiel, a.total + base.get("ssd_port")):
                statut = "candidat"
        db.execute("INSERT OR IGNORE INTO ssd (id, vu_le, titre, url, image, prix, total, etat, nom, classe, norme, abime, statut, potentiel) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (a.id, time.time(), a.titre, a.url, a.image, a.prix, a.total, a.etat, s.nom, s.classe or None, norme(a.prix, s), abime, statut, potentiel))
        return statut == "candidat"

    def recalculer(self) -> int:
        """Relit tous les titres gardés avec les règles d'aujourd'hui (après une amélioration de ssd.py). Aucune requête."""
        n = 0
        with self.base.cnx() as db:
            for r in db.execute("SELECT id, titre, prix, nom, classe, norme, abime FROM ssd WHERE statut IN ('vu', 'releve', 'expire', 'hors_periode')").fetchall():
                s, d = ssd.lire_ssd(r["titre"]), ssd.diagnostiquer_ssd(r["titre"])
                neuf = (s.nom, s.classe or None, norme(r["prix"], s), int(bool(ssd.pas_un_ssd(r["titre"]) or s.faux or d.risques or d.arnaques)))
                if neuf != (r["nom"], r["classe"], r["norme"], r["abime"]):
                    db.execute("UPDATE ssd SET nom=?, classe=?, norme=?, abime=? WHERE id=?", (*neuf, r["id"]))
                    n += 1
        return n

    def relever(self, bandes=((8, 20), (20, 35), (35, 60), (60, 100), (100, 200), (200, 900)), pause: float = 25) -> int:
        """Apprentissage de départ : une page par tranche de prix. Ces annonces apprennent les prix mais ne donnent pas d'alerte."""
        nouvelles, debuts = 0, []
        for i, (bas, haut) in enumerate(bandes):
            if i:
                time.sleep(pause)
            annonces = vinted.lire_recherche(vinted.telecharger(url_categorie(bas, haut)))
            with self.base.cnx() as db:
                for a in annonces:
                    if not db.execute("SELECT 1 FROM ssd WHERE id=?", (a.id,)).fetchone():
                        self.enregistrer(db, a, candidat_possible=False, statut="releve")
                        nouvelles += 1
            if annonces:
                debuts.append(sorted(a.id for a in annonces)[len(annonces) // 10])
        self.garder_meme_periode(debuts)
        return nouvelles

    def garder_meme_periode(self, debuts: list[int]):
        """96 annonces chères couvrent des semaines, 96 pas chères quelques heures : tout garder ferait croire que les chères sont nombreuses.
        On ne compte que la période couverte par toutes les tranches (NVMe 1 To le 23/12 : médiane 138 € au lieu de 167 €)."""
        if debuts:
            with self.base.cnx() as db:
                db.execute("UPDATE ssd SET statut='hors_periode' WHERE statut='releve' AND id<?", (max(debuts),))

    def eclair(self, row) -> EvaluationSsd | None:
        base = self.base
        ev = evaluer_ssd(base, annonce_id=row["id"], titre=row["titre"], url=row["url"], image=row["image"], prix=row["prix"], total=row["total"], etat=row["etat"] or "", fiche=None)
        if isinstance(ev, str) or titre_reserve(row["titre"]) or ev.exclue or ev.douteuse or not ev.appris or ev.ssd.gamme == -2:
            return None
        return ev if ev.marge >= base.get("ssd_marge_mp") and assez_rentable(base, ev.marge, ev.tout_compris) else None

    def _analyser(self, row) -> EvaluationSsd | None:
        base, self.raison = self.base, ""
        try:
            fiche = vinted.lire_fiche(vinted.telecharger(row["url"], priorite=True))
        except vinted.AnnonceIntrouvable:
            fiche = None
        if fiche is None:
            with base.cnx() as db:
                db.execute("UPDATE ssd SET statut='ignore' WHERE id=?", (row["id"],))
            self.raison = "déjà vendue"
            return None
        prix, total = prix_actuel(row, fiche)
        ev = evaluer_ssd(base, annonce_id=row["id"], titre=row["titre"], url=row["url"], image=row["image"], prix=prix, total=total, etat=row["etat"] or "", fiche=fiche)
        with base.cnx() as db:
            if isinstance(ev, str):
                db.execute("UPDATE ssd SET statut='ignore', abime=1, details=? WHERE id=?", (ev, row["id"]))
                self.raison = ev
                return None
            alerte = assez_rentable(base, ev.marge, ev.tout_compris) and not ev.exclue and ev.appris
            db.execute("UPDATE ssd SET statut=?, prix=?, total=?, nom=?, classe=?, norme=?, abime=?, marge=?, details=? WHERE id=?",
                       ("alerte" if alerte else "analyse", prix, total, ev.ssd.nom, ev.ssd.classe or None, norme(prix, ev.ssd), int(bool(ev.diag.risques or ev.diag.arnaques or ev.exclue == FAUX)), ev.marge,
                        f"{ev.exclue or ev.ssd.nom} | " + " ".join(fiche.description.split())[:400], row["id"]))
            if alerte:  # aussi dans la table commune : les boutons Acheté / Dispo / Calcul marchent pareil
                db.execute("INSERT OR IGNORE INTO annonces (id, vu_le, titre, url, image, prix, total, etat, modele, stockage, abime, statut, marge, calcul, vendeur)"
                           " VALUES (?,?,?,?,?,?,?,?,?,?,1,'alerte',?,?,?)",
                           (row["id"], time.time(), ev.titre, ev.url, ev.image, prix, total, ev.etat, ev.ssd.nom, ev.ssd.capacite, ev.marge, ev.calcul_json(), fiche.vendeur))
        if not alerte:
            self.raison = ev.exclue or f"{ev.ssd.nom} d'après l'annonce, marge ~{euros(ev.marge)}"
        return ev if alerte else None

    def tour(self, sur_alerte=None, sur_eclair=None, sur_fausse=None) -> ResultatSsd:
        """Même déroulé que la RAM : alerte éclair d'après le titre, puis confirmation ou retrait après lecture."""
        base, res = self.base, ResultatSsd()
        self.echecs.du_tour.clear()
        annonces = vinted.lire_recherche(vinted.telecharger(vinted.a_jour(url_categorie(base.get("ssd_prix_min"), base.get("ssd_prix_max")))))
        with base.cnx() as db:
            db.execute("UPDATE ssd SET statut='expire' WHERE statut='candidat' AND vu_le<?", (time.time() - 3600,))
            deja = {x[0] for x in db.execute(f"SELECT id FROM ssd WHERE id IN ({','.join('?' * len(annonces))})", [a.id for a in annonces])} if annonces else set()
            for a in annonces:
                if a.id not in deja:
                    deja.add(a.id)
                    res.nouvelles += 1
                    res.candidats += self.echecs.essayer(self.enregistrer, db, a) or 0
            a_lire = db.execute("SELECT * FROM ssd WHERE statut='candidat' ORDER BY potentiel DESC LIMIT ?", (self.FICHES_MAX,)).fetchall()
        eclairs = {row["id"]: ev for row in a_lire if sur_eclair and row["id"] not in self.eclairs_faits and (ev := self.echecs.essayer(self.eclair, row))}
        self.eclairs_faits.update(eclairs)
        for ev in eclairs.values():
            sur_eclair(ev)
        for row in a_lire:
            res.fiches += 1
            try:
                ev = self._analyser(row)
            except Exception as e:
                if self.echecs.passer(row["id"], e):
                    if row["id"] in eclairs:
                        self.eclairs_finis.add(row["id"])
                        sur_fausse(row["id"], "")  # pas pu vérifier : l'alerte éclair reste, avec un avertissement
                    continue
                for id_ in eclairs:
                    if id_ not in self.eclairs_finis:
                        sur_fausse(id_, "")  # pas pu vérifier : l'alerte éclair reste, avec un avertissement
                raise
            self.eclairs_finis.add(row["id"])
            if ev:
                res.alertes.append(ev)
                if sur_alerte:
                    sur_alerte(ev)
            elif row["id"] in eclairs and sur_fausse:
                sur_fausse(row["id"], self.raison)
        if res.nouvelles or res.fiches:
            log.info("Tour SSD : %d nouvelles annonces, %d à creuser, %d fiches lues, %d alertes", res.nouvelles, res.candidats, res.fiches, len(res.alertes))
        return res
