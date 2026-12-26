"""Commande passée en un clic, point atelier du matin, grille fixe contre coût réel."""
import json
import random
import re
import sqlite3
import sys
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for dossier in (ROOT, ROOT / "tests"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

import atelier_crm as A
import crm
import fournisseurs_pieces as F
import rapport_nuit
import recap_reparation as RR
import stock_pieces
import test_panier_garanties as pg

qc, il_y_a = pg.qc, pg.il_y_a
JOUR = 86400
ROUTE = "/fournisseurs/panier/commander"
SHA = re.compile(r"[0-9a-f]{64}")


class Base(pg.Base):
    def demande(self, nom="Mobilax", **query):
        """Ce que le tableau enverrait pour ce panier."""
        p = self.panier(**query)
        x = next(x for x in p["paniers"] if x["nom"] == nom)
        return dict(fournisseur=x["cle"], mode=p["mode"], choix=",".join(map(str, p["choix"])),
                    empreinte=x["empreinte"], telephones=x["telephones"])

    def commander(self, corps=None, **options):
        return F.commander(self.root, corps or self.demande(), **options)

    def alertes(self):
        """Alertes du CRM, vérifiées identiques à celles de Discord."""
        vues = A.payload_atelier(self.root)["alertes"]
        self.assertEqual(RR.resume_atelier(self.root)["alertes"], vues)
        return vues

    def vieillir(self, ident, secondes):
        self.sql("UPDATE inventaire SET created_at=?, etape_at=NULL WHERE id=?", (time.time() - secondes, ident))


class Migration(Base):
    def preparer(self, *ordres):
        with closing(sqlite3.connect(self.root / "crm.sqlite")) as db, db:
            for ordre in ordres:
                db.execute(ordre)

    def colonnes(self):
        return [ligne[1] for ligne in self.sql("PRAGMA table_info(pieces_posees)")]

    def test_colonnes_ajoutees_vides_et_dans_le_meme_ordre(self):
        self.preparer(crm.SCHEMA["inventaire"], qc.ANCIEN_CARNET, qc.Migration.DEAL,
                      "INSERT INTO pieces_posees VALUES(3,7,'ecran','occasion','Mobilax',5000,'n','2026-01-02',9)")
        p = self.tel(7)["pieces"][0]
        self.assertEqual((p["cout_cts"], p["port_cts"], p["commande"]), (5000, None, None))
        migrees = self.colonnes()
        self.assertEqual(migrees[-3:], ["port_cts", "commande", "recue_at"])
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute(crm.SCHEMA["pieces_posees"])
            self.assertEqual([x[1] for x in db.execute("PRAGMA table_info(pieces_posees)")], migrees)

    def test_ouvertures_simultanees(self):
        self.preparer(crm.SCHEMA["inventaire"], qc.ANCIEN_CARNET, qc.Migration.DEAL)
        self.assertEqual(pg.simultanes(lambda: F.payload_fournisseurs(self.root)), [200] * 6)


class Port(unittest.TestCase):
    def test_exemples(self):
        for port, prix, parts in (
            (590, [5490, 2000, 2000], [341, 125, 124]),
            (1, [100, 100, 100], [1, 0, 0]),
            (100, [1, 1, 1], [34, 33, 33]),
            (0, [5490, 2000], [0, 0]),
            (590, [5490], [590]),
            (591, [0, 0], [296, 295]),  # pièces gratuites : parts égales, reste au premier
            (590, [0, 100], [0, 590]),
            (590, [], []),
        ):
            with self.subTest(port=port, prix=prix):
                self.assertEqual(F.repartir_port(port, prix), parts)

    def test_somme_exacte_et_moins_d_un_centime_d_ecart(self):
        alea = random.Random(5)
        for essai in range(500):
            port = alea.randrange(3000)
            prix = [alea.choice((0, alea.randrange(1, 20000))) for _ in range(alea.randint(1, 12))]
            parts = F.repartir_port(port, prix)
            with self.subTest(essai=essai):
                self.assertEqual(sum(parts), port)
                self.assertTrue(all(type(p) is int and p >= 0 for p in parts))
                poids = prix if sum(prix) else [1] * len(prix)
                self.assertTrue(all(abs(p * sum(poids) - port * x) < sum(poids) for p, x in zip(parts, poids)))
                self.assertEqual(F.repartir_port(port, prix), parts)


class Attribution(Base):
    def test_le_stock_sert_les_besoins_sans_deal_puis_les_plus_anciens(self):
        stock_pieces.enregistrer_mouvement(
            dict(type="entree", modele="iPhone 12", piece="batterie", quantite=2, prix_unitaire=10), root=self.root)
        besoins = [dict(modele="iPhone 12", piece="batterie", telephone=t) for t in (9, None, 4, 7)]
        ligne = stock_pieces.liste_pieces_a_commander(besoins, root=self.root)["lignes"][0]
        self.assertEqual((ligne["besoin"], ligne["a_commander"], ligne["telephones"], ligne["sans_telephone"]), (4, 2, [7, 9], 0))

    def test_couples_sans_telephone(self):
        ligne = stock_pieces.liste_pieces_a_commander([("iPhone 12", "batterie")] * 2, root=self.root)["lignes"][0]
        self.assertEqual((ligne["a_commander"], ligne["telephones"], ligne["sans_telephone"]), (2, [], 2))


class Commande(Base):
    def test_pieces_port_garantie_et_etape(self):
        a, b = self.deal(titre="iPhone 12 écran cassé batterie HS"), self.deal(titre="iPhone 12 batterie HS", statut="en_transit")
        self.tarif(fournisseur="  mobilax ", prix_cts=5490), self.tarif(type="batterie", qualite="neuve_origine", prix_cts=2000)
        self.fiche(port=590, franco=20000, garantie=90)
        r = self.commander()
        self.assertEqual((r["ok"], r["deja"], r["fournisseur"], r["nb_pieces"], r["telephones"]), (True, False, "Mobilax", 3, [a, b]))
        self.assertEqual((r["pieces_cts"], r["port_cts"], r["total_cts"]), (9490, 590, 10080))
        self.assertRegex(r["commande"], SHA)
        self.assertEqual(
            self.sql("SELECT deal_id,type,etat,fournisseur,cout_cts,port_cts,note,date,garantie_jours,recue_le,commande"
                     " FROM pieces_posees ORDER BY id"),
            [(a, "batterie", "neuve_origine", "Mobilax", 2125, 125, "Batterie", il_y_a(0), 90, None, r["commande"]),
             (a, "ecran", "neuve_compatible", "Mobilax", 5831, 341, "Écran OLED", il_y_a(0), 90, None, r["commande"]),
             (b, "batterie", "neuve_origine", "Mobilax", 2124, 124, "Batterie", il_y_a(0), 90, None, r["commande"])])
        self.assertEqual(
            self.sql("SELECT id,statut,etape,cout_reparation_cts,cout_estime_cts,version FROM inventaire ORDER BY id"),
            [(a, "recu", "piece_commandee", 7956, 6400, 1), (b, "en_transit", "piece_commandee", 2124, 6400, 1)])
        self.assertEqual(self.tel(a)["jours"], 0)
        self.assertEqual(self.panier()["nb_pieces"], 0)

    def test_franco_atteint_et_port_inconnu(self):
        self.deal()
        self.tarif(prix_cts=5490)
        self.commander()
        self.deal()
        self.fiche(port=590, franco=5490)
        self.commander()
        self.assertEqual(self.sql("SELECT cout_cts,port_cts,garantie_jours FROM pieces_posees ORDER BY id"),
                         [(5490, None, None), (5490, 0, None)])

    def test_pieces_gratuites_port_a_parts_egales(self):
        self.deal(), self.deal()
        self.tarif(prix_cts=0), self.fiche(port=591)
        self.assertEqual(self.panier()["paniers"][0]["total_cts"], 591)
        self.assertEqual(self.commander()["total_cts"], 591)
        self.assertEqual(self.sql("SELECT cout_cts,port_cts FROM pieces_posees ORDER BY id"), [(296, 296), (295, 295)])

    def test_incell_choisi_garde_son_nom_en_note(self):
        self.deal()
        incell = self.tarif(type="ecran_incell", prix_cts=2000)
        self.commander(self.demande(choix=str(incell["id"])))
        self.assertEqual(self.sql("SELECT type,note FROM pieces_posees"), [("ecran", "Écran Incell")])

    def test_stock_partiel_les_derniers_achetes_attendent_la_commande(self):
        a, b, c = (self.deal() for _ in range(3))
        stock_pieces.enregistrer_mouvement(
            dict(type="entree", modele="iPhone 12", piece="ecran_oled", quantite=1, prix_unitaire=50), root=self.root)
        self.tarif()
        self.assertEqual(self.commander()["telephones"], [b, c])
        self.assertEqual([self.tel(i)["etape"] for i in (a, b, c)], ["achete", "piece_commandee", "piece_commandee"])
        self.assertEqual(self.panier()["nb_pieces"], 0)

    def test_remplacante_sans_reculer_l_etape(self):
        ident = self.deal(statut="en_reparation")
        self.sav(ident, self.achat(ident), "defectueuse", panne_motif="ecran_noir")
        self.tarif()
        avant = self.tel(ident)
        self.commander()
        t = self.tel(ident)
        self.assertEqual((t["etape"], t["depuis"], len(t["pieces"])), ("en_reparation", avant["depuis"], 2))
        # La remplaçante est en route : elle ne compte pas encore dans la fiabilité du fournisseur.
        self.assertEqual(self.stats()["nb_pieces"], 1)

    def test_deja_a_l_etape_garde_sa_date(self):
        ident = self.deal(titre="iPhone 12 écran cassé batterie HS")
        self.tarif(fournisseur="A", prix_cts=5000), self.tarif(fournisseur="B", type="batterie", prix_cts=2000)
        self.commander(self.demande("A"), maintenant=time.time() - 3 * JOUR)
        depuis = self.tel(ident)["depuis"]
        self.commander(self.demande("B"))
        self.assertEqual((self.tel(ident)["etape"], self.tel(ident)["depuis"]), ("piece_commandee", depuis))

    def test_controle_sans_deal_bloque_avec_la_raison(self):
        self.deal()
        self.controle(999, echecs=("ecran_tactile",))
        self.tarif()
        p = self.panier()["paniers"][0]
        self.assertEqual((p["nb_pieces"], p["nb_sans_telephone"], len(p["telephones"])), (2, 1, 1))
        self.assertIn("aucun téléphone", self.refus(400, self.commander))

    def test_prix_du_client_ignores(self):
        self.deal(), self.tarif(prix_cts=5490), self.fiche(port=590)
        faux = dict(prix_cts=1, port_cts=0, total_cts=1, lignes=[dict(prix_cts=1)])
        self.assertEqual(self.commander({**self.demande(), **faux})["total_cts"], 6080)

    def test_remboursement_hors_port_par_defaut_plafonne_au_cout_livre(self):
        ident = self.deal()
        self.tarif(prix_cts=5490), self.fiche(port=590, garantie=90)
        self.commander()
        p = self.tel(ident)["pieces"][0]["id"]
        self.sav(ident, p, "defectueuse", panne_motif="ecran_noir")
        self.assertEqual(A.payload_atelier(self.root)["remboursable_cts"], 5490)
        self.assertEqual(self.sav(ident, p, "remboursee")["pieces"][0]["rembourse_cts"], 5490)
        self.assertEqual(self.sav(ident, p, "remboursee", rembourse_cts=6080)["pieces_cts"], 0)
        self.refus(400, self.sav, ident, p, "remboursee", rembourse_cts=6081)


class Concurrence(Base):
    def setUp(self):
        super().setUp()
        self.a, self.b = self.deal(), self.deal()
        self.t = self.tarif()
        self.f = self.fiche(port=590)

    def marque(self, x):
        return {c: x[c] for c in ("id", "version", "empreinte")}

    def changements(self):
        return dict(
            telephone=lambda: self.qc(self.b, dict(charge=True)),
            tarif=lambda: F.enregistrer(self.root, dict(
                self.marque(self.t), modele="iPhone 12", type="ecran_oled", qualite="neuve_compatible",
                fournisseur="Mobilax", prix_cts=5491, delai_jours=3)),
            fiche=lambda: self.fiche(port=590, garantie=30, **self.marque(self.f)),
        )

    def test_changement_avant_la_commande(self):
        for nom in ("telephone", "tarif", "fiche"):
            with self.subTest(nom=nom):
                corps = self.demande()
                self.changements()[nom]()
                self.refus(409, self.commander, corps)
        self.assertEqual(self.sql("SELECT count(*) FROM pieces_posees"), [(0,)])

    def test_changement_entre_le_calcul_et_le_verrou(self):
        """Le panier recalculé est encore l'ancien : seul le contrôle sous verrou peut refuser."""
        for nom in ("telephone", "tarif", "fiche"):
            with self.subTest(nom=nom):
                corps, ancien = self.demande(), self.panier()
                self.changements()[nom]()
                with mock.patch.object(F, "payload_panier", return_value=ancien):
                    self.refus(409, self.commander, corps)

    def test_erreur_en_cours_d_ecriture_annule_tout(self):
        corps, avant, appels = self.demande(), self.contenu(), []
        vrai = crm.ecrire_deal

        def casse(*args):
            appels.append(args)
            if len(appels) == 2:
                raise sqlite3.OperationalError("disque plein")
            return vrai(*args)

        with mock.patch.object(crm, "ecrire_deal", casse), self.assertRaises(sqlite3.OperationalError):
            self.commander(corps)
        self.assertEqual((len(appels), self.contenu()), (2, avant))
        self.assertFalse(self.commander(corps)["deja"])

    def test_telephones_manquants_ou_en_trop(self):
        corps = self.demande()
        self.refus(409, self.commander, {**corps, "telephones": corps["telephones"][:1]})
        self.refus(409, self.commander, {**corps, "telephones": corps["telephones"] + [dict(id=99, version=0, empreinte="x")]})
        self.refus(409, self.commander, {**corps, "fournisseur": "ailleurs"})
        self.refus(409, self.commander, {**corps, "empreinte": "x"})

    def test_double_clic(self):
        corps = self.demande()
        un, avant = self.commander(corps), self.contenu()
        deux = self.commander(corps)
        self.assertEqual((un["deja"], deux["deja"]), (False, True))
        self.assertEqual({**un, "deja": True}, deux)
        self.assertEqual(self.contenu(), avant)

    def test_six_envois_simultanes_une_seule_commande(self):
        corps = self.demande()
        self.assertEqual(pg.simultanes(lambda: self.commander(corps)), [200] * 6)
        self.assertEqual(self.sql("SELECT count(*),count(DISTINCT commande),sum(port_cts) FROM pieces_posees"), [(2, 1, 590)])
        self.assertEqual(self.sql("SELECT version FROM inventaire"), [(1,), (1,)])

    def test_deux_fournisseurs_pour_le_meme_telephone(self):
        c = self.deal(titre="iPhone 13 écran cassé batterie HS")
        self.tarif(modele="iPhone 13", fournisseur="A"), self.tarif(modele="iPhone 13", type="batterie", fournisseur="B")
        a, b = self.demande("A"), self.demande("B")
        self.commander(a)
        self.refus(409, self.commander, b)
        self.assertEqual(self.commander(self.demande("B"))["telephones"], [c])

    def test_annulee_puis_renvoyee(self):
        corps = self.demande()
        self.commander(corps)
        for ident in (self.a, self.b):
            A.retirer_piece(self.root, self.corps(ident, piece_id=self.tel(ident)["pieces"][0]["id"]))
        self.refus(409, self.commander, corps)

    def test_saisies_refusees(self):
        corps, tel = self.demande(), self.demande()["telephones"][0]
        for faux in (
            dict(fournisseur=""), dict(fournisseur=None), dict(fournisseur=1), dict(empreinte=None), dict(empreinte=""),
            dict(mode="gratuit"), dict(mode=["prix"]), dict(choix="x"), dict(choix=[1]),
            dict(telephones=None), dict(telephones=[]), dict(telephones=[1]), dict(telephones=[tel, tel]),
            dict(telephones=[{**tel, "version": True}]), dict(telephones=[{**tel, "version": "0"}]),
            dict(telephones=[{**tel, "empreinte": None}]), dict(telephones=[{**tel, "id": "1"}]), dict(telephones=[tel] * 201),
        ):
            with self.subTest(faux=str(faux)[:60]):
                self.refus(400, self.commander, {**corps, **faux})


class Fuites(Base):
    def test_annonce_sans_la_commande_ni_piece_non_recue(self):
        ident = self.deal(titre="iPhone 12 128 Go écran cassé", notes="SECRET-NOTE", vendeur="SECRET-VENDEUR")
        self.tarif(fournisseur="SECRET-GROSSISTE", prix_cts=5490), self.fiche("SECRET-GROSSISTE", port=587, garantie=77)
        commande = self.commander(self.demande("SECRET-GROSSISTE"))["commande"]
        self.etape(ident, "teste")

        def publie():
            a = A.annonce(self.root, str(ident))
            texte = json.dumps([a["vinted"], a["leboncoin"]], ensure_ascii=False).casefold()
            for prive in ("secret", commande, "commande", "587", "5,87", "77", "garantie", "colis", "écran oled"):
                self.assertNotIn(prive, texte)
            return a, texte

        a, texte = publie()
        for absent in ("écran neuf", "pièces remplacées", "réparé"):
            self.assertNotIn(absent, texte)
        self.assertTrue(any("pas encore reçue" in x for x in a["a_confirmer"]))
        self.assertNotIn("pièces remplacées (carnet vide)", a["a_confirmer"])
        self.recue(ident, self.tel(ident)["pieces"][0]["id"])
        a, texte = publie()
        self.assertIn("écran neuf", texte)
        self.assertIn("- écran : pièce neuve compatible", texte)
        self.assertFalse(any("pas encore reçue" in x for x in a["a_confirmer"]))

    def test_panier_et_alertes_sans_note(self):
        ident = self.deal(notes="SECRET-NOTE", vendeur="SECRET-VENDEUR")
        self.tarif()
        self.assertNotIn("SECRET", json.dumps(self.panier()))
        self.sav(ident, self.achat(ident, note="SECRET-PIECE"), "rma_envoye", panne_motif="tactile_hs")
        alertes = json.dumps(self.alertes(), ensure_ascii=False)
        for prive in ("SECRET", "tactile_hs", A.MOTIFS_PANNE["tactile_hs"]):
            self.assertNotIn(prive, alertes)

    def test_controle_fait_avant_l_arrivee_a_revoir(self):
        ident, maintenant = self.deal(), time.time()
        self.tarif()
        self.commander(maintenant=maintenant - 5 * JOUR)
        etat = lambda: self.tel(ident)["qc"]["points"]["tactile"]["etat"]
        self.qc(ident, dict(tactile=True), maintenant=maintenant - 3 * JOUR)
        self.assertEqual(etat(), "valide")
        self.recue(ident, self.tel(ident)["pieces"][0]["id"])
        self.assertEqual(etat(), "a_revoir")
        self.qc(ident, dict(tactile=True))
        self.assertEqual(etat(), "valide")


class Alertes(Base):
    def test_rien_a_signaler(self):
        self.deal()
        self.assertEqual(self.alertes(), dict(bloques=[], colis=[], garanties=[], remboursements=[], nb=0,
                                              garanties_cts=0, remboursements_cts=0))

    def test_bloques_apres_sept_jours_les_plus_anciens_d_abord(self):
        a, b, c, d = self.deal(), self.deal(), self.deal(), self.deal(statut="en_vente")
        for ident, age in ((a, 7 * JOUR - 60), (b, 7 * JOUR + 60), (c, 12 * JOUR), (d, 30 * JOUR)):
            self.vieillir(ident, age)
        self.assertEqual([(x["id"], x["jours"]) for x in self.alertes()["bloques"]], [(c, 12), (b, 7)])
        # Corriger une note ne débloque rien : c'est l'étape qui compte.
        crm.modifier_inventaire(self.root, c, dict(notes="vu"))
        self.assertEqual(len(self.alertes()["bloques"]), 2)

    def test_colis_delai_annonce_puis_reel(self):
        a, b = self.deal(), self.deal()
        self.achat(a, date=il_y_a(3)), self.achat(b, date=il_y_a(4))
        self.assertEqual(self.alertes()["colis"], [], "délai inconnu : pas d'alerte")
        self.tarif(delai_jours=3)
        colis = self.alertes()["colis"]
        self.assertEqual([(c["fournisseur"], c["jours"], c["delai_jours"], c["delai_observe"], c["telephones"][0]["id"]) for c in colis],
                         [("Mobilax", 4, 3, False, b)])
        vendu = self.deal(titre="iPhone 11", statut="vendu")
        p = self.achat(vendu, date=il_y_a(20))
        self.recue(vendu, p, date=il_y_a(18))
        self.assertEqual([(c["jours"], c["delai_jours"], c["delai_observe"]) for c in self.alertes()["colis"]], [(4, 2.0, True), (3, 2.0, True)])
        self.recue(vendu, p, date=il_y_a(10))
        self.assertEqual(self.alertes()["colis"], [])

    def test_une_commande_un_colis_jusqu_a_reception(self):
        a, b = self.deal(), self.deal()
        self.tarif(delai_jours=3)
        self.commander(maintenant=time.time() - 6 * JOUR)
        colis = self.alertes()["colis"]
        self.assertEqual([(c["nb_pieces"], [t["id"] for t in c["telephones"]]) for c in colis], [(2, [a, b])])
        self.recue(a, self.tel(a)["pieces"][0]["id"], date=il_y_a(0))
        self.recue(b, self.tel(b)["pieces"][0]["id"], date=il_y_a(0))
        self.assertEqual(self.alertes()["colis"], [])

    def test_ancien_carnet_et_telephones_avances_silencieux(self):
        self.tarif(delai_jours=3)
        for statut in ("en_reparation", "en_vente", "vendu"):
            self.achat(self.deal(statut=statut), date=il_y_a(60))
        self.assertEqual(self.alertes()["colis"], [])

    def test_remplacante_en_retard_pendant_la_reparation(self):
        ident = self.deal(statut="en_reparation")
        self.vieillir(ident, 20 * JOUR)
        self.sav(ident, self.achat(ident), "defectueuse", panne_motif="ecran_noir")
        self.tarif(delai_jours=3)
        self.commander(maintenant=time.time() - 6 * JOUR)
        self.assertEqual([c["nb_pieces"] for c in self.alertes()["colis"]], [1])

    def test_garanties_de_zero_a_sept_jours(self):
        idents = {}
        for reste in (-1, 0, 7, 8):
            ident = self.deal(statut="vendu", prix_revente_reel_cts=20000)
            self.sav(ident, self.achat(ident, garantie_jours=20 + reste), "defectueuse", panne_motif="ecran_noir")
            idents[reste] = ident
        saine = self.deal()
        self.achat(saine, garantie_jours=21)
        r = self.alertes()
        self.assertEqual([(g["id"], g["garantie_restante"], g["montant_cts"]) for g in r["garanties"]], [(idents[0], 0, 5000), (idents[7], 7, 5000)])
        self.assertEqual((r["garanties_cts"], r["remboursements"]), (10000, []))

    def test_remboursements_attendus_hors_port_vendus_compris(self):
        a = self.deal()
        self.tarif(prix_cts=5490), self.fiche(port=590)
        self.commander()
        self.sav(a, self.tel(a)["pieces"][0]["id"], "rma_envoye", panne_motif="ecran_noir")
        b = self.deal(statut="vendu", prix_revente_reel_cts=20000)
        p = self.achat(b, cout=3000)
        self.sav(b, p, "rma_envoye", panne_motif="ecran_noir", panne_le=il_y_a(5))
        r = self.alertes()
        self.assertEqual([(x["id"], x["montant_cts"]) for x in r["remboursements"]], [(b, 3000), (a, 5490)])
        self.assertEqual((r["remboursements_cts"], type(r["remboursements_cts"])), (8490, int))
        self.sav(b, p, "remboursee")
        self.assertEqual(self.alertes()["remboursements_cts"], 5490)

    def test_bases_anciennes_ou_absentes_sans_rien_ecrire(self):
        r = RR.resume_atelier(self.root)
        self.assertEqual((r["disponible"], r["alertes"], list(self.root.iterdir())), (False, None, []))
        with closing(sqlite3.connect(self.root / "crm.sqlite")) as db, db:
            db.execute(qc.socle.ANCIEN_INVENTAIRE)
            db.execute(qc.Migration.DEAL)
        for ordre in (None, qc.ANCIEN_CARNET):
            if ordre:
                self.sql(ordre)
                self.sql("INSERT INTO pieces_posees VALUES(3,7,'ecran','occasion','Mobilax',5000,'n','2026-01-02',9)")
            octets = (self.root / "crm.sqlite").read_bytes()
            r = RR.resume_atelier(self.root)
            self.assertEqual([x["id"] for x in r["alertes"]["bloques"]], [7])
            self.assertEqual((r["alertes"]["nb"], r["dormants"]), (1, r["alertes"]["bloques"]))
            self.assertEqual((self.root / "crm.sqlite").read_bytes(), octets)


class Discord(Base):
    def quatre_alertes(self, nombre=1, titre="iPhone 12 écran cassé"):
        """Colis, garanties et remboursements partagent des téléphones bloqués."""
        self.tarif(delai_jours=3)
        for _ in range(nombre):
            for etat in (None, "defectueuse", "rma_envoye"):
                ident = self.deal(titre=titre)
                p = self.achat(ident, garantie_jours=25)
                if etat:
                    self.sav(ident, p, etat, panne_motif="ecran_noir")
                self.vieillir(ident, 9 * JOUR)

    def verifier(self, texte):
        self.assertLessEqual(len(texte), 1024)
        for attendu in ("⚠️", "plus de 7 jours", "en retard", "garantie(s) à faire jouer", "remboursement(s) attendu(s)"):
            self.assertIn(attendu, texte)

    def test_rapport_de_nuit_bilan_et_reparation(self):
        self.quatre_alertes()
        bilan = rapport_nuit.generer_bilan(heures=12, root=self.root, cfg={"dry_run": True})
        self.assertEqual({c: len(bilan["atelier"]["alertes"][c]) for c in ("bloques", "colis", "garanties", "remboursements")},
                         dict(bloques=3, colis=1, garanties=1, remboursements=1))
        json.dumps(bilan)
        for carte in (rapport_nuit.formater_bilan_discord(bilan), RR.embed_reparation(RR.lignes_recap(self.root))):
            texte = next(c.value for c in carte.fields if c.name == "🧰 Atelier")
            self.verifier(texte)
            self.assertIn("1 colis en retard : Mobilax (20 j, annoncé 3 j)", texte)
            self.assertIn("50,00 €", texte)
            self.assertLessEqual(len(carte), 6000)

    def test_titres_pieges_et_longs(self):
        self.quatre_alertes(nombre=5, titre="iPhone 12 *gras* [x](https://x.test) " + "*_" * 60)
        texte = RR.texte_atelier(RR.resume_atelier(self.root))
        self.verifier(texte)
        self.assertIn("\\*gras\\*", texte)
        self.assertNotIn("](", texte)

    def test_calme_et_lecture_impossible(self):
        self.deal()
        texte = RR.texte_atelier(RR.resume_atelier(self.root))
        self.assertIn("Aucun appareil en atelier depuis plus de 7 jours.", texte)
        self.assertNotIn("📦", texte)
        with mock.patch.object(RR, "alertes_atelier", side_effect=RuntimeError):
            self.assertIn("lecture impossible", RR.texte_atelier(RR.resume_atelier(self.root)))


class Comparatif(Base):
    def lignes(self):
        return F.payload_comparatif(self.root)["lignes"]

    def test_calcul_du_cout_reel(self):
        bilan = lambda nb, paye, perte: dict(nb_pieces=nb, paye_cts=paye, perte_cts=perte)
        for b, attendu in (
            (None, (5490, False)),
            (bilan(4, 20000, 5000), (5490, False)),
            (bilan(5, 25000, 0), (5490, True)),
            (bilan(5, 25000, 5000), (6863, True)),  # 6862,5 : au centime supérieur
            (bilan(5, 25000, 25000), (None, True)),
        ):
            with self.subTest(b=b):
                self.assertEqual(F._cout_reel(5490, b), attendu)

    def test_seuil_de_cinq_pour_cent(self):
        for reel, verdict in ((6719, "proche"), (6720, "plus_cher"), (6081, "proche"), (6080, "moins_cher"), (6400, "proche")):
            with self.subTest(reel=reel):
                self.assertEqual(F._verdict(reel - 6400, 6400), verdict)

    def test_pannes_comptees_seulement_si_non_remboursees(self):
        self.tarif(prix_cts=5490), self.fiche(port=590)
        ident = self.deal(statut="en_reparation")
        pieces = [self.achat(ident) for _ in range(4)]
        self.sav(ident, pieces[0], "defectueuse", panne_motif="ecran_noir")
        l = self.lignes()[0]
        self.assertEqual((l["grille_cts"], l["cout_reel_cts"], l["fiabilite_connue"], l["verdict"], l["ecart_cts"], l["ecart_pct"]),
                         (6400, 5490, False, "moins_cher", -910, -14.2))
        self.achat(ident)
        l = self.lignes()[0]
        self.assertEqual((l["cout_reel_cts"], l["fiabilite_connue"], l["nb_pannes"], l["nb_pieces"], l["verdict"], l["ecart_cts"], l["ecart_pct"]),
                         (6863, True, 1, 5, "plus_cher", 463, 7.2))
        self.assertEqual(l["port_seul_cts"], 590)
        self.sav(ident, pieces[0], "remboursee")
        self.assertEqual(self.lignes()[0]["cout_reel_cts"], 5490)

    def test_seules_les_pieces_comparables(self):
        self.tarif(type="ecran_incell", prix_cts=2000), self.tarif(type="chassis", prix_cts=3000)
        self.tarif(modele="iPhone 11", type="ecran_oled", prix_cts=7000)
        self.tarif(modele="iPhone 11", type="ecran_incell", prix_cts=1500)
        r = F.payload_comparatif(self.root)
        self.assertEqual([(l["modele"], l["type"], l["grille_cts"]) for l in r["lignes"]], [("iPhone 11", "ecran_incell", 4500)])
        self.assertEqual(r["nb_non_comparables"], 3)

    def test_moins_cher_retenu_et_risques_en_tete(self):
        self.tarif(fournisseur="A", prix_cts=5000), self.tarif(fournisseur="B", prix_cts=4500)
        self.tarif(type="batterie", prix_cts=2800), self.tarif(type="camera", prix_cts=6000)
        avant = self.contenu()
        r = F.payload_comparatif(self.root)
        self.assertEqual([(l["type"], l["fournisseur"], l["nb_tarifs"], l["verdict"]) for l in r["lignes"]],
                         [("camera", "Mobilax", 1, "plus_cher"), ("ecran_oled", "B", 2, "moins_cher"), ("batterie", "Mobilax", 1, "proche")])
        self.assertEqual((r["nb_plus_chers"], r["nb_moins_chers"]), (1, 1))
        self.assertEqual(self.contenu(), avant)
        self.assertTrue(all(type(v) is int for l in r["lignes"] for c, v in l.items() if c.endswith("_cts")))


class Api(qc.Requetes, Base):
    def test_commander_tous_les_codes(self):
        ident = self.deal()
        self.tarif(fournisseur=pg.PIEGE), self.fiche(pg.PIEGE)
        corps = self.demande(pg.PIEGE)
        avant = self.contenu()
        self.interdit(ROUTE, corps)
        self.assertEqual(self.req("POST", ROUTE, {**corps, "telephones": []})[0], 400)
        self.assertEqual(self.req("POST", ROUTE, "[]")[0], 400)
        self.assertEqual(self.req("POST", ROUTE, {**corps, "empreinte": "x"})[0], 409)
        self.assertEqual(self.req("GET", ROUTE)[0], 404)
        self.assertEqual(self.contenu(), avant, "un refus n'écrit rien")
        reponses = [self.req("POST", ROUTE, corps) for _ in range(2)]
        self.assertEqual([(code, r["deja"], r["fournisseur"]) for code, r in reponses], [(200, False, pg.PIEGE), (200, True, pg.PIEGE)])
        self.assertEqual(self.sql("SELECT count(*) FROM pieces_posees"), [(1,)])
        code, r = self.req("GET", "/atelier")
        self.assertEqual((code, r["telephones"][0]["id"], r["telephones"][0]["etape"], r["alertes"]["nb"]), (200, ident, "piece_commandee", 0))

    def test_comparatif(self):
        self.tarif(fournisseur=pg.PIEGE)
        code, r = self.req("GET", "/fournisseurs/comparatif-grille")
        self.assertEqual((code, r["ok"], r["lignes"][0]["fournisseur"]), (200, True, pg.PIEGE))
        self.assertIn("script-src 'self';", self.csp)
        self.assertEqual(self.req("GET", "/fournisseurs/comparatif-grille", Host="ailleurs.example")[0], 403)
        self.assertEqual(self.req("POST", "/fournisseurs/comparatif-grille", {"a": 1})[0], 404)


class Interface(unittest.TestCase):
    def setUp(self):
        self.html = (ROOT / "tableau.html").read_text(encoding="utf-8")
        self.js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")

    def fonction(self, nom):
        return self.js.split(f"function {nom}(", 1)[1].split("\n}\n", 1)[0]

    def test_rien_d_injecte(self):
        for nom in ("commanderPanier", "cartePanier", "renderAlertes", "chargerGrille"):
            for interdit in ("innerHTML", "outerHTML", "insertAdjacentHTML", "setAttribute('on", "eval("):
                with self.subTest(nom=nom, interdit=interdit):
                    self.assertNotIn(interdit, self.fonction(nom))
        self.assertEqual(re.findall(r"<[^>]*\son[a-z]+\s*=", self.html), [])
        self.assertEqual(re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", self.html), [])

    def test_identifiants_presents_une_fois(self):
        for i in ("at-alertes", "at-cg-table", "at-cg-sub"):
            with self.subTest(i=i):
                self.assertEqual(self.html.count(f'id="{i}"'), 1)
                self.assertIn(f"$('{i}')", self.js)

    def test_routes_et_cles_reprises_du_serveur(self):
        self.assertIn("api/reparations" + ROUTE, self.js)
        self.assertIn("api/reparations/fournisseurs/comparatif-grille", self.js)
        tons = re.search(r"const TON_GRILLE = \{(.*?)\};", self.js).group(1)
        self.assertEqual(re.findall(r"(\w+):", tons), list(F.VERDICTS))
        for cle in ("bloques", "colis", "garanties", "remboursements"):
            self.assertIn("a." + cle, self.fonction("renderAlertes"))

    def test_aucun_prix_envoye_et_boutons_bloques_pendant_l_envoi(self):
        envoi = self.fonction("commanderPanier")
        self.assertNotIn("_cts:", envoi)
        self.assertIn("if (PN.envoi) return;", envoi)
        self.assertIn("b.disabled = true", envoi)


if __name__ == "__main__":
    unittest.main()
