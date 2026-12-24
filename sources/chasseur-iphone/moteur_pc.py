"""
Surveillance des PC portables : toute la catégorie « Ordinateurs portables » de Vinted, une page par minute.
Même base de données, même rythme prudent (vinted.telecharger) et mêmes boutons que pour les iPhone.
"""
from __future__ import annotations

import json
import logging
import re
import statistics
import time
import urllib.parse
from dataclasses import dataclass, field

import pc
import ventes
import vinted
from analyse import FAUX, faux_prix, normaliser, titre_reserve
from moteur import FICHIER_ALERTES, NOTE_REPUBLIEE, Base, Echecs, euros, memo, prix_actuel, reputation, titre_actuel

log = logging.getLogger("chasseur")

CATEGORIE, CATEGORIE_FIXE = "3580-laptops", "3581-desktop-computers"
JOURS_MARCHE = 30
SCHEMA_PC = """
CREATE TABLE IF NOT EXISTS pc (
  id INTEGER PRIMARY KEY, vu_le REAL NOT NULL, titre TEXT, url TEXT, image TEXT, prix REAL, total REAL, etat TEXT,
  modele_vinted TEXT, nom TEXT, classe TEXT, norme REAL, abime INTEGER DEFAULT 0, statut TEXT DEFAULT 'vu',
  potentiel REAL, marge REAL, details TEXT
);
CREATE INDEX IF NOT EXISTS idx_pc_statut ON pc(statut);
CREATE INDEX IF NOT EXISTS idx_pc_classe ON pc(classe, vu_le);
"""
# Valeur supposée d'un PC dont le titre ne dit rien (« Ordinateur portable ») : on lit sa fiche si même
# un PC moyen à ce prix serait une affaire.
VALEUR_INCONNU = 130.0
VALEUR_INCONNU_GAMER = 430.0  # « Pc gamer » sans détail
VALEUR_INCONNU_PRISE = 300.0  # XPS, X1 Carbon, ZenBook... sans processeur indiqué
NOMS_CLASSES = {"bas": "Celeron / Pentium / vieux AMD", "n100": "Intel N100 / N95", "corem": "Intel Core M", "arm": "Snapdragon",
                "ultra": "Intel Core Ultra", "ryzen": "Ryzen (série inconnue)", "mac_neo": "MacBook Neo"}


def nom_classe(c: str) -> str:
    if c.startswith("fixe "):
        cpu, _, carte = c[5:].partition(" ")
        return f"PC fixe {nom_classe(cpu)}" + (f" + {carte.upper()}" if carte else "")
    if c.startswith("jeu "):
        return f"portable gamer {c[4:].upper()}"
    if c.startswith("serie "):
        return f"série {c[6:].upper()}"
    if c in NOMS_CLASSES:
        return NOMS_CLASSES[c]
    if c.startswith("intel"):
        return f"Intel {c[5:]}e génération"
    if c.startswith("ryzen"):
        return f"Ryzen série {c[5:]}000"
    if c.startswith("mac_m"):
        return f"MacBook {c[4:].upper()}"
    return f"MacBook {c[3:]}" if c.startswith("mac") else c


def preparer(base: Base):
    with base.cnx() as db:
        db.executescript(SCHEMA_PC)
        if "fixe" not in {r[1] for r in db.execute("PRAGMA table_info(pc)")}:
            db.execute("ALTER TABLE pc ADD COLUMN fixe INTEGER DEFAULT 0")


def url_categorie(prix_min: float, prix_max: float, fixe: bool = False) -> str:
    p = {"order": "newest_first", "price_from": int(prix_min)}
    if prix_max:
        p["price_to"] = int(prix_max)
    return f"{vinted.VINTED}/catalog/{CATEGORIE_FIXE if fixe else CATEGORIE}?" + urllib.parse.urlencode(p)


def assez_rentable(base: Base, marge: float, paye: float, prisee: bool) -> bool:
    """Référence recherchée : petite marge acceptée. Sinon, marge minimale ET pourcentage du prix payé."""
    if prisee:
        return marge >= base.get("pc_marge_prisee")
    return marge >= base.get("pc_marge") and marge >= paye * base.get("pc_rentabilite") / 100


def cout(base: Base, cle: str) -> float:
    v = base.interne(f"pc_piece:{cle}")
    return float(v) if v is not None else float(pc.COUTS_PC[cle][1])


# ---------------------------------------------------------------------------
# Valeur
# ---------------------------------------------------------------------------

def norme(prix: float, s: pc.Specs) -> float | None:
    """Prix ramené à un PC standard (i5, 8 Go, SSD 256), pour comparer des PC différents entre eux."""
    v = pc.valeur_base(s)
    if not v:
        return None
    ajuste, _ = pc.ajuster(v, s)
    return round(prix * v / ajuste, 2) if ajuste > 0 else None


@memo
def marche(base: Base, classe: str) -> dict | None:
    with base.cnx() as db:
        l = [r[0] for r in db.execute("SELECT norme FROM pc WHERE classe=? AND abime=0 AND norme IS NOT NULL AND vu_le>?",
                                      (classe, time.time() - JOURS_MARCHE * 86400))]
    return {"mediane": statistics.median(l), "bas": sorted(l)[len(l) // 4], "n": len(l)} if l else None


def estimer(base: Base, s: pc.Specs, etat: str, clavier_etranger: bool) -> tuple[float, str, list[str]] | None:
    depart = pc.valeur_base(s)
    if not depart:
        return None
    m = marche(base, s.classe_prix)
    valeur, source = depart, "mon estimation, pas encore assez d'annonces"
    if m and m["n"] >= 8:
        # prix demandé -> prix vendu, sans jamais s'éloigner de plus de 30 % du point de départ
        # série sans carte graphique précisée : c'est souvent le petit modèle, on prend le quart le moins cher
        reference = m["bas"] if s.classe_prix.startswith("serie ") else m["mediane"]
        # et jamais au-dessus du quart bas du marché : un acheteur compare avec les moins chers
        valeur = max(depart * 0.7, min(depart * 1.3, reference * base.get("pc_coef"), m["bas"] * 0.95))
        source = f"appris sur {m['n']} annonces {nom_classe(s.classe_prix)}"
    if (vendu := ventes.prix_vendu(base, "pc", s.classe_prix)):  # de vraies ventes valent mieux que des prix demandés
        valeur, source = max(depart * 0.6, min(depart * 1.4, vendu)), f"ventes vues de {nom_classe(s.classe_prix)}"
    valeur, detail = pc.ajuster(valeur, s, etat, clavier_etranger)
    return round(valeur, 2), source, detail


# ---------------------------------------------------------------------------
# Évaluation
# ---------------------------------------------------------------------------

@dataclass
class EvaluationPC:
    annonce_id: int
    titre: str
    url: str
    image: str
    prix: float
    total: float
    etat: str
    port: float
    specs: pc.Specs
    diag: pc.DiagPC
    valeur: float
    source: str
    detail: list[str]
    reparations: list[tuple[str, float]]
    marge: float
    fiche: vinted.Fiche | None = None
    exclue: str = ""
    notes: list[str] = field(default_factory=list)
    social: float = 0.0  # cotisations sur la revente

    @property
    def tout_compris(self) -> float:
        return self.total + self.port

    def calcul_json(self) -> str:
        return json.dumps({"revente": self.valeur, "source": self.source, "total": self.total, "port": self.port,
                           "reparations": self.reparations, "cotisations": self.social, "marge": self.marge}, ensure_ascii=False)


def evaluer_pc(base: Base, *, annonce_id: int, titre: str, url: str, image: str, prix: float, total: float, etat: str,
               modele_vinted: str, fiche: vinted.Fiche | None, fixe: bool = False) -> EvaluationPC | str:
    description, vu, titre = fiche.description if fiche else "", titre, titre_actuel(titre, fiche)
    if pc.pas_un_pc(titre, description):
        return "pas un PC portable à revendre (accessoire, pièce, lot, vieux PC de collection...)"
    s = pc.lire_specs(titre, modele_vinted, description, fixe)
    if s.chromebook and not base.get("pc_chromebook"):
        return "Chromebook"
    if s.mac and not base.get("pc_mac"):
        return "MacBook"
    texte = f"{titre}\n{description}"
    d = pc.diagnostiquer_pc(texte, s)
    est = estimer(base, s, etat, d.clavier_etranger)
    if est is None and s.prisee:  # référence recherchée sans détail : à vérifier sur les photos plutôt que perdue
        s.douteuse = True
        est = (VALEUR_INCONNU_PRISE, "référence recherchée, mais pas assez d'infos pour estimer", [])
    if est is None:
        return "processeur et modèle inconnus : impossible à estimer"
    valeur, source, detail = est
    reps = [(l, cout(base, c)) for c, l in d.reparations]
    port = base.get("pc_port_fixe" if s.fixe else "pc_port")
    social = base.cotisations(valeur)
    marge = round(valeur - total - port - social - sum(c for _, c in reps), 2)
    ev = EvaluationPC(annonce_id, vu, url, image, prix, total, etat, port, s, d, valeur, source, detail, reps, marge, fiche, social=social)

    n = ev.notes
    if total < valeur * 0.25 and not s.douteuse:  # trop beau pour être vrai : Claude regarde les photos avant Discord
        s.douteuse = True
        n.append("Prix quatre fois sous la valeur : modèle ou état sûrement mal décrit, à vérifier sur les photos")
    if fiche and base.republiee(annonce_id, vu, prix, fiche.vendeur):
        n.append(NOTE_REPUBLIEE)
    if (avertissement := reputation(fiche)[1]):
        n.append(avertissement)
    n += d.notes
    if s.douteuse and s.classe and not s.serie:
        n.append(f"« {s.nom} » vient seulement du champ modèle de Vinted, souvent faux : à vérifier sur les photos")
    elif s.douteuse and not s.serie:
        n.append("Processeur pas indiqué : valeur au hasard, à vérifier sur les photos")
    elif s.douteuse:
        n.append(f"« {s.serie.upper()} » vient seulement du champ modèle de Vinted, souvent faux : à vérifier sur les photos")
    elif s.serie and not s.jeu:
        n.append("Carte graphique pas indiquée : c'est elle qui fait le prix, demande-la avant tout")
    if s.jeu and not s.fixe:
        n.append("PC gamer : demande une vidéo en jeu (chauffe, ventilateurs, écran)")
    if s.fixe:
        n.append("PC fixe : lourd et fragile à envoyer, vérifie que l'envoi est possible et bien emballé")
    if s.deduit:
        n.append("Génération du processeur déduite du modèle : demande la photo de « Informations système »")
    if not s.ram:
        n.append("RAM pas indiquée : j'ai compté " + ("4 Go" if s.classe in ("bas", "intel1", "intel2", "intel3", "corem") else "8 Go"))
    if not s.disque and not s.stockage:
        n.append("Disque pas indiqué : demande si c'est un SSD (sinon compte ~35 €)")
    if s.classe and not s.windows11 and not s.mac and not s.chromebook:
        n.append("Pas compatible officiellement avec Windows 11 : plus dur à revendre")
    if s.mac:
        n.append("Mac : vérifie qu'il n'y a plus de compte iCloud ni de gestion d'entreprise (MDM)")
        if s.classe == "mac2020":
            n.append("MacBook 2020 sans la puce : demande si c'est un Intel ou un M1 (le M1 vaut environ 100 € de plus)")
    elif any(x in s.nom.lower() for x in ("thinkpad", "latitude", "elitebook", "probook", "precision", "zbook", "lifebook")):
        n.append("PC d'entreprise : demande une photo du BIOS ouvert (pas de mot de passe)")
    if total < valeur * 0.35:
        n.append("Prix très bas : demande une photo du PC allumé (panne cachée ou arnaque possible)")

    normal = normaliser(texte)
    if faux_prix(texte):
        ev.exclue = FAUX
    elif (mal_note := reputation(fiche)[0]):
        ev.exclue = mal_note
    elif d.arnaques:
        ev.exclue = "arnaque probable : " + ", ".join(d.arnaques)
    elif d.risques:
        ev.exclue = "risques : " + ", ".join(d.risques)
    elif (mot := next((m for m in base.filtres("mot") if m in normal), None)):
        ev.exclue = f"mot filtré : {mot}"
    elif fiche and fiche.vendeur and fiche.vendeur.lower() in base.filtres("vendeur"):
        ev.exclue = f"vendeur bloqué : {fiche.vendeur}"
    elif fiche and not fiche.disponible:
        ev.exclue = "plus disponible"
    elif fiche and fiche.reserve:
        ev.exclue = "réservée"
    elif s.ram and s.ram < base.get("pc_ram_min"):
        ev.exclue = f"moins de {base.get('pc_ram_min')} Go de RAM"
    elif base.get("pc_taille_max") and s.taille and s.taille > base.get("pc_taille_max"):
        ev.exclue = f'écran de plus de {base.get("pc_taille_max"):g}"'
    elif base.get("pc_windows11") and not s.windows11 and not s.mac:
        ev.exclue = "pas compatible Windows 11"
    return ev


def verifier_lien_pc(base: Base, lien: str) -> EvaluationPC | str:
    id_ = vinted.id_depuis_lien(lien)
    if not id_:
        return "Lien Vinted invalide."
    try:
        fiche = vinted.lire_fiche(vinted.telecharger(vinted.url_annonce(id_)))
    except vinted.AnnonceIntrouvable:
        return "Cette annonce n'existe plus."
    if not fiche or fiche.prix is None:
        return "Impossible de lire cette annonce."
    return evaluer_pc(base, annonce_id=id_, titre=fiche.titre, url=vinted.url_annonce(id_), image=fiche.image, prix=fiche.prix,
                      total=round(fiche.prix + vinted.frais_protection(fiche.prix), 2), etat=fiche.etat, modele_vinted="", fiche=fiche)


def journaliser_pc(ev: EvaluationPC, chemin=FICHIER_ALERTES):
    f = ev.fiche
    ligne = {"type": "pc", "heure": time.time(), "id": ev.annonce_id, "titre": ev.titre, "url": ev.url, "modele": ev.specs.nom, "prisee": ev.specs.prisee, "douteuse": ev.specs.douteuse,
             "specs": ev.specs.resume(), "windows11": ev.specs.windows11, "stockage": ev.specs.stockage, "prix": ev.prix, "total": ev.total,
             "port_estime": ev.port, "etat": ev.etat, "revente": ev.valeur, "source": ev.source, "detail": ev.detail, "marge": ev.marge,
             "reparations": [[l, c] for l, c in ev.reparations], "notes": ev.notes, "batterie": None, "mediane": None,
             "description": f.description if f else "", "vendeur": f.vendeur if f else "", "avis": f.avis if f else None,
             "note": f.note if f else None, "ajoute": f.ajoute if f else "", "photos": f.photos if f else [ev.image]}
    with open(chemin, "a", encoding="utf-8") as sortie:
        sortie.write(json.dumps(ligne, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------
# Surveillance
# ---------------------------------------------------------------------------

@dataclass
class ResultatPC:
    nouvelles: int = 0
    candidats: int = 0
    fiches: int = 0
    alertes: list[EvaluationPC] = field(default_factory=list)


class ScannerPC:
    FICHES_MAX = 3  # par tour : la recherche iPhone ne doit pas attendre

    def __init__(self, base: Base):
        self.base = base
        self.echecs = Echecs(base, "pc")
        self.eclairs_faits, self.eclairs_finis, self.raison = set(), set(), ""
        preparer(base)

    def enregistrer(self, db, a: vinted.Annonce, candidat_possible: bool = True, fixe: bool = False) -> bool:
        base = self.base
        s = pc.lire_specs(a.titre, a.modele_vinted, fixe=fixe)
        d = pc.diagnostiquer_pc(a.titre, s)
        hors_sujet = pc.pas_un_pc(a.titre) or (s.chromebook and not base.get("pc_chromebook")) or (s.mac and not base.get("pc_mac"))
        graves = set(d.risques) - {pc.POUR_PIECES_PC, pc.INCONNUE_PC}  # la description dit peut-être que c'est réparable
        abime = int(bool(d.reparations or d.risques or hors_sujet or a.etat.lower().startswith("satisfaisant")))
        statut, potentiel = "vu", None
        if candidat_possible and not hors_sujet and not graves and not d.arnaques:
            est = estimer(base, s, a.etat, d.clavier_etranger)
            gamer = bool(re.search(r"gam(?:er|ing)", a.titre, re.I))
            valeur = est[0] if est else VALEUR_INCONNU_GAMER if gamer else VALEUR_INCONNU_PRISE if s.prisee else 200 if s.cpu else VALEUR_INCONNU
            port = base.get("pc_port_fixe" if s.fixe else "pc_port")
            potentiel = valeur - a.total - port - base.cotisations(valeur) - sum(cout(base, c) for c, _ in d.reparations)
            # la description peut annoncer mieux que le titre (RAM, carte graphique) : on lit aussi un peu en dessous
            mieux = 0 if not est else 120 if s.classe_prix.startswith("serie ") else 25
            if assez_rentable(base, potentiel + mieux, a.total + port, s.prisee):
                statut = "candidat"
        db.execute("INSERT OR IGNORE INTO pc (id, vu_le, titre, url, image, prix, total, etat, modele_vinted, nom, classe, norme, abime, statut, potentiel, fixe)"
                   " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (a.id, time.time(), a.titre, a.url, a.image, a.prix, a.total, a.etat, a.modele_vinted, s.nom, s.classe_prix or None,
                    None if s.douteuse else norme(a.prix, s), abime, statut, potentiel, int(fixe)))  # modèle pas sûr : n'apprend rien au marché
        return statut == "candidat"

    def recalculer(self) -> int:
        """Relit tous les titres gardés avec les règles d'aujourd'hui (après une amélioration de pc.py). Aucune requête."""
        n = 0
        with self.base.cnx() as db:
            for r in db.execute("SELECT * FROM pc WHERE statut IN ('vu', 'releve', 'expire')").fetchall():
                s = pc.lire_specs(r["titre"], r["modele_vinted"] or "", fixe=bool(r["fixe"]))
                d = pc.diagnostiquer_pc(r["titre"], s)
                neuf = (s.nom, s.classe_prix or None, None if s.douteuse else norme(r["prix"], s),
                        int(bool(d.reparations or d.risques or pc.pas_un_pc(r["titre"]) or (r["etat"] or "").lower().startswith("satisfaisant"))))
                if neuf != (r["nom"], r["classe"], r["norme"], r["abime"]):
                    db.execute("UPDATE pc SET nom=?, classe=?, norme=?, abime=? WHERE id=?", (*neuf, r["id"]))
                    n += 1
        return n

    def eclair(self, row) -> EvaluationPC | None:
        """Le titre seul donne le processeur ou la carte graphique, et une grosse marge : on prévient avant de lire l'annonce."""
        base = self.base
        ev = evaluer_pc(base, annonce_id=row["id"], titre=row["titre"], url=row["url"], image=row["image"], prix=row["prix"], total=row["total"],
                        etat=row["etat"] or "", modele_vinted="", fiche=None, fixe=bool(row["fixe"]))
        if isinstance(ev, str) or titre_reserve(row["titre"]) or ev.exclue or ev.specs.douteuse or not (ev.specs.cpu or ev.specs.gpu) or ev.marge < base.get("pc_marge_mp"):
            return None
        return ev

    def _analyser(self, row) -> EvaluationPC | None:
        base = self.base
        self.raison = "déjà vendue"
        try:
            fiche = vinted.lire_fiche(vinted.telecharger(row["url"]))
        except vinted.AnnonceIntrouvable:
            fiche = None
        if fiche is None:
            with base.cnx() as db:
                db.execute("UPDATE pc SET statut='ignore' WHERE id=?", (row["id"],))
            return None
        prix, total = prix_actuel(row, fiche)
        ev = evaluer_pc(base, annonce_id=row["id"], titre=row["titre"], url=row["url"], image=row["image"], prix=prix, total=total,
                        etat=row["etat"] or "", modele_vinted=row["modele_vinted"] or "", fiche=fiche, fixe=bool(row["fixe"]))
        with base.cnx() as db:
            if isinstance(ev, str):
                db.execute("UPDATE pc SET statut='ignore', abime=1, details=? WHERE id=?", (ev, row["id"]))
                self.raison = ev
                return None
            alerte = assez_rentable(base, ev.marge, ev.tout_compris, ev.specs.prisee) and not ev.exclue
            self.raison = ("modèle pas sûr, je vérifie les photos" if ev.specs.douteuse else "") if alerte else ev.exclue or f"marge trop petite après lecture de l'annonce (~{euros(ev.marge)})"
            abime = int(bool(ev.reparations or ev.diag.risques or ev.diag.arnaques or ev.exclue == FAUX or ev.etat.lower().startswith("satisfaisant")))
            db.execute("UPDATE pc SET statut=?, prix=?, total=?, nom=?, classe=?, norme=?, abime=?, marge=?, details=? WHERE id=?",
                       ("alerte" if alerte else "analyse", prix, total, ev.specs.nom, ev.specs.classe_prix or None, norme(prix, ev.specs), abime, ev.marge,
                        ev.exclue or ev.specs.resume(), row["id"]))
            if alerte:  # aussi dans la table commune : les boutons Acheté / Dispo / Calcul marchent pareil
                db.execute("INSERT OR IGNORE INTO annonces (id, vu_le, titre, url, image, prix, total, etat, modele, stockage, abime, statut,"
                           " marge, calcul, vendeur) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'alerte', ?, ?, ?)",
                           (row["id"], time.time(), ev.titre, ev.url, ev.image, prix, total, ev.etat, ev.specs.nom, ev.specs.stockage,
                            ev.marge, ev.calcul_json(), fiche.vendeur))
        return ev if alerte else None

    def tour(self, sur_alerte=None, fixe: bool = False, sur_eclair=None, sur_fausse=None) -> ResultatPC:
        base, res = self.base, ResultatPC()
        self.echecs.du_tour.clear()
        annonces = vinted.lire_recherche(vinted.telecharger(vinted.a_jour(url_categorie(base.get("pc_prix_min"), base.get("pc_prix_max"), fixe))))
        with base.cnx() as db:
            vide = not db.execute("SELECT 1 FROM pc WHERE fixe=? LIMIT 1", (int(fixe),)).fetchone()
            db.execute("UPDATE pc SET statut='expire' WHERE statut='candidat' AND vu_le<?", (time.time() - 3600,))
            deja = {r[0] for r in db.execute(f"SELECT id FROM pc WHERE id IN ({','.join('?' * len(annonces))})",
                                             [a.id for a in annonces])} if annonces else set()
            for a in annonces:
                if a.id not in deja:
                    deja.add(a.id)
                    res.nouvelles += 1
                    res.candidats += self.echecs.essayer(self.enregistrer, db, a, candidat_possible=not vide, fixe=fixe) or 0
            a_lire = db.execute("SELECT * FROM pc WHERE statut='candidat' ORDER BY potentiel DESC LIMIT ?", (self.FICHES_MAX,)).fetchall()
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
                        sur_fausse(id_, "")
                raise
            self.eclairs_finis.add(row["id"])
            if row["id"] in eclairs and (not ev or ev.specs.douteuse):
                sur_fausse(row["id"], self.raison)
            if ev:
                res.alertes.append(ev)
                if sur_alerte:
                    sur_alerte(ev)
        if res.nouvelles or res.fiches:
            log.info("Tour PC" + (" fixes" if fixe else "") + " : %d nouvelles annonces, %d à creuser, %d fiches lues, %d alertes",
                     res.nouvelles, res.candidats, res.fiches, len(res.alertes))
        return res


def texte_pc(ev: EvaluationPC) -> str:
    """Résumé en texte (console, tests)."""
    return "\n".join([f"{ev.specs.nom} · {euros(ev.prix)} ({euros(ev.tout_compris)} tout compris) · marge ~{euros(ev.marge)}" + (f" · EXCLUE : {ev.exclue}" if ev.exclue else ""),
                      f"  {ev.specs.resume()} · Windows 11 : {'oui' if ev.specs.windows11 else 'non'}",
                      f"  valeur ~{euros(ev.valeur)} ({ev.source}) {' ; '.join(ev.detail)}",
                      f"  réparations : {', '.join(f'{l} {c:.0f} €' for l, c in ev.reparations) or 'aucune'}"])
