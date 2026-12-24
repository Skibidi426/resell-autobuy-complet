"""
Moteur du Chasseur d'iPhone : réglages, base de données, prix du marché,
calcul de marge, tour de surveillance et suivi des achats/ventes.

Rien ici ne dépend de Discord : bot.py s'en sert.
"""
from __future__ import annotations

import functools
import json
import logging
import re
import sqlite3
import statistics
import sys
import threading
import time
import tomllib
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import vinted
from analyse import (A_NUANCER, FAUX, Diagnostic, diagnostiquer, ecran_non_original, faux_prix, normaliser, pas_un_telephone, titre_reserve,
                     trouver_modele, trouver_stockage)

_memoire = threading.local()


@contextmanager
def memoriser():
    """Le temps d'un gros calcul (radar à négocier, site), garde les prix du marché au lieu de les recalculer des centaines de fois."""
    avant = getattr(_memoire, "deja", None)
    _memoire.deja = {} if avant is None else avant
    try:
        yield
    finally:
        _memoire.deja = avant


def memo(f):
    """Pour une fonction f(base, ...) qui lit seulement. Sans effet en dehors de « with memoriser() »."""
    @functools.wraps(f)
    def lire(base, *args):
        deja = getattr(_memoire, "deja", None)
        if deja is None:
            return f(base, *args)
        cle = (f.__module__, f.__qualname__, id(base), args)
        if cle not in deja:
            deja[cle] = f(base, *args)
        return deja[cle]
    return lire


DOSSIER = Path(__file__).resolve().parent
FICHIER_CONFIG = DOSSIER / "config.toml"
FICHIER_DB = DOSSIER / "donnees.db"
FICHIER_ALERTES = DOSSIER / "alertes.jsonl"  # une ligne par alerte, lue par veille.py
JOURS_HISTORIQUE = 21

PIECES = {"batterie": "Batterie", "dos": "Dos / châssis", "connecteur_charge": "Connecteur de charge",
          "camera": "Caméra", "vitre_camera": "Vitre caméra", "haut_parleur": "Haut-parleur",
          "micro": "Micro", "boutons": "Boutons"}
# Prix des pièces si config.toml ne les donne pas (pièces compatibles, en €)
COUTS_DEFAUT = {"batterie": 20, "dos": 40, "connecteur_charge": 15, "camera": 35, "vitre_camera": 8,
                "haut_parleur": 12, "micro": 15, "boutons": 15}

log = logging.getLogger("chasseur")

ECRAN_COMPATIBLE = 0.87  # un iPhone avec un écran qui n'est pas d'origine (le vendeur l'a changé, ou toi) se revend environ 13 % moins cher

# Réglages modifiables depuis Discord : nom -> (type, valeur par défaut)
REGLAGES = {
    "marge_min": (float, 40.0),        # alerte dans le salon
    "marge_mp": (float, 70.0),         # « pépite » : MP + mention du rôle
    "intervalle": (int, 60),           # secondes entre deux tours (la RAM est plus rapide : ram_intervalle)
    "frais_port": (float, 5.0),
    "prix_min": (float, 40.0),
    "ignorer_risques": (bool, True),
    "fiches_max": (int, 8),
    "heure_resume": (int, 21),
    "seuil_batterie": (int, 82),
    "coef_prix_appris": (float, 0.9),
    "avis_min": (int, 0),              # vendeurs avec moins d'avis ignorés (0 = pas de filtre)
    "salon": (int, 0),                 # salon des alertes
    "role": (int, 0),                  # rôle mentionné pour les pépites
    "pause": (bool, False),
    "budget_max": (int, 0),            # prix max par téléphone, protection et port compris (0 = pas de limite)
    # PC portables (moteur_pc.py)
    "pc_actif": (bool, True),
    "pc_salon": (int, 0),
    "pc_marge": (float, 40.0),
    "pc_marge_mp": (float, 70.0),
    "pc_prix_min": (float, 20.0),
    "pc_prix_max": (float, 0.0),       # 0 = tous les prix
    "pc_intervalle": (int, 180),
    "pc_port": (float, 7.0),
    "pc_port_fixe": (float, 15.0),     # une tour est plus lourde
    "pc_fixe": (bool, True),           # surveiller aussi les PC fixes
    "pc_marge_prisee": (float, 25.0),  # séries recherchées (TUF, Legion, ROG, RTX...) : alerte dès cette marge
    "pc_rentabilite": (int, 10),       # autres PC : la marge doit aussi faire au moins ce % du prix payé
    # alarme du téléphone (alarme.py)
    "autobuy_auto": (bool, True),      # ouvrir sans clic, sur le PC, les offres exceptionnelles
    "autobuy_prepare": (bool, True),   # placer l'onglet caché du PC sur chaque bonne offre, sans cliquer
    "autobuy_ram_seule": (bool, True),  # sans clic : seulement la RAM (ailleurs, les « ×3 » étaient surtout des boîtes vides et des écrans seuls)
    "autobuy_multiple": (float, 3.0),  # revente d'au moins X fois le coût total (réparations et port compris)
    "autobuy_total_max": (float, 47.0),  # jamais au-dessus de ce coût total
    "autobuy_max_jour": (int, 5),      # ouvertures sans clic par jour, au maximum
    "ventes_actif": (bool, True),      # tracker : relit des annonces connues pour savoir lesquelles se vendent
    "ventes_intervalle": (int, 100),   # secondes entre deux relectures
    "alarme_active": (bool, True),
    "alarme_silence_debut": (int, 0),  # pas de sonnerie entre ces deux heures
    "alarme_silence_fin": (int, 8),
    "pc_coef": (float, 0.8),           # prix demandé -> prix vendu
    "pc_ram_min": (int, 0),
    "pc_taille_max": (float, 0.0),
    "pc_windows11": (bool, False),
    "pc_mac": (bool, True),
    "pc_chromebook": (bool, False),
    # barrettes de RAM (moteur_ram.py)
    "ssd_actif": (bool, True),
    "budget_ttc": (float, 300.0),       # salon « toutes les offres » : seulement ce qui coûte moins, protection et port compris (/budget)
    "plafond_achat": (float, 40.0),     # ce que sa carte peut payer en une fois en ce moment (0 = pas de limite) : au-dessus, un simple avertissement
    "toutes_actif": (bool, True),       # salon « toutes les offres » : les alertes iPhone, PC, RAM et SSD réunies, en silencieux
    "toutes_brut": (bool, False),       # y mettre aussi chaque annonce ordinaire, sans tri
    "toutes_salon": (int, 0),
    "ssd_salon": (int, 0),
    "ssd_marge": (float, 15.0),
    "ssd_marge_mp": (float, 25.0),     # MP et alerte éclair
    "ssd_rentabilite": (int, 30),      # la marge doit aussi faire au moins ce % du prix payé
    "ssd_prix_min": (float, 8.0),
    "ssd_prix_max": (float, 0.0),      # 0 = tous les prix
    "ssd_intervalle": (int, 180),
    "ssd_port": (float, 3.5),
    "ssd_coef": (float, 0.75),         # prix demandé -> prix vendu
    "ram_actif": (bool, True),
    "ram_salon": (int, 0),
    "ram_marge": (float, 15.0),
    "ram_marge_mp": (float, 20.0),      # MP et alerte éclair : la RAM part en 30 secondes
    "ram_rentabilite": (int, 25),      # la marge doit aussi faire au moins ce % du prix payé
    "ram_prix_min": (float, 5.0),
    "ram_prix_max": (float, 0.0),      # 0 = tous les prix
    "ram_intervalle": (int, 25),
    "ram_port": (float, 3.5),          # une barrette, c'est une petite enveloppe
    "ram_coef": (float, 0.75),          # prix demandé -> prix vendu
    "ram_ddr3": (bool, True),
    "ram_ddr4": (bool, True),
    "ram_ddr5": (bool, True),
    # radar « à négocier » (nego.py)
    "nego_actif": (bool, True),
    "nego_salon": (int, 0),
    "nego_budget": (float, 120.0),     # offre + frais + port, tout compris
    "nego_heures": (float, 3.0),       # heures entre deux passages, de 9 h à 23 h
    "ram_mystere_max": (float, 60.0),  # RAM sans type ni capacité écrits : lue en photo jusqu'à ce prix
    "salon_infos": (int, 0),           # salon du graphique des prix et des prix des pièces
    "heure_pieces": (int, 10),         # heure de la vérification quotidienne des pièces (-1 = jamais)
    "pieces_auto": (bool, False),      # utiliser les prix iFixit relevés pour calculer les marges
}


# ---------------------------------------------------------------------------
# config.toml
# ---------------------------------------------------------------------------

@dataclass
class Modele:
    nom: str
    revente: float
    ecran: float
    stockage_base: int
    dos: float | None = None  # vitre arrière propre au modèle (iPhone 14 : démontable, donc moins chère)
    marge_min: float | None = None  # marge minimale propre au modèle (14 Pro : seulement les très bonnes affaires)


@dataclass
class Config:
    token: str
    admins: set[int]
    defauts: dict
    couts: dict[str, float]
    bonus_stockage: dict[int, float]
    recherches: list[dict]
    modeles: dict[str, Modele]  # clé : nom en minuscules

    def modele(self, nom: str | None) -> Modele | None:
        return self.modeles.get((nom or "").lower())


def charger_config(chemin: Path = FICHIER_CONFIG) -> Config:
    if not chemin.exists():
        sys.exit(f"Fichier de réglages introuvable : {chemin}")
    with open(chemin, "rb") as f:
        try:
            c = tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            sys.exit(f"Erreur dans config.toml : {e}")

    modeles = {nom.lower(): Modele(nom, float(v["revente"]), float(v["ecran"]), int(v.get("stockage_base", 128)),
                                   float(v["dos"]) if "dos" in v else None,
                                   float(v["marge_min"]) if "marge_min" in v else None)
               for nom, v in c.get("modeles", {}).items()}
    if not modeles:
        sys.exit('Aucun modèle dans config.toml (sections [modeles."iPhone 13"] ...)')
    couts = {"batterie": 20.0, "dos": 40.0, "connecteur_charge": 15.0, "camera": 35.0}
    couts.update({k: float(v) for k, v in c.get("couts_reparation", {}).items()})
    defauts = {}
    for cle, (typ, defaut) in REGLAGES.items():
        defauts[cle] = typ(c.get(cle, defaut))
    return Config(
        token=str(c.get("token_discord", "")).strip(),
        admins={int(x) for x in c.get("admins", [])},
        defauts=defauts,
        couts=couts,
        bonus_stockage={int(k): float(v) for k, v in c.get("bonus_stockage", {}).items()},
        recherches=[r for r in c.get("recherches", []) if str(r.get("texte", "")).strip()],
        modeles=modeles,
    )


# ---------------------------------------------------------------------------
# Base de données
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS annonces (
  id INTEGER PRIMARY KEY, vu_le REAL NOT NULL,
  titre TEXT, url TEXT, image TEXT, prix REAL, total REAL, etat TEXT,
  modele TEXT, stockage INTEGER, abime INTEGER DEFAULT 0,
  statut TEXT DEFAULT 'vu', potentiel REAL, marge REAL, details TEXT
);
CREATE INDEX IF NOT EXISTS idx_statut ON annonces(statut);
CREATE INDEX IF NOT EXISTS idx_modele ON annonces(modele, vu_le);
CREATE TABLE IF NOT EXISTS reglages (cle TEXT PRIMARY KEY, valeur TEXT);
CREATE TABLE IF NOT EXISTS operations (id INTEGER PRIMARY KEY, le REAL, benefice REAL);
CREATE TABLE IF NOT EXISTS recherches (
  id INTEGER PRIMARY KEY AUTOINCREMENT, texte TEXT NOT NULL, prix_max REAL, active INTEGER DEFAULT 1, cree_le REAL
);
CREATE TABLE IF NOT EXISTS abonnes (user_id INTEGER PRIMARY KEY, seuil REAL, actif INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS filtres (type TEXT, valeur TEXT, PRIMARY KEY (type, valeur));
CREATE TABLE IF NOT EXISTS prix_jour (
  jour TEXT, modele TEXT, mediane REAL, n INTEGER, PRIMARY KEY (jour, modele)
);
CREATE TABLE IF NOT EXISTS pieces_prix (
  jour TEXT, modele TEXT, cle TEXT, nom TEXT, prix REAL, stock INTEGER, url TEXT, piece_seule INTEGER,
  PRIMARY KEY (jour, modele, cle, nom)
);
CREATE TABLE IF NOT EXISTS suivi (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, annonce_id INTEGER, modele TEXT, stockage INTEGER,
  prix_achat REAL, pieces REAL DEFAULT 0, achete_le REAL, prix_vente REAL, frais_vente REAL DEFAULT 0,
  vendu_le REAL, note TEXT
);
"""
COLONNES_AJOUTEES = {"details": "TEXT", "calcul": "TEXT", "vendeur": "TEXT", "recherche": "INTEGER"}


def taille_lot(modele: str | None) -> int:
    """« RAM DDR4 5×8 Go » ou « RAM DDR4 40 Go (5×8) » -> 5 objets."""
    m = re.search(r"\b(\d{1,2}) ?[×x] ?\d", modele or "")
    return max(1, int(m.group(1))) if m else 1


class DejaAchete(Exception):
    """Cette annonce est déjà dans le suivi : un double clic ne doit pas compter l'argent deux fois."""

    def __init__(self, id_: int):
        super().__init__(f"annonce déjà dans l'achat n°{id_}")
        self.id = id_


class Base:
    def __init__(self, cfg: Config, chemin: Path = FICHIER_DB):
        self.cfg = cfg
        self.chemin = chemin
        self._cache: dict[str, object] = {}  # réglages déjà lus (seul ce programme les modifie)
        with self.cnx() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            colonnes = {r[1] for r in db.execute("PRAGMA table_info(annonces)")}
            for nom, typ in COLONNES_AJOUTEES.items():
                if nom not in colonnes:
                    db.execute(f"ALTER TABLE annonces ADD COLUMN {nom} {typ}")
            if "quantite" not in {r[1] for r in db.execute("PRAGMA table_info(suivi)")}:  # lots : vendus en plusieurs fois
                db.execute("ALTER TABLE suivi ADD COLUMN quantite INTEGER DEFAULT 1")
                for r in db.execute("SELECT id, modele FROM suivi").fetchall():
                    db.execute("UPDATE suivi SET quantite=? WHERE id=?", (taille_lot(r["modele"]), r["id"]))
            if "lot_id" not in {r[1] for r in db.execute("PRAGMA table_info(suivi)")}:  # vente partielle -> l'achat d'où elle vient
                db.execute("ALTER TABLE suivi ADD COLUMN lot_id INTEGER")
            if "taux" not in {r[1] for r in db.execute("PRAGMA table_info(suivi)")}:  # cotisations comprises dans les frais d'une vente
                db.execute("ALTER TABLE suivi ADD COLUMN taux REAL")
            # Première fois : on reprend les recherches de config.toml
            if not db.execute("SELECT 1 FROM reglages WHERE cle='_recherches_init'").fetchone():
                for r in cfg.recherches:
                    db.execute("INSERT INTO recherches (texte, prix_max, cree_le) VALUES (?, ?, ?)",
                               (r["texte"], r.get("prix_max"), time.time()))
                db.execute("INSERT INTO reglages VALUES ('_recherches_init', '1')")

    @contextmanager
    def cnx(self):
        db = sqlite3.connect(self.chemin, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    # -- réglages ----------------------------------------------------------
    def get(self, cle: str):
        if cle in self._cache:
            return self._cache[cle]
        typ, _ = REGLAGES[cle]
        with self.cnx() as db:
            r = db.execute("SELECT valeur FROM reglages WHERE cle=?", (cle,)).fetchone()
        if r is None:
            valeur = self.cfg.defauts[cle]
        elif typ is bool:
            valeur = r[0] in ("1", "True", "true")
        else:
            valeur = typ(r[0])
        self._cache[cle] = valeur
        return valeur

    def set(self, cle: str, valeur):
        typ = REGLAGES[cle][0]
        valeur = typ(valeur)
        with self.cnx() as db:
            db.execute("INSERT OR REPLACE INTO reglages (cle, valeur) VALUES (?, ?)",
                       (cle, ("1" if valeur else "0") if typ is bool else str(valeur)))
        self._cache[cle] = valeur

    def calme_jusqua(self) -> float:
        """Fin du mode calme (compte Vinted suspendu : rien à acheter), ou 0. Se termine tout seul."""
        fin = float(self.interne("calme_jusqua") or 0)
        return fin if fin > time.time() else 0.0

    def interne(self, cle: str, valeur=None):
        """Valeurs internes : dernier résumé, dernier tour, prix des pièces modifiés..."""
        cle = "_" + cle
        if valeur is None:
            if cle not in self._cache:
                with self.cnx() as db:
                    r = db.execute("SELECT valeur FROM reglages WHERE cle=?", (cle,)).fetchone()
                self._cache[cle] = r[0] if r else None
            return self._cache[cle]
        with self.cnx() as db:
            db.execute("INSERT OR REPLACE INTO reglages (cle, valeur) VALUES (?, ?)", (cle, str(valeur)))
        self._cache[cle] = str(valeur)

    def effacer_interne(self, cle: str):
        cle = "_" + cle
        with self.cnx() as db:
            db.execute("DELETE FROM reglages WHERE cle=?", (cle,))
        self._cache[cle] = None

    def cout_piece(self, cle: str) -> float:
        v = self.interne(f"piece:{cle}")
        return float(v) if v is not None else float(self.cfg.couts.get(cle, COUTS_DEFAUT.get(cle, 0.0)))

    def cout_reparation(self, modele: Modele, cle: str) -> float:
        """Prix d'une réparation pour ce modèle : ton prix (/reglage) > prix iFixit relevé (si pieces_auto)
        > config.toml (l'écran et parfois le dos dépendent du modèle)."""
        manuel = self.interne(f"ecran:{modele.nom}" if cle == "ecran" else f"piece:{cle}")
        if manuel is not None:
            return float(manuel)
        if self.get("pieces_auto"):
            auto = self.interne(f"auto:{cle}:{modele.nom}")
            if auto is not None:
                return float(auto)
        if cle == "ecran":
            return modele.ecran
        if cle == "dos" and modele.dos is not None:
            return modele.dos
        return float(self.cfg.couts.get(cle, COUTS_DEFAUT.get(cle, 0.0)))

    def cout_ecran(self, modele: Modele) -> float:
        return self.cout_reparation(modele, "ecran")

    def revente_fixe(self, modele: Modele) -> float | None:
        v = self.interne(f"revente:{modele.nom}")
        return float(v) if v is not None and float(v) > 0 else None

    # -- recherches --------------------------------------------------------
    def recherches(self, actives_seulement=False) -> list[sqlite3.Row]:
        with self.cnx() as db:
            sql = "SELECT * FROM recherches" + (" WHERE active=1" if actives_seulement else "") + " ORDER BY id"
            return db.execute(sql).fetchall()

    def ajouter_recherche(self, texte: str, prix_max: float | None) -> int:
        with self.cnx() as db:
            return db.execute("INSERT INTO recherches (texte, prix_max, cree_le) VALUES (?, ?, ?)",
                              (texte.strip(), prix_max, time.time())).lastrowid

    def supprimer_recherche(self, id_: int) -> bool:
        with self.cnx() as db:
            return db.execute("DELETE FROM recherches WHERE id=?", (id_,)).rowcount > 0

    def activer_recherche(self, id_: int, active: bool) -> bool:
        with self.cnx() as db:
            return db.execute("UPDATE recherches SET active=? WHERE id=?", (int(active), id_)).rowcount > 0

    # -- abonnés MP --------------------------------------------------------
    def abonnes(self) -> list[sqlite3.Row]:
        with self.cnx() as db:
            return db.execute("SELECT * FROM abonnes WHERE actif=1").fetchall()

    def abonner(self, user_id: int, seuil: float):
        with self.cnx() as db:
            db.execute("INSERT OR REPLACE INTO abonnes (user_id, seuil, actif) VALUES (?, ?, 1)", (user_id, seuil))

    def desabonner(self, user_id: int) -> bool:
        with self.cnx() as db:
            return db.execute("UPDATE abonnes SET actif=0 WHERE user_id=?", (user_id,)).rowcount > 0

    def seuil_effectif(self) -> float:
        """Marge la plus basse qui intéresse quelqu'un (salon ou MP)."""
        seuils = [self.get("marge_min")] + [a["seuil"] for a in self.abonnes()]
        return min(seuils)

    # -- filtres -----------------------------------------------------------
    def filtres(self, type_: str) -> list[str]:
        with self.cnx() as db:
            return [r[0] for r in db.execute("SELECT valeur FROM filtres WHERE type=? ORDER BY valeur", (type_,))]

    def ajouter_filtre(self, type_: str, valeur: str) -> bool:
        with self.cnx() as db:
            return db.execute("INSERT OR IGNORE INTO filtres VALUES (?, ?)",
                              (type_, valeur.strip().lower())).rowcount > 0

    def retirer_filtre(self, type_: str, valeur: str) -> bool:
        with self.cnx() as db:
            return db.execute("DELETE FROM filtres WHERE type=? AND valeur=?",
                              (type_, valeur.strip().lower())).rowcount > 0

    # -- annonces ----------------------------------------------------------
    def annonce(self, id_: int) -> sqlite3.Row | None:
        with self.cnx() as db:
            return db.execute("SELECT * FROM annonces WHERE id=?", (id_,)).fetchone()

    def republiee(self, id_: int, titre: str, prix: float, vendeur: str) -> bool:
        """La même annonce (vendeur, titre, prix) a-t-elle déjà donné une alerte sous un autre numéro ?"""
        if not vendeur:
            return False
        with self.cnx() as db:
            return db.execute("SELECT 1 FROM annonces WHERE vendeur=? AND titre=? AND abs(prix-?)<1 AND id<>?"
                              " AND statut IN ('alerte','achete') LIMIT 1", (vendeur, titre, prix, id_)).fetchone() is not None

    def piege_connu(self, id_: int, titre: str, prix: float, vendeur: str) -> str:
        """Même vendeur, même titre qu'une annonce déjà reconnue bloquée (à n'importe quel prix) ou à prix bidon (au même prix) :
        renvoie la raison d'alors, sinon « »."""
        if not vendeur:
            return ""
        with self.cnx() as db:
            r = db.execute("SELECT details FROM annonces WHERE vendeur=? AND titre=? AND id<>? AND (details LIKE 'téléphone bloqué%'"
                           " OR (details LIKE 'faux prix%' AND abs(prix-?)<1)) LIMIT 1", (vendeur, titre, id_, prix)).fetchone()
        return r[0] if r else ""

    def marquer(self, id_: int, statut: str):
        with self.cnx() as db:
            db.execute("UPDATE annonces SET statut=? WHERE id=?", (statut, id_))

    def dernieres_alertes(self, n: int) -> list[sqlite3.Row]:
        with self.cnx() as db:
            return db.execute("SELECT * FROM annonces WHERE statut IN ('alerte','achete') ORDER BY vu_le DESC LIMIT ?",
                              (n,)).fetchall()

    # -- prix du marché ----------------------------------------------------
    # -- historique des prix (graphique) ----------------------------------
    def photo_prix(self, jour: str | None = None) -> int:
        """Prix médian demandé (bon état) de chaque modèle sur les 7 jours qui finissent ce jour-là."""
        import datetime as dt
        j = dt.date.fromisoformat(jour) if jour else dt.date.today()
        fin = time.mktime((j + dt.timedelta(days=1)).timetuple())
        debut = fin - 7 * 86400
        faits = 0
        with self.cnx() as db:
            for m in self.cfg.modeles.values():
                prix = [r[0] for r in db.execute(
                    "SELECT prix FROM annonces WHERE modele=? AND abime=0 AND vu_le>=? AND vu_le<?", (m.nom, debut, fin))]
                if len(prix) >= 3:
                    db.execute("INSERT OR REPLACE INTO prix_jour VALUES (?, ?, ?, ?)",
                               (j.isoformat(), m.nom, statistics.median(prix), len(prix)))
                    faits += 1
        return faits

    def remplir_historique(self):
        """Calcule les jours passés qui manquent (à partir des annonces déjà vues)."""
        import datetime as dt
        with self.cnx() as db:
            premier = db.execute("SELECT MIN(vu_le) FROM annonces").fetchone()[0]
            deja = {r[0] for r in db.execute("SELECT DISTINCT jour FROM prix_jour")}
        if not premier:
            return
        j, fin = dt.date.fromtimestamp(premier), dt.date.today()
        while j <= fin:
            if j.isoformat() not in deja or j == fin:
                self.photo_prix(j.isoformat())
            j += dt.timedelta(days=1)

    def historique_prix(self, jours: int = 60) -> dict[str, list[tuple[str, float, int]]]:
        import datetime as dt
        depuis = (dt.date.today() - dt.timedelta(days=jours)).isoformat()
        h: dict[str, list] = {}
        with self.cnx() as db:
            for r in db.execute("SELECT jour, modele, mediane, n FROM prix_jour WHERE jour>=? ORDER BY jour", (depuis,)):
                h.setdefault(r["modele"], []).append((r["jour"], r["mediane"], r["n"]))
        return h

    # -- prix des pièces neuves ---------------------------------------------
    def enregistrer_pieces(self, liste, jour: str):
        with self.cnx() as db:
            db.execute("DELETE FROM pieces_prix WHERE jour=?", (jour,))
            db.executemany("INSERT OR REPLACE INTO pieces_prix VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                           [(jour, p.modele, p.cle, p.nom, p.prix, p.stock, p.url, int(p.piece_seule)) for p in liste])

    def releves_pieces(self, rang: int = 0) -> tuple[str | None, list[sqlite3.Row]]:
        """Le dernier relevé (rang 0) ou celui d'avant (rang 1)."""
        with self.cnx() as db:
            jours = [r[0] for r in db.execute("SELECT DISTINCT jour FROM pieces_prix ORDER BY jour DESC LIMIT 2")]
            if len(jours) <= rang:
                return None, []
            return jours[rang], db.execute("SELECT * FROM pieces_prix WHERE jour=? ORDER BY modele, cle, prix",
                                           (jours[rang],)).fetchall()

    @memo
    def cotisations(self, prix: float) -> float:
        """Ce que la micro-entreprise verse sur une vente à ce prix, au taux réglé dans le CRM. 0 si rien n'est réglé."""
        import expert_mobile
        return expert_mobile.frais_vente(self, prix, 0)[0]

    @memo
    def prix_marche(self, modele: str, stockage: int | None = None) -> dict | None:
        depuis = time.time() - JOURS_HISTORIQUE * 86400
        with self.cnx() as db:
            if stockage:
                prix = [r[0] for r in db.execute(
                    "SELECT prix FROM annonces WHERE modele=? AND stockage=? AND abime=0 AND vu_le>?",
                    (modele, stockage, depuis))]
            else:
                prix = [r[0] for r in db.execute(
                    "SELECT prix FROM annonces WHERE modele=? AND abime=0 AND vu_le>?", (modele, depuis))]
        if not prix:
            return None
        s = sorted(prix)
        return {"n": len(s), "mediane": statistics.median(s), "q25": s[len(s) // 4], "q75": s[(3 * len(s)) // 4],
                "min": s[0], "max": s[-1]}

    def estimer_revente(self, modele: Modele, stockage: int | None) -> tuple[float, str]:
        fixe = self.revente_fixe(modele)
        if fixe:
            return fixe, "prix fixé avec /reglage revente"
        coef = self.get("coef_prix_appris")
        if stockage:
            import ventes  # ici : ventes.py a lui-même besoin de ce fichier
            if (vendu := ventes.prix_vendu(self, "iphone", f"{modele.nom} {stockage} Go")):
                return round(vendu), f"ventes vues de {modele.nom} {stockage} Go"
            m = self.prix_marche(modele.nom, stockage)
            if m and m["n"] >= 8:
                return round(min(m["mediane"] * coef, m["q25"] * 0.95)), f"appris sur {m['n']} annonces {stockage} Go"
        m = self.prix_marche(modele.nom)
        if m and m["n"] >= 15:
            return round(min(m["mediane"] * coef, m["q25"] * 0.95)), f"appris sur {m['n']} annonces"
        base = modele.stockage_base
        bonus = self.cfg.bonus_stockage.get(stockage or base, 0) - self.cfg.bonus_stockage.get(base, 0)
        return modele.revente + max(0, bonus), "valeur par défaut"

    # -- suivi achats / ventes --------------------------------------------
    def ajouter_achat(self, user_id: int, modele: str, prix: float, pieces: float = 0, stockage: int | None = None,
                      annonce_id: int | None = None, note: str = "", quantite: int | None = None, commun: bool = True) -> int:
        """commun : l'annonce est « achetée » pour tout le monde. Faux pour un autre membre, qui ne remplit que son propre suivi."""
        with self.cnx() as db:
            db.execute("BEGIN IMMEDIATE")
            if annonce_id and (deja := db.execute("SELECT id FROM suivi WHERE user_id=? AND annonce_id=? AND lot_id IS NULL", (user_id, annonce_id)).fetchone()):
                raise DejaAchete(deja[0])
            id_ = db.execute(
                "INSERT INTO suivi (user_id, annonce_id, modele, stockage, prix_achat, pieces, achete_le, note, quantite)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (user_id, annonce_id, modele, stockage, round(prix, 2), round(pieces or 0, 2), time.time(), note, quantite or taille_lot(modele))).lastrowid
            if annonce_id and commun:
                db.execute("UPDATE annonces SET statut='achete' WHERE id=?", (annonce_id,))
            return id_

    def vendre(self, user_id: int, id_: int, prix: float, frais: float = 0, quantite: int | None = None, operation: int | None = None) -> float | None:
        """Bénéfice de cette vente, ou None si l'achat n'existe pas. quantite : combien d'objets du lot viennent d'être vendus (tout, par défaut).

        Vendre 2 barrettes d'un lot de 5 : ces 2-là emportent 2/5 du prix d'achat, et les 3 autres restent en stock avec le reste.
        operation : numéro de la commande Discord. La même reçue deux fois ne note qu'une vente."""
        import expert_mobile  # ici : ce module dépend de brouillons.py, inutile au reste du moteur
        complets, taux = expert_mobile.frais_vente(self, prix, frais)
        with self.cnx() as db:
            db.execute("BEGIN IMMEDIATE")  # Discord et le CRM peuvent vendre le même lot au même instant
            if operation and (deja := db.execute("SELECT benefice FROM operations WHERE id=?", (operation,)).fetchone()):
                return deja[0]
            r = db.execute("SELECT * FROM suivi WHERE id=? AND user_id=?", (id_, user_id)).fetchone()
            if r is None:
                return None
            total = r["quantite"] or 1
            n = total if quantite is None or r["prix_vente"] is not None else max(1, min(quantite, total))
            # Au centime : la dernière part prend le reste, et la somme des parts fait le prix du lot.
            cout, pieces = round(r["prix_achat"] * n / total, 2), round((r["pieces"] or 0) * n / total, 2)
            if n < total:
                frais = complets
                db.execute("INSERT INTO suivi (user_id, annonce_id, modele, stockage, prix_achat, pieces, achete_le, prix_vente, frais_vente, vendu_le, note, quantite, lot_id, taux)"
                           " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           (user_id, r["annonce_id"], f"{r['modele']} ({n} sur {total})", r["stockage"], cout, pieces, r["achete_le"], prix, frais, time.time(), r["note"], n, id_, taux))
                db.execute("UPDATE suivi SET prix_achat=?, pieces=?, quantite=? WHERE id=?",
                           (round(r["prix_achat"] - cout, 2), round((r["pieces"] or 0) - pieces, 2), total - n, id_))
            else:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='crm_fiche'").fetchone():
                    from crm_stock import frais_discord
                    frais = frais_discord(db, user_id, id_, prix, frais, complets)
                else:
                    frais = complets
                db.execute("UPDATE suivi SET prix_vente=?, frais_vente=?, vendu_le=?, taux=? WHERE id=?", (prix, frais, time.time(), taux, id_))
            benefice = round(prix - frais - cout - pieces, 2)
            if operation:
                db.execute("INSERT INTO operations VALUES (?, ?, ?)", (operation, time.time(), benefice))
            return benefice

    def supprimer_suivi(self, user_id: int, id_: int) -> str:
        """« supprime », « annulee » (une vente partielle : les objets reviennent en stock) ou "" si la ligne n'existe pas."""
        with self.cnx() as db:
            db.execute("BEGIN IMMEDIATE")
            r = db.execute("SELECT * FROM suivi WHERE id=? AND user_id=?", (id_, user_id)).fetchone()
            if r is None:
                return ""
            if r["lot_id"] and r["prix_vente"] is not None:
                lot = db.execute("SELECT * FROM suivi WHERE id=? AND user_id=? AND prix_vente IS NULL", (r["lot_id"], user_id)).fetchone()
                if lot:
                    db.execute("UPDATE suivi SET prix_achat=round(prix_achat+?, 2), pieces=round(COALESCE(pieces, 0)+?, 2), quantite=quantite+? WHERE id=?", (r["prix_achat"], r["pieces"] or 0, r["quantite"] or 1, lot["id"]))
                    db.execute("DELETE FROM suivi WHERE id=?", (id_,))
                else:  # le reste du lot est déjà vendu : ces objets-là redeviennent un achat en stock
                    db.execute("UPDATE suivi SET prix_vente=NULL, frais_vente=0, vendu_le=NULL, taux=NULL WHERE id=?", (id_,))
                return "annulee"
            db.execute("DELETE FROM suivi WHERE id=?", (id_,))
            return "supprime"

    def suivi(self, user_id: int) -> list[sqlite3.Row]:
        with self.cnx() as db:
            return db.execute("SELECT * FROM suivi WHERE user_id=? ORDER BY achete_le DESC", (user_id,)).fetchall()

    def bilan(self, user_id: int) -> dict:
        lignes = self.suivi(user_id)
        vendus = [r for r in lignes if r["prix_vente"] is not None]
        stock = [r for r in lignes if r["prix_vente"] is None]
        benefs = [r["prix_vente"] - r["frais_vente"] - r["prix_achat"] - r["pieces"] for r in vendus]
        jours = [(r["vendu_le"] - r["achete_le"]) / 86400 for r in vendus if r["vendu_le"]]
        return {
            "achats": len(lignes), "vendus": len(vendus), "en_stock": len(stock),
            "investi_stock": sum(r["prix_achat"] + r["pieces"] for r in stock),
            "chiffre": sum(r["prix_vente"] for r in vendus),
            "benefice": sum(benefs),
            "marge_moyenne": statistics.mean(benefs) if benefs else 0.0,
            "meilleure": max(benefs) if benefs else 0.0,
            "jours_moyens": statistics.mean(jours) if jours else None,
        }

    # -- statistiques ------------------------------------------------------
    def stats(self, heures: float = 24) -> dict:
        depuis = time.time() - heures * 3600
        with self.cnx() as db:
            def compte(sql, *p):
                return db.execute(sql, p).fetchone()[0]
            return {
                "vues": compte("SELECT COUNT(*) FROM annonces WHERE vu_le>?", depuis),
                "telephones": compte("SELECT COUNT(*) FROM annonces WHERE vu_le>? AND modele IS NOT NULL", depuis),
                "analysees": compte("SELECT COUNT(*) FROM annonces WHERE vu_le>? AND statut NOT IN ('vu','candidat','expire')", depuis),
                "alertes": compte("SELECT COUNT(*) FROM annonces WHERE vu_le>? AND statut IN ('alerte','achete','rejete')", depuis),
                "total": compte("SELECT COUNT(*) FROM annonces"),
            }


# ---------------------------------------------------------------------------
# Évaluation d'une annonce
# ---------------------------------------------------------------------------

@dataclass
class Evaluation:
    annonce_id: int
    titre: str
    url: str
    image: str
    modele: str
    stockage: int | None
    prix: float
    total: float
    etat: str
    frais_port: float
    revente: float
    source_revente: str
    reparations: list[tuple[str, float]]
    marge: float
    diag: Diagnostic
    fiche: vinted.Fiche | None = None
    infos_vendeur: list[str] = field(default_factory=list)
    exclue: str = ""  # raison de ne pas alerter
    marche: dict | None = None  # prix demandés pour ce modèle en bon état (médiane, n...)
    social: float = 0.0  # cotisations sur la revente

    @property
    def trop_beau(self) -> bool:
        """Aucun défaut lu, mais moins de la moitié du prix du marché : sûrement une panne que le texte ne dit pas (ou mal comprise)."""
        return bool(not self.reparations and self.marche and self.prix < self.marche["mediane"] * 0.5)

    @property
    def categorie(self) -> str:
        """risque · reparer · bon_plan (rien à réparer, pas cher) · ok"""
        if self.diag.risques or self.diag.arnaques:
            return "risque"
        if self.reparations:
            return "reparer"
        if self.sous_marche and self.sous_marche > 0 and not self.etat.lower().startswith("satisfaisant"):
            return "bon_plan"
        return "ok"

    @property
    def sous_marche(self) -> float | None:
        """Combien d'euros sous le prix médian demandé pour ce modèle en bon état."""
        if not self.marche:
            return None
        return self.marche["mediane"] - self.prix

    @property
    def cout_pieces(self) -> float:
        return sum(c for _, c in self.reparations)

    @property
    def cout_total(self) -> float:
        return self.total + self.frais_port + self.cout_pieces

    def calcul_json(self) -> str:
        return json.dumps({"revente": self.revente, "source": self.source_revente, "total": self.total,
                           "port": self.frais_port, "reparations": self.reparations, "cotisations": self.social, "marge": self.marge},
                          ensure_ascii=False)


# iPhone 14 Plus à 99 € : « Plus d'information en dm », et en message le vendeur a dit qu'il était bloqué iCloud
INFOS_EN_PRIVE = re.compile(r"\b(?:infos?|informations?|d[ée]tails?|questions?|renseignements?|photos?|informazioni|dettagli|infos)\b[^.\n]{0,20}\b(?:en|par|in|in the|im|per|al) (?:dms?|mp|message priv[ée]|priv[ée]|privato|privado|pn|chat)\b")

NOTE_VENDEUR_MIN = 2.5  # en dessous, l'annonce est écartée


def reputation(fiche: vinted.Fiche | None) -> tuple[str, str]:
    """(raison d'exclure, avertissement) d'après les avis du vendeur."""
    if not fiche or fiche.avis is None:
        return "", ""
    if fiche.avis == 0:
        return "", "Vendeur sans aucun avis"
    if fiche.note is not None and fiche.note < NOTE_VENDEUR_MIN:
        return f"vendeur très mal noté ({fiche.note:g}/5 sur {fiche.avis} avis)", ""
    if fiche.note is not None and fiche.note < 4.0:
        return "", f"Note vendeur basse ({fiche.note:g}/5)"
    return "", ""


def titre_actuel(titre: str, fiche: vinted.Fiche | None) -> str:
    """Le vendeur a pu corriger son titre (« bloqué iCloud ») depuis la recherche : c'est celui de la page qui compte."""
    return fiche.titre.strip() if fiche and fiche.titre.strip() else titre


def prix_actuel(row, fiche: vinted.Fiche) -> tuple[float, float]:
    """Prix et total d'aujourd'hui. Page en vente mais prix illisible : relue plus tard, une marge calculée sur l'ancien prix serait inventée."""
    if not fiche.prix:
        if fiche.disponible and not fiche.reserve:
            raise vinted.PageEnErreur("prix illisible")
        return row["prix"], row["total"]
    if abs(fiche.prix - row["prix"]) > 0.5:  # le vendeur a changé son prix entre-temps
        return fiche.prix, round(fiche.prix + vinted.frais_protection(fiche.prix), 2)
    return row["prix"], row["total"]


NOTE_REPUBLIEE = ("🔁 Déjà vue : même annonce remise en ligne par le même vendeur (vente annulée, ou photos utilisées"
                  " plusieurs fois). Demande une photo du jour avec son pseudo sur un papier")


def evaluer(base: Base, *, annonce_id: int, titre: str, url: str, image: str, prix: float, total: float,
            etat: str, modele_vinted: str, fiche: vinted.Fiche | None) -> Evaluation | str:
    """Calcule la marge d'une annonce. Renvoie une Evaluation, ou un texte expliquant pourquoi c'est impossible."""
    cfg = base.cfg
    description, vu, titre = fiche.description if fiche else "", titre, titre_actuel(titre, fiche)
    if pas_un_telephone(titre, description):
        return "ce n'est pas un iPhone complet (boîte, coque, pièce...)"
    nom = trouver_modele(titre, modele_vinted) or trouver_modele(vu, "") or (trouver_modele(description, "") if description else None)
    modele = cfg.modele(nom)
    if not modele:
        return f"modèle non suivi ({nom or 'inconnu'}). Ajoute-le dans config.toml"

    texte = f"{titre}\n{description}"
    diag = diagnostiquer(texte, base.get("seuil_batterie"))
    stockage = trouver_stockage(titre) or trouver_stockage(description)
    revente, source = base.estimer_revente(modele, stockage)
    if ecran_non_original(texte):
        revente, source = round(revente * ECRAN_COMPATIBLE), source + ", écran non original −13 %"
        diag.notes.append("Écran pas d'origine : à dire à la revente, et l'iPhone affiche « pièce inconnue » dans ses réglages")
    elif any(cle == "ecran" for cle, _ in diag.reparations):  # l'écran que TU poses n'est pas d'origine non plus
        revente, source = round(revente * ECRAN_COMPATIBLE), source + ", écran remplacé −13 %"
        diag.notes.append("Après ta réparation, l'iPhone affichera « pièce inconnue » : compté dans la revente, et à dire à l'acheteur")
    reps = [(libelle, base.cout_reparation(modele, cle))
            for cle, libelle in diag.reparations]
    port, social = base.get("frais_port"), base.cotisations(revente)
    marge = revente - total - port - social - sum(c for _, c in reps)

    if not reps and etat.lower().startswith("satisfaisant"):
        diag.notes.append("État « Satisfaisant » sur Vinted = défauts visibles : demande des photos de près")
    if fiche is not None and len(description.strip()) < 60:
        diag.notes.append("Description quasi vide : demande santé batterie, Face ID, iCloud et photos")
    if INFOS_EN_PRIVE.search(normaliser(description)) and not diag.bloque:
        diag.notes.append("🔒 « Infos en privé » : souvent un défaut caché. Demande s'il est bloqué iCloud AVANT de payer")
    marche = base.prix_marche(modele.nom, stockage) if stockage else None
    if not marche or marche["n"] < 5:
        marche = base.prix_marche(modele.nom)
    if marche and marche["n"] < 5:
        marche = None
    if not reps and total < 0.6 * revente:
        if etat.lower().startswith("neuf"):
            diag.notes.append("« Neuf » à ce prix : très suspect (faux iPhone ou arnaque)")
        else:
            diag.notes.append("Prix très bas : demande des photos et une vidéo qui marche (panne cachée possible)")

    if fiche and base.republiee(annonce_id, vu, prix, fiche.vendeur):
        diag.notes.append(NOTE_REPUBLIEE)

    infos = []
    if fiche and fiche.avis is not None:
        if fiche.avis == 0:
            infos.append("⚠️ Vendeur sans aucun avis")
        elif fiche.note is not None and fiche.note < 4.0:
            infos.append(f"⚠️ Note vendeur basse ({fiche.note}/5)")
        if fiche.pro:
            infos.append("Vendeur professionnel")

    ev = Evaluation(annonce_id=annonce_id, titre=vu, url=url, image=(fiche.image if fiche and fiche.image else image),
                    modele=modele.nom, stockage=stockage, prix=prix, total=total, etat=etat, frais_port=port,
                    revente=revente, source_revente=source, reparations=reps, marge=marge, diag=diag,
                    fiche=fiche, infos_vendeur=infos, marche=marche, social=social)

    # Raisons de ne pas alerter
    normal = normaliser(texte)
    if faux_prix(texte):
        ev.exclue = FAUX
    elif fiche and (piege := base.piege_connu(annonce_id, vu, prix, fiche.vendeur)):
        ev.exclue = piege
    elif (mal_note := reputation(fiche)[0]):
        ev.exclue = mal_note
    elif diag.arnaques:  # toujours retirées : pollution + arnaque
        ev.exclue = "arnaque probable : " + ", ".join(diag.arnaques)
    elif diag.bloque:  # toujours retirés aussi, même avec /reglage risques : le téléphone est inutilisable
        ev.exclue = "téléphone bloqué : " + ", ".join(diag.bloque)
    elif base.get("ignorer_risques") and diag.risques:
        ev.exclue = "risques : " + ", ".join(diag.risques)
    elif (budget := base.get("budget_max")) and total + base.get("frais_port") > budget:
        ev.exclue = f"au-dessus de ton budget ({euros(total + base.get('frais_port'))} tout compris, max {budget} €)"
    elif (mot := next((m for m in base.filtres("mot") if m in normal), None)):
        ev.exclue = f"mot filtré : {mot}"
    elif fiche and fiche.vendeur and fiche.vendeur.lower() in base.filtres("vendeur"):
        ev.exclue = f"vendeur bloqué : {fiche.vendeur}"
    elif fiche and base.get("avis_min") and (fiche.avis or 0) < base.get("avis_min"):
        ev.exclue = f"vendeur avec moins de {base.get('avis_min')} avis"
    elif fiche and not fiche.disponible:
        ev.exclue = "plus disponible"
    elif fiche and fiche.reserve:
        ev.exclue = "réservée"
    elif modele.marge_min and marge < modele.marge_min:
        ev.exclue = f"pas assez bas pour un {modele.nom} (il faut {euros(modele.marge_min)} de marge)"
    return ev


def journaliser_alerte(ev: Evaluation, chemin: Path = FICHIER_ALERTES):
    """Garde l'alerte complète (description entière, photos, vendeur) pour la veille."""
    f = ev.fiche
    ligne = {
        "heure": time.time(), "id": ev.annonce_id, "titre": ev.titre, "url": ev.url, "modele": ev.modele,
        "stockage": ev.stockage, "prix": ev.prix, "total": ev.total, "port_estime": ev.frais_port, "etat": ev.etat,
        "revente": round(ev.revente, 2), "marge": round(ev.marge, 2),
        "reparations": [[l, c] for l, c in ev.reparations], "notes": ev.diag.notes,
        "batterie": ev.diag.batterie_pourcent, "mediane": (ev.marche or {}).get("mediane"),
        "description": f.description if f else "", "vendeur": f.vendeur if f else "", "avis": f.avis if f else None,
        "note": f.note if f else None, "ajoute": f.ajoute if f else "", "photos": f.photos if f else [ev.image]}
    with open(chemin, "a", encoding="utf-8") as sortie:
        sortie.write(json.dumps(ligne, ensure_ascii=False) + "\n")


def verifier_lien(base: Base, lien: str) -> Evaluation | str:
    """Analyse n'importe quelle annonce Vinted à la demande (/verifier)."""
    id_ = vinted.id_depuis_lien(lien)
    if not id_:
        return "Lien Vinted invalide."
    try:
        fiche = vinted.lire_fiche(vinted.telecharger(vinted.url_annonce(id_)))
    except vinted.AnnonceIntrouvable:
        return "Cette annonce n'existe plus."
    if not fiche or fiche.prix is None:
        return "Impossible de lire cette annonce."
    total = round(fiche.prix + vinted.frais_protection(fiche.prix), 2)
    ev = evaluer(base, annonce_id=id_, titre=fiche.titre, url=vinted.url_annonce(id_), image=fiche.image,
                 prix=fiche.prix, total=total, etat=fiche.etat, modele_vinted="", fiche=fiche)
    if isinstance(ev, Evaluation):
        with base.cnx() as db:
            db.execute(
                "INSERT INTO annonces (id, vu_le, titre, url, image, prix, total, etat, modele, stockage, abime, statut, marge, calcul, vendeur)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'verifie', ?, ?, ?)"
                " ON CONFLICT(id) DO UPDATE SET marge=excluded.marge, calcul=excluded.calcul, prix=excluded.prix,"
                " total=excluded.total, modele=excluded.modele, stockage=excluded.stockage",
                (id_, time.time(), ev.titre, ev.url, ev.image, ev.prix, ev.total, ev.etat, ev.modele, ev.stockage,
                 ev.marge, ev.calcul_json(), fiche.vendeur))
    return ev


def calculer(base: Base, nom_modele: str, prix: float, stockage: int | None, pannes: list[str],
             avec_frais_vinted: bool = True) -> Evaluation | str:
    """Calcul de marge à la main (/calcul)."""
    modele = base.cfg.modele(nom_modele)
    if not modele:
        return f"Modèle inconnu : {nom_modele}"
    diag = Diagnostic(reparations=[(p, "Écran" if p == "ecran" else PIECES.get(p, p)) for p in pannes])
    revente, source = base.estimer_revente(modele, stockage)
    if "ecran" in pannes:
        revente, source = round(revente * ECRAN_COMPATIBLE), source + ", écran remplacé −13 %"
    reps = [(libelle, base.cout_reparation(modele, cle))
            for cle, libelle in diag.reparations]
    total = round(prix + vinted.frais_protection(prix), 2) if avec_frais_vinted else prix
    port, social = base.get("frais_port") if avec_frais_vinted else 0.0, base.cotisations(revente)
    marge = revente - total - port - social - sum(c for _, c in reps)
    return Evaluation(annonce_id=0, titre=f"{modele.nom}", url="", image="", modele=modele.nom, stockage=stockage,
                      prix=prix, total=total, etat="", frais_port=port, revente=revente, source_revente=source,
                      reparations=reps, marge=marge, diag=diag, social=social)


def prix_max_achat(base: Base, nom_modele: str, stockage: int | None, pannes: list[str], marge_voulue: float) -> float | None:
    """Prix maximum à payer (affiché sur Vinted) pour garder la marge voulue."""
    ev = calculer(base, nom_modele, 0, stockage, pannes)
    if isinstance(ev, str):
        return None
    # total = prix * 1.05 + 0.70 ; marge = revente - total - port - cotisations - pièces
    budget = ev.revente - ev.frais_port - ev.social - ev.cout_pieces - marge_voulue
    return max(0.0, (budget - 0.70) / 1.05)


def nombre(texte: str) -> float:
    """« 85 », « 85,50 € » ou « 85€50 ». ValueError pour tout le reste : un montant mal lu fausserait le bénéfice."""
    t = re.sub(r"\s", "", texte)
    if not t:
        return 0.0
    if not (m := re.fullmatch(r"(\d{1,6})(?:(?:[.,]|€)(\d{1,2}))?(?:€|euros?|eur)?", t, re.I)):
        raise ValueError(texte)
    return int(m.group(1)) + int((m.group(2) or "0").ljust(2, "0")) / 100


def euros(x: float) -> str:
    return f"{x:.0f} €" if abs(x - round(x)) < 0.005 else f"{x:.2f} €".replace(".", ",")


def moins_cotisations(ev) -> str:
    """La suite d'un calcul écrit en une ligne : rien tant qu'aucun taux n'est réglé."""
    return f" − cotisations {euros(ev.social)}" if ev.social else ""


def texte_evaluation(ev: Evaluation) -> str:
    """Version texte d'une alerte (pour la console et les tests)."""
    lignes = [f"{ev.modele}{f' {ev.stockage} Go' if ev.stockage else ''} à {euros(ev.prix)} : marge ~{euros(ev.marge)}",
              f"  {ev.url}",
              f"  tu payes {euros(ev.total)} + {euros(ev.frais_port)} de port ; revente {euros(ev.revente)} ({ev.source_revente}){moins_cotisations(ev)}",
              "  réparations : " + (", ".join(f"{l} {euros(c)}" for l, c in ev.reparations) or "aucune")
              + (f" (total {euros(ev.cout_pieces)})" if ev.reparations else "")]
    if ev.sous_marche is not None:
        lignes.append(f"  marché : médiane {euros(ev.marche['mediane'])} ({ev.marche['n']} annonces), "
                      f"{euros(abs(ev.sous_marche))} {'sous le' if ev.sous_marche >= 0 else 'au-dessus du'} marché")
    if ev.fiche and ev.fiche.vendeur:
        note = f" {ev.fiche.note}/5" if ev.fiche.note is not None else ""
        lignes.append(f"  vendeur : {ev.fiche.vendeur}{note} ({ev.fiche.avis} avis), ajouté {ev.fiche.ajoute or '?'}")
    for x in ev.diag.risques + ev.diag.arnaques:
        lignes.append(f"  ⛔ {x}")
    for x in ev.diag.notes + ev.infos_vendeur:
        lignes.append(f"  ⚠️ {x}")
    if ev.exclue:
        lignes.append(f"  (pas d'alerte : {ev.exclue})")
    return "\n".join(lignes)


# ---------------------------------------------------------------------------
# Tour de surveillance
# ---------------------------------------------------------------------------

@dataclass
class ResultatTour:
    nouvelles: int = 0
    candidats: int = 0
    fiches: int = 0
    alertes: list[Evaluation] = field(default_factory=list)


class Echecs:
    """Fiches que le bot n'arrive pas à lire. Sans ça, la première de la liste arrêtait chaque tour et bloquait toutes les autres."""
    ESSAIS_MAX = 3  # tours avant d'abandonner une annonce, et fiches ratées dans un même tour avant de s'arrêter

    def __init__(self, base: Base, table: str):
        self.base, self.table = base, table
        self.essais: dict[int, int] = {}
        self.du_tour: set[int] = set()

    def passer(self, id_: int, erreur: Exception) -> bool:
        """Vrai : on lit la suivante. Faux : on arrête ce tour."""
        if not vinted.une_seule_annonce(erreur):
            return False
        self.du_tour.add(id_)
        self.essais[id_] = n = self.essais.get(id_, 0) + 1
        log.warning("Annonce %s illisible, essai %d sur %d (%s : %s)", id_, n, self.ESSAIS_MAX, type(erreur).__name__, erreur)
        if n >= self.ESSAIS_MAX:
            del self.essais[id_]
            with self.base.cnx() as db:
                db.execute(f"UPDATE {self.table} SET statut='ignore', details='page illisible' WHERE id=?", (id_,))
        return len(self.du_tour) < self.ESSAIS_MAX

    def essayer(self, fonction, *args, **kw):
        """Résultat de la fonction, ou None si cette annonce la fait planter."""
        try:
            return fonction(*args, **kw)
        except Exception:
            log.exception("Annonce ignorée")
            return None


class Scanner:
    def __init__(self, base: Base):
        self.base = base
        self.echecs = Echecs(base, "annonces")
        self.eclairs_faits, self.eclairs_finis = set(), set()  # une seule alerte éclair par annonce
        self.raison = ""  # pourquoi la dernière annonce lue n'a pas donné d'alerte

    def _enregistrer(self, db, a: vinted.Annonce, recherche, seuil: float, mots: list[str]) -> bool:
        base, cfg = self.base, self.base.cfg
        nom = trouver_modele(a.titre, a.modele_vinted)
        modele = cfg.modele(nom)
        stockage = trouver_stockage(a.titre)
        diag = diagnostiquer(a.titre, base.get("seuil_batterie"))
        est_telephone = bool(a.modele_vinted) and not pas_un_telephone(a.titre)
        abime = int(diag.abime or a.etat.lower().startswith("satisfaisant") or not est_telephone)

        statut, potentiel = "vu", None
        prix_max = recherche["prix_max"]
        titre_normal = normaliser(a.titre)
        if (est_telephone and modele and a.prix >= base.get("prix_min")
                and (not prix_max or a.prix <= prix_max)
                and (not base.get("budget_max") or a.total + base.get("frais_port") <= base.get("budget_max"))
                and not (base.get("ignorer_risques") and set(diag.risques) - A_NUANCER)
                and not diag.arnaques and not diag.bloque
                and not any(m in titre_normal for m in mots)):
            revente, _ = base.estimer_revente(modele, stockage)
            potentiel = revente - a.total - base.get("frais_port") - base.cotisations(revente)
            if potentiel >= max(seuil, modele.marge_min or 0):
                statut = "candidat"
        db.execute(
            "INSERT OR IGNORE INTO annonces (id, vu_le, titre, url, image, prix, total, etat, modele, stockage, abime,"
            " statut, potentiel, recherche) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (a.id, time.time(), a.titre, a.url, a.image, a.prix, a.total, a.etat,
             modele.nom if modele else nom, stockage, abime, statut, potentiel, recherche["id"]))
        return statut == "candidat"

    def eclair(self, row) -> Evaluation | None:
        """Le titre seul annonce une pépite d'un modèle clairement nommé : on prévient avant de lire l'annonce."""
        base = self.base
        ev = evaluer(base, annonce_id=row["id"], titre=row["titre"], url=row["url"], image=row["image"], prix=row["prix"], total=row["total"],
                     etat=row["etat"] or "", modele_vinted="", fiche=None)
        if isinstance(ev, str) or titre_reserve(row["titre"]) or ev.exclue or ev.diag.risques or ev.modele != row["modele"] or ev.marge < base.get("marge_mp"):
            return None
        return ev

    def _analyser(self, row, seuil: float) -> Evaluation | None:
        base = self.base
        self.raison = "déjà vendue"
        try:
            fiche = vinted.lire_fiche(vinted.telecharger(row["url"]))
        except vinted.AnnonceIntrouvable:
            base.marquer(row["id"], "ignore")
            return None
        if fiche is None:
            base.marquer(row["id"], "analyse")
            return None
        prix, total = prix_actuel(row, fiche)
        if prix != row["prix"]:
            with base.cnx() as db:
                db.execute("UPDATE annonces SET prix=?, total=? WHERE id=?", (prix, total, row["id"]))
        ev = evaluer(base, annonce_id=row["id"], titre=row["titre"], url=row["url"], image=row["image"],
                     prix=prix, total=total, etat=row["etat"] or "", modele_vinted=row["modele"] or "",
                     fiche=fiche)
        if isinstance(ev, str):
            with base.cnx() as db:
                db.execute("UPDATE annonces SET statut='ignore', abime=1, details=? WHERE id=?", (ev, row["id"]))
            self.raison = ev
            return None
        alerte = ev.marge >= seuil and not ev.exclue
        self.raison = "" if alerte else ev.exclue or f"marge trop petite après lecture de l'annonce (~{euros(ev.marge)})"
        details = ev.exclue or "; ".join(filter(None, [
            "réparations : " + ", ".join(l for l, _ in ev.reparations) if ev.reparations else "",
            "risques : " + ", ".join(ev.diag.risques) if ev.diag.risques else ""]))
        with base.cnx() as db:
            # la description vient peut-être d'annoncer une panne : cet iPhone ne doit plus compter comme « bon état » dans les prix
            en_panne = int(bool(ev.reparations or ev.diag.risques or ev.diag.arnaques or ev.diag.bloque or ev.exclue == FAUX))
            db.execute("UPDATE annonces SET statut=?, marge=?, stockage=?, details=?, calcul=?, vendeur=?, abime=MAX(COALESCE(abime, 0), ?) WHERE id=?",
                       ("alerte" if alerte else "analyse", ev.marge, ev.stockage, details, ev.calcul_json(),
                        fiche.vendeur, en_panne, row["id"]))
        return ev if alerte else None

    def _lire_candidats(self, res: ResultatTour, seuil: float, budget: int, sur_alerte, sur_eclair=None, sur_fausse=None) -> int:
        """Lit les fiches des meilleurs candidats ; chaque alerte part dès qu'elle est prête."""
        if budget <= 0:
            return 0
        with self.base.cnx() as db:
            a_lire = db.execute("SELECT * FROM annonces WHERE statut='candidat' ORDER BY potentiel DESC"
                                " LIMIT ?", (budget + len(self.echecs.du_tour),)).fetchall()
        a_lire = [row for row in a_lire if row["id"] not in self.echecs.du_tour][:budget]
        eclairs = {row["id"]: ev for row in a_lire if sur_eclair and row["id"] not in self.eclairs_faits and (ev := self.echecs.essayer(self.eclair, row))}
        self.eclairs_faits.update(eclairs)
        for ev in eclairs.values():
            sur_eclair(ev)
        for row in a_lire:
            res.fiches += 1
            try:
                ev = self._analyser(row, seuil)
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
            if not ev and row["id"] in eclairs:
                sur_fausse(row["id"], self.raison)
            if ev:
                res.alertes.append(ev)
                if sur_alerte:
                    try:
                        sur_alerte(ev)
                    except Exception:
                        log.exception("Envoi de l'alerte impossible")
        return len(a_lire)

    def tour(self, sur_alerte=None, sur_eclair=None, sur_fausse=None) -> ResultatTour:
        """Un tour de surveillance. sur_alerte(ev) est appelé dès qu'une bonne affaire est trouvée."""
        base = self.base
        self.echecs.du_tour.clear()
        res = ResultatTour()
        seuil = base.seuil_effectif()
        mots = base.filtres("mot")
        budget = base.get("fiches_max")
        with base.cnx() as db:
            db.execute("UPDATE annonces SET statut='expire' WHERE statut='candidat' AND vu_le<?", (time.time() - 86400,))
        for recherche in base.recherches(actives_seulement=True):
            annonces = vinted.lire_recherche(vinted.telecharger(vinted.a_jour(vinted.url_recherche(recherche["texte"], base.get("prix_min")))))
            with base.cnx() as db:
                deja = {r[0] for r in db.execute(
                    f"SELECT id FROM annonces WHERE id IN ({','.join('?' * len(annonces))})",
                    [a.id for a in annonces])} if annonces else set()
                for a in annonces:
                    if a.id in deja:
                        continue
                    deja.add(a.id)
                    res.nouvelles += 1
                    res.candidats += self.echecs.essayer(self._enregistrer, db, a, recherche, seuil, mots) or 0
            # les nouvelles annonces de cette recherche sont lues tout de suite, sans attendre les suivantes
            budget -= self._lire_candidats(res, seuil, budget, sur_alerte, sur_eclair, sur_fausse)
        base.interne("dernier_tour", time.time())
        log.info("Tour : %d nouvelles annonces, %d à creuser, %d fiches lues, %d alertes",
                 res.nouvelles, res.candidats, res.fiches, len(res.alertes))
        return res
