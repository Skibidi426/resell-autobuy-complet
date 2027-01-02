"""Atelier de réparation : migration, étapes, carnet de pièces, marges, annonce, routes."""
import json
import re
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import atelier_crm as A
import compta_export
import crm
import fiscalite_resell
import rentabilite_horaire
import reparation_crm
from assistant_ram import Handler, Serveur
from diagnostic_iphone import POINTS, enregistrer_diagnostic

JOUR = 86400
SECRET = "Ajout automatique, payé 80 € à Kevin"
PIEGE = "<img src=x onerror=alert(1)>"
# Mise en vente assumée sans contrôle qualité (l'alerte est testée dans test_qc_fournisseurs).
SANS_CONTROLE = dict(confirmation_qc=["icloud", "tactile", "charge"], confirmation_icloud=True)

# Schéma de l'inventaire tel qu'il était avant l'atelier.
ANCIEN_INVENTAIRE = """CREATE TABLE inventaire(
    id INTEGER PRIMARY KEY,
    niche TEXT, titre TEXT, url TEXT, vendeur TEXT,
    prix_achat_cts INTEGER, frais_vinted_cts INTEGER,
    cout_reparation_cts INTEGER, prix_revente_estime_cts INTEGER,
    prix_revente_reel_cts INTEGER, statut TEXT, notes TEXT,
    created_at REAL, updated_at REAL, vendu_at REAL)"""


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def deal(self, **champs):
        d = dict(niche="iphone", titre="iPhone 12 128 Go écran cassé", statut="recu", prix_achat_cts=8000,
                 frais_vinted_cts=470, cout_reparation_cts=6400, prix_revente_estime_cts=20000, notes=SECRET)
        return crm.ajouter_inventaire(self.root, {**d, **champs})["id"]

    def tel(self, ident, **options):
        for t in A.payload_atelier(self.root, **options)["telephones"]:
            if t["id"] == ident:
                return t
        self.fail(f"téléphone {ident} absent")

    def corps(self, ident, **champs):
        t = self.tel(ident)
        return dict(id=ident, version=t["version"], empreinte=t["empreinte"], **champs)

    def piece(self, ident, cout=5490, type_="ecran", etat="neuve_compatible", **champs):
        corps = self.corps(ident, type=type_, etat=etat, cout_cts=cout, **champs)
        return A.ajouter_piece(self.root, corps)["telephone"]

    def etape(self, ident, etape, **champs):
        if etape == "en_vente":
            champs = {**SANS_CONTROLE, **champs}
        return A.changer_etape(self.root, self.corps(ident, etape=etape, **champs))["telephone"]

    def controle(self, ident, echecs=(), maintenant=None, **champs):
        d = dict(modele="iPhone 12", batterie_pct=87, etat_cosmetique="bon", reference_lot=str(ident),
                 points={p: p not in echecs for p in POINTS})
        return enregistrer_diagnostic({**d, **champs}, root=self.root, maintenant=maintenant)

    def sql(self, ordre, args=()):
        with closing(sqlite3.connect(self.root / "crm.sqlite")) as db, db:
            return db.execute(ordre, args).fetchall()


class Migration(Base):
    def setUp(self):
        super().setUp()
        with closing(sqlite3.connect(self.root / "crm.sqlite")) as db, db:
            db.execute(ANCIEN_INVENTAIRE)
            db.execute(
                "INSERT INTO inventaire VALUES(7,'iphone','iPhone 12 écran cassé','','',8000,470,6400,20000,"
                "NULL,'en_reparation','note',?,?,NULL)", (time.time() - 3 * JOUR, 2.0))

    def test_ancienne_base_completee_sans_perte(self):
        avant = self.sql("SELECT * FROM inventaire")[0]
        for _ in range(2):
            t = self.tel(7)
        self.assertEqual((t["etape"], t["version"], t["jours"], t["pieces"]), ("en_reparation", 0, 3, []))
        self.assertEqual(self.sql("SELECT * FROM inventaire")[0], avant + (None,) * 4 + ("", "") + (None,) * 5)  # + imei, plateforme_vente, puis 5 colonnes de suivi des ventes
        index = self.sql("SELECT name FROM sqlite_master WHERE type='index'")
        self.assertIn(("idx_pieces_posees_deal_id",), index)

    def test_ancienne_base_modifiable_partout(self):
        self.assertEqual(self.piece(7)["pieces_cts"], 5490)
        self.assertEqual(crm.modifier_inventaire(self.root, 7, dict(statut="en_vente"))["version"], 2)
        self.assertEqual(self.tel(7)["etape"], "en_vente")
        self.assertTrue(crm.supprimer_inventaire(self.root, 7)["deleted"])

    def test_ancien_code_ecrit_encore_dans_la_nouvelle_base(self):
        self.tel(7)
        self.sql("INSERT INTO inventaire(niche,titre,statut,created_at,updated_at) VALUES('iphone','iPhone 13','recu',1,1)")
        self.assertEqual(self.tel(8)["etape"], "achete")


class SuppressionEtId(Base):
    def test_id_reutilise_sans_pieces_heritees(self):
        ident = self.deal()
        self.piece(ident)
        crm.supprimer_inventaire(self.root, ident)
        self.assertEqual(self.sql("SELECT count(*) FROM pieces_posees"), [(0,)])
        self.assertEqual(self.deal(), ident, "SQLite réutilise bien l'id")
        self.assertEqual(self.tel(ident)["pieces"], [])

    def test_pieces_orphelines_d_une_ancienne_version(self):
        ident = self.deal()
        self.piece(ident)
        self.sql("DELETE FROM inventaire")
        self.assertEqual(self.deal(), ident)
        self.assertEqual(self.tel(ident)["pieces"], [])

    def test_suppression_ne_touche_pas_les_autres(self):
        a, b = self.deal(), self.deal()
        self.piece(a), self.piece(b)
        crm.supprimer_inventaire(self.root, a)
        self.assertEqual(len(self.tel(b)["pieces"]), 1)


class Centimes(Base):
    INVALIDES = (True, False, 12.0, 12.5, float("nan"), float("inf"), "1200", "abc", "", None, [], {}, -1, 1_000_001, 10**30)

    def test_cout_de_piece(self):
        ident = self.deal()
        for brut in self.INVALIDES:
            with self.subTest(brut=brut), self.assertRaises(ValueError):
                self.piece(ident, brut)
        self.assertEqual((self.tel(ident)["pieces"], self.tel(ident)["version"]), ([], 0), "rien n'est écrit")
        self.piece(ident, 0), self.piece(ident, 1_000_000)
        self.assertEqual(self.tel(ident)["pieces_cts"], 1_000_000)

    def test_prix_de_vente_strictement_positif(self):
        ident = self.deal()
        for brut in self.INVALIDES + (0,):
            with self.subTest(brut=brut), self.assertRaises(ValueError):
                self.etape(ident, "vendu", prix_vente_cts=brut)
        self.assertEqual(self.tel(ident)["etape"], "achete")
        t = self.etape(ident, "vendu", prix_vente_cts=1)
        self.assertEqual((t["etape"], t["vente_cts"], t["source_vente"]), ("vendu", 1, "reelle"))

    def test_autres_champs(self):
        ident = self.deal()
        for faux in (dict(type_="moteur"), dict(type_=["ecran"]), dict(etat="neuve"), dict(etat=None), dict(date="hier"),
                     dict(date=20260101), dict(fournisseur=5), dict(fournisseur="x" * 81), dict(note="x" * 241)):
            with self.subTest(faux=faux), self.assertRaises(ValueError):
                self.piece(ident, **faux)
        p = self.piece(ident, date="2026-12-24", fournisseur="  Atelier   Lyon ", note="nappe")["pieces"][0]
        self.assertEqual((p["date"], p["fournisseur"], p["note"]), ("2026-12-24", "Atelier Lyon", "nappe"))
        self.assertRegex(self.piece(ident)["pieces"][1]["date"], r"^\d{4}-\d\d-\d\d$")


class Couts(Base):
    def test_le_carnet_fait_le_cout_puis_l_estimation_revient(self):
        ident = self.deal()
        t = self.tel(ident)
        self.assertEqual((t["revient_cts"], t["revient_reel"], t["ecart_cts"]), (14870, False, None))
        self.piece(ident, 5490)
        t = self.piece(ident, 310, "autre")
        self.assertEqual((t["revient_cts"], t["revient_estime_cts"], t["ecart_cts"]), (14270, 14870, -600))
        self.assertTrue(t["revient_reel"])
        for reste in (310, 6400):
            p = self.tel(ident)["pieces"][0]["id"]
            A.retirer_piece(self.root, self.corps(ident, piece_id=p))
            self.assertEqual(self.sql("SELECT cout_reparation_cts FROM inventaire"), [(reste,)])
        t = self.tel(ident)
        self.assertEqual((t["revient_cts"], t["pieces"]), (14870, []))
        self.assertEqual(self.sql("SELECT cout_estime_cts FROM inventaire"), [(None,)])

    def test_estimation_par_la_grille_si_rien_n_est_saisi(self):
        ident = self.deal(cout_reparation_cts=0)
        t = self.tel(ident)
        self.assertEqual((t["source_estimation"], t["revient_estime_cts"]), ("grille", 8470 + 6400))
        t = self.piece(ident, 7000)
        self.assertEqual((t["revient_estime_cts"], t["ecart_cts"]), (14870, 600))

    def test_sans_panne_ni_estimation(self):
        t = self.piece(self.deal(titre="iPhone 12 128 Go", cout_reparation_cts=0), 500)
        self.assertEqual((t["revient_estime_cts"], t["ecart_cts"], t["revient_cts"]), (None, None, 8970))

    def test_edition_du_deal_ne_contredit_pas_le_carnet(self):
        ident = self.deal()
        self.piece(ident)
        with self.assertRaisesRegex(ValueError, "carnet"):
            crm.modifier_inventaire(self.root, ident, dict(cout_reparation_cts=1))
        crm.modifier_inventaire(self.root, ident, dict(cout_reparation_cts=5490, notes="ok"))
        self.assertEqual(self.tel(ident)["revient_cts"], 13960)

    def test_marge_sans_et_avec_cotisations(self):
        ident = self.deal()
        self.piece(ident)
        self.etape(ident, "vendu", prix_vente_cts=19990)
        for taux, cotis in ((0.0, 0), (0.123, 2459)):
            with self.subTest(taux=taux):
                t = self.tel(ident, cfg=dict(taux_urssaf=taux))
                self.assertEqual((t["cotisations_cts"], t["marge_nette_cts"]), (cotis, 19990 - 13960 - cotis))
                self.assertIs(type(t["marge_nette_cts"]), int)
                s = t["seuil_cts"]
                self.assertGreaterEqual(s - A.cotisations_cts(s, taux), 13960)
                self.assertLess(s - 1 - A.cotisations_cts(s - 1, taux), 13960)
                fisc = fiscalite_resell.calculer_fiscalite(root=self.root, taux_urssaf=taux)
                self.assertIn(t["marge_nette_cts"], _valeurs(fisc, "benefice_net_net_cts"))

    def test_meme_cout_partout(self):
        ident = self.deal()
        self.piece(ident, 5490), self.piece(ident, 1234, "batterie")
        self.etape(ident, "vendu", prix_vente_cts=20000)
        deal = crm.lister_inventaire(self.root)[0]
        self.assertEqual(fiscalite_resell.cout_pieces_cts(deal), 6724)
        self.assertEqual(compta_export._totaux([deal])["pieces"], 6724)
        self.assertEqual(rentabilite_horaire.cout_total_cts(deal), self.tel(ident)["revient_cts"])
        self.assertEqual(deal["marge_realisee_cts"], self.tel(ident)["marge_nette_cts"])

    def test_vendu_sans_prix_depuis_le_kanban(self):
        ident = self.deal()
        crm.modifier_inventaire(self.root, ident, dict(statut="vendu"))
        t = self.tel(ident)
        self.assertEqual((t["source_vente"], t["marge_nette_cts"]), ("manquante", None))
        self.assertEqual(self.etape(ident, "vendu", prix_vente_cts=20000)["vente_cts"], 20000)
        with self.assertRaisesRegex(ValueError, "déjà"):
            self.etape(ident, "vendu", prix_vente_cts=21000)


class Etapes(Base):
    def test_parcours_complet(self):
        ident = self.deal(statut="en_transit")
        attendus = (("piece_commandee", "en_transit"), ("en_reparation", "en_reparation"), ("teste", "en_reparation"),
                    ("en_vente", "en_vente"), ("teste", "en_reparation"), ("achete", "recu"))
        for etape, statut in attendus:
            t = self.etape(ident, etape)
            self.assertEqual((t["etape"], t["statut"]), (etape, statut))
            with self.assertRaisesRegex(ValueError, "déjà"):
                self.etape(ident, etape)
        with self.assertRaisesRegex(ValueError, "Étape"):
            self.etape(ident, "perdu")

    def test_le_kanban_l_emporte(self):
        ident = self.deal()
        cas = (("teste", "en_vente", "en_vente"), ("teste", "recu", "achete"),
               ("piece_commandee", "en_vente", "en_vente"), ("piece_commandee", "en_reparation", "en_reparation"))
        for etape, statut, attendu in cas:
            with self.subTest(etape=etape, statut=statut):
                self.etape(ident, etape)
                crm.modifier_inventaire(self.root, ident, dict(statut=statut))
                self.assertEqual(self.tel(ident)["etape"], attendu)
        self.etape(ident, "teste")
        crm.modifier_inventaire(self.root, ident, dict(statut="en_reparation", notes="même statut"))
        self.assertEqual(self.tel(ident)["etape"], "teste", "une note ne change pas l'étape")

    def test_en_tete_compte_aussi_les_telephones_en_vente(self):
        # Cas de l'issue #198 : 0 en atelier, 2 en vente à 95 € et 155 €, 250 € immobilisés.
        for prix in (9500, 15500):
            ident = self.deal(prix_achat_cts=prix, frais_vinted_cts=0, cout_reparation_cts=0)
            self.etape(ident, "en_vente")
        p = A.payload_atelier(self.root)
        self.assertEqual((p["nb_atelier"], p["nb_en_vente"], p["immobilise_cts"]), (0, 2, 25000))
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("num(p.nb_atelier) + ' en atelier · ' + num(p.nb_en_vente) + ' en vente · '", js)

    def test_hors_atelier(self):
        annule, ram = self.deal(statut="annule"), self.deal(niche="ddr5", titre="RAM DDR5 16 Go")
        self.assertEqual(A.payload_atelier(self.root)["telephones"], [])
        for ident in (annule, ram):
            item = crm.lister_inventaire(self.root)[0 if ident == ram else 1]
            brut = {k: v for k, v in item.items() if k not in ("cout_total_cts", "marge_realisee_cts", "marge_latente_cts")}
            corps = dict(id=ident, version=0, empreinte=A.empreinte(brut, []), etape="teste")
            with self.assertRaises(ValueError):
                A.changer_etape(self.root, corps)

    def test_seuil_exact_des_sept_jours(self):
        ident, t0 = self.deal(), 1_800_000_000.0
        self.sql("UPDATE inventaire SET created_at=?", (t0,))
        for ecart, bloque in ((7 * JOUR, False), (7 * JOUR + 1, True)):
            self.assertIs(self.tel(ident, maintenant=t0 + ecart)["bloque"], bloque)
        # Une nouvelle étape relance le compteur, une pièce ou une note non.
        A.changer_etape(self.root, self.corps(ident, etape="teste"), maintenant=t0 + 8 * JOUR)
        self.piece(ident)
        self.assertFalse(self.tel(ident, maintenant=t0 + 15 * JOUR)["bloque"])
        p = A.payload_atelier(self.root, maintenant=t0 + 15 * JOUR + 1)
        self.assertEqual((p["nb_bloques"], p["telephones"][0]["jours"]), (1, 7))
        self.etape(ident, "en_vente")
        self.assertFalse(self.tel(ident, maintenant=t0 + 99 * 365 * JOUR)["bloque"])


class Concurrence(Base):
    def test_double_clic_une_seule_piece(self):
        corps = self.corps(self.deal(), type="ecran", etat="occasion", cout_cts=100)
        depart, codes = threading.Barrier(6), []

        def clic():
            depart.wait()
            try:
                A.ajouter_piece(self.root, corps)
                codes.append(200)
            except ValueError as exc:
                codes.append(getattr(exc, "code_http", 400))

        fils = [threading.Thread(target=clic) for _ in range(6)]
        [f.start() for f in fils]
        [f.join() for f in fils]
        self.assertEqual(sorted(codes), [200] + [409] * 5)
        self.assertEqual(self.sql("SELECT count(*) FROM pieces_posees"), [(1,)])

    def test_toute_modification_perime_la_fiche(self):
        ident = self.deal()
        actions = (
            lambda: crm.modifier_inventaire(self.root, ident, dict(notes="x")),
            lambda: self.piece(ident),
            lambda: self.sql("UPDATE inventaire SET prix_achat_cts=1"),  # sans toucher à la version
            lambda: self.sql("UPDATE pieces_posees SET cout_cts=1"),
        )
        for i, action in enumerate(actions):
            corps = self.corps(ident, etape="teste")
            action()
            with self.subTest(i=i), self.assertRaises(ValueError) as ctx:
                A.changer_etape(self.root, corps)
            self.assertEqual(ctx.exception.code_http, 409)

    def test_version_et_empreinte_obligatoires(self):
        ident = self.deal()
        for faux in (dict(version=None), dict(version="0"), dict(version=True), dict(empreinte=None), dict(id="1"), dict(id=0)):
            with self.subTest(faux=faux), self.assertRaises(ValueError) as ctx:
                A.changer_etape(self.root, {**self.corps(ident, etape="teste"), **faux})
            self.assertFalse(hasattr(ctx.exception, "code_http"))


class PiecesACommander(Base):
    def lignes(self):
        r = reparation_crm.collecter_opportunites(self.root, query=dict(source="stock"))
        return [(x["piece"], x["a_commander"]) for x in r["pieces_a_commander"]["lignes"]]

    def test_piece_au_carnet_ou_telephone_pret_ne_sont_plus_a_commander(self):
        ident = self.deal(titre="iPhone 12 écran cassé batterie HS")
        self.assertEqual(self.lignes(), [("batterie", 1), ("ecran_oled", 1)])
        self.piece(ident)
        self.assertEqual(self.lignes(), [("batterie", 1)])
        for etape in ("teste", "en_vente"):
            self.etape(ident, etape)
            self.assertEqual(self.lignes(), [])
        self.etape(ident, "en_reparation")
        self.assertEqual(self.lignes(), [("batterie", 1)])


class Annonce(Base):
    def annonce(self, ident):
        return A.annonce(self.root, str(ident))

    def test_disponible_des_teste(self):
        ident = self.deal()
        for etape in ("achete", "piece_commandee", "en_reparation"):
            if etape != "achete":
                self.etape(ident, etape)
            with self.subTest(etape=etape), self.assertRaisesRegex(ValueError, "Testé"):
                self.annonce(ident)
        for etape in ("teste", "en_vente"):
            self.etape(ident, etape)
            self.assertTrue(self.annonce(ident)["ok"])
        for faux in ("", None, "x", "-1", "²", "0", "9" * 40):
            with self.subTest(faux=faux), self.assertRaises(ValueError):
                A.annonce(self.root, faux)

    def test_textes_complets_et_sans_note_interne(self):
        ident = self.deal(vendeur="kevin93")
        self.piece(ident, note="négocié", fournisseur="Grossiste X")
        self.piece(ident, 2000, "batterie", "neuve_origine"), self.piece(ident, 900, "camera", "occasion")
        self.piece(ident, 250, "autre")
        self.controle(ident, echecs=("true_tone", "nettoyage_complet"), batterie_pct=100, notes="client pénible")
        self.etape(ident, "teste")
        a = self.annonce(ident)
        self.assertEqual(a["vinted"]["titre"], "iPhone 12 128 Go · écran neuf · batterie neuve · testé")
        for texte in (a["vinted"]["description"], a["leboncoin"]["description"]):
            for attendu in ("iPhone 12 128 Go réparé et testé.", "Santé de la batterie : 100 %", "- Écran : pièce neuve compatible",
                            "- Batterie : pièce neuve d'origine", "- Caméra : pièce d'occasion", "À savoir : True Tone absent",
                            "iCloud et Localiser désactivés"):
                self.assertIn(attendu, texte)
        self.assertIn("Vinted", a["vinted"]["description"])
        self.assertIn("Leboncoin", a["leboncoin"]["description"])
        publie = json.dumps([a["vinted"], a["leboncoin"]], ensure_ascii=False).lower()
        for prive in ("ajout automatique", "kevin", "négocié", "grossiste", "pénible", "cassé", "joints", "nettoyage",
                      "reconditionn", "80 €", "54,90"):
            self.assertNotIn(prive, publie)
        self.assertEqual(a["a_confirmer"], [])
        self.assertIs(a["publication_auto"], False)

    def test_piece_d_occasion_jamais_dite_neuve(self):
        ident = self.deal()
        self.piece(ident, etat="occasion")
        self.etape(ident, "teste")
        self.assertNotIn("neuf", json.dumps(self.annonce(ident)["vinted"], ensure_ascii=False).lower())

    def test_controle_absent_ancien_ou_a_reprendre(self):
        ident = self.deal()
        self.etape(ident, "teste")
        self.assertIn("santé de la batterie (aucun contrôle enregistré)", self.annonce(ident)["a_confirmer"])
        # Contrôle d'un ancien deal qui portait le même numéro : ignoré.
        self.controle(ident, maintenant=time.time() - 30 * JOUR)
        self.assertNotIn("87 %", self.annonce(ident)["vinted"]["description"])
        # Contrôle à la réception : la batterie d'origine reste valable, pas l'écran cassé.
        self.controle(ident, echecs=("ecran_tactile",))
        self.assertIn("Écran et tactile : non conforme", self.annonce(ident)["vinted"]["description"])
        self.assertNotIn("testé", self.annonce(ident)["vinted"]["titre"])
        time.sleep(0.02)
        self.piece(ident)
        a = self.annonce(ident)
        self.assertIn("87 %", a["vinted"]["description"])
        self.assertNotIn("non conforme", a["vinted"]["description"])
        self.assertTrue(any("contrôle à refaire" in x for x in a["a_confirmer"]))
        time.sleep(0.02)
        self.piece(ident, 2000, "batterie")
        self.assertNotIn("87 %", self.annonce(ident)["vinted"]["description"])

    def test_prix_argus_borne_par_les_cotes(self):
        ident = self.deal()
        self.etape(ident, "teste")
        cotes = reparation_crm.filtre_iphone.cotes_revente("iPhone 12", 128)
        prudente, marche = cotes["cote_prudente_cts"], cotes["cote_marche_cts"]
        self.assertEqual(self.annonce(ident)["prix_conseille_cts"], prudente)
        milieu = (prudente + marche) // 2
        for vu, attendu in ((milieu, milieu), (3000, prudente), (marche * 2, marche)):
            self.sql("DELETE FROM flux_annonces")
            for i in range(5):
                crm.noter_flux(self.root, dict(titre="iPhone 12 128 Go", prix=vu, niche="iphone", url=f"https://www.vinted.fr/items/{i}"))
            a = self.annonce(ident)
            self.assertEqual(a["prix_conseille_cts"], attendu)
            self.assertIn("5 annonces", a["source_prix"])

    def test_alerte_de_vente_a_perte(self):
        ident = self.deal(prix_achat_cts=50000)
        self.etape(ident, "teste")
        a = self.annonce(ident)
        self.assertLess(a["marge_nette_cts"], 0)
        self.assertIn("perte", a["alerte"])


class AvecServeur(Base):
    def setUp(self):
        super().setUp()
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.origin = f"http://127.0.0.1:{self.httpd.server_port}"
        self.httpd.instance, self.httpd.root = "test", self.root
        self.httpd.cfg = dict(port=self.httpd.server_port, taux_urssaf=0.0)
        self.httpd.worker = SimpleNamespace(is_alive=lambda: True)
        fil = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        fil.start()
        self.addCleanup(fil.join, 10)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)


class Api(AvecServeur):
    def req(self, methode, suite, corps=None, **entetes):
        with closing(HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)) as conn:
            h = {"Host": self.httpd.origin[7:]}
            if corps is not None:
                h.update({"Content-Type": "application/json", "Origin": self.httpd.origin})
                corps = corps if isinstance(corps, str) else json.dumps(corps)
            conn.request(methode, "/api/reparations/atelier" + suite, body=corps, headers={**h, **entetes})
            r = conn.getresponse()
            self.csp = r.getheader("Content-Security-Policy")
            return r.status, json.loads(r.read() or b"{}")

    def test_parcours_200(self):
        ident = self.deal()
        code, p = self.req("GET", "")
        self.assertEqual((code, [e["cle"] for e in p["etapes"]]), (200, [c for c, _ in A.ETAPES]))
        self.assertIn("script-src 'self';", self.csp)
        code, r = self.req("POST", "/piece", self.corps(ident, type="ecran", etat="occasion", cout_cts=900, fournisseur=PIEGE))
        t = r["telephone"]
        self.assertEqual((code, t["pieces"][0]["fournisseur"], t["version"]), (200, PIEGE, 1))
        code, r = self.req("POST", "/piece/supprimer",
                           dict(id=ident, piece_id=t["pieces"][0]["id"], version=1, empreinte=t["empreinte"]))
        self.assertEqual((code, r["telephone"]["pieces"]), (200, []))
        code, r = self.req("POST", "/etape", self.corps(ident, etape="teste"))
        self.assertEqual((code, r["telephone"]["etape"]), (200, "teste"))
        self.assertEqual(self.req("GET", f"/annonce?id={ident}")[0], 200)

    def test_400(self):
        ident = self.deal()
        for cout in ("true", "12.5", "NaN", '"12"', "-1", "1000001", "null"):
            brut = json.dumps(self.corps(ident, type="ecran", etat="occasion", cout_cts=0)).replace('"cout_cts": 0', '"cout_cts": ' + cout)
            with self.subTest(cout=cout):
                self.assertEqual(self.req("POST", "/piece", brut)[0], 400)
        self.assertEqual(self.req("POST", "/etape", self.corps(ident, etape="vendu"))[0], 400)
        self.assertEqual(self.req("POST", "/etape", self.corps(ident, etape="vendu", prix_vente_cts=0))[0], 400)
        self.assertEqual(self.req("GET", f"/annonce?id={ident}")[0], 400)
        self.assertEqual(self.req("GET", "/annonce")[0], 400)
        self.assertEqual(self.sql("SELECT count(*) FROM pieces_posees"), [(0,)])

    def test_403(self):
        corps = self.corps(self.deal(), etape="teste")
        for entetes in ({"Origin": "https://ailleurs.example"}, {"Host": "ailleurs.example"}, {"Content-Type": "text/plain"}):
            with self.subTest(entetes=entetes):
                self.assertEqual(self.req("POST", "/etape", corps, **entetes)[0], 403)

    def test_404(self):
        ident = self.deal()
        absent = dict(id=999, version=0, empreinte="x")
        for suite in ("/etape", "/piece", "/piece/supprimer"):
            self.assertEqual(self.req("POST", suite, absent)[0], 404)
        self.assertEqual(self.req("POST", "/piece/supprimer", self.corps(ident, piece_id=5))[0], 404)
        self.assertEqual(self.req("GET", "/annonce?id=999")[0], 404)
        self.assertEqual(self.req("GET", "/inconnu")[0], 404)
        self.assertEqual(self.req("POST", "/inconnu", {"a": 1})[0], 404)

    def test_409(self):
        corps = self.corps(self.deal(), type="ecran", etat="occasion", cout_cts=900)
        self.assertEqual([self.req("POST", "/piece", corps)[0] for _ in range(2)], [200, 409])


class Interface(unittest.TestCase):
    """Contrat HTML / JS : ids branchés, rien d'injecté, section Stock intacte."""

    def setUp(self):
        self.html = (ROOT / "tableau.html").read_text(encoding="utf-8")
        self.js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.bloc = self.js.split("   Atelier : étapes, carnet", 1)[1].split("/* =====", 1)[0]

    def test_ids_branches_et_hors_du_stock(self):
        ids = re.findall(r'id="(at-[a-z-]+)"', self.html)
        self.assertGreater(len(ids), 20)
        self.assertEqual(len(ids), len(set(ids)))
        for i in set(ids) - {"at-card"}:
            with self.subTest(id=i):
                self.assertRegex(self.bloc, r"['#]" + i + r"\b")
        stock = self.html.split('id="view-stock"', 1)[1].split("</section>", 1)[0]
        self.assertNotIn('"at-', stock)

    def test_aucune_injection_possible(self):
        for interdit in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "Function("):
            with self.subTest(interdit=interdit):
                self.assertNotIn(interdit, self.bloc)
        self.assertNotRegex(self.html, r"<script(?![^>]*\bsrc=\"/static/)")
        self.assertNotRegex(self.html, r"<[^>]+\son[a-z]+\s*=")

    def test_aucun_achat_ni_publication(self):
        for interdit in ("autocop", "autobuy", "checkout", "api/acheter", "vinted.fr", "leboncoin.fr"):
            self.assertNotIn(interdit, self.bloc.lower())


class Ecran(AvecServeur):
    def setUp(self):
        super().setUp()
        from searcher import config

        self.httpd.cfg = dict(config(), port=self.httpd.server_port, taux_urssaf=0.123)

    def test_edge_parcours_atelier(self):
        from playwright.sync_api import sync_playwright

        ident = self.deal(titre="iPhone 12 128 Go " + PIEGE)
        self.sql("UPDATE inventaire SET created_at=?", (time.time() - 9 * JOUR,))
        erreurs = []
        with sync_playwright() as pw:
            nav = pw.chromium.launch(channel="msedge", headless=True)
            try:
                page = nav.new_page(viewport=dict(width=1360, height=900))
                page.set_default_timeout(15000)
                page.on("pageerror", lambda e: erreurs.append(str(e)))
                page.on("console", lambda m: erreurs.append(m.text) if "Content Security" in m.text else None)
                page.on("dialog", lambda d: (erreurs.append("alerte " + d.message), d.dismiss()))
                page.goto(self.httpd.origin, timeout=45000)
                page.get_by_text("Searcher local actif", exact=False).wait_for(timeout=45000)
                page.click('button.nav[data-view="reparation"]')
                carte = page.locator('#at-liste [data-id="%d"]' % ident)
                carte.get_by_text("Bloqué depuis 9 j").wait_for()

                carte.locator('[data-action="suite"]').click()
                carte.locator('li.ici', has_text="Pièce commandée").wait_for()
                self.assertEqual(carte.get_by_text("Bloqué depuis").count(), 0)

                carte.locator('[data-action="pieces"]').click()
                page.fill('#at-form [name="cout"]', "abc")
                page.click("#at-form button.primary")
                page.locator("#at-form output.bad").wait_for()
                page.fill('#at-form [name="cout"]', "54,90")
                page.fill('#at-form [name="fournisseur"]', PIEGE)
                page.click("#at-form button.primary")
                page.locator("#at-pieces li", has_text=PIEGE).wait_for()

                # Le rafraîchissement automatique n'efface pas une saisie en cours.
                page.fill('#at-form [name="cout"]', "12,34")
                page.wait_for_timeout(5600)
                self.assertEqual(page.input_value('#at-form [name="cout"]'), "12,34")

                # Fiche modifiée ailleurs : refus lisible, carnet rechargé, rien d'enregistré.
                crm.modifier_inventaire(self.root, ident, dict(notes="depuis Discord"))
                page.click("#at-form button.primary")
                page.locator("#at-form output", has_text="modifiée entre-temps").wait_for()
                page.click("#at-form button.primary")
                page.locator("#at-pieces li").nth(1).wait_for()
                supprimer = page.locator("#at-pieces li").nth(1).get_by_title("Supprimer cette pièce")
                supprimer.click()
                supprimer.click()
                page.locator("#at-pieces li").nth(1).wait_for(state="detached")
                self.assertEqual(self.sql("SELECT cout_reparation_cts FROM inventaire"), [(5490,)])

                page.select_option("#at-etape", "teste")
                page.locator("#at-etat", has_text="Testé").wait_for()
                page.click("#at-close")
                carte.locator('[data-action="annonce"]').click()
                page.locator("#at-annonce-texte").wait_for()
                self.assertIn("Vinted", page.input_value("#at-annonce-texte"))
                page.click('#at-site [data-site="leboncoin"]')
                texte = page.input_value("#at-annonce-texte")
                self.assertIn("Écran : pièce neuve compatible", texte)
                self.assertNotIn("onerror", texte)
                # Presse-papiers absent : la copie se rabat sur la sélection du champ.
                page.evaluate("Object.defineProperty(navigator, 'clipboard', {value: undefined})")
                page.click("#at-copier-texte")
                page.locator("#toast", has_text=re.compile("Description copiée|Ctrl")).wait_for()
                choisi = page.evaluate("(() => { const t = document.querySelector('#at-annonce-texte');"
                                       " return t.selectionEnd - t.selectionStart; })()")
                self.assertGreater(choisi, 50)
                page.click("#at-close")

                carte.locator('[data-action="suite"]').click()
                page.check("#at-alerte-icloud")
                page.click("#at-alerte-forcer")
                carte.locator('li.ici', has_text="En vente").wait_for()
                carte.locator('[data-action="suite"]').click()
                page.fill("#at-prix", "199,90")
                page.click("#at-vente button.primary")
                carte.get_by_text("vente réelle").wait_for()
                self.assertIn("35,71", carte.inner_text())  # 199,90 − 139,60 − 24,59 de cotisations
                self.assertEqual(page.locator("#view-reparation img").count(), 0)
            finally:
                nav.close()
        self.assertEqual(erreurs, [])


def _valeurs(donnees, cle):
    """Toutes les valeurs de ``cle``, à n'importe quelle profondeur."""
    if isinstance(donnees, dict):
        for k, v in donnees.items():
            if k == cle:
                yield v
            yield from _valeurs(v, cle)
    elif isinstance(donnees, list):
        for v in donnees:
            yield from _valeurs(v, cle)


if __name__ == "__main__":
    unittest.main()
