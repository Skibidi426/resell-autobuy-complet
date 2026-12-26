"""Panier par fournisseur, garanties et SAV des pièces, modèle jamais tiré des notes."""
import itertools
import json
import random
import re
import sqlite3
import sys
import time
import unittest
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for dossier in (ROOT, ROOT / "tests"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

import atelier_crm as A
import crm
import fournisseurs_pieces as F
import recap_reparation
import reparation_crm
import test_qc_fournisseurs as qc

PIEGE = qc.PIEGE
simultanes = qc.simultanes
TABLES = ("inventaire", "pieces_posees", "qc_points", "tarifs_pieces", "fournisseurs")


def il_y_a(jours):
    return (date.today() - timedelta(days=jours)).isoformat()


class Base(qc.Base):
    def contenu(self):
        return [self.sql(f"SELECT * FROM {t} ORDER BY 1,2") for t in TABLES]

    def fiche(self, nom="Mobilax", port=590, franco=0, garantie=None, **champs):
        corps = dict(nom=nom, frais_port_cts=port, franco_cts=franco, garantie_jours=garantie)
        return F.enregistrer_fiche(self.root, {**corps, **champs})["fournisseur"]

    def sav(self, ident, piece_id, etat, **champs):
        corps = self.corps(ident, piece_id=piece_id, etat_sav=etat, **champs)
        return A.suivre_sav(self.root, corps)["telephone"]

    def achat(self, ident, cout=5000, **champs):
        """Pose une pièce Mobilax commandée il y a 20 jours et rend son identifiant."""
        champs = {**dict(fournisseur="Mobilax", date=il_y_a(20)), **champs}
        return self.piece(ident, cout, **champs)["pieces"][-1]["id"]

    def panier(self, **query):
        return F.payload_panier(self.root, query=query)

    def stats(self, nom="Mobilax"):
        cle = A.cle_fournisseur(nom)
        return next(f for f in F.payload_fournisseurs(self.root)["fournisseurs"] if f["cle"] == cle)


class Modele(Base):
    def test_le_titre_public_ne_reprend_pas_les_notes(self):
        ident = self.deal(titre="iPhone SE", notes="échangé contre iPhone 12 64 Go")
        self.etape(ident, "teste")
        a = A.annonce(self.root, str(ident))
        self.assertEqual(self.tel(ident)["modele"], "")
        self.assertIn("modèle exact", a["a_confirmer"])
        for site in ("vinted", "leboncoin"):
            self.assertNotIn("12", a[site]["titre"])
            self.assertNotIn("64 Go", a[site]["description"])

    def test_ddr5_en_note_ne_retire_pas_le_telephone(self):
        ident = self.deal(titre="iPhone SE", notes="payé avec la vente de la DDR5")
        self.assertEqual(self.tel(ident)["id"], ident)


class Migration(Base):
    def preparer(self, *ordres):
        with closing(sqlite3.connect(self.root / "crm.sqlite")) as db, db:
            for ordre in ordres:
                db.execute(ordre)

    # Carnet de pièces de la PR #91 : réception connue, ni garantie ni SAV.
    CARNET_91 = qc.ANCIEN_CARNET.replace("created_at REAL)", "created_at REAL, recue_le TEXT)")

    def test_base_de_la_pr_91(self):
        self.preparer(crm.SCHEMA["inventaire"], self.CARNET_91, crm.SCHEMA["tarifs_pieces"], qc.Migration.DEAL,
                      "INSERT INTO pieces_posees VALUES(3,7,'ecran','occasion','Mobilax',5000,'n','2026-01-02',9,'2026-01-05')",
                      "INSERT INTO tarifs_pieces VALUES(1,'iPhone 12','batterie','neuve_origine','Mobilax',2000,3,1,1,0)")
        deal, piece, tarif = (self.sql(f"SELECT * FROM {t}") for t in ("inventaire", "pieces_posees", "tarifs_pieces"))
        p = self.tel(7)["pieces"][0]
        self.assertEqual((p["etat_sav"], p["garantie_restante"], p["cout_net_cts"], p["remboursable"]), ("ok", None, 5000, False))
        self.assertEqual(self.sql("SELECT * FROM inventaire"), deal)
        self.assertEqual(self.sql("SELECT * FROM pieces_posees"), [piece[0] + (None,) * 8])
        self.assertEqual(self.sql("SELECT * FROM tarifs_pieces"), tarif)
        self.assertEqual(self.sql("SELECT count(*) FROM fournisseurs"), [(0,)])
        self.assertEqual(self.sav(7, 3, "defectueuse", panne_motif="ecran_noir")["pieces"][0]["etat_sav"], "defectueuse")

    def test_base_d_avant_l_atelier(self):
        self.preparer(qc.socle.ANCIEN_INVENTAIRE, qc.Migration.DEAL)
        avant = self.sql("SELECT * FROM inventaire")[0]
        F.payload_fournisseurs(self.root)
        self.assertEqual(self.sql("SELECT * FROM inventaire")[0][: len(avant)], avant)

    def test_rejouable_sans_ecriture(self):
        self.deal()
        octets = (self.root / "crm.sqlite").read_bytes()
        for _ in range(3):
            A.payload_atelier(self.root), F.payload_fournisseurs(self.root), self.panier()
        self.assertEqual((self.root / "crm.sqlite").read_bytes(), octets)

    def test_ouvertures_simultanees(self):
        self.preparer(qc.socle.ANCIEN_INVENTAIRE, self.CARNET_91, qc.Migration.DEAL)
        self.assertEqual(simultanes(lambda: F.payload_fournisseurs(self.root)), [200] * 6)

    def test_lecteurs_directs_sans_les_nouvelles_colonnes(self):
        self.preparer(crm.SCHEMA["inventaire"], self.CARNET_91, qc.Migration.DEAL,
                      "INSERT INTO pieces_posees VALUES(3,7,'ecran','occasion','',5000,'','2026-01-02',9,NULL)")
        self.assertEqual(recap_reparation.resume_atelier(self.root)["pieces_reelles_cts"], 5000)
        self.assertEqual(reparation_crm._pieces_reelles_par_deal(self.root), {7: 5000})


class Garantie(Base):
    def test_dernier_jour_inclus_et_depart_a_la_reception(self):
        ident = self.deal()
        p = self.achat(ident, garantie_jours=20)
        self.sav(ident, p, "defectueuse", panne_motif="tactile_hs")
        minuit = time.mktime(date.today().timetuple()) + 43200
        for decalage, reste, remboursable in ((0, 0, True), (1, -1, False)):
            vue = self.tel(ident, maintenant=minuit + decalage * 86400)["pieces"][0]
            self.assertEqual((vue["garantie_restante"], vue["remboursable"]), (reste, remboursable))
        self.recue(ident, p, date=il_y_a(15))
        self.assertEqual(self.tel(ident)["pieces"][0]["garantie_restante"], 5)

    def test_copiee_du_fournisseur_puis_figee(self):
        f, ident = self.fiche(garantie=180), self.deal()
        self.achat(ident, fournisseur="  MOBILAX "), self.achat(ident, garantie_jours=30), self.achat(ident, fournisseur="Autre")
        self.fiche(garantie=365, **{k: f[k] for k in ("id", "version", "empreinte")})
        self.assertEqual([p["garantie_jours"] for p in self.tel(ident)["pieces"]], [180, 30, None])

    def test_correction_sur_une_piece_existante(self):
        ident = self.deal()
        p = self.achat(ident)
        for jours in (90, None):
            t = A.changer_garantie(self.root, self.corps(ident, piece_id=p, garantie_jours=jours))["telephone"]
            self.assertEqual(t["pieces"][0]["garantie_jours"], jours)
        for faux in (0, -1, 3651, True, 90.0, "90"):
            with self.subTest(faux=faux):
                self.refus(400, A.changer_garantie, self.root, self.corps(ident, piece_id=p, garantie_jours=faux))
        self.refus(400, A.changer_garantie, self.root, self.corps(ident, piece_id=p))
        self.refus(404, A.changer_garantie, self.root, self.corps(ident, piece_id=99, garantie_jours=90))


class Sav(Base):
    def test_etats_et_motifs_fermes(self):
        self.assertEqual(tuple(A.ETATS_SAV), ("ok", "defectueuse", "rma_envoye", "remboursee"))
        ident = self.deal()
        p = self.achat(ident)
        cas = [dict(etat_sav=e) for e in ("panne", "", None, 1, ["ok"])]
        cas += [dict(panne_motif=m) for m in (None, "", "l'écran de Kevin", 3)]
        cas += [dict(panne_le=j) for j in ("hier", 5, False, il_y_a(-1), il_y_a(21))]
        cas += [dict(rembourse_cts=10), dict(echangee=True), dict(echangee="oui")]
        for faux in cas:
            with self.subTest(faux=faux):
                corps = self.corps(ident, piece_id=p, **{**dict(etat_sav="defectueuse", panne_motif="ecran_noir"), **faux})
                self.refus(400, A.suivre_sav, self.root, corps)
        self.refus(400, self.sav, ident, p, "ok")
        self.refus(404, self.sav, ident, 99, "defectueuse", panne_motif="ecran_noir")

    def test_remboursement_partiel_au_centime(self):
        ident = self.deal()
        p = self.achat(ident, 5491)
        self.achat(ident, 2000, type_="batterie")
        self.sav(ident, p, "defectueuse", panne_motif="lignes_pixels")
        self.assertEqual(self.tel(ident)["pieces_cts"], 7491)
        for faux in (5492, -1, 10.0, True, "10"):
            with self.subTest(faux=faux):
                self.refus(400, self.sav, ident, p, "remboursee", rembourse_cts=faux)
        t = self.sav(ident, p, "remboursee", rembourse_cts=4901)
        self.assertEqual((t["pieces_cts"], t["revient_cts"]), (2590, 8000 + 470 + 2590))
        self.assertEqual(self.sql("SELECT cout_reparation_cts FROM inventaire"), [(2590,)])
        self.assertEqual(recap_reparation.resume_atelier(self.root)["pieces_reelles_cts"], 2590)
        self.assertEqual(reparation_crm._pieces_reelles_par_deal(self.root), {ident: 2590})
        # Sans montant : tout le coût ; un second envoi garde le montant déjà noté.
        self.assertEqual(self.sav(ident, p, "remboursee")["pieces"][0]["rembourse_cts"], 4901)
        self.sav(ident, p, "rma_envoye")
        self.assertEqual(self.tel(ident)["pieces_cts"], 7491)
        self.assertEqual(self.sav(ident, p, "remboursee")["pieces_cts"], 2000)
        # Le carnet garde le bon total quand il change ensuite.
        self.assertEqual(self.piece(ident, 100, "autre")["pieces_cts"], 2100)
        self.assertEqual(self.sql("SELECT cout_reparation_cts FROM inventaire"), [(2100,)])

    def test_echange_garde_la_panne_et_annulation_l_efface(self):
        ident = self.deal()
        p = self.achat(ident)
        self.recue(ident, p, date=il_y_a(18))
        self.sav(ident, p, "defectueuse", panne_motif="ecran_noir", panne_le=il_y_a(3))
        vue = self.sav(ident, p, "ok", echangee=True)["pieces"][0]
        self.assertEqual((vue["etat_sav"], vue["panne_le"], vue["panne_motif"]), ("ok", il_y_a(3), "ecran_noir"))
        s = self.stats()
        self.assertEqual((s["nb_pannes"], s["taux_panne_pct"], s["cout_moyen_reel_cts"], s["perte_cts"]), (1, 100.0, 5000, 0))
        # Elle retombe en panne : nouvelle panne, donc nouveau motif exigé.
        self.refus(400, self.sav, ident, p, "defectueuse")
        vue = self.sav(ident, p, "defectueuse", panne_motif="tactile_hs")["pieces"][0]
        self.assertEqual((vue["panne_le"], vue["panne_motif"]), (il_y_a(0), "tactile_hs"))
        self.sav(ident, p, "ok")
        self.assertEqual(self.sql("SELECT etat_sav,panne_le,panne_motif,rembourse_cts FROM pieces_posees"), [(None,) * 4])
        self.assertEqual(self.stats()["nb_pannes"], 0)

    def test_alertes_vendus_compris(self):
        vieux = self.deal(titre="iPhone 13 vendu")
        p = self.achat(vieux, 7000, garantie_jours=365)
        self.etape(vieux, "vendu", prix_vente_cts=20000)
        self.sql("UPDATE inventaire SET etape_at=1")
        for i in range(A.VENDUS_AFFICHES):
            self.etape(self.deal(titre=f"iPhone 12 n{i}"), "vendu", prix_vente_cts=20000)
        r = A.payload_atelier(self.root)
        self.assertNotIn(vieux, [t["id"] for t in r["telephones"]])
        self.assertEqual((r["nb_vendus_masques"], r["sav"]), (1, []))
        tous = A.payload_atelier(self.root, tous_les_vendus=True)["telephones"]
        t = next(x for x in tous if x["id"] == vieux)
        vendu_le = self.sql("SELECT vendu_at FROM inventaire WHERE id=?", (vieux,))
        A.suivre_sav(self.root, dict(id=vieux, version=t["version"], empreinte=t["empreinte"], piece_id=p,
                                     etat_sav="defectueuse", panne_motif="charge_hs"))
        r = A.payload_atelier(self.root)
        self.assertEqual([(l["deal_id"], l["garantie_restante"]) for l in r["sav"]], [(vieux, 345)])
        self.assertEqual((r["nb_remboursables"], r["remboursable_cts"]), (1, 7000))
        self.assertIn(vieux, [x["id"] for x in r["telephones"]])
        self.assertEqual(self.sql("SELECT vendu_at FROM inventaire WHERE id=?", (vieux,)), vendu_le)

    def test_ordre_des_alertes(self):
        ident = self.deal()
        attendu = {}
        for nom, garantie, etat in (("finie", 5, "defectueuse"), ("rma", 90, "rma_envoye"), ("inconnue", None, "defectueuse"),
                                    ("large", 365, "defectueuse"), ("presse", 21, "defectueuse"), ("soldee", 90, "remboursee")):
            attendu[nom] = self.achat(ident, garantie_jours=garantie)
            self.sav(ident, attendu[nom], etat, panne_motif="autre_defaut")
        ordre = [l["piece_id"] for l in A.payload_atelier(self.root)["sav"]]
        self.assertEqual(ordre, [attendu[n] for n in ("presse", "large", "inconnue", "rma", "finie")])

    def test_concurrence(self):
        ident = self.deal()
        p = self.achat(ident)
        corps = self.corps(ident, piece_id=p, etat_sav="defectueuse", panne_motif="ecran_noir")
        self.assertEqual(simultanes(lambda: A.suivre_sav(self.root, corps)), [200] + [409] * 5)
        self.sql("UPDATE pieces_posees SET panne_motif='autre_defaut'")
        perime = dict(corps, version=self.tel(ident)["version"])
        self.refus(409, A.suivre_sav, self.root, perime)


class Statistiques(Base):
    def test_taux_et_cout_reel(self):
        ident = self.deal(statut="en_reparation")
        ids = [self.achat(ident, c) for c in (5000, 5000, 5001)]
        self.sav(ident, ids[0], "defectueuse", panne_motif="ecran_noir")
        s = self.stats()
        # 150,01 € payés pour deux écrans en service : 75,005 € arrondis au centime.
        self.assertEqual((s["nb_pieces"], s["nb_pannes"], s["taux_panne_pct"], s["cout_moyen_reel_cts"], s["perte_cts"]),
                         (3, 1, 33.3, 7501, 5000))
        self.sav(ident, ids[0], "remboursee", rembourse_cts=4000)
        s = self.stats()
        self.assertEqual((s["cout_moyen_reel_cts"], s["perte_cts"]), (5501, 1000))
        self.assertIs(type(s["cout_moyen_reel_cts"]), int)

    def test_detail_par_type_et_aucune_en_service(self):
        ident = self.deal(statut="en_reparation")
        self.achat(ident, 6000), self.sav(ident, self.achat(ident, 2000, type_="batterie"), "defectueuse", panne_motif="autonomie_faible")
        detail = {d["type"]: (d["nb_pannes"], d["cout_moyen_reel_cts"]) for d in self.stats()["par_type"]}
        self.assertEqual(detail, dict(ecran=(0, 6000), batterie=(1, None)))

    def test_piece_attendue_pas_comptee(self):
        ident = self.deal()
        p = self.achat(ident)
        self.assertEqual((self.stats()["nb_pieces"], self.stats()["taux_panne_pct"]), (0, None))
        self.recue(ident, p)
        self.assertEqual(self.stats()["nb_pieces"], 1)


class Fuites(Base):
    def test_rien_du_sav_dans_les_annonces(self):
        for etat, motif in itertools.product(("defectueuse", "rma_envoye", "remboursee", "echangee"), A.MOTIFS_PANNE):
            with self.subTest(etat=etat, motif=motif):
                ident = self.deal(titre="iPhone 12 128 Go", notes="SECRET-NOTE", vendeur="SECRET-VENDEUR")
                p = self.achat(ident, fournisseur="SECRET-GROSSISTE", note="SECRET-PIECE", garantie_jours=90)
                self.etape(ident, "teste")
                sain = A.annonce(self.root, str(ident))
                self.sav(ident, p, "defectueuse" if etat == "echangee" else etat, panne_motif=motif)
                if etat == "echangee":
                    self.sav(ident, p, "ok", echangee=True)
                a = A.annonce(self.root, str(ident))
                publie = json.dumps([a["vinted"], a["leboncoin"]], ensure_ascii=False).casefold()
                for prive in ("secret", motif, A.MOTIFS_PANNE[motif], "garantie", "rembours", "renvoy", "échang", "sav", "rma",
                              "defectueu", "en panne"):
                    self.assertNotIn(prive.casefold(), publie)
                if etat == "echangee":
                    self.assertEqual((a["vinted"], a["leboncoin"]), (sain["vinted"], sain["leboncoin"]))
                else:
                    self.assertNotIn("écran neuf", a["vinted"]["titre"])
                    self.assertNotIn("Pièces remplacées", a["vinted"]["description"])
                    self.assertIn("pièce en panne au carnet, sans remplaçante", a["a_confirmer"])

    def test_seule_la_remplacante_est_citee(self):
        ident = self.deal(titre="iPhone 12 128 Go")
        p = self.achat(ident, etat="neuve_origine")
        self.sav(ident, p, "defectueuse", panne_motif="ecran_noir")
        self.achat(ident, etat="occasion")
        self.etape(ident, "teste")
        a = A.annonce(self.root, str(ident))
        self.assertIn("- Écran : pièce d'occasion", a["vinted"]["description"])
        self.assertNotIn("d'origine", a["vinted"]["description"])
        self.assertNotIn("pièce en panne au carnet, sans remplaçante", a["a_confirmer"])


class Fiches(Base):
    def test_ajout_et_modification(self):
        f = self.fiche(" Éco  Pièces ", 590, 10000, 365)
        self.assertEqual((f["nom"], f["frais_port_cts"], f["franco_cts"], f["garantie_jours"], f["version"]),
                         ("Éco Pièces", 590, 10000, 365, 0))
        marque = {k: f[k] for k in ("id", "version", "empreinte")}
        m = self.fiche("ÉCO PIÈCES", 0, **marque)
        self.assertEqual((m["id"], m["nom"], m["frais_port_cts"], m["franco_cts"], m["garantie_jours"], m["version"]),
                         (f["id"], "ÉCO PIÈCES", 0, 0, None, 1))
        self.refus(409, self.fiche, "Éco Pièces", **marque)
        self.refus(409, self.fiche, "éco pièces")
        self.refus(400, self.fiche, "Autre", **{k: m[k] for k in marque})
        self.refus(404, self.fiche, "Éco Pièces", **{**marque, "id": 99})

    def test_saisies_refusees(self):
        self.fiche("Déjà là")
        cas = [(c, v) for c in ("frais_port_cts", "franco_cts") for v in (True, 5.9, "590", None, -1, 1_000_001, float("nan"))]
        cas += [("garantie_jours", v) for v in (0, -1, 3651, True, 90.0, "90")] + [("nom", v) for v in ("", "  ", None, 5, "x" * 81)]
        for cle, valeur in cas:
            with self.subTest(cle=cle, valeur=valeur):
                self.refus(400, self.fiche, **{cle: valeur})

    def test_concurrence(self):
        self.assertEqual(simultanes(self.fiche), [200] + [409] * 5)
        f = self.stats()
        marque = {k: f[k] for k in ("id", "version", "empreinte")}
        self.assertEqual(simultanes(lambda: self.fiche(port=700, **marque)), [200] + [409] * 5)
        self.assertEqual((self.stats()["frais_port_cts"], self.stats()["version"]), (700, 1))

    def test_fournisseurs_connus_sans_fiche(self):
        self.tarif(fournisseur="Tarif seul"), self.achat(self.deal(), fournisseur="Pièce seule")
        liste = F.payload_fournisseurs(self.root)["fournisseurs"]
        self.assertEqual([(f["nom"], f["id"], f["frais_port_cts"]) for f in liste], [("Pièce seule", None, None), ("Tarif seul", None, None)])

    def test_tarif_saisi_avant_le_port_a_verifier(self):
        t = self.tarif()
        self.fiche(port=0)
        self.assertFalse(F.payload_fournisseurs(self.root)["tarifs"][0]["port_a_verifier"])
        self.sql("UPDATE fournisseurs SET frais_port_cts=590, created_at=? ", (time.time() + 5,))
        self.assertTrue(F.payload_fournisseurs(self.root)["tarifs"][0]["port_a_verifier"])
        self.sql("UPDATE fournisseurs SET created_at=1")
        self.assertFalse(F.payload_fournisseurs(self.root)["tarifs"][0]["port_a_verifier"])
        self.assertEqual(t["port_a_verifier"], False)


class Panier(Base):
    def setUp(self):
        super().setUp()
        self.ident = self.deal(titre="iPhone 12 écran cassé batterie HS")

    def resume(self, **query):
        return {p["nom"]: (p["sous_total_cts"], p["port_cts"], p["total_cts"], p["manque_franco_cts"]) for p in self.panier(**query)["paniers"]}

    def test_franco_a_un_centime_pres(self):
        self.tarif(prix_cts=5000), self.tarif(type="batterie", prix_cts=2000)
        f = self.fiche(port=590, franco=7001)
        self.assertEqual(self.resume(), dict(Mobilax=(7000, 590, 7590, 1)))
        f = self.fiche(port=590, franco=7000, **{k: f[k] for k in ("id", "version", "empreinte")})
        self.assertEqual(self.resume(), dict(Mobilax=(7000, 0, 7000, 0)))
        self.fiche(port=590, franco=0, **{k: f[k] for k in ("id", "version", "empreinte")})
        self.assertEqual(self.resume(), dict(Mobilax=(7000, 590, 7590, 0)))

    def test_sans_fiche_prix_livre(self):
        self.tarif(prix_cts=5000)
        p = self.panier()["paniers"][0]
        self.assertEqual((p["port_connu"], p["port_cts"], p["total_cts"]), (False, 0, 5000))
        self.assertIn("Port : inclus dans les prix", p["texte"])

    def test_port_compris_un_seul_colis_bat_deux_moins_chers(self):
        self.fiche("A", 600), self.fiche("B", 600)
        self.tarif(fournisseur="A", prix_cts=5000), self.tarif(fournisseur="B", prix_cts=5300)
        self.tarif(fournisseur="A", type="batterie", prix_cts=2400), self.tarif(fournisseur="B", type="batterie", prix_cts=2000)
        self.assertEqual(self.resume(), dict(B=(7300, 600, 7900, 0)))
        r = self.panier()
        self.assertEqual((r["exact"], r["pieces_cts"], r["port_cts"], r["total_cts"]), (True, 7300, 600, 7900))

    def test_plus_rapide_delai_observe_sinon_annonce(self):
        self.tarif(fournisseur="Promet", prix_cts=4000, delai_jours=1), self.tarif(fournisseur="Tient", prix_cts=6000, delai_jours=4)
        self.assertEqual(list(self.resume(mode="delai")), ["Promet"])
        vendu = self.deal(titre="iPhone 11", statut="vendu")
        self.recue(vendu, self.achat(vendu, fournisseur="Promet", date=il_y_a(20)), date=il_y_a(10))
        r = self.panier(mode="delai")["paniers"]
        self.assertEqual([(p["nom"], p["delai_jours"], p["delai_observe"]) for p in r], [("Tient", 4, False)])
        self.assertEqual(list(self.resume(mode="prix")), ["Promet"])

    def test_incell_jamais_d_office_pour_un_oled(self):
        incell = self.tarif(type="ecran_incell", prix_cts=2000)
        r = self.panier()
        self.assertEqual((r["paniers"], {l["piece"] for l in r["sans_tarif"]}), ([], {"ecran_oled", "batterie"}))
        ecran = next(l for l in r["sans_tarif"] if l["piece"] == "ecran_oled")
        self.assertEqual([(o["id"], o["d_office"]) for o in ecran["options"]], [(incell["id"], False)])
        self.tarif(prix_cts=5000)
        for mode in F.MODES:
            self.assertEqual(self.panier(mode=mode)["paniers"][0]["lignes"][0]["libelle"], "Écran OLED")
        r = self.panier(choix=str(incell["id"]))
        self.assertEqual((r["choix"], r["paniers"][0]["lignes"][0]["libelle"]), ([incell["id"]], "Écran Incell"))

    def test_iphone_11_prend_l_incell(self):
        self.deal(titre="iPhone 11 écran cassé"), self.tarif(modele="iPhone 11", type="ecran_incell", prix_cts=1500)
        lignes = [l for p in self.panier()["paniers"] for l in p["lignes"]]
        self.assertEqual([(l["modele"], l["piece"], l["total_cts"]) for l in lignes], [("iPhone 11", "ecran_lcd", 1500)])

    def test_choix(self):
        a, b = self.tarif(fournisseur="A", prix_cts=5000), self.tarif(fournisseur="B", prix_cts=6000)
        self.assertEqual(list(self.resume(choix=str(b["id"]))), ["B"])
        F.supprimer(self.root, {k: b[k] for k in ("id", "version", "empreinte")})
        r = self.panier(choix=f"{b['id']},{10**9}")
        self.assertEqual((r["choix"], r["paniers"][0]["lignes"][0]["tarif_id"]), ([], a["id"]))
        for faux in ("x", "1,", "-1", "1.5", "²", "1" * 19, ",".join(["1"] * 201)):
            with self.subTest(faux=faux):
                self.refus(400, self.panier, choix=faux)
        self.refus(400, self.panier, mode="gratuit")

    def test_quantites_et_stock(self):
        self.deal(titre="iPhone 12 écran cassé bleu"), self.deal(titre="iPhone 12 écran cassé noir")
        self.tarif(prix_cts=5490)
        ligne = self.panier()["paniers"][0]["lignes"][0]
        self.assertEqual((ligne["quantite"], ligne["total_cts"]), (3, 16470))
        from stock_pieces import enregistrer_mouvement
        enregistrer_mouvement(dict(type="entree", modele="iPhone 12", piece="ecran_oled", quantite=2, prix_unitaire=50), root=self.root)
        self.assertEqual(self.panier()["paniers"][0]["lignes"][0]["quantite"], 1)

    def test_filtres_d_affichage_sans_effet(self):
        lire = lambda **q: reparation_crm.collecter_opportunites(self.root, query=dict(source="stock", **q))["pieces_a_commander"]
        complet = lire()
        self.assertEqual(complet["nb_a_commander"], 2)
        for filtre in (dict(limite=1), dict(modele="iPhone 15"), dict(benefice_net_min=99999), dict(temps_max=0)):
            with self.subTest(filtre=filtre):
                self.assertEqual(lire(**filtre), complet)

    def test_piece_en_panne_a_racheter(self):
        besoins = lambda: {l["piece"]: l["quantite"] for l in self.panier()["sans_tarif"]}
        p = self.achat(self.ident)
        self.assertEqual(besoins(), dict(batterie=1))
        self.sav(self.ident, p, "defectueuse", panne_motif="ecran_noir")
        self.assertEqual(besoins(), dict(batterie=1, ecran_oled=1))
        self.achat(self.ident)
        self.assertEqual(besoins(), dict(batterie=1))
        # Panne qui n'est écrite nulle part dans la fiche, pièce entièrement remboursée.
        sain = self.deal(titre="iPhone 13 bleu", cout_reparation_cts=0, notes="")
        self.sav(sain, self.achat(sain, type_="camera"), "remboursee", panne_motif="camera_hs")
        self.assertEqual(besoins(), dict(batterie=1, camera=1))
        self.etape(sain, "teste")
        self.assertEqual(besoins(), dict(batterie=1))

    def test_texte_exact_et_sans_rien_de_prive(self):
        self.sql("UPDATE inventaire SET titre='iPhone 12 écran cassé SECRET-TITRE', notes='SECRET-NOTE', vendeur='SECRET-VENDEUR'")
        self.tarif(prix_cts=5490), self.fiche(port=590, franco=10000)
        self.assertEqual(self.panier()["paniers"][0]["texte"],
                         "Commande Mobilax\n\n- Écran OLED iPhone 12 (neuve compatible) : 1 x 54,90 € = 54,90 €\n\n"
                         "Sous-total : 54,90 €\nPort : 5,90 €\nTotal : 60,80 €")
        self.assertNotIn("SECRET", json.dumps(self.panier(), ensure_ascii=False))

    def test_lecture_seule_et_montants_entiers(self):
        self.tarif(prix_cts=5490), self.fiche(port=590, franco=10000)
        avant = self.contenu()
        r = self.panier()
        self.assertEqual(self.contenu(), avant)
        self.assertIs(r["commande_auto"], False)

        def montants(x):
            for k, v in x.items() if isinstance(x, dict) else enumerate(x) if isinstance(x, list) else ():
                if isinstance(k, str) and k.endswith("_cts"):
                    yield k, v
                yield from montants(v)

        self.assertEqual([(k, v) for k, v in montants(r) if v is not None and type(v) is not int], [])

    def test_rien_a_commander(self):
        self.etape(self.ident, "teste")
        r = self.panier()
        self.assertEqual((r["paniers"], r["sans_tarif"], r["total_cts"], r["exact"]), ([], [], 0, True))


class Affectation(unittest.TestCase):
    """Le calcul seul, contre une recherche exhaustive écrite à part."""

    def cas(self, alea, nb_lignes, nb_fournisseurs):
        fournisseurs = {str(f): dict(frais_port_cts=alea.choice((None, 0, 490, 990)), franco_cts=alea.choice((0, 5000, 12000)))
                        for f in range(nb_fournisseurs)}
        numero = itertools.count(1)
        options = [[dict(id=next(numero), cle_fournisseur=f, prix_cts=alea.randrange(1000, 9000), delai_jours=alea.randrange(9),
                         delai_reel_jours=None) for f in alea.sample(sorted(fournisseurs), alea.randint(1, nb_fournisseurs))]
                   for _ in range(nb_lignes)]
        return [alea.randint(1, 3) for _ in options], options, fournisseurs

    def total(self, quantites, tarifs, fournisseurs):
        somme = 0
        for cle, f in fournisseurs.items():
            sous = sum(q * t["prix_cts"] for q, t in zip(quantites, tarifs) if t["cle_fournisseur"] == cle)
            offert = not sous or (f["franco_cts"] > 0 and sous >= f["franco_cts"])
            somme += sous + (0 if offert else f["frais_port_cts"] or 0)
        return somme

    def test_total_minimal(self):
        alea = random.Random(3)
        for essai in range(60):
            quantites, options, fournisseurs = self.cas(alea, alea.randint(1, 5), alea.randint(1, 4))
            choisis, exact = F._affecter(quantites, options, fournisseurs)
            meilleur = min(self.total(quantites, t, fournisseurs) for t in itertools.product(*options))
            with self.subTest(essai=essai):
                self.assertTrue(exact)
                self.assertEqual(self.total(quantites, choisis, fournisseurs), meilleur)

    def test_grand_panier_approche_et_le_dit(self):
        alea = random.Random(4)
        quantites, options, fournisseurs = self.cas(alea, 30, 5)
        options = [o if len(o) > 1 else o + [dict(o[0], id=o[0]["id"] + 1000)] for o in options]
        debut = time.perf_counter()
        choisis, exact = F._affecter(quantites, options, fournisseurs)
        self.assertLess(time.perf_counter() - debut, 3)
        self.assertFalse(exact)
        self.assertTrue(all(t in o for t, o in zip(choisis, options)))
        moins_cher = [min(o, key=lambda t: t["prix_cts"]) for o in options]
        self.assertLessEqual(self.total(quantites, choisis, fournisseurs), self.total(quantites, moins_cher, fournisseurs))


class Api(qc.Requetes, Base):
    FICHE = dict(nom=PIEGE, frais_port_cts=590, franco_cts=10000, garantie_jours=90)

    def test_sav_et_garantie_tous_les_codes(self):
        ident = self.deal()
        p = self.achat(ident)
        for suite, bon, faux in (
            ("/atelier/piece/garantie", dict(garantie_jours=90), dict(garantie_jours="90")),
            ("/atelier/piece/sav", dict(etat_sav="defectueuse", panne_motif="ecran_noir"), dict(panne_motif="texte libre")),
        ):
            corps = self.corps(ident, piece_id=p, **bon)
            avant = self.contenu()
            self.interdit(suite, corps)
            for code, c in ((400, {**corps, **faux}), (400, {**corps, "version": None}), (404, {**corps, "piece_id": 99}),
                            (404, {**corps, "id": 99}), (409, {**corps, "version": 99}), (409, {**corps, "empreinte": "x"})):
                with self.subTest(suite=suite, code=code):
                    self.assertEqual(self.req("POST", suite, c)[0], code)
            self.assertEqual(self.contenu(), avant, "un refus n'écrit rien")
            self.assertEqual([self.req("POST", suite, corps)[0] for _ in range(2)], [200, 409])
        code, r = self.req("GET", "/atelier")
        self.assertEqual((code, r["sav"][0]["garantie_restante"], r["nb_remboursables"]), (200, 70, 1))
        self.assertEqual(self.req("GET", "/atelier?vendus=tous")[0], 200)
        self.assertEqual(self.req("GET", "/atelier/piece/sav")[0], 404)

    def test_fiche_tous_les_codes(self):
        self.interdit("/fournisseurs/fiche", self.FICHE)
        for prix in ("true", "5.9", "NaN", '"590"', "-1", "null"):
            brut = json.dumps(self.FICHE).replace('"frais_port_cts": 590', '"frais_port_cts": ' + prix)
            self.assertEqual(self.req("POST", "/fournisseurs/fiche", brut)[0], 400)
        self.assertEqual(self.req("POST", "/fournisseurs/fiche", "[]")[0], 400)
        self.assertEqual(self.req("GET", "/fournisseurs")[1]["fournisseurs"], [])
        code, r = self.req("POST", "/fournisseurs/fiche", self.FICHE)
        self.assertEqual((code, r["fournisseur"]["nom"]), (200, PIEGE))
        self.assertEqual(self.req("POST", "/fournisseurs/fiche", self.FICHE)[0], 409)
        marque = {k: r["fournisseur"][k] for k in ("id", "version", "empreinte")}
        self.assertEqual(self.req("POST", "/fournisseurs/fiche", {**self.FICHE, **marque, "id": 99})[0], 404)
        self.assertEqual([self.req("POST", "/fournisseurs/fiche", {**self.FICHE, **marque})[0] for _ in range(2)], [200, 409])
        self.assertEqual(self.req("GET", "/fournisseurs/fiche")[0], 404)

    def test_panier(self):
        self.deal(), self.tarif(fournisseur=PIEGE), self.fiche(PIEGE)
        code, r = self.req("GET", "/fournisseurs/panier?mode=delai")
        self.assertEqual((code, r["mode"], r["paniers"][0]["nom"]), (200, "delai", PIEGE))
        self.assertIn("script-src 'self';", self.csp)
        for suite, code in (("?mode=x", 400), ("?choix=x", 400), ("/x", 404)):
            self.assertEqual(self.req("GET", "/fournisseurs/panier" + suite)[0], code)
        self.assertEqual(self.req("GET", "/fournisseurs/panier", Host="ailleurs.example")[0], 403)
        self.assertEqual(self.req("POST", "/fournisseurs/panier", {"a": 1})[0], 404)


class Interface(unittest.TestCase):
    def setUp(self):
        self.html = (ROOT / "tableau.html").read_text(encoding="utf-8")
        self.js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")

    def test_rien_d_injecte(self):
        panier = self.js.split("/* Panier par fournisseur", 1)[1].split("function preparerSimulateur", 1)[0]
        atelier = self.js.split("   Atelier : étapes, carnet", 1)[1].split("/* =====", 1)[0]
        for bloc in (panier, atelier):
            for interdit in ("innerHTML", "outerHTML", "insertAdjacentHTML", "setAttribute('on", "eval(", "javascript:"):
                self.assertNotIn(interdit, bloc)
        self.assertEqual(re.findall(r"<[^>]*\son[a-z]+\s*=", self.html), [])

    def test_identifiants_presents_une_fois(self):
        for i in ("at-sav", "at-vendus", "at-suivi", "at-suivi-etat", "at-suivi-motif", "at-suivi-aide", "at-suivi-fermer", "at-suivi-titre",
                  "at-port-info", "at-fr-table", "at-fr-form", "at-fr-annuler", "rp-panier", "rp-panier-mode", "rp-commandes"):
            with self.subTest(i=i):
                self.assertEqual(self.html.count(f'id="{i}"'), 1)
                self.assertRegex(self.js, rf"['#]{i}\b")
        self.assertEqual(re.findall(r'data-mode="(\w+)"', self.html), list(F.MODES))


if __name__ == "__main__":
    unittest.main()
