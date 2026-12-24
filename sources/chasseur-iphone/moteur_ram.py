"""
Surveillance des barrettes de RAM : la catégorie « RAM » de Vinted, une page toutes les 25 secondes : elle passe avant tout le reste.
Même base, même rythme prudent (vinted.telecharger) et mêmes boutons que pour les iPhone et les PC.
"""
from __future__ import annotations

import json
import logging
import re
import statistics
import time
import urllib.parse
from dataclasses import dataclass, field

import ram
import ventes
import vinted
from analyse import FAUX, faux_prix, titre_reserve
from moteur import FICHIER_ALERTES, NOTE_REPUBLIEE, Base, Echecs, euros, memo, prix_actuel, reputation, titre_actuel

log = logging.getLogger("chasseur")

CATEGORIE = "3603-ram-units"
FICHIER_MYSTERES = FICHIER_ALERTES.with_name("mysteres.jsonl")
JOURS_MARCHE = 30
SCHEMA = """
CREATE TABLE IF NOT EXISTS ram (
  id INTEGER PRIMARY KEY, vu_le REAL NOT NULL, titre TEXT, url TEXT, image TEXT, prix REAL, total REAL, etat TEXT,
  nom TEXT, classe TEXT, norme REAL, abime INTEGER DEFAULT 0, statut TEXT DEFAULT 'vu', potentiel REAL, marge REAL, details TEXT
);
CREATE INDEX IF NOT EXISTS idx_ram_statut ON ram(statut);
CREATE INDEX IF NOT EXISTS idx_ram_classe ON ram(classe, vu_le);
"""
FORMATS = {"portable": "PC portable", "fixe": "PC fixe", "serveur": "serveur", "?": "format non précisé"}


def nom_classe(c: str) -> str:
    type_, format_, total = c.split()
    return f"{type_.upper()} {total} Go {FORMATS.get(format_, format_)}"


def preparer(base: Base):
    with base.cnx() as db:
        db.executescript(SCHEMA)


def url_categorie(prix_min: float, prix_max: float) -> str:
    p = {"order": "newest_first", "price_from": int(prix_min)}
    if prix_max:
        p["price_to"] = int(prix_max)
    return f"{vinted.VINTED}/catalog/{CATEGORIE}?" + urllib.parse.urlencode(p)


def assez_rentable(base: Base, marge: float, paye: float) -> bool:
    return marge >= base.get("ram_marge") and marge >= paye * base.get("ram_rentabilite") / 100


# ---------------------------------------------------------------------------
# Valeur
# ---------------------------------------------------------------------------

def norme(prix: float, r: ram.Ram) -> float | None:
    """Prix ramené à une barrette ordinaire de même type et même capacité."""
    v = ram.valeur_base(r)
    if not v:
        return None
    ajuste, _ = ram.ajuster(v, r)
    return round(prix * v / ajuste, 2) if ajuste > 0 else None


@memo
def marche(base: Base, classe: str) -> dict | None:
    with base.cnx() as db:
        l = [x[0] for x in db.execute("SELECT norme FROM ram WHERE classe=? AND abime=0 AND norme IS NOT NULL AND vu_le>?",
                                      (classe, time.time() - JOURS_MARCHE * 86400))]
    return {"mediane": statistics.median(l), "bas": sorted(l)[len(l) // 4], "n": len(l)} if l else None


def estimer(base: Base, r: ram.Ram) -> tuple[float, str, list[str]] | None:
    if r.nb >= 3 and r.unite:  # un lot de petites barrettes se revend une par une, pas au prix d'un kit 2×16
        une = estimer(base, ram.Ram(**{**r.__dict__, "total": r.unite, "nb": 1}))
        return (round(une[0] * r.nb * 0.9, 2), f"{r.nb} barrettes à revendre une par une, ~{une[0]:.0f} € pièce", une[2]) if une else None
    depart = ram.valeur_base(r)
    if not depart:
        return None
    valeur, source = depart, "mon estimation, pas encore assez d'annonces"
    m = marche(base, r.classe)
    if m and m["n"] >= 8:  # un acheteur prend la moins chère : on se cale sur le bas du marché, pas sur le prix moyen demandé
        valeur = max(depart * 0.75, min(depart * 1.15, m["mediane"] * base.get("ram_coef"), m["bas"] * 0.85))
        source = f"appris sur {m['n']} annonces {nom_classe(r.classe)}"
    if (vendu := ventes.prix_vendu(base, "ram", r.classe)):  # de vraies ventes valent mieux que des prix demandés
        valeur, source = max(depart * 0.6, min(depart * 1.4, vendu)), f"ventes vues de {nom_classe(r.classe)}"
    valeur, detail = ram.ajuster(valeur, r)
    return valeur, source, detail


# ---------------------------------------------------------------------------
# Évaluation
# ---------------------------------------------------------------------------

@dataclass
class EvaluationRam:
    annonce_id: int
    titre: str
    url: str
    image: str
    prix: float
    total: float
    etat: str
    port: float
    ram: ram.Ram
    diag: ram.DiagRam
    valeur: float
    source: str
    detail: list[str]
    marge: float
    mediane: float | None = None
    fiche: vinted.Fiche | None = None
    exclue: str = ""
    douteuse: bool = False   # type ou capacité pas écrits : Claude regarde les photos avant
    notes: list[str] = field(default_factory=list)
    social: float = 0.0  # cotisations sur la revente

    @property
    def tout_compris(self) -> float:
        return self.total + self.port

    def calcul_json(self) -> str:
        return json.dumps({"revente": self.valeur, "source": self.source, "total": self.total, "port": self.port,
                           "reparations": [], "cotisations": self.social, "marge": self.marge}, ensure_ascii=False)


def supposer(r: ram.Ram, prix: float) -> bool:
    """Complète ce que le vendeur n'a pas écrit, prudemment. Renvoie True si on a dû deviner."""
    devine = False
    if not r.type and r.total >= 8:      # 8 Go et plus sans type : presque toujours de la DDR4, parfois de la DDR3
        r.type, r.type_deduit, devine = 4, True, True
    if r.type >= 4 and not r.total:
        r.total, r.nb, devine = 16 if r.gamer else 8, 2 if r.gamer else 1, True
    return devine


def evaluer_ram(base: Base, *, annonce_id: int, titre: str, url: str, image: str, prix: float, total: float, etat: str,
                fiche: vinted.Fiche | None) -> EvaluationRam | str:
    description, vu, titre = fiche.description if fiche else "", titre, titre_actuel(titre, fiche)
    if (raison := ram.pas_de_la_ram(titre, description)):
        return raison
    r = ram.lire_ram(titre, description)
    if r.type == 2:
        return "RAM trop vieille (DDR2 ou avant)"
    d = ram.diagnostiquer_ram(f"{titre}\n{description}")
    if d.prix_unitaire:  # « 4x16 Go, 90 €/u » : on ne paie qu'une barrette
        total_desc, nb_desc, _ = ram._capacite(ram.normaliser(description))
        if nb_desc > 1:
            r.total, r.nb = total_desc, nb_desc
        r.total, r.nb, r.capacite_douteuse = r.unite, 1, False
    douteuse = supposer(r, prix)
    if r.format == "serveur":
        return "RAM de serveur (ne marche pas dans un PC normal)"
    est = estimer(base, r)
    if est is None:
        return "type ou capacité inconnus : impossible à estimer"
    valeur, source, detail = est
    port, social = base.get("ram_port"), base.cotisations(valeur)
    m = marche(base, r.classe)
    ev = EvaluationRam(annonce_id, vu, url, image, prix, total, etat, port, r, d, valeur, source, detail,
                       round(valeur - total - port - social, 2), m["mediane"] if m and m["n"] >= 5 else None, fiche, douteuse=douteuse, social=social)

    n = ev.notes
    if fiche and base.republiee(annonce_id, vu, prix, fiche.vendeur):
        n.append(NOTE_REPUBLIEE)
    if (avertissement := reputation(fiche)[1]):
        n.append(avertissement)
    if douteuse:
        n.append("Type ou capacité pas écrits : j'ai supposé, à lire sur l'étiquette en photo")
    elif r.type_deduit:
        n.append(f"DDR{r.type} déduit de la fréquence : à vérifier sur l'étiquette")
    if r.capacite_douteuse and r.nb == 1:
        n.append(f"Plusieurs capacités dans l'annonce : j'ai compté la plus petite ({r.total} Go)")
    elif r.capacite_douteuse:
        n.append(f"{r.nb} barrettes, {r.total} Go chacune ou en tout ? J'ai compté {r.total} Go en tout")
    if d.prix_unitaire:
        n.append("Le prix est pour UNE barrette")
    if not r.format:
        n.append("Format pas précisé : la barrette d'un PC portable (courte) ne va pas dans un PC fixe (longue)")
    if r.ecc:
        n.append("ECC : beaucoup de PC normaux ne l'acceptent pas, demande avant")
    if total < valeur * 0.45:
        n.append("Prix très bas : demande une photo de l'étiquette et une capture qui montre qu'elle marche")

    if faux_prix(f"{titre}\n{description}"):
        ev.exclue = FAUX
    elif (mal_note := reputation(fiche)[0]):
        ev.exclue = mal_note
    elif d.arnaques:
        ev.exclue = "arnaque probable : " + ", ".join(d.arnaques)
    elif d.risques:
        ev.exclue = "risques : " + ", ".join(d.risques)
    elif (mot := next((x for x in base.filtres("mot") if x in ram.normaliser(f"{titre}\n{description}")), None)):
        ev.exclue = f"mot filtré : {mot}"
    elif fiche and fiche.vendeur and fiche.vendeur.lower() in base.filtres("vendeur"):
        ev.exclue = f"vendeur bloqué : {fiche.vendeur}"
    elif fiche and not fiche.disponible:
        ev.exclue = "plus disponible"
    elif fiche and fiche.reserve:
        ev.exclue = "réservée"
    elif not base.get(f"ram_ddr{r.type}"):
        ev.exclue = f"DDR{r.type} désactivée"
    return ev


def verifier_lien_ram(base: Base, lien: str) -> EvaluationRam | str:
    id_ = vinted.id_depuis_lien(lien)
    if not id_:
        return "Lien Vinted invalide."
    try:
        fiche = vinted.lire_fiche(vinted.telecharger(vinted.url_annonce(id_)))
    except vinted.AnnonceIntrouvable:
        return "Cette annonce n'existe plus."
    if not fiche or fiche.prix is None:
        return "Impossible de lire cette annonce."
    return evaluer_ram(base, annonce_id=id_, titre=fiche.titre, url=vinted.url_annonce(id_), image=fiche.image, prix=fiche.prix,
                       total=round(fiche.prix + vinted.frais_protection(fiche.prix), 2), etat=fiche.etat, fiche=fiche)


def journaliser_ram(ev: EvaluationRam, chemin=FICHIER_ALERTES):
    f = ev.fiche
    ligne = {"type": "ram", "heure": time.time(), "id": ev.annonce_id, "titre": ev.titre, "url": ev.url, "modele": ev.ram.nom, "douteuse": ev.douteuse,
             "specs": ev.ram.resume(), "stockage": ev.ram.total, "prix": ev.prix, "total": ev.total, "port_estime": ev.port, "etat": ev.etat,
             "revente": ev.valeur, "source": ev.source, "detail": ev.detail, "marge": ev.marge, "reparations": [], "notes": ev.notes,
             "batterie": None, "mediane": ev.mediane, "description": f.description if f else "", "vendeur": f.vendeur if f else "",
             "avis": f.avis if f else None, "note": f.note if f else None, "ajoute": f.ajoute if f else "", "photos": f.photos if f else [ev.image]}
    with open(chemin, "a", encoding="utf-8") as sortie:
        sortie.write(json.dumps(ligne, ensure_ascii=False) + "\n")


def journaliser_mystere(row, f: vinted.Fiche, chemin=FICHIER_MYSTERES):
    """RAM dont rien ne dit le type : la veille regroupe les photos, et Claude lit les étiquettes."""
    with open(chemin, "a", encoding="utf-8") as sortie:
        sortie.write(json.dumps({"heure": time.time(), "id": row["id"], "titre": row["titre"], "url": row["url"], "prix": f.prix or row["prix"], "etat": row["etat"],
                                 "description": f.description, "vendeur": f.vendeur, "avis": f.avis, "note": f.note, "photos": f.photos}, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------
# Surveillance
# ---------------------------------------------------------------------------

@dataclass
class ResultatRam:
    nouvelles: int = 0
    candidats: int = 0
    fiches: int = 0
    alertes: list[EvaluationRam] = field(default_factory=list)


class ScannerRam:
    FICHES_MAX = 2  # par tour : les iPhone passent avant

    def __init__(self, base: Base):
        self.base = base
        self.echecs = Echecs(base, "ram")
        self.eclairs_faits, self.eclairs_finis = set(), set()  # une seule alerte éclair par annonce, même si sa fiche doit être relue
        self.raison = ""  # pourquoi la dernière annonce lue n'a pas donné d'alerte
        preparer(base)

    def enregistrer(self, db, a: vinted.Annonce, candidat_possible: bool = True) -> bool:
        base = self.base
        r = ram.lire_ram(a.titre)
        d = ram.diagnostiquer_ram(a.titre)
        hors_sujet = bool(ram.pas_de_la_ram(a.titre)) or r.type == 2 or r.format == "serveur"
        classe, n = r.classe, norme(a.prix, r)
        statut, potentiel = "vu", None
        if candidat_possible and not hors_sujet and not d.risques and not d.arnaques:
            supposer(r, a.prix)
            est = estimer(base, r) if r.type and base.get(f"ram_ddr{r.type}") else None
            if est:
                # la description peut annoncer mieux que le titre (deux barrettes de 8 au lieu d'une)
                valeur = est[0] * (r.nb if r.capacite_douteuse else 1)
                potentiel = round(valeur - a.total - base.get("ram_port") - base.cotisations(valeur), 2)
                if assez_rentable(base, potentiel, a.total + base.get("ram_port")):
                    statut = "candidat"
            elif r.type in (0, 4, 5) and not ram.lire_ram(a.titre).total and 5 <= a.prix <= base.get("ram_mystere_max") and not ram.RE_VIEUX.search(ram.normaliser(a.titre)) and not ram.RE_DDR1_VAGUE.search(ram.normaliser(a.titre)):
                statut, potentiel = "candidat", 0.0  # « Barrette de memoire » : les autocops ne la voient pas, on lit l'annonce et les photos
        db.execute("INSERT OR IGNORE INTO ram (id, vu_le, titre, url, image, prix, total, etat, nom, classe, norme, abime, statut, potentiel)"
                   " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (a.id, time.time(), a.titre, a.url, a.image, a.prix, a.total, a.etat, r.nom, classe or None, n,
                    int(bool(hors_sujet or d.risques or d.arnaques or r.capacite_douteuse)), statut, potentiel))
        return statut == "candidat"

    def eclair(self, row) -> EvaluationRam | None:
        """Le titre suffit et la marge est grosse : on prévient tout de suite, la fiche est lue juste après."""
        base = self.base
        ev = evaluer_ram(base, annonce_id=row["id"], titre=row["titre"], url=row["url"], image=row["image"], prix=row["prix"], total=row["total"],
                         etat=row["etat"] or "", fiche=None)
        if isinstance(ev, str) or titre_reserve(row["titre"]) or ev.exclue or ev.douteuse or ev.ram.capacite_douteuse or ev.ram.type_deduit:
            return None
        return ev if ev.marge >= base.get("ram_marge_mp") and assez_rentable(base, ev.marge, ev.tout_compris) else None

    def _analyser(self, row) -> EvaluationRam | None:
        base = self.base
        self.raison = ""
        try:
            fiche = vinted.lire_fiche(vinted.telecharger(row["url"], priorite=True))
        except vinted.AnnonceIntrouvable:
            fiche = None
        if fiche is None:
            with base.cnx() as db:
                db.execute("UPDATE ram SET statut='ignore' WHERE id=?", (row["id"],))
            self.raison = "déjà vendue"
            return None
        prix, total = prix_actuel(row, fiche)
        ev = evaluer_ram(base, annonce_id=row["id"], titre=row["titre"], url=row["url"], image=row["image"], prix=prix, total=total,
                         etat=row["etat"] or "", fiche=fiche)
        with base.cnx() as db:
            if isinstance(ev, str):
                db.execute("UPDATE ram SET statut='ignore', abime=1, details=? WHERE id=?", (ev, row["id"]))
                self.raison = ev
                r = ram.lire_ram(row["titre"], fiche.description)
                petite = r.type in (2, 3) or ram.RE_DDR1_VAGUE.search(ram.normaliser(f"{row['titre']} {fiche.description}")) or 0 < r.total < 8 or (not r.total and re.search(r"\b[1-7]\s?g[ob]\b", ram.normaliser(f"{row['titre']} {fiche.description}")))  # vieille ou minuscule : rien à gagner, inutile de lire l'étiquette
                if ev.startswith("type ou capacité inconnus") and not petite and fiche.disponible and not fiche.reserve and not reputation(fiche)[0]:
                    journaliser_mystere(row, fiche)
                return None
            alerte = assez_rentable(base, ev.marge, ev.tout_compris) and not ev.exclue
            if ev.douteuse and ev.marge < base.get("ram_marge_mp"):  # deviné ET petite marge : pas la peine
                alerte = False
            db.execute("UPDATE ram SET statut=?, prix=?, total=?, nom=?, classe=?, norme=?, abime=?, marge=?, details=? WHERE id=?",
                       ("alerte" if alerte else "analyse", prix, total, ev.ram.nom, None if ev.douteuse else ev.ram.classe or None,
                        norme(prix, ev.ram), int(bool(ev.diag.risques or ev.diag.arnaques or ev.douteuse or ev.exclue == FAUX)), ev.marge,
                        f"{ev.exclue or ev.ram.resume()} | {ev.ram.nom} | " + " ".join(fiche.description.split())[:400], row["id"]))
            if alerte:  # aussi dans la table commune : les boutons Acheté / Dispo / Calcul marchent pareil
                db.execute("INSERT OR IGNORE INTO annonces (id, vu_le, titre, url, image, prix, total, etat, modele, stockage, abime, statut,"
                           " marge, calcul, vendeur) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'alerte', ?, ?, ?)",
                           (row["id"], time.time(), ev.titre, ev.url, ev.image, prix, total, ev.etat, ev.ram.nom, ev.ram.total,
                            ev.marge, ev.calcul_json(), fiche.vendeur))
        if not alerte:
            self.raison = ev.exclue or ((f"prix pour UNE barrette de {ev.ram.total} Go" if ev.diag.prix_unitaire else f"{ev.ram.nom} d'après l'annonce")
                                        + f", marge ~{euros(ev.marge)}")
        return ev if alerte else None

    def tour(self, sur_alerte=None, sur_eclair=None, sur_fausse=None) -> ResultatRam:
        """sur_eclair(ev) : grosse marge d'après le titre seul. Ensuite sur_alerte(ev) la confirme, ou sur_fausse(id, raison) l'annule."""
        base, res = self.base, ResultatRam()
        self.echecs.du_tour.clear()
        annonces = vinted.lire_recherche(vinted.telecharger(vinted.a_jour(url_categorie(base.get("ram_prix_min"), base.get("ram_prix_max"))), priorite=True))
        with base.cnx() as db:
            vide = not db.execute("SELECT 1 FROM ram WHERE statut!='releve' LIMIT 1").fetchone()  # premier tour : on apprend seulement
            db.execute("UPDATE ram SET statut='expire' WHERE statut='candidat' AND vu_le<?", (time.time() - 3600,))
            deja = {x[0] for x in db.execute(f"SELECT id FROM ram WHERE id IN ({','.join('?' * len(annonces))})",
                                             [a.id for a in annonces])} if annonces else set()
            for a in annonces:
                if a.id not in deja:
                    deja.add(a.id)
                    res.nouvelles += 1
                    res.candidats += self.echecs.essayer(self.enregistrer, db, a, candidat_possible=not vide) or 0
            a_lire = db.execute("SELECT * FROM ram WHERE statut='candidat' ORDER BY potentiel DESC LIMIT ?", (self.FICHES_MAX,)).fetchall()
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
            log.info("Tour RAM : %d nouvelles annonces, %d à creuser, %d fiches lues, %d alertes", res.nouvelles, res.candidats, res.fiches, len(res.alertes))
        return res


def texte_ram(ev: EvaluationRam) -> str:
    """Résumé en texte (console, tests)."""
    return "\n".join([f"{ev.ram.nom} · {euros(ev.prix)} ({euros(ev.tout_compris)} tout compris) · marge ~{euros(ev.marge)}" + (f" · EXCLUE : {ev.exclue}" if ev.exclue else ""),
                      f"  {ev.ram.resume()}", f"  valeur ~{euros(ev.valeur)} ({ev.source}) {' ; '.join(ev.detail)}"])
