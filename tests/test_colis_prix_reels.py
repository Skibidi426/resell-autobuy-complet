"""Colis reçu en un clic, prix max aux vrais tarifs, point atelier du matin.

Horloge et expéditeur Discord injectés partout : aucun message réel.
"""
import asyncio
import datetime as dt
import json
import os
import re
import sqlite3
import sys
import time
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for dossier in (ROOT, ROOT / "tests"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

import assistant_nego as N
import atelier_crm as A
import couts_reparation
import crm
import diagnostic_reparation as D
import fournisseurs_pieces as F
import point_matin as P
import recap_reparation as RR
import reparation_crm as R
import stock_pieces
import test_commande_point_matin as cp

pg, qc, il_y_a, JOUR = cp.pg, cp.qc, cp.il_y_a, cp.JOUR
EN_COURS = "/fournisseurs/commandes-en-cours"
RECEVOIR = "/fournisseurs/commandes/recevoir"
CASSEE, MANQUANTE = "casse_livraison", "manquante_colis"


class Base(cp.Base):
    def colis(self, nom=None, maintenant=None):
        """Colis attendus, ou celui de ce fournisseur."""
        tous = F.payload_colis(self.root, maintenant=maintenant)["colis"]
        return tous if nom is None else next(c for c in tous if c["fournisseur"] == nom)

    def reception(self, nom="Mobilax", **champs):
        """Ce que le tableau enverrait pour ce colis."""
        c = self.colis(nom)
        return dict({x: c[x] for x in ("cle", "version", "empreinte")}, **champs)

    def recevoir(self, corps=None, maintenant=None):
        return F.recevoir_colis(self.root, corps or self.reception(), maintenant=maintenant)

    def commande_de(self, nombre, jours=6, **champs):
        """``nombre`` téléphones et un colis commandé il y a ``jours`` jours."""
        idents = [self.deal(**champs) for _ in range(nombre)]
        self.tarif(delai_jours=3)
        self.commander(maintenant=time.time() - jours * JOUR)
        return idents


class Migration(Base):
    def test_colonne_ajoutee_vide_sans_perte(self):
        ident = self.deal()
        self.achat(ident)
        self.sql("ALTER TABLE pieces_posees DROP COLUMN recue_at")
        avant = self.sql("SELECT * FROM pieces_posees")
        self.assertEqual(len(self.tel(ident)["pieces"]), 1)
        self.assertEqual(self.sql("SELECT * FROM pieces_posees"), [avant[0] + (None,)])

    def test_ouvertures_simultanees(self):
        self.achat(self.deal())
        self.sql("ALTER TABLE pieces_posees DROP COLUMN recue_at")
        self.assertEqual(pg.simultanes(lambda: F.payload_colis(self.root)), [200] * 6)


class ColisAttendus(Base):
    def test_une_commande_un_colis_comme_dans_les_alertes(self):
        a, b = self.commande_de(2)
        (c,), (alerte,) = self.colis(), self.alertes()["colis"]
        self.assertEqual((c["cle"], c["nb_pieces"], [t["id"] for t in c["telephones"]]), (c["commande"], 2, [a, b]))
        self.assertEqual((c["jours"], c["delai_jours"], c["delai_observe"], c["retard_jours"]), (6, 3, False, 3))
        self.assertEqual((alerte["jours"], alerte["delai_jours"], alerte["nb_pieces"]), (6, 3, 2))
        self.assertEqual({t["etape"] for t in c["telephones"]}, {"piece_commandee"})
        self.assertEqual([p["deal_id"] for p in c["pieces"]], [a, b])

    def test_pieces_saisies_a_la_main(self):
        a, b, c = (self.deal() for _ in range(3))
        self.achat(a), self.achat(b, fournisseur=" mobilax ")
        self.piece(c)  # sans fournisseur : aucun colis à attendre
        (lot,) = self.colis()
        self.assertEqual((lot["nb_pieces"], lot["commande"], lot["delai_jours"], lot["retard_jours"]), (2, None, None, 0))
        self.tarif(delai_jours=3)
        self.assertEqual((len(self.colis()), len(self.alertes()["colis"])), (1, 1))
        self.assertEqual(self.recevoir()["nb_recues"], 2)
        self.assertEqual((self.colis(), self.alertes()["colis"]), ([], []))

    def test_pas_encore_en_retard(self):
        self.commande_de(1, jours=2)
        self.assertEqual((self.colis()[0]["retard_jours"], self.alertes()["colis"]), (0, []))

    def test_annule_exclu(self):
        ident, = self.commande_de(1)
        self.sql("UPDATE inventaire SET statut='annule' WHERE id=?", (ident,))
        self.assertEqual(self.colis(), [])

    def test_ni_note_ni_motif(self):
        self.commande_de(1, notes="SECRET-NOTE", vendeur="SECRET-VENDEUR")
        self.sql("UPDATE pieces_posees SET note='SECRET-PIECE'")
        self.assertNotIn("SECRET", json.dumps(F.payload_colis(self.root), ensure_ascii=False))


class Reception(Base):
    def lignes(self):
        return self.sql("SELECT recue_le,coalesce(etat_sav,'ok'),panne_le,panne_motif FROM pieces_posees ORDER BY id")

    def test_tout_le_colis(self):
        a, b = self.commande_de(2)
        r = self.recevoir()
        self.assertEqual((r["deja"], r["nb_recues"], r["nb_anomalies"], [t["id"] for t in r["avances"]], r["en_attente"]),
                         (False, 2, 0, [a, b], []))
        self.assertEqual(self.lignes(), [(il_y_a(0), "ok", None, None)] * 2)
        self.assertEqual(self.sql("SELECT count(*) FROM pieces_posees WHERE recue_at IS NULL"), [(0,)])
        self.assertEqual(self.sql("SELECT statut,etape,version FROM inventaire"), [("en_reparation", None, 2)] * 2)
        self.assertEqual((self.colis(), self.stats()["delai_reel_jours"], self.stats()["nb_livraisons"]), ([], 6, 2))

    def test_cassee_et_manquante_reviennent_au_panier(self):
        a, b, c = self.commande_de(3)
        pieces = [p["id"] for p in self.colis()[0]["pieces"]]
        r = self.recevoir(self.reception(anomalies=[dict(piece_id=pieces[0], motif=CASSEE), dict(piece_id=pieces[1], motif=MANQUANTE)]))
        self.assertEqual((r["nb_recues"], r["nb_anomalies"], [t["id"] for t in r["avances"]]), (1, 2, [c]))
        self.assertEqual([(t["id"], t["raison"]) for t in r["en_attente"]], [(x, "une pièce est à recommander") for x in (a, b)])
        jour = il_y_a(0)
        self.assertEqual(self.lignes(), [
            (jour, "defectueuse", jour, CASSEE),
            (None, "defectueuse", jour, MANQUANTE),  # jamais arrivée : elle ne compte pas dans le délai
            (jour, "ok", None, None)])
        self.assertEqual(self.stats()["nb_livraisons"], 2)
        self.assertEqual({s["deal_id"] for s in A.payload_atelier(self.root)["sav"]}, {a, b})
        self.assertEqual(self.panier()["nb_pieces"], 2)

        # Les remplaçantes arrivent : les deux téléphones avancent.
        self.commander()
        self.assertEqual([t["id"] for t in self.recevoir()["avances"]], [a, b])

    def test_second_colis_encore_attendu(self):
        ident = self.deal(titre="iPhone 12 écran cassé batterie HS")
        self.tarif(fournisseur="A"), self.tarif(fournisseur="B", type="batterie", prix_cts=2000)
        self.commander(self.demande("A")), self.commander(self.demande("B"))
        r = self.recevoir(self.reception("A"))
        self.assertEqual((r["avances"], r["en_attente"][0]["raison"]), ([], "une autre pièce est encore attendue"))
        self.assertEqual(self.tel(ident)["etape"], "piece_commandee")
        self.assertEqual([t["id"] for t in self.recevoir(self.reception("B"))["avances"]], [ident])

    def test_telephone_en_transit_n_avance_pas(self):
        ident, = self.commande_de(1, statut="en_transit")
        r = self.recevoir()
        self.assertEqual((r["avances"], r["en_attente"][0]["raison"]), ([], "le téléphone est encore en transit"))
        self.assertEqual(self.sql("SELECT statut,etape FROM inventaire WHERE id=?", (ident,)), [("en_transit", "piece_commandee")])

    def test_jamais_de_recul(self):
        for etape in ("en_reparation", "teste", "en_vente", "vendu"):
            with self.subTest(etape=etape):
                ident = self.deal()
                self.tarif(fournisseur=etape, prix_cts=1000)
                self.commander(self.demande(etape))
                self.etape(ident, etape, **(dict(prix_vente_cts=20000) if etape == "vendu" else {}))
                r = self.recevoir(self.reception(etape))
                self.assertEqual((r["nb_recues"], r["avances"], r["en_attente"]), (1, [], []))
                self.assertEqual(self.tel(ident)["etape"], etape)
                self.sql("DELETE FROM tarifs_pieces")

    def test_date_anterieure_sans_heure(self):
        self.commande_de(1)
        self.recevoir(self.reception(date=il_y_a(2)))
        self.assertEqual(self.sql("SELECT recue_le,recue_at FROM pieces_posees"), [(il_y_a(2), None)])
        self.assertEqual(self.stats()["delai_reel_jours"], 4)


class ControleDuMatin(Base):
    def setUp(self):
        super().setUp()
        hier = dt.date.today() - dt.timedelta(days=1)
        self.a_9h, self.a_14h = (dt.datetime.combine(hier, dt.time(h)).timestamp() for h in (9, 14))
        self.ident, = self.commande_de(1)
        self.qc(self.ident, dict(tactile=True, icloud=True), maintenant=self.a_9h)

    def etats(self):
        points = self.tel(self.ident)["qc"]["points"]
        return points["tactile"]["etat"], points["icloud"]["etat"]

    def test_colis_l_apres_midi(self):
        self.assertEqual(self.etats(), ("valide", "valide"))
        self.recevoir(maintenant=self.a_14h)
        self.assertEqual(self.etats(), ("a_revoir", "valide"))
        self.recue(self.ident, self.tel(self.ident)["pieces"][0]["id"], recue=False)
        self.assertEqual(self.etats(), ("valide", "valide"))
        self.assertEqual(self.sql("SELECT recue_le,recue_at FROM pieces_posees"), [(None, None)])

    def test_piece_seule_l_apres_midi(self):
        piece = self.tel(self.ident)["pieces"][0]["id"]
        self.recue(self.ident, piece, maintenant=self.a_14h)
        self.assertEqual(self.etats(), ("a_revoir", "valide"))

    def test_controle_apres_reception(self):
        self.recevoir(maintenant=self.a_14h)
        self.qc(self.ident, dict(tactile=True), maintenant=self.a_14h + 60)
        self.assertEqual(self.etats(), ("valide", "valide"))


class Concurrence(Base):
    def setUp(self):
        super().setUp()
        self.a, self.b = self.commande_de(2)

    def test_changement_depuis_l_affichage(self):
        corps = self.reception()
        self.qc(self.b, dict(charge=True))
        self.refus(409, self.recevoir, corps)
        self.refus(409, self.recevoir, {**self.reception(), "empreinte": "x"})
        self.assertEqual(self.recevoir()["nb_recues"], 2)

    def test_erreur_en_cours_d_ecriture_annule_tout(self):
        corps, avant, appels = self.reception(), self.contenu(), []
        vrai = crm.ecrire_deal

        def casse(*args):
            appels.append(args)
            if len(appels) == 2:
                raise sqlite3.OperationalError("disque plein")
            return vrai(*args)

        with mock.patch.object(crm, "ecrire_deal", casse), self.assertRaises(sqlite3.OperationalError):
            self.recevoir(corps)
        self.assertEqual((len(appels), self.contenu()), (2, avant))
        self.assertFalse(self.recevoir(corps)["deja"])

    def test_double_clic(self):
        corps = self.reception(anomalies=[dict(piece_id=self.colis()[0]["pieces"][0]["id"], motif=MANQUANTE)])
        un, avant = self.recevoir(corps), self.contenu()
        deux = self.recevoir(corps)
        self.assertEqual((un["deja"], deux["deja"], deux["nb_recues"], deux["nb_anomalies"]), (False, True, 1, 1))
        self.assertEqual(self.contenu(), avant)
        # Une autre réception du même colis n'est pas un double clic.
        self.refus(409, self.recevoir, {**corps, "anomalies": []})
        self.refus(409, self.recevoir, {**corps, "date": il_y_a(1)})

    def test_six_envois_simultanes(self):
        corps = self.reception()
        self.assertEqual(pg.simultanes(lambda: self.recevoir(corps)), [200] * 6)
        self.assertEqual(self.sql("SELECT version FROM inventaire"), [(2,), (2,)])

    def test_saisies_refusees(self):
        corps, piece = self.reception(), self.colis()[0]["pieces"][0]["id"]
        bon = dict(piece_id=piece, motif=CASSEE)
        for faux in (
            dict(cle=None), dict(cle=""), dict(version=None), dict(version=True), dict(version="2"), dict(empreinte=None),
            dict(date="hier"), dict(date=5), dict(date=il_y_a(-1)), dict(date=il_y_a(30)),
            dict(anomalies="x"), dict(anomalies=[1]), dict(anomalies=[bon, bon]), dict(anomalies=[bon] * 201),
            dict(anomalies=[{**bon, "motif": "ecran_noir"}]), dict(anomalies=[{**bon, "motif": None}]),
            dict(anomalies=[{**bon, "piece_id": 999}]), dict(anomalies=[{**bon, "piece_id": str(piece)}]),
        ):
            with self.subTest(faux=str(faux)[:60]):
                self.refus(400, self.recevoir, {**corps, **faux})
        self.refus(404, self.recevoir, {**corps, "cle": "inconnu"})


class CoutsReels(Base):
    def grille(self):
        return {(l["modele"], l["type"]): l for l in F.payload_comparatif(self.root)["lignes"]}

    def test_sans_base_lisible(self):
        self.assertEqual((F.couts_reels(None), F.couts_reels(self.root), F.cout_reel(self.root, "iPhone 12", "ecran")), ({}, {}, None))
        self.assertEqual(list(self.root.iterdir()), [], "aucune base créée")
        chemin = self.root / "crm.sqlite"
        for contenu in (b"", b"ceci n'est pas une base" * 100):
            chemin.write_bytes(contenu)
            self.assertEqual(F.couts_reels(self.root), {})
            self.assertEqual(chemin.read_bytes(), contenu)
        chemin.unlink()
        with closing(sqlite3.connect(chemin)) as db, db:
            db.execute(qc.socle.ANCIEN_INVENTAIRE)
            db.execute(qc.ANCIEN_CARNET)
        octets = chemin.read_bytes()
        self.assertEqual(F.couts_reels(self.root), {})
        self.assertEqual(chemin.read_bytes(), octets, "aucune migration")

    def test_tarif_seul_port_a_part(self):
        self.tarif(prix_cts=5490), self.fiche(port=590)
        self.assertEqual(F.cout_reel(self.root, "iPhone 12", "ecran"),
                         dict(cout_cts=5490, prix_cts=5490, fournisseur="Mobilax", qualite="neuve_compatible",
                              fiabilite_connue=False, port_seul_cts=590, ancien=False, age_jours=0))

    def test_pannes_comptees_a_partir_de_cinq_pieces_comme_le_comparatif(self):
        self.tarif(prix_cts=5490)
        ident = self.deal(statut="en_reparation")
        pieces = [self.achat(ident) for _ in range(4)]
        self.sav(ident, pieces[0], "defectueuse", panne_motif="ecran_noir")
        for attendu in (5490, 6863):
            self.assertEqual(F.cout_reel(self.root, "iPhone 12", "ecran")["cout_cts"], attendu)
            self.assertEqual(self.grille()["iPhone 12", "ecran_oled"]["cout_reel_cts"], attendu)
            pieces.append(self.achat(ident))

    def test_aucune_piece_en_service_revient_a_la_grille(self):
        self.tarif()
        ident = self.deal(statut="en_reparation")
        for piece in [self.achat(ident) for _ in range(5)]:
            self.sav(ident, piece, "defectueuse", panne_motif="ecran_noir")
        self.assertIsNone(F.cout_reel(self.root, "iPhone 12", "ecran"))

    def test_pieces_comparables_et_moins_cher(self):
        self.tarif(type="ecran_incell", prix_cts=2000)  # jamais à la place d'un OLED
        self.tarif(modele="iPhone 11", type="ecran_incell", prix_cts=1500)
        self.tarif(type="batterie", fournisseur="A", prix_cts=2500), self.tarif(type="batterie", fournisseur="B", prix_cts=2000)
        self.tarif(type="chassis", prix_cts=3000), self.tarif(type="camera", prix_cts=0)
        self.assertEqual({cle: (c["cout_cts"], c["fournisseur"]) for cle, c in F.couts_reels(self.root).items()}, {
            ("iPhone 11", "ecran"): (1500, "Mobilax"), ("iPhone 12", "batterie"): (2000, "B"), ("iPhone 12", "chassis"): (3000, "Mobilax")})


class PrixMax(Base):
    PANNES = ["ecran_casse", "batterie_faible"]

    def fiche_calculee(self, couts=None):
        return R.calculer_fiche(modele="iPhone 12", pannes=self.PANNES, prix_achat=80, couts_reels=couts)

    def test_sans_tarif_identique_a_la_grille(self):
        for modele in couts_reparation.COUTS_PIECES:
            with self.subTest(modele=modele):
                self.assertEqual(R._chiffrer_pieces(modele, list(R.MINUTES_PANNE))[0],
                                 round(couts_reparation.cout_pieces(modele, list(R.MINUTES_PANNE)) * 100))
        f = self.fiche_calculee()
        self.assertEqual((f["cout_pieces_eur"], f["source_pieces"], f["source_pieces_libelle"], f["port_pieces_max_cts"]),
                         (92.0, "grille", "Grille fixe", 0))
        self.assertEqual(self.fiche_calculee({}), f)

    def test_melange_tarif_et_grille(self):
        self.tarif(prix_cts=5490), self.fiche(port=590)
        couts = F.couts_reels(self.root)
        f, grille = self.fiche_calculee(couts), self.fiche_calculee()
        self.assertEqual((f["cout_pieces_eur"], f["source_pieces"], f["source_pieces_libelle"]),
                         (82.9, "mixte", "Tarif fournisseur réel (Mobilax) + Grille fixe"))
        self.assertEqual({(d["cout_cts"], d["source"], d["fournisseur"]) for d in f["detail_cout_pieces"]},
                         {(5490, "fournisseur", "Mobilax"), (2800, "grille", "")})
        self.assertGreater(f["prix_max_a_payer_eur"], grille["prix_max_a_payer_eur"])
        self.assertEqual(R.prix_max_a_payer("iPhone 12", self.PANNES, couts_reels=couts), f["prix_max_a_payer_eur"])
        # Le port est affiché à part, il ne change pas le prix max.
        self.assertEqual(f["port_pieces_max_cts"], 590)
        self.fiche(port=0, **{c: self.stats()[c] for c in ("id", "version", "empreinte")})
        self.assertEqual(self.fiche_calculee(F.couts_reels(self.root))["prix_max_a_payer_eur"], f["prix_max_a_payer_eur"])

    def test_opportunites_et_simulateur(self):
        self.deal(), self.tarif(prix_cts=5490)
        x, = R.payload_opportunites(self.root, query=dict(source="stock"))["opportunites"]
        self.assertEqual((x["source_pieces"], x["source_cout_pieces"], x["cout_pieces_estime_cts"]), ("fournisseur", "estime", 5490))
        demande = dict(modele="iPhone 12", defauts=["ecran_casse"], prix_achat=80)
        self.assertEqual(R.payload_simuler(demande, root=self.root)["cout_pieces_eur"], 54.9)
        self.assertEqual(R.payload_simuler(demande)["cout_pieces_eur"], 64.0)


class Negociation(Base):
    def plan(self, root=None, titre="iPhone 12 128 Go écran cassé", **champs):
        return N.calculer_plan_nego(titre, prix_annonce_centimes=20000, taux_urssaf=0, root=root, **champs)

    def test_appel_pur_sans_base(self):
        with mock.patch.object(F, "couts_reels") as lecture:
            plan = self.plan()
        lecture.assert_not_called()
        self.assertEqual((plan["cout_pieces_centimes"], plan["source_pieces_libelle"]), (6400, "Grille fixe"))
        self.assertNotIn("source_pieces", D.diagnostiquer_annonce_iphone("iPhone 12 écran cassé", "", 10000))
        # Base absente, vide ou abîmée : exactement le même plan.
        self.assertEqual(self.plan(self.root), plan)
        for contenu in (b"", b"abime" * 500):
            (self.root / "crm.sqlite").write_bytes(contenu)
            self.assertEqual(self.plan(self.root), plan)

    def test_plafond_suit_le_tarif(self):
        self.tarif(prix_cts=5490)
        grille, reel = self.plan(), self.plan(self.root)
        self.assertEqual((reel["cout_pieces_centimes"], reel["source_pieces"]), (5490, "fournisseur"))
        self.assertGreater(reel["prix_max_rentable_centimes"], grille["prix_max_rentable_centimes"])
        explicite = self.plan(self.root, titre="iPhone 12 128 Go", pannes=["ecran", "batterie", "face_id"])
        self.assertEqual((explicite["cout_pieces_centimes"], explicite["source_pieces"]), (5490 + 2800, "mixte"))
        self.assertEqual(len(explicite["detail_cout_pieces"]), 2, "Face ID n'est pas une pièce")

    def test_aucun_fournisseur_dans_les_messages(self):
        self.tarif(fournisseur="Grossiste *X* [ici](https://x.test)", prix_cts=5490)
        plan = self.plan(self.root)
        self.assertIn("Grossiste", plan["source_pieces_libelle"])
        self.assertEqual(len(plan["messages"]), 3)
        self.assertNotIn("grossiste", json.dumps(plan["messages"], ensure_ascii=False).casefold())
        diagnostic = N.embed_nego(plan).fields[0].value
        self.assertIn("Tarif fournisseur réel", diagnostic)
        self.assertNotIn("](", diagnostic)
        self.assertNotIn(" *X*", diagnostic)


class Fuites(Base):
    def test_annonce_sans_colis_ni_anomalie(self):
        ident = self.deal(titre="iPhone 12 128 Go écran cassé", notes="SECRET-NOTE")
        self.tarif(fournisseur="SECRET-GROSSISTE", prix_cts=5490)
        self.commander(self.demande("SECRET-GROSSISTE"))
        piece = self.colis()[0]["pieces"][0]["id"]
        self.recevoir(self.reception("SECRET-GROSSISTE", anomalies=[dict(piece_id=piece, motif=MANQUANTE)]))
        self.commander(self.demande("SECRET-GROSSISTE"))
        self.recevoir(self.reception("SECRET-GROSSISTE"))
        self.etape(ident, "teste")
        a = A.annonce(self.root, str(ident))
        texte = json.dumps([a["vinted"], a["leboncoin"]], ensure_ascii=False).casefold()
        for prive in ("secret", "manquante", "colis", "défectueuse", "5490", "54,90"):
            self.assertNotIn(prive, texte)
        self.assertIn("écran neuf", texte)


class Refus(Exception):
    def __init__(self, status):
        super().__init__(status)
        self.status = status


class Expediteur:
    """Faux Discord : garde ce qu'il reçoit, puis échoue comme prévu."""

    def __init__(self, *echecs):
        self.recus, self.echecs = [], list(echecs)

    async def __call__(self, atelier):
        self.recus.append(atelier)
        echec = self.echecs.pop(0) if self.echecs else None
        if echec:
            raise echec


class PointMatin(Base, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.envoi = Expediteur()

    def instant(self, h, m, jour=12, mois=1):
        return stock_pieces.maintenant_paris(dt.datetime(2027, mois, jour, h, m)).timestamp()

    def alerte(self):
        """Un téléphone bloqué depuis longtemps à la date simulée."""
        ident = self.deal(notes="SECRET-NOTE")
        self.sql("UPDATE inventaire SET created_at=?, etape_at=NULL WHERE id=?", (self.instant(8, 0, jour=1), ident))

    async def passer(self, h, m, envoi=None, cfg=None, **quand):
        return await P.verifier(self.root, cfg or {}, self.instant(h, m, **quand), envoi or self.envoi)

    def etat(self):
        return json.loads((self.root / P.ETAT).read_text(encoding="utf-8"))

    async def test_une_fois_par_jour_a_partir_de_8h30(self):
        self.alerte()
        statuts = [await self.passer(8, m) for m in (29, 30, 31)]
        self.assertEqual((statuts, len(self.envoi.recus)), (["hors_horaire", "envoye", "deja"], 1))
        self.assertEqual(self.envoi.recus[0]["alertes"]["nb"], 1)
        autre = Expediteur()  # bot redémarré : seul le fichier s'en souvient
        self.assertEqual([await self.passer(9, 0, autre), await self.passer(8, 30, autre, jour=13)], ["deja", "envoye"])
        self.assertEqual(len(autre.recus), 1)

    async def test_changements_d_heure(self):
        self.alerte()
        for mois, jour, heure_utc in ((3, 28, 6), (10, 31, 7)):
            with self.subTest(mois=mois):
                juste = dt.datetime(2027, mois, jour, heure_utc, 30, tzinfo=dt.timezone.utc).timestamp()
                self.assertEqual(await P.verifier(self.root, {}, juste - 60, self.envoi), "hors_horaire")
                self.assertEqual(await P.verifier(self.root, {}, juste, self.envoi), "envoye")

    async def test_rattrapage_de_six_heures(self):
        self.alerte()
        self.assertEqual(await self.passer(14, 30), "hors_horaire")
        self.assertEqual(await self.passer(14, 29), "envoye")

    async def test_silence_sans_alerte(self):
        self.assertEqual(await self.passer(8, 30), "sans_base")
        self.assertEqual(list(self.root.iterdir()), [])
        ident = self.deal()
        self.sql("UPDATE inventaire SET created_at=?, etape_at=NULL WHERE id=?", (self.instant(8, 0), ident))
        self.assertEqual(await self.passer(8, 31), "calme")
        self.alerte()
        self.assertEqual((await self.passer(8, 32), self.envoi.recus), ("deja", []))

    async def test_lecture_impossible_n_est_pas_calme(self):
        self.alerte()
        with mock.patch.object(RR, "alertes_atelier", side_effect=RuntimeError):
            self.assertEqual(await self.passer(8, 30), "lecture_impossible")
        self.assertEqual((await self.passer(8, 31), len(self.envoi.recus)), ("envoye", 1))

    async def test_refus_certain_trois_essais(self):
        self.alerte()
        envoi = Expediteur(P.NonEnvoye(), Refus(403), Refus(429))
        passages = [(8, 30), (8, 31), (8, 40), (8, 50), (9, 0)]
        self.assertEqual([await self.passer(h, m, envoi) for h, m in passages], ["a_reessayer", "attente", "a_reessayer", "echec", "deja"])
        self.assertEqual(len(envoi.recus), 3)

    async def test_refus_puis_succes(self):
        self.alerte()
        envoi = Expediteur(Refus(403))
        self.assertEqual([await self.passer(8, m, envoi) for m in (30, 40, 41)], ["a_reessayer", "envoye", "deja"])

    async def test_coupure_ambigue_jamais_de_doublon(self):
        self.alerte()
        for jour, echec in ((12, ConnectionResetError()), (13, Refus(503)), (14, TimeoutError())):
            with self.subTest(echec=repr(echec)):
                envoi = Expediteur(echec)
                self.assertEqual([await self.passer(8, m, envoi, jour=jour) for m in (30, 45)], ["incertain", "deja"])
                self.assertEqual(len(envoi.recus), 1)

    async def test_jour_reserve_avant_l_envoi(self):
        self.alerte()
        vus = []

        async def arrete(atelier):
            vus.append(self.etat())
            raise asyncio.CancelledError

        with self.assertRaises(asyncio.CancelledError):
            await self.passer(8, 30, arrete)
        self.assertEqual((vus[0]["jour"], vus[0]["statut"]), ("2027-01-12", "reserve"))
        self.assertEqual(await self.passer(8, 31), "deja")

    async def test_reservation_impossible_rien_n_est_envoye(self):
        self.alerte()
        with mock.patch.object(P, "ecrire_json", side_effect=OSError), self.assertRaises(OSError):
            await self.passer(8, 30)
        self.assertEqual(self.envoi.recus, [])

    async def test_fichier_abime(self):
        self.alerte()
        for jour, contenu in ((12, "{"), (14, "[]"), (16, '{"jour": 5}')):
            with self.subTest(contenu=contenu):
                (self.root / P.ETAT).write_text(contenu, encoding="utf-8")
                self.assertEqual([await self.passer(8, m, jour=jour) for m in (30, 31)], ["etat_illisible", "deja"])
                self.assertEqual(await self.passer(8, 30, jour=jour + 1), "envoye")
        self.assertEqual(len(self.envoi.recus), 3)

    async def test_reglages(self):
        self.alerte()
        self.assertEqual(await self.passer(8, 30, cfg=dict(point_matin=False)), "inactif")
        self.assertEqual(await self.passer(7, 15, cfg=dict(point_matin_heure="07:15")), "envoye")

    def test_heure_lue_avec_repli(self):
        self.addCleanup(P._HEURES_SIGNALEES.clear)
        P._HEURES_SIGNALEES.clear()
        for brut, attendue in (("7:05", (7, 5)), ("21h40", (21, 40)), (dt.time(9, 15), (9, 15)), (None, (8, 30)), ("", (8, 30))):
            with self.subTest(brut=brut):
                self.assertEqual(P.heure(dict(point_matin_heure=brut)), dt.time(*attendue))
        self.assertEqual((P.heure(None), P.heure({})), (P.HEURE_DEFAUT,) * 2)
        with self.assertLogs("point_matin", "WARNING") as journal:
            for _ in range(3):
                self.assertEqual(P.heure(dict(point_matin_heure="25:00")), P.HEURE_DEFAUT)
        self.assertEqual(len(journal.output), 1)
        self.assertEqual([P.actif(c) for c in (None, {}, dict(point_matin=True), dict(point_matin=False), dict(point_matin="non"))],
                         [True, True, True, False, False])

    async def test_boucle_survit_aux_erreurs_et_s_arrete(self):
        self.alerte()
        heures = iter([self.instant(8, 29), self.instant(8, 30), self.instant(8, 31)])
        pauses, racines = [], iter([OSError("disque"), None, None, None, None])

        def racine():
            if isinstance(erreur := next(racines), Exception):
                raise erreur
            return self.root

        async def dormir(secondes):
            pauses.append(secondes)
            if len(pauses) == 4:
                (self.root / "STOP").touch()

        await asyncio.wait_for(P.boucle(racine, lambda: {}, self.envoi, horloge=lambda: next(heures), dormir=dormir), 20)
        self.assertEqual((pauses, len(self.envoi.recus)), ([60] * 4, 1))

    async def test_une_seule_tache_par_client_connecte(self):
        async def attendre(*_):
            await asyncio.sleep(3600)

        client = NS(is_ready=lambda: True)
        with mock.patch.object(P, "boucle", attendre):
            self.assertIsNone(P.demarrer(NS(is_ready=lambda: False), 42, self.root, {}))
            self.assertIsNone(P.demarrer(mock.MagicMock(), 42, self.root, {}))
            self.assertIsNone(P.demarrer(client, 42, self.root, dict(point_matin=False)))
            tache = P.demarrer(client, 42, self.root, lambda: {})
            self.addCleanup(tache.cancel)
            self.assertIs(P.demarrer(client, 42, self.root, lambda: {}), tache)

    async def test_message_prive_au_seul_proprietaire(self):
        self.alerte()
        atelier = RR.resume_atelier(self.root, maintenant=self.instant(8, 30))
        salon = NS(send=mock.AsyncMock())

        def client(ident):
            return NS(fetch_user=mock.AsyncMock(return_value=NS(id=ident, create_dm=mock.AsyncMock(return_value=salon))))

        coupe = NS(fetch_user=mock.AsyncMock(side_effect=ConnectionError))
        with mock.patch.dict(os.environ):
            os.environ.pop("DISCORD_OWNER_ID", None)
            for faux, owner in ((client(7), 42), (client(42), None), (coupe, 42)):
                with self.assertRaises(P.NonEnvoye):
                    await P.expediteur(faux, owner, {})(atelier)
            salon.send.assert_not_awaited()
            await P.expediteur(client(42), lambda: 42, lambda: dict(proprietaire_id=0))(atelier)
        options = salon.send.await_args.kwargs
        self.assertEqual(options["allowed_mentions"].to_dict(), {"parse": []})
        texte = json.dumps(options["embed"].to_dict(), ensure_ascii=False)
        self.assertIn("Point atelier du matin", texte)
        self.assertNotIn("SECRET", texte)


class Api(qc.Requetes, Base):
    def test_commandes_en_cours(self):
        ident, = self.commande_de(1)
        code, r = self.req("GET", EN_COURS)
        self.assertEqual((code, r["ok"], r["aujourdhui"], r["colis"][0]["telephones"][0]["id"]), (200, True, il_y_a(0), ident))
        self.assertEqual([m["cle"] for m in r["motifs"]], [CASSEE, MANQUANTE])
        self.assertIn("script-src 'self';", self.csp)
        self.assertEqual(self.req("GET", EN_COURS, Host="ailleurs.example")[0], 403)
        self.assertEqual(self.req("POST", EN_COURS, {"a": 1})[0], 404)

    def test_recevoir_tous_les_codes(self):
        self.commande_de(1)
        corps, avant = self.reception(), self.contenu()
        self.interdit(RECEVOIR, corps)
        for code, faux in ((400, "[]"), (400, {**corps, "version": "1"}), (409, {**corps, "empreinte": "x"}), (404, {**corps, "cle": "x"})):
            with self.subTest(code=code):
                self.assertEqual(self.req("POST", RECEVOIR, faux)[0], code)
        self.assertEqual(self.req("GET", RECEVOIR)[0], 404)
        self.assertEqual(self.contenu(), avant, "un refus n'écrit rien")
        reponses = [self.req("POST", RECEVOIR, corps) for _ in range(2)]
        self.assertEqual([(code, r["deja"]) for code, r in reponses], [(200, False), (200, True)])


class Interface(cp.Interface):
    def test_rien_d_injecte(self):
        for nom in ("chargerColis", "pieceColis", "carteColis", "renderColis", "recevoirColis", "rendreNego", "renderReparation"):
            for interdit in ("innerHTML", "outerHTML", "insertAdjacentHTML", "setAttribute('on", "eval("):
                with self.subTest(nom=nom, interdit=interdit):
                    self.assertNotIn(interdit, self.fonction(nom))
        self.assertEqual(re.findall(r"<[^>]*\son[a-z]+\s*=", self.html), [])
        self.assertEqual(re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", self.html), [])

    def test_identifiants_presents_une_fois(self):
        self.assertEqual(self.html.count('id="at-colis"'), 1)
        self.assertIn("$('at-colis')", self.js)

    def test_routes_et_cles_reprises_du_serveur(self):
        self.assertIn("api/reparations" + EN_COURS, self.js)
        self.assertIn("api/reparations" + RECEVOIR, self.js)
        self.assertIn("chargerColis()", self.fonction("loadReparation"))
        for cle in ("source_pieces_libelle", "detail_cout_pieces", "port_pieces_max_cts"):
            self.assertIn("x." + cle, self.js)

    def test_negocier_n_oublie_aucune_panne(self):
        table = dict(re.findall(r"(\w+): '(\w+)'", re.search(r"const NEGO_PANNES = \{(.*?)\};", self.js).group(1)))
        self.assertLessEqual(set(table), set(R.LIBELLES_PANNES))
        self.assertEqual(N._normaliser_pannes_explicites(list(table.values())), [p for p in D.PANNES_CANONIQUES if p != "chassis"])
        for panne, piece in couts_reparation._DEFAUT_PIECE.items():
            self.assertEqual(table[panne], piece)
        self.assertIn("pannes.every(Boolean)", self.fonction("demandeNegoReparation"))


if __name__ == "__main__":
    unittest.main()
