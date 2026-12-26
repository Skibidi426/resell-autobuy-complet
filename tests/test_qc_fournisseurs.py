"""Contrôle qualité avant vente et carnet fournisseurs de l'atelier."""
import json
import re
import sqlite3
import sys
import threading
import time
import unittest
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for dossier in (ROOT, ROOT / "tests"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

import atelier_crm as A
import crm
import diagnostic_iphone
import test_atelier_reparation as socle

JOUR = socle.JOUR
PIEGE = socle.PIEGE
TOUT_BON = {cle: True for cle in A.POINTS_QC}
CRITIQUES_BONS = {cle: True for cle in A.POINTS_CRITIQUES}

# Carnet de pièces tel qu'il était avant la date de réception.
ANCIEN_CARNET = """CREATE TABLE pieces_posees(
    id INTEGER PRIMARY KEY,
    deal_id INTEGER NOT NULL, type TEXT NOT NULL, etat TEXT NOT NULL,
    fournisseur TEXT, cout_cts INTEGER NOT NULL, note TEXT, date TEXT,
    created_at REAL)"""


def simultanes(action, nombre=6):
    """Codes HTTP rendus par ``nombre`` appels lancés en même temps."""
    depart, codes = threading.Barrier(nombre), []

    def appel():
        depart.wait()
        try:
            action()
            codes.append(200)
        except ValueError as exc:
            codes.append(getattr(exc, "code_http", 400))

    fils = [threading.Thread(target=appel) for _ in range(nombre)]
    [f.start() for f in fils]
    [f.join() for f in fils]
    return sorted(codes)


class Base(socle.Base):
    def qc(self, ident, points, maintenant=None, **champs):
        return A.noter_qc(self.root, self.corps(ident, points=points, **champs), maintenant=maintenant)["telephone"]

    def refus(self, code, action, *args, **champs):
        """Vérifie le code du refus et que la base n'a pas bougé d'un octet."""
        avant = self.contenu()
        with self.assertRaises(ValueError) as ctx:
            action(*args, **champs)
        self.assertEqual(getattr(ctx.exception, "code_http", 400), code, str(ctx.exception))
        self.assertEqual(self.contenu(), avant, "un refus n'écrit rien")
        return str(ctx.exception)

    def contenu(self):
        return [self.sql(f"SELECT * FROM {t} ORDER BY 1,2") for t in ("inventaire", "pieces_posees", "qc_points", "tarifs_pieces")]


class Migration(Base):
    def preparer(self, *ordres):
        with closing(sqlite3.connect(self.root / "crm.sqlite")) as db, db:
            for ordre in ordres:
                db.execute(ordre)

    def objets(self):
        return self.sql("SELECT type,name,sql FROM sqlite_master ORDER BY name")

    DEAL = ("INSERT INTO inventaire(id,niche,titre,prix_achat_cts,statut,notes,created_at,updated_at)"
            " VALUES(7,'iphone','iPhone 12 128 Go',8000,'en_reparation','note',5,6)")

    def test_base_d_avant_l_atelier(self):
        self.preparer(socle.ANCIEN_INVENTAIRE, self.DEAL)
        avant = self.sql("SELECT * FROM inventaire")[0]
        self.assertEqual(self.tel(7)["qc"]["score"], 0)
        self.assertEqual(self.sql("SELECT * FROM inventaire")[0][: len(avant)], avant)
        self.assertEqual(self.qc(7, TOUT_BON)["qc"]["score"], 10)

    def test_base_avec_atelier_mais_sans_controle(self):
        self.preparer(crm.SCHEMA["inventaire"], ANCIEN_CARNET, self.DEAL,
                      "INSERT INTO pieces_posees VALUES(3,7,'ecran','occasion','Mobilax',5000,'n','2026-01-02',9)")
        inventaire, piece = self.sql("SELECT * FROM inventaire"), self.sql("SELECT * FROM pieces_posees")[0]
        self.assertEqual(self.tel(7)["pieces"][0]["recue_le"], None)
        self.assertEqual(self.sql("SELECT * FROM inventaire"), inventaire)
        self.assertEqual(self.sql("SELECT * FROM pieces_posees"), [piece + (None,)])

    def test_rejouable_et_sans_ecriture_une_fois_faite(self):
        self.deal()
        objets, octets = self.objets(), (self.root / "crm.sqlite").read_bytes()
        for _ in range(3):
            A.payload_atelier(self.root)
        self.assertEqual(self.objets(), objets)
        self.assertEqual((self.root / "crm.sqlite").read_bytes(), octets)
        noms = {nom for _, nom, _ in objets}
        self.assertLessEqual({"qc_points", "tarifs_pieces", "idx_tarifs_pieces_unique", "qc_points_suppression"}, noms)

    def test_migration_simultanee(self):
        self.preparer(socle.ANCIEN_INVENTAIRE, self.DEAL)
        self.assertEqual(simultanes(lambda: A.payload_atelier(self.root)), [200] * 6)

    def test_ancien_code_ecrit_encore(self):
        ident = self.deal()
        self.sql("INSERT INTO pieces_posees(deal_id,type,etat,fournisseur,cout_cts,note,date,created_at)"
                 " VALUES(?,'ecran','occasion','',1,'','2026-01-01',1)", (ident,))
        self.assertEqual(len(self.tel(ident)["pieces"]), 1)


class Points(Base):
    def test_trois_etats_et_score(self):
        ident = self.deal()
        q = self.tel(ident)["qc"]
        self.assertEqual((q["score"], q["critiques_manquants"]), (0, ["icloud", "tactile", "charge"]))
        q = self.qc(ident, {**TOUT_BON, "boutons": False})["qc"]
        self.assertEqual((q["score"], q["points"]["boutons"]["etat"], q["critiques_manquants"]), (9, "defaut", []))
        q = self.qc(ident, dict(boutons=True, true_tone=None, charge=False))["qc"]
        self.assertEqual((q["score"], q["points"]["true_tone"]["etat"], q["critiques_manquants"]), (8, "", ["charge"]))

    def test_dix_points_et_trois_critiques(self):
        p = A.payload_atelier(self.root)["points_qc"]
        self.assertEqual(len(p), 10)
        self.assertEqual({x["cle"] for x in p if x["critique"]}, {"icloud", "tactile", "charge"})
        self.assertEqual(set(A.POINTS_A_REVOIR), set(A.TYPES_PIECES))
        for table in (A._QC_BON, A._QC_DEFAUT, A._QC_DIAGNOSTIC):
            self.assertEqual(list(table), list(A.POINTS_QC))
        for cles in A._QC_DIAGNOSTIC.values():
            self.assertLessEqual(set(cles), set(diagnostic_iphone.POINTS))

    def test_batterie(self):
        ident = self.deal()
        for pct in (0, 87, 100):
            t = self.qc(ident, dict(batterie=True), batterie_pct=pct)
            self.assertEqual(t["qc"]["points"]["batterie"]["valeur"], pct)
        self.assertIsNone(self.qc(ident, dict(batterie=True), batterie_pct=None)["qc"]["points"]["batterie"]["valeur"])
        for pct in (True, False, 87.0, 87.5, float("nan"), float("inf"), "87", "", [], {}, -1, 101, 10**30):
            with self.subTest(pct=pct):
                self.refus(400, A.noter_qc, self.root, self.corps(ident, points=dict(batterie=True), batterie_pct=pct))
        for points in (dict(charge=True), dict(batterie=None)):
            self.refus(400, A.noter_qc, self.root, self.corps(ident, points=points, batterie_pct=80))

    def test_saisies_refusees(self):
        ident = self.deal()
        for points in (None, {}, [], "icloud", dict(icloud=1), dict(icloud=0), dict(icloud="true"), dict(moteur=True),
                       dict(charge=True, moteur=True), dict(charge=True, icloud="oui")):
            with self.subTest(points=points):
                self.refus(400, A.noter_qc, self.root, self.corps(ident, points=points))

    def test_peremption_par_type_de_piece(self):
        for type_, touches in A.POINTS_A_REVOIR.items():
            with self.subTest(type_=type_):
                ident, t0 = self.deal(), time.time()
                self.qc(ident, TOUT_BON, maintenant=t0 - 60)
                q = self.piece(ident, 100, type_)["qc"]
                self.assertEqual({c for c, p in q["points"].items() if p["etat"] == "a_revoir"}, set(touches))
                self.assertEqual(q["points"]["icloud"]["etat"], "valide", "aucune pièce ne touche iCloud")
                self.assertEqual(q["score"], 10 - len(touches))
                self.assertEqual(self.qc(ident, TOUT_BON, maintenant=t0 + 60)["qc"]["score"], 10)

    def test_retirer_la_piece_rend_les_points(self):
        ident = self.deal()
        self.qc(ident, {**TOUT_BON, "tactile": False}, maintenant=time.time() - 60)
        t = self.piece(ident)
        self.assertEqual(t["qc"]["points"]["tactile"]["etat"], "a_revoir")
        t = A.retirer_piece(self.root, self.corps(ident, piece_id=t["pieces"][0]["id"]))["telephone"]
        self.assertEqual((t["qc"]["score"], t["qc"]["points"]["tactile"]["etat"]), (9, "defaut"))

    def test_id_reutilise_sans_ancien_controle(self):
        effacements = (
            lambda i: crm.supprimer_inventaire(self.root, i),
            lambda i: self.sql("DELETE FROM inventaire WHERE id=?", (i,)),  # ancienne version du CRM
            lambda i: self.sql("DELETE FROM inventaire"),
        )
        for i, effacer in enumerate(effacements):
            with self.subTest(i=i):
                ident = self.deal()
                self.qc(ident, TOUT_BON)
                effacer(ident)
                self.assertEqual(self.sql("SELECT count(*) FROM qc_points"), [(0,)])
                self.assertEqual(self.deal(), ident, "SQLite réutilise bien l'id")
                self.assertEqual(self.tel(ident)["qc"]["score"], 0)
                crm.supprimer_inventaire(self.root, ident)

    def test_suppression_ne_touche_pas_les_autres(self):
        a, b = self.deal(), self.deal()
        self.qc(a, TOUT_BON), self.qc(b, TOUT_BON)
        crm.supprimer_inventaire(self.root, a)
        self.assertEqual(self.tel(b)["qc"]["score"], 10)

    def test_aucun_texte_libre_dans_la_table(self):
        self.deal()
        colonnes = {c[1]: c[2] for c in self.sql("PRAGMA table_info(qc_points)")}
        self.assertEqual([c for c, t in colonnes.items() if t == "TEXT"], ["point"])


class MiseEnVente(Base):
    def vendre(self, ident, **champs):
        return A.changer_etape(self.root, self.corps(ident, etape="en_vente", **champs))["telephone"]

    def test_controle_critique_complet(self):
        ident = self.deal()
        self.qc(ident, CRITIQUES_BONS)
        self.assertEqual(self.vendre(ident)["etape"], "en_vente")

    def test_chaque_critique_seul(self):
        for manque in A.POINTS_CRITIQUES:
            for etat in (None, False):
                with self.subTest(manque=manque, etat=etat):
                    ident = self.deal()
                    self.qc(ident, {**TOUT_BON, manque: etat})
                    message = self.refus(409, self.vendre, ident)
                    self.assertIn(A.POINTS_QC[manque], message)
                    if manque == "icloud":
                        self.assertIn("iCloud", self.refus(409, self.vendre, ident, confirmation_qc=[manque]))
                    t = self.vendre(ident, confirmation_qc=[manque], confirmation_icloud=manque == "icloud")
                    self.assertEqual((t["etape"], t["qc"]["critiques_manquants"]), ("en_vente", [manque]))

    def test_icloud_exige_son_propre_accord(self):
        ident, tous = self.deal(), list(A.POINTS_CRITIQUES)
        for icloud in (None, False):
            self.refus(409, self.vendre, ident, confirmation_qc=tous, confirmation_icloud=icloud)
        self.refus(409, self.vendre, ident, confirmation_icloud=True)
        for icloud in (1, "true", [True]):
            self.refus(400, self.vendre, ident, confirmation_qc=tous, confirmation_icloud=icloud)
        self.assertEqual(self.vendre(ident, confirmation_qc=tous[::-1], confirmation_icloud=True)["etape"], "en_vente")

    def test_confirmation_partielle_ou_de_trop(self):
        ident = self.deal()
        self.qc(ident, dict(charge=True))
        for liste in ([], ["icloud"], ["tactile"], ["icloud", "tactile", "charge"], ["icloud", "icloud"]):
            with self.subTest(liste=liste):
                self.refus(409, self.vendre, ident, confirmation_qc=liste, confirmation_icloud=True)
        for liste in ("icloud", ["boutons"], [None], [["icloud"]], {"icloud": True}, True):
            with self.subTest(liste=liste):
                self.refus(400, self.vendre, ident, confirmation_qc=liste, confirmation_icloud=True)

    def test_confirmation_perimee(self):
        ident = self.deal()
        self.qc(ident, {**TOUT_BON, "charge": None}, maintenant=time.time() - 60)
        corps = self.corps(ident, etape="en_vente", confirmation_qc=["charge"])
        self.piece(ident)  # le tactile est à revérifier : la confirmation affichée ne vaut plus
        self.refus(409, A.changer_etape, self.root, corps)
        self.assertIn("Tactile", self.refus(409, self.vendre, ident, confirmation_qc=["charge"]))

    def test_deja_en_vente_reste_une_erreur_400(self):
        ident = self.deal(statut="en_vente")
        self.refus(400, self.vendre, ident)

    def test_autres_etapes_sans_controle(self):
        ident = self.deal()
        for etape in ("piece_commandee", "en_reparation", "teste"):
            self.assertEqual(self.etape(ident, etape)["etape"], etape)

    def test_kanban_signale_le_manque(self):
        ident = self.deal()
        crm.modifier_inventaire(self.root, ident, dict(statut="en_vente"))
        t = self.tel(ident)
        self.assertEqual((t["etape"], t["qc"]["critiques_manquants"][0]), ("en_vente", "icloud"))


class Concurrence(Base):
    def test_meme_coche_une_seule_ecriture(self):
        corps = self.corps(self.deal(), points=dict(icloud=True))
        self.assertEqual(simultanes(lambda: A.noter_qc(self.root, corps)), [200] + [409] * 5)
        self.assertEqual(self.sql("SELECT count(*) FROM qc_points"), [(1,)])

    def test_un_controle_perime_toutes_les_actions(self):
        ident = self.deal()
        corps = self.corps(ident, etape="teste", points=dict(charge=True), type="ecran", etat="occasion", cout_cts=1)
        self.qc(ident, dict(icloud=True))
        for action in (A.changer_etape, A.ajouter_piece, A.noter_qc):
            self.refus(409, action, self.root, corps)

    def test_empreinte_couvre_le_controle_sans_la_version(self):
        ident = self.deal()
        self.qc(ident, dict(icloud=False))
        corps = self.corps(ident, points=dict(charge=True))
        self.sql("UPDATE qc_points SET ok=1")
        self.refus(409, A.noter_qc, self.root, corps)

    def test_version_et_empreinte_obligatoires(self):
        ident = self.deal()
        for faux in (dict(version=None), dict(version=True), dict(version=0.0), dict(empreinte=None), dict(id="1")):
            with self.subTest(faux=faux):
                self.refus(400, A.noter_qc, self.root, {**self.corps(ident, points=dict(charge=True)), **faux})


class Annonce(Base):
    def annonce(self, ident):
        return A.annonce(self.root, str(ident))

    def lignes(self, ident):
        return self.annonce(ident)["vinted"]["description"].split("\n")

    def test_phrase_exacte(self):
        ident = self.deal()
        self.etape(ident, "teste")
        self.assertNotIn("Contrôlé avant vente", self.annonce(ident)["vinted"]["description"])
        self.qc(ident, dict(icloud=True, charge=True, biometrie=True))
        self.assertIn("Contrôlé avant vente : Face ID OK, charge OK, réinitialisé et iCloud désactivé.", self.lignes(ident))
        self.assertIn("écran et tactile", self.annonce(ident)["a_confirmer"])
        self.qc(ident, TOUT_BON, batterie_pct=91)
        a = self.annonce(ident)
        for texte in (a["vinted"]["description"], a["leboncoin"]["description"]):
            self.assertIn(
                "Contrôlé avant vente : True Tone OK, Face ID OK, écran et tactile OK, caméras avant et arrière OK, "
                "micros et haut-parleurs OK, Wi-Fi, réseau mobile et Bluetooth OK, charge OK, boutons OK, "
                "réinitialisé et iCloud désactivé.", texte)
            self.assertIn("Santé de la batterie : 91 %", texte)
            self.assertNotIn("débloqué", texte)
        self.assertEqual([x for x in a["a_confirmer"] if x not in ("état extérieur", "pièces remplacées (carnet vide)")], [])

    def test_modele_inconnu_ne_promet_pas_face_id(self):
        ident = self.deal(titre="iPhone SE")
        self.etape(ident, "teste")
        self.qc(ident, dict(biometrie=True))
        self.assertIn("Contrôlé avant vente : Face ID / Touch ID OK.", self.lignes(ident))

    def test_defauts_dits_et_jamais_vantes(self):
        ident = self.deal()
        self.etape(ident, "teste")
        self.qc(ident, {**TOUT_BON, "biometrie": False, "icloud": False})
        a = self.annonce(ident)
        self.assertIn("À savoir : Face ID hors service, iCloud encore actif", self.lignes(ident))
        self.assertNotIn("Face ID OK", a["vinted"]["description"])
        self.assertNotIn("iCloud désactivé", a["vinted"]["description"])
        self.assertNotIn("testé", a["vinted"]["titre"])
        self.assertIn("ne publie pas", a["alerte"])
        self.assertIn("iCloud désactivé", a["a_confirmer"])

    def test_point_perime_absent_de_l_annonce(self):
        ident = self.deal()
        self.etape(ident, "teste")
        self.qc(ident, TOUT_BON, maintenant=time.time() - 60, batterie_pct=80)
        self.piece(ident, 3000, "batterie"), self.piece(ident)
        texte = self.annonce(ident)["vinted"]["description"]
        self.assertIn("Contrôlé avant vente : Wi-Fi, réseau mobile et Bluetooth OK, charge OK, boutons OK, réinitialisé", texte)
        self.assertNotIn("80 %", texte)

    def test_le_controle_le_plus_recent_l_emporte(self):
        ident, t0 = self.deal(), time.time()
        self.etape(ident, "teste")
        self.controle(ident, echecs=("charge_port", "vibreur"), maintenant=t0 + 10)
        self.qc(ident, {**TOUT_BON, "charge": True}, maintenant=t0 + 5, batterie_pct=70)
        a = self.annonce(ident)
        self.assertIn("Port de charge : non conforme", a["vinted"]["description"])
        self.assertIn("87 %", a["vinted"]["description"])
        self.assertNotIn("Contrôlé avant vente", a["vinted"]["description"])
        self.qc(ident, dict(charge=True, icloud=True, batterie=True), maintenant=t0 + 20, batterie_pct=95)
        texte = self.annonce(ident)["vinted"]["description"]
        self.assertIn("Contrôlé avant vente : charge OK, réinitialisé et iCloud désactivé.", texte)
        self.assertIn("À savoir : vibreur hors service", texte)
        self.assertIn("95 %", texte)
        self.assertEqual(texte.count("iCloud"), 1, "iCloud n'est dit qu'une fois")

    def test_aucune_note_privee(self):
        secrets = {k: f"SECRET-{k}" for k in ("deal", "vendeur", "piece", "fournisseur", "diagnostic", "titre")}
        ident = self.deal(titre="iPhone 12 128 Go " + secrets["titre"], notes=secrets["deal"], vendeur=secrets["vendeur"],
                          prix_achat_cts=81234)
        self.piece(ident, 5678, note=secrets["piece"], fournisseur=secrets["fournisseur"])
        self.controle(ident, notes=secrets["diagnostic"])
        self.etape(ident, "teste")
        for points in (TOUT_BON, {c: False for c in A.POINTS_QC}, {c: None for c in A.POINTS_QC}):
            self.qc(ident, points)
            a = self.annonce(ident)
            publie = json.dumps([a["vinted"], a["leboncoin"], a["a_confirmer"], a["alerte"]], ensure_ascii=False)
            for interdit in ("SECRET", "812", "56,78", "5678"):
                self.assertNotIn(interdit, publie)

    def test_phrase_tiree_des_seules_constantes(self):
        ident = self.deal()
        self.etape(ident, "teste")
        self.qc(ident, TOUT_BON)
        self.sql("INSERT INTO qc_points VALUES(?,'SECRET',1,5,?)", (ident, time.time()))
        ligne = next(x for x in self.lignes(ident) if x.startswith("Contrôlé avant vente : "))
        self.assertEqual(ligne, "Contrôlé avant vente : " + ", ".join(A._QC_BON.values()) + ".")


class Requetes(socle.AvecServeur, Base):
    """Requêtes HTTP réelles, avec les mêmes contrôles que le tableau."""

    def req(self, methode, suite, corps=None, **entetes):
        with closing(HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)) as conn:
            h = {"Host": self.httpd.origin[7:]}
            if corps is not None:
                h.update({"Content-Type": "application/json", "Origin": self.httpd.origin})
                corps = corps if isinstance(corps, str) else json.dumps(corps)
            conn.request(methode, "/api/reparations" + suite, body=corps, headers={**h, **entetes})
            r = conn.getresponse()
            self.csp = r.getheader("Content-Security-Policy")
            return r.status, json.loads(r.read() or b"{}")

    def interdit(self, suite, corps):
        for entetes in ({"Origin": "https://ailleurs.example"}, {"Host": "ailleurs.example"}, {"Content-Type": "text/plain"}):
            with self.subTest(suite=suite, entetes=entetes):
                self.assertEqual(self.req("POST", suite, corps, **entetes)[0], 403)


class ApiControle(Requetes):
    def test_200(self):
        ident = self.deal()
        code, r = self.req("POST", "/atelier/qc", self.corps(ident, points=TOUT_BON, batterie_pct=88))
        self.assertEqual((code, r["telephone"]["qc"]["score"], r["telephone"]["version"]), (200, 10, 1))
        code, p = self.req("GET", "/atelier")
        self.assertEqual((code, len(p["points_qc"]), p["telephones"][0]["qc"]["score"]), (200, 10, 10))
        self.assertIn("script-src 'self';", self.csp)
        self.assertEqual(self.req("POST", "/atelier/etape", self.corps(ident, etape="en_vente"))[0], 200)

    def test_400(self):
        ident = self.deal()
        for points, plus in (({}, {}), (dict(moteur=True), {}), (dict(charge=1), {}), (dict(batterie=True), dict(batterie_pct="87"))):
            with self.subTest(points=points):
                self.assertEqual(self.req("POST", "/atelier/qc", self.corps(ident, points=points, **plus))[0], 400)
        brut = json.dumps(self.corps(ident, points=dict(batterie=True), batterie_pct=0)).replace('"batterie_pct": 0', '"batterie_pct": NaN')
        self.assertEqual(self.req("POST", "/atelier/qc", brut)[0], 400)
        self.assertEqual(self.sql("SELECT count(*) FROM qc_points"), [(0,)])

    def test_403(self):
        corps = self.corps(self.deal(), points=TOUT_BON)
        self.interdit("/atelier/qc", corps)
        self.assertEqual(self.sql("SELECT count(*) FROM qc_points"), [(0,)])

    def test_404(self):
        self.assertEqual(self.req("POST", "/atelier/qc", dict(id=99, version=0, empreinte="x", points=TOUT_BON))[0], 404)
        self.assertEqual(self.req("GET", "/atelier/qc")[0], 404)
        self.assertEqual(self.req("POST", "/atelier/qc/inconnu", {"a": 1})[0], 404)

    def test_409(self):
        ident = self.deal()
        corps = self.corps(ident, points=dict(charge=True))
        self.assertEqual([self.req("POST", "/atelier/qc", corps)[0] for _ in range(2)], [200, 409])
        code, r = self.req("POST", "/atelier/etape", self.corps(ident, etape="en_vente"))
        self.assertEqual(code, 409)
        self.assertIn("Réinitialisé, iCloud désactivé, Tactile et affichage", r["error"])
        crm.modifier_inventaire(self.root, ident, dict(notes="x"))
        self.assertEqual(self.tel(ident)["etape"], "achete")

    def test_message_le_plus_long_non_coupe(self):
        code, r = self.req("POST", "/atelier/etape", self.corps(self.deal(), etape="en_vente"))
        self.assertTrue(code == 409 and r["error"].endswith("Charge et connecteur"), r)


class Interface(unittest.TestCase):
    def setUp(self):
        self.html = (ROOT / "tableau.html").read_text(encoding="utf-8")
        self.js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.css = (ROOT / "static" / "stripe.css").read_text(encoding="utf-8")

    def test_rien_d_injecte(self):
        bloc = self.js.split("   Atelier : étapes, carnet", 1)[1].split("/* =====", 1)[0]
        for interdit in ("innerHTML", "outerHTML", "insertAdjacentHTML", "setAttribute('on", "eval(", "javascript:"):
            self.assertNotIn(interdit, bloc)

    def test_couleurs_par_jetons(self):
        bloc = self.css.split("/* ---------- Atelier ---------- */", 1)[1].split("/* ----------", 1)[0]
        self.assertEqual(re.findall(r"#[0-9A-Fa-f]{3,8}\b(?=[;\s,)])", bloc), [])


class Ecran(Requetes):
    def setUp(self):
        super().setUp()
        from searcher import config

        self.httpd.cfg = dict(config(), port=self.httpd.server_port, taux_urssaf=0.0)
        self.erreurs = []

    def page(self, pw):
        nav = pw.chromium.launch(channel="msedge", headless=True)
        page = nav.new_page(viewport=dict(width=1360, height=900))
        page.set_default_timeout(15000)
        page.on("pageerror", lambda e: self.erreurs.append(str(e)))
        page.on("console", lambda m: self.erreurs.append(m.text) if "Content Security" in m.text else None)
        page.on("dialog", lambda d: (self.erreurs.append("alerte " + d.message), d.dismiss()))
        page.goto(self.httpd.origin, timeout=45000)
        page.get_by_text("Searcher local actif", exact=False).wait_for(timeout=45000)
        page.click('button.nav[data-view="reparation"]')
        return nav, page

    def attendre(self, condition, message, delai=10):
        fin = time.monotonic() + delai
        while not condition():
            self.assertLess(time.monotonic(), fin, message)
            time.sleep(0.05)

    def test_edge_controle_et_alerte(self):
        from playwright.sync_api import sync_playwright

        ident = self.deal(titre="iPhone 12 128 Go " + PIEGE)
        autre = self.deal(titre="iPhone 13 kanban", statut="en_vente")
        self.etape(ident, "teste")
        compter = lambda: self.sql("SELECT count(*) FROM qc_points WHERE deal_id=? AND ok=1", (ident,))[0][0]
        with sync_playwright() as pw:
            nav, page = self.page(pw)
            try:
                carte = page.locator('#at-liste [data-id="%d"]' % ident)
                carte.locator('[data-qc="manque"]', has_text="iCloud non vérifié").wait_for()
                page.locator('#at-liste [data-id="%d"] [data-qc="manque"]' % autre).wait_for()

                # Alerte : iCloud demande sa propre case, rien n'est écrit avant.
                carte.locator('[data-action="suite"]').click()
                page.locator("#at-alerte-points li").nth(2).wait_for()
                self.assertTrue(page.is_disabled("#at-alerte-forcer"))
                self.assertEqual(self.tel(ident)["etape"], "teste")
                page.click("#at-alerte-controle")

                # Dix coches en rafale, plus vite que le serveur ne répond.
                avant = self.req("GET", "/atelier")[1]
                page.fill("#at-qc-pct", "87")
                page.evaluate("document.querySelectorAll('#at-qc-points .bon').forEach(b => b.click())")
                self.assertEqual(page.inner_text("#at-qc-score"), "10/10")
                self.attendre(lambda: compter() == 10, "coches perdues")
                self.assertEqual(self.tel(ident)["qc"]["points"]["batterie"]["valeur"], 87)

                # Une lecture partie avant ces coches et arrivée après ne les efface pas de l'écran.
                page.route("**/api/reparations/atelier", lambda r: r.fulfill(json=avant))
                page.click("#at-close")
                with page.expect_response("**/api/reparations/atelier"):
                    page.click('button.nav[data-view="reparation"]')
                page.wait_for_timeout(300)
                page.unroute("**/api/reparations/atelier")
                carte.locator('[data-action="qc"]', has_text="10/10").click()

                # Clics réels et séparés : tout annuler puis tout recocher.
                boutons = page.locator("#at-qc-points .bon")
                for _ in range(2):
                    for i in range(10):
                        boutons.nth(i).click()
                self.attendre(lambda: compter() == 10 and not page.evaluate("document.querySelectorAll('#at-qc-points .bon[aria-pressed=false]').length"),
                              "coches perdues")

                # Clavier : le focus reste sur le bouton, Espace annule puis note de nouveau.
                icloud = page.locator('[data-point="icloud"] .bon')
                icloud.focus()
                page.keyboard.press("Space")
                self.attendre(lambda: compter() == 9, "annulation au clavier")
                page.wait_for_timeout(300)
                self.assertTrue(icloud.evaluate("b => b === document.activeElement"))
                page.locator('[data-point="icloud"] .mauvais').click()
                self.attendre(lambda: self.tel(ident)["qc"]["points"]["icloud"]["etat"] == "defaut", "défaut non noté")
                page.click("#at-close")

                carte.locator('[data-action="suite"]').click()
                page.locator("#at-alerte-points li", has_text="défaut noté").wait_for()
                self.assertEqual(page.locator("#at-alerte-points li").count(), 1)
                page.check("#at-alerte-icloud")
                page.click("#at-alerte-forcer")
                carte.locator("li.ici", has_text="En vente").wait_for()
                carte.locator('[data-qc="manque"]', has_text="iCloud non vérifié").wait_for()

                carte.locator('[data-action="qc"]').click()
                icloud.click()
                carte.locator('[data-qc="manque"]').wait_for(state="detached")
                page.click("#at-close")
                carte.locator('[data-action="annonce"]').click()
                page.locator("#at-annonce-texte").wait_for()
                self.assertIn("réinitialisé et iCloud désactivé.", page.input_value("#at-annonce-texte"))
                self.assertEqual(page.locator("#view-reparation img").count(), 0)
            finally:
                nav.close()
        self.assertEqual(self.erreurs, [])


if __name__ == "__main__":
    unittest.main()
