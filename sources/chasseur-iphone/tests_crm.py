"""CRM : prix, réglages, rattachement et interface. Base jetable, aucune requête externe."""

import asyncio
import contextlib
import io
import json
import re
import socket
import tempfile
import time
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import aiohttp
from aiohttp import web
from playwright.async_api import async_playwright

import brouillons
import crm_conseil as conseil
import crm_corbeille
import crm_demo
import crm_depenses
import crm_flux
import crm_lecture
import crm_local
import crm_stock as stock
import expert_mobile as expert
import moteur
import ventes

MOI = 5
PHOTO = Path(__file__).with_name("icone_serveur.png")


class Socle(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.dossier = Path(
            self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True))
        )
        self.enterContext(
            patch.object(brouillons, "DOSSIER", self.dossier / "Brouillons")
        )
        self.base = moteur.Base(moteur.charger_config(), self.dossier / "test.db")
        stock.preparer(self.base)
        ventes.preparer(self.base)
        self.fiche = {
            "modele": "iPhone 13",
            "stockage": "128",
            "achat": 80,
            "port": 5,
            "protection": 4.70,
            "pieces": 60,
            "cible": 190,
            "objectif": 40,
            "reserve": 15,
        }

    def lire(self, ident=None):
        lignes = stock.liste(self.base, MOI)
        return next(f for f in lignes if ident in (None, f["id"]))

    def annonce(self, ident, titre, prix, modele="iPhone 13", stockage=128, details=""):
        with self.base.cnx() as db:
            db.execute(
                "INSERT INTO annonces(id,titre,prix,total,statut,vu_le,modele,stockage,details,abime)"
                " VALUES(?,?,?,?,'alerte',?,?,?,?,1)",
                (
                    ident,
                    titre,
                    prix,
                    prix * 1.05 + 0.7,
                    time.time(),
                    modele,
                    stockage,
                    details,
                ),
            )


class Prix(Socle):
    def analyse(self, **k):
        return expert.evaluer(self.base, dict.fromkeys(expert.CHAINE, "") | k)

    def test_budget_archive(self):
        self.annonce(1,"iPhone 12 64 Go",55,"iPhone 12",64,"réparations : Batterie à changer")
        self.annonce(2,"iPhone 12 64 Go batterie 75%",55,"iPhone 12",64)
        lignes={a["id"]:a for a in crm_flux.archives(self.base,{})["lignes"]}
        self.assertIsNone(lignes["1"]["marge_actuelle"])
        self.assertTrue(lignes["1"]["resume_seul"])
        self.assertEqual(lignes["2"]["batterie"],75)
        self.assertEqual(lignes["2"]["marge_actuelle"],26.55)
        self.assertEqual(lignes["2"]["budget_pieces"],6.55)
        self.assertEqual(lignes["2"]["marge_basse"],13.05)

    def test_scenario_revente(self):
        c=expert.calcul(dict(cible=200,achat=100,pieces=10,taux=10,objectif=40))
        self.assertEqual(c["budget_pieces"],40)
        self.assertEqual(c["marge_basse"],52)
        self.assertEqual(c["marge"],70)

    def test_meme_cote_partout(self):
        """Expert, calculateur et fiche affichent le même prix de revente."""
        self.base.interne("revente:iPhone 13", 171)
        fiche, _ = self.analyse(
            modele="iPhone 13", stockage="128", prix="80", defauts="Écran cassé"
        )
        cote = expert.cote(self.base, "iPhone 13", "128")[0]
        prix = {
            fiche["cible"],
            cote,
            expert.catalogue(self.base)["iPhone 13"]["cible"],
        }
        self.assertEqual(prix, {171})

    def test_capacites_douteuses(self):
        for v in (128.5, "128,5", "2560", "abc", 0):
            with self.subTest(v=v):
                self.assertIsNone(expert.cote(self.base,"iPhone 13",v)[0])
                f,t=self.analyse(modele="iPhone 13",stockage=str(v),prix="50",defauts="Écran cassé")
                self.assertFalse(f["stockage"])
                self.assertFalse(f["cible"])
                self.assertNotIn("plafond pour",t)
        self.assertEqual(expert.capacite_cote("2 To"),2048)
        self.assertEqual(expert.capacite_cote("1 To", "iPhone 13 Pro"),1024)
        self.assertFalse(expert.capacite_cote("1 To", "iPhone 13"))
        self.assertFalse(expert.capacite_cote(128, "iPhone 11 Pro"))
        self.assertFalse(set(expert.catalogue(self.base))-set(expert.CAPACITES))
        self.assertEqual(expert.capacite_cote(128.0),128)

    def test_cote_suit_le_stockage(self):
        petit = expert.cote(self.base, "iPhone 13", 128)[0]
        grand = expert.cote(self.base, "iPhone 13", 512)[0]
        self.assertGreater(grand, petit)
        # Modèle simulé : une capacité plus petite n'a pas de cote, une plus grande garde la cote prudente.
        ligne = dict(expert.modeles_simules()["iPhone 11 Pro"], stockage=256)
        with patch.object(
            expert, "modeles_simules", return_value={"iPhone 11 Pro": ligne}
        ):
            self.assertIsNone(expert.cote(self.base, "iPhone 11 Pro", 64)[0])
            self.assertEqual(
                expert.cote(self.base, "iPhone 11 Pro", 512)[0], ligne["cible"]
            )
            _, texte = self.analyse(
                modele="iPhone 11 Pro",
                stockage="64",
                prix="30",
                defauts="Écran cassé",
                revente_estimee="400",
            )
        self.assertIn("À vérifier", texte)
        self.assertNotIn("400", texte)
        self.assertNotIn("plafond pour", texte)
        self.assertEqual(expert.cote(self.base, "Nokia 3310", 1)[0], None)

    def test_ecran_jamais_sous_le_prix_fournisseur(self):
        offre = {
            "modele": "iPhone 13",
            "qualite": "OLED hard",
            "fournisseur": "Test",
            "prix_ttc": 70,
            "port": 3,
            "date": "2026-12-23",
            "rupture": False,
        }
        prix = lambda o: expert.catalogue(self.base, o)["iPhone 13"]["ecran"]
        self.assertEqual(prix([]), 60)
        self.assertEqual(prix([offre]), 73)
        self.assertEqual(prix([offre | {"rupture": True}]), 60)
        self.assertEqual(prix([offre | {"port": None}]), 60)
        self.assertEqual(prix([offre | {"prix_ttc": 30}]), 60)
        self.base.interne("ecran:iPhone 13", 45)
        self.assertEqual(prix([offre]), 45)

    def test_sans_fichier_de_modeles(self):
        with patch.object(expert, "RACINE", self.dossier):
            self.assertEqual(expert.ecrans(), [])
            self.assertIn("iPhone 13", expert.catalogue(self.base))

    def test_reglages(self):
        self.assertEqual(expert.reglages(self.base)["taux"], 0)
        with self.assertRaises(ValueError):
            expert.regler(self.base, {"taux": 100})
        with self.assertRaises(ValueError):
            expert.regler(self.base, {"reserve": -1})
        expert.regler(
            self.base,
            {
                "taux": "12.3",
                "objectif": "",
                "reserve": "20",
                "port": "6",
                "divers": "8",
            },
        )
        fiche, texte = self.analyse(
            modele="iPhone 13", stockage="128", prix="40", defauts="Écran cassé"
        )
        self.assertEqual(
            (fiche["taux"], fiche["reserve"], fiche["port"], fiche["protection"]),
            (12.3, 20, 6, 0),
        )
        self.assertIn("réserve 20 €", texte)
        self.base.interne("crm_reglages", "abîmé")
        self.assertEqual(expert.reglages(self.base), expert.REGLAGES)

    def test_cotisations_sans_ecart_avec_le_bilan(self):
        """Discord, lot et CRM : le bénéfice reste le même partout, cotisations comprises."""
        expert.regler(self.base, {"taux": 12.3})
        b = self.base
        seul = b.ajouter_achat(MOI, "iPhone 12", 50)
        lot = b.ajouter_achat(MOI, "Lot RAM", 100, quantite=4)
        self.assertEqual(b.vendre(MOI, seul, 100, 2), round(100 - 50 - 2 - 12.3, 2))
        b.vendre(MOI, lot, 60, 1, 2)
        reste = self.lire("s" + str(lot))
        stock.vendre_lot(
            b, MOI, {"id": reste["id"], "avant": 2, "n": 1, "prix": 30, "frais": 0}
        )
        stock.sauver(b, MOI, dict(self.fiche, statut="Vendu", vente=200, taux=12.3))
        crm = sum(f["calcul"].get("realise", 0) for f in stock.liste(b, MOI))
        self.assertAlmostEqual(crm, b.bilan(MOI)["benefice"], places=2)
        attendu = (100 - 50 - 2 - 12.3) + (60 - 50 - 1 - 7.38) + (30 - 25 - 3.69)
        attendu += 200 - 149.7 - 24.6
        self.assertAlmostEqual(crm, attendu, places=2)

    def test_seuil_exact(self):
        """Au centime près, le plus petit prix qui ne perd rien."""
        for taux in (0, 1230, 2200, 4550):
            for cout in (0, 1, 7, 9999, 14970, 123456):
                p = expert.seuil(cout, taux)
                self.assertGreaterEqual(p - expert.cotisation(p, taux), cout)
                self.assertLess(p - 2 - expert.cotisation(p - 2, taux), cout)

    def test_vente_discord_puis_fiche(self):
        """Cotisations comprises dans la vente : ouvrir la fiche ensuite ne les perd ni ne les double."""
        expert.regler(self.base, {"taux": 12.3})
        sid = self.base.ajouter_achat(MOI, "iPhone 13", 50)
        self.base.vendre(MOI, sid, 100, 4)
        expert.regler(self.base, {"taux": 20})
        for _ in range(2):
            f = self.lire()
            self.assertEqual((f["frais"], f["taux"], f["calcul"]["cotisation"]), (4, 12.3, 12.3))
            self.assertAlmostEqual(f["calcul"]["realise"], self.base.bilan(MOI)["benefice"])
            self.assertAlmostEqual(f["calcul"]["realise"], 33.7)
            stock.sauver(self.base, MOI, f | {"note": f["note"] + "vu"})

    def test_taux_applique_aux_fiches_non_vendues(self):
        a = stock.sauver(self.base, MOI, dict(self.fiche, statut="À vendre"))
        v = stock.sauver(self.base, MOI, dict(self.fiche, statut="Vendu", vente=200))
        avant = self.base.bilan(MOI)["benefice"]
        self.assertEqual(stock.appliquer_taux(self.base, MOI, 12.3), 1)
        self.assertEqual(stock.appliquer_taux(self.base, MOI, 12.3), 0)
        self.assertEqual((self.lire(a)["taux"], self.lire(v)["taux"]), (12.3, 0))
        self.assertEqual(self.base.bilan(MOI)["benefice"], avant)
        self.assertEqual(stock.appliquer_taux(self.base, 6, 5), 0)


class Rattachement(Socle):
    def test_achat_discord_complete_sans_doublon(self):
        b = self.base
        sid = b.ajouter_achat(MOI, "iPhone 13", 85, stockage=128)
        achat = self.lire("s" + str(sid))
        piste = stock.sauver(b, MOI, self.fiche)
        f = dict(self.lire(piste), statut="À réparer", achat=85, port=0, protection=0)
        lien = {"rattacher": achat["id"], "empreinte": achat["empreinte"]}
        with self.assertRaises(ValueError):
            stock.sauver(b, MOI, f | lien | {"empreinte": "ancienne"})
        with self.assertRaises(ValueError):
            stock.sauver(b, 6, dict(self.fiche, statut="À réparer") | lien)
        stock.sauver(b, MOI, f | lien)
        self.assertEqual(len(b.suivi(MOI)), 1)
        self.assertEqual(len(stock.liste(b, MOI)), 1)
        self.assertEqual(b.bilan(MOI)["investi_stock"], 145)
        with self.assertRaises(ValueError):
            stock.sauver(b, MOI, dict(self.fiche, statut="À réparer") | lien)

    def test_historique_complet(self):
        b = self.base
        sid = b.ajouter_achat(MOI, "iPhone 12", 50)
        with b.cnx() as db:
            db.execute("UPDATE suivi SET achete_le=achete_le-90000")
        ident = stock.sauver(b, MOI, dict(self.lire(), statut="À réparer", pieces=30))
        for i in range(320):
            stock.sauver(b, MOI, dict(self.fiche, achat=i + 1))
        self.assertEqual(len(crm_flux.donnees(b, MOI)["journal"]), 300)
        detail = [x["detail"] for x in crm_flux.historique(b, MOI, ident)]
        self.assertTrue(any("Pièces : 30\u00a0€" in x for x in detail))
        self.assertTrue(any("Achat Discord : 50\u00a0€" in x for x in detail))
        self.assertEqual(crm_flux.historique(b, 6, ident), [])
        autre = b.ajouter_achat(MOI, "Lot", 10)
        b.vendre(MOI, autre, 20)
        journal = crm_flux.donnees(b, MOI)["journal"]
        self.assertIn("Vente : 20\u00a0€", [x["detail"] for x in journal])
        self.assertEqual(sid, 1)

    def test_brouillon_abime_ne_masque_pas_les_autres(self):
        for ref in ("11", "22"):
            brouillons.creer(ref, [PHOTO.read_bytes()])
        p = brouillons.chemin("22") / "brouillon.json"
        p.write_text(
            json.dumps(json.loads(p.read_text("utf-8")) | {"creation": "hier"}), "utf-8"
        )
        self.assertEqual(len(crm_flux.liste_brouillons()), 2)


class Corbeille(Socle):
    def tout(self):
        """Toutes les fiches, sans ce qu'une restauration a le droit de changer."""
        return [
            {k: v for k, v in f.items() if k not in ("version", "empreinte", "images")}
            for f in stock.liste(self.base, MOI)
        ]

    def corbeille(self):
        with self.base.cnx() as db:
            return crm_corbeille.liste(db, MOI)

    def compter(self, table, ref):
        with self.base.cnx() as db:
            return db.execute(f"SELECT count(*) FROM {table} WHERE ref=?", (ref,)).fetchone()[0]

    def fiche_complete(self, **suite):
        import base64
        import io

        from PIL import Image

        image = io.BytesIO()
        Image.new("RGB", (4, 4)).save(image, "PNG")
        return stock.sauver(
            self.base,
            MOI,
            self.fiche
            | {"origine": "article77", "ajouts": [base64.b64encode(image.getvalue()).decode()]}
            | suite,
        )

    def supprimer(self, ident):
        f = self.lire(ident)
        stock.supprimer(
            self.base, MOI, {"id": ident, "version": f["version"], "empreinte": f.get("empreinte")}
        )

    def test_aller_retour_complet(self):
        for suite in ({}, {"statut": "À réparer"}, {"statut": "Vendu", "vente": 200, "frais": 3}):
            with self.subTest(suite):
                ident = self.fiche_complete(**suite)
                avant, bilan = self.tout(), self.base.bilan(MOI)
                self.supprimer(ident)
                self.assertEqual(stock.liste(self.base, MOI), [])
                self.assertEqual(self.compter("crm_photo", ident), 0)
                self.assertEqual(self.compter("crm_liens", ident), 0)
                [jete] = self.corbeille()
                self.assertEqual(crm_corbeille.restaurer(self.base, MOI, jete["id"]), ident)
                self.assertEqual(self.tout(), avant)
                self.assertEqual(self.base.bilan(MOI), bilan)
                self.assertEqual(self.compter("crm_photo", ident), 1)
                self.assertEqual(self.compter("crm_liens", ident), 1)
                self.assertGreaterEqual(self.compter("crm_journal", ident), 2)
                self.assertEqual(self.corbeille(), [])
                # Toujours modifiable, puis supprimable à nouveau.
                stock.sauver(self.base, MOI, self.lire(ident) | {"note": "suite"})
                self.supprimer(ident)
                with self.base.cnx() as db:
                    db.execute("DELETE FROM crm_corbeille")
                    db.execute("DELETE FROM crm_photo")

    def test_suppression_depuis_discord(self):
        seul = self.base.ajouter_achat(MOI, "iPhone 13", 85, stockage=128)
        ident = self.fiche_complete(statut="À vendre")
        avant = self.tout()
        with self.base.cnx() as db:
            sids = [r[0] for r in db.execute("SELECT id FROM suivi")]
        for sid in sids:
            self.assertEqual(self.base.supprimer_suivi(MOI, sid), "supprime")
        self.assertEqual(len(self.corbeille()), 2)
        for jete in self.corbeille():
            crm_corbeille.restaurer(self.base, MOI, jete["id"])
        cle = lambda f: f["id"]  # noqa: E731
        self.assertEqual(sorted(self.tout(), key=cle), sorted(avant, key=cle))
        self.assertEqual({f["id"] for f in avant}, {f"s{seul}", ident})

    def test_part_de_lot_annulee_sans_double_compte(self):
        lot = self.base.ajouter_achat(MOI, "Lot RAM", 100, quantite=5)
        self.base.vendre(MOI, lot, 60, 1, 2)
        with self.base.cnx() as db:
            part = db.execute("SELECT id FROM suivi WHERE lot_id=?", (lot,)).fetchone()[0]
        self.assertEqual(self.base.supprimer_suivi(MOI, part), "annulee")
        self.assertEqual(self.corbeille(), [])
        self.assertEqual(self.lire(f"s{lot}")["quantite"], 5)

    def test_part_revenue_en_stock_se_restaure(self):
        lot = self.base.ajouter_achat(MOI, "Lot", 100, annonce_id=4, quantite=3)
        self.base.vendre(MOI, lot, 40, quantite=1)
        part = next(r["id"] for r in self.base.suivi(MOI) if r["lot_id"])
        self.base.vendre(MOI, lot, 90)
        self.base.supprimer_suivi(MOI, part)
        avant = stock.liste(self.base, MOI)
        self.base.supprimer_suivi(MOI, part)
        with self.base.cnx() as db:
            ident = crm_corbeille.liste(db, MOI)[0]["id"]
        crm_corbeille.restaurer(self.base, MOI, ident)
        apres = stock.liste(self.base, MOI)
        self.assertEqual([f["empreinte"] for f in apres], [f["empreinte"] for f in avant])

    def test_base_d_avant_mise_a_jour(self):
        """L'ancien déclencheur est remplacé, et une copie faite sans les nouvelles colonnes se restaure."""
        with self.base.cnx() as db:
            db.execute("DROP TRIGGER crm_garde_achat")
            db.execute("CREATE TRIGGER crm_garde_achat BEFORE DELETE ON suivi WHEN OLD.lot_id IS NULL BEGIN SELECT 1; END")
        stock.preparer(self.base)
        sid = self.base.ajouter_achat(MOI, "iPhone 13", 50)
        self.base.supprimer_suivi(MOI, sid)
        with self.base.cnx() as db:
            db.execute("UPDATE crm_corbeille SET suivi=json_remove(suivi,'$.taux','$.lot_id')")
            ident = crm_corbeille.liste(db, MOI)[0]["id"]
        crm_corbeille.restaurer(self.base, MOI, ident)
        self.assertEqual(self.lire()["achat"], 50)

    def test_restauration_refusee_ou_prudente(self):
        ident = self.fiche_complete(statut="À vendre", brouillon="brouillon5")
        self.supprimer(ident)
        [jete] = self.corbeille()
        with self.assertRaises(ValueError):
            crm_corbeille.restaurer(self.base, MOI + 1, jete["id"])
        # Même annonce rachetée depuis : on ne la compte pas deux fois, et rien n'est à moitié restauré.
        autre = stock.sauver(self.base, MOI, self.fiche | {"origine": "article77", "statut": "À vendre"})
        with self.assertRaises(ValueError):
            crm_corbeille.restaurer(self.base, MOI, jete["id"])
        self.assertEqual(len(stock.liste(self.base, MOI)), 1)
        self.assertEqual(len(self.corbeille()), 1)
        self.supprimer(autre)
        # Le brouillon sert maintenant à une autre fiche : elle le garde.
        stock.sauver(self.base, MOI, self.fiche | {"brouillon": "brouillon5"})
        crm_corbeille.restaurer(self.base, MOI, jete["id"])
        f = self.lire(ident)
        self.assertEqual((f["brouillon"], f["origine"]), ("", "article77"))
        stock.sauver(self.base, MOI, f)

    def test_vidage_apres_un_mois(self):
        self.supprimer(self.fiche_complete())
        with self.base.cnx() as db:
            db.execute("UPDATE crm_corbeille SET le=le-40*86400")
        stock.preparer(self.base)
        self.assertEqual(self.corbeille(), [])
        with self.base.cnx() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM crm_photo").fetchone()[0], 0)

    def test_sauvegarde_une_fois_par_jour(self):
        import os

        import sauvegarde

        ici = Path(self.base.chemin).parent
        appels = []

        def fausse(motif):
            (ici / "sauvegardes").mkdir(exist_ok=True)
            appels.append(motif)
            p = ici / "sauvegardes" / "x.zip"
            p.write_bytes(b"")
            return p

        with (
            patch.object(sauvegarde, "ICI", ici),
            patch.object(sauvegarde, "DOSSIER", ici / "sauvegardes"),
            patch.object(sauvegarde, "sauvegarder", fausse),
        ):
            # Une base d'essai ne déclenche jamais de copie.
            self.assertFalse(crm_local.sauvegarder_si_besoin(self.base))
            with patch.object(self.base, "chemin", ici / "donnees.db"):
                self.assertTrue(crm_local.sauvegarder_si_besoin(self.base))
                self.assertFalse(crm_local.sauvegarder_si_besoin(self.base))
                vieux = time.time() - 21 * 3600
                os.utime(ici / "sauvegardes" / "x.zip", (vieux, vieux))
                self.assertTrue(crm_local.sauvegarder_si_besoin(self.base))
        self.assertEqual(appels, ["auto", "auto"])


class Conseils(Socle):
    def test_lot_jamais_chiffre_comme_un_seul_telephone(self):
        for titre in ("Lot iPhone 11 et iPhone 12 écrans cassés", "iPhone 12 / iPhone 13 écran cassé", "3 iPhone 12 écran cassé", "Lot de 2 téléphones iPhone 12 écran cassé"):
            with self.subTest(titre):
                r = crm_lecture.lire(self.base, titre + "\n150 €")
                self.assertEqual((r["avis"], r["fiche"]["cible"]), ("À vérifier", 0))
                self.assertIn("Plusieurs téléphones", " ".join(r["alertes"]))
        for titre in ("iPhone 12 Pro 128 Go écran cassé", "Apple iPhone 13 - iPhone 13 128 Go écran cassé", "iPhone 11 pilote tout, écran cassé"):
            with self.subTest(titre):
                self.assertNotIn("Plusieurs", " ".join(crm_lecture.lire(self.base, titre + "\n80 €")["alertes"]))

    def test_negociation_ne_depasse_jamais_le_plafond(self):
        """Sur beaucoup de cas, l'offre proposée laisse toujours le bénéfice souhaité."""
        cas = 0
        for achat in range(10, 400, 13):
            for cible in range(60, 500, 37):
                for recue in (0, round(achat * 0.7), achat):
                    f = dict(
                        self.fiche,
                        achat=achat,
                        cible=cible,
                        taux=12.3,
                        offre_recue=recue,
                        protection=expert.protection(achat * 100) / 100,
                    )
                    n = conseil.negociation(f)
                    if "offre" not in n:
                        continue
                    cas += 1
                    self.assertLessEqual(n["offre"], n["plafond"])
                    self.assertIn(conseil.euros(n["offre"]), n["message"])
                    if not recue:
                        self.assertLessEqual(n["offre"], achat)
                        self.assertGreaterEqual(n["offre"], achat * 0.64)
                    p = expert.protection(expert.montant(n["offre"])) / 100
                    c = expert.calcul(dict(f, achat=n["offre"], protection=p))
                    self.assertGreaterEqual(c["marge"], 40 - 0.011)
        self.assertGreater(cas, 150)

    def test_negociation_cas_limites(self):
        avis = lambda **k: conseil.negociation(dict(self.fiche, **k))["avis"]
        self.assertEqual(avis(cible=0), "À chiffrer")
        self.assertEqual(avis(achat=0, protection=0), "À chiffrer")
        self.assertEqual(avis(cible=100), "À éviter")
        self.assertEqual(avis(achat=250, protection=13.2), "Trop cher")
        self.assertEqual(avis(achat=40, protection=2.7), "Le prix passe, propose moins")
        self.assertEqual(avis(offre_recue=60), "Tu peux accepter")
        self.assertEqual(
            avis(offre_recue=75, offre_emise=50), "Fais une contre-offre"
        )
        self.assertEqual(avis(offre_recue=75, offre_emise=66), "Trop cher")

    def test_ecran_change_ou_seulement_cite(self):
        for travaux, change in (
            ("Écran", True),
            ("Écran remplacé, batterie testée", True),
            ("Batterie · écran OLED soft", True),
            ("Remplacement de l’écran et nettoyage", True),
            ("Nettoyage de l’écran", False),
            ("Écran d’origine conservé", False),
            ("Batterie changée, écran à changer", False),
            ("Pose d’un film sur l’écran", False),
            ("Batterie", False),
        ):
            self.assertEqual(conseil.ecran_change(travaux), change, travaux)

    def test_contre_offre_et_prix_affiche(self):
        f = {"modele": "iPhone 13", "achat": 100, "objectif": 40}
        # Sous 60 €, Vinted refuse l'offre. Ailleurs, elle reste possible.
        n = conseil.negociation(f | {"cible": 85, "offre_recue": 75})
        self.assertNotIn("offre", n)
        n = conseil.negociation(f | {"cible": 85, "offre_recue": 75, "plateforme": "Leboncoin"})
        self.assertLessEqual(n["offre"], n["plafond"])
        n = conseil.negociation(f | {"cible": 105, "offre_recue": 90, "offre_emise": 20})
        self.assertGreaterEqual(n["offre"], 60)
        self.assertLessEqual(n["offre"], n["plafond"])
        for cible in (120, 160, 400):
            n = conseil.negociation(f | {"cible": cible, "offre_recue": 130})
            self.assertLessEqual(n.get("offre", 0), min(100, n["plafond"]))

    def test_prix_de_vente(self):
        f = dict(self.fiche, taux=12.3)
        v = conseil.vente(f)
        marge = lambda prix: expert.calcul(
            dict(f, statut="Vendu", vente=prix, cible=prix)
        )
        gain = lambda prix: prix - marge(prix)["cout"]
        self.assertGreaterEqual(gain(v["plancher"]), 40)
        self.assertLess(gain(v["plancher"] - 1), 40)
        self.assertGreaterEqual(gain(v["perte"]), 0)
        self.assertLess(gain(v["perte"] - 1), 0)
        self.assertTrue(v["serre"])

    def test_controles_et_alertes(self):
        with self.assertRaises(ValueError):
            stock.sauver(self.base, MOI, dict(self.fiche, controles="autre:ok"))
        with self.assertRaises(ValueError):
            stock.sauver(self.base, MOI, dict(self.fiche, batterie="101"))
        tous = ";".join(f"{k}:ok" for k in conseil.CONTROLES)
        ident = stock.sauver(
            self.base, MOI, dict(self.fiche, controles=tous, batterie="88")
        )
        self.assertEqual(self.lire(ident)["controles"], tous)
        c = conseil.conseil(dict(self.fiche, controles="icloud:ko"))
        self.assertIn("n’achète pas", c["alertes"][0])
        c = conseil.conseil(dict(self.fiche, statut="À vendre", controles="son:ok"))
        self.assertIn("13 contrôles à faire", c["alertes"][0])
        c = conseil.conseil(dict(self.fiche, statut="À vendre", controles=tous))
        self.assertEqual(c["alertes"], [])
        c = conseil.conseil(dict(self.fiche, modele="Lot RAM"))
        self.assertEqual((c["alertes"], c["questions"]), ([], ""))

    def test_actions_du_jour(self):
        jour = 86400
        maintenant = time.mktime((2026, 12, 24, 12, 0, 0, 0, 0, -1))

        def action(jours=0, **k):
            f = dict(self.fiche, version=1, depuis=maintenant - jours * jour)
            return conseil.a_faire(f | k, maintenant) or (None, "")

        self.assertEqual(action(statut="Vendu"), (None, ""))
        self.assertIn(
            "aujourd’hui", action(statut="En ligne", relance="2026-12-24")[1]
        )
        self.assertIn("22/12", action(statut="Piste", relance="2026-12-22")[1])
        self.assertEqual(action(statut="Piste", relance="2026-12-25"), (None, ""))
        self.assertEqual(action(statut="À réparer")[0], 0)
        vus = "icloud:ok;imei:ok;mdm:ok"
        self.assertEqual(action(statut="À réparer", controles=vus), (None, ""))
        self.assertIn("8 jours", action(8, statut="À réparer", controles=vus)[1])
        self.assertIn("Discord", action(statut="À vendre", version=0)[1])
        self.assertIn("pas encore en ligne", action(statut="À vendre")[1])
        # Baisse conseillée : jamais sous le prix qui fait perdre de l'argent.
        f = dict(statut="En ligne", controles=vus)
        self.assertIn("186", action(15, **f, prix_affiche=200)[1])
        self.assertIn("150", action(15, **f, prix_affiche=155)[1])
        self.assertIn("plus bas sans perte", action(15, **f, prix_affiche=150)[1])

    def test_modeles_proches_jamais_confondus(self):
        lire = crm_lecture.analyse.modele_depuis_texte
        for texte, attendu in (
            ("iPhone 16e 128 Go", "iPhone 16e"),
            ("iPhone 16 e 128", "iPhone 16e"),
            ("iPhone 17 Air", "iPhone Air"),
            ("iPhone 16 e caricatore", "iPhone 16"),
            ("iPhone 16 Plus", "iPhone 16 Plus"),
            ("iPhone 13 e cover", "iPhone 13"),
        ):
            self.assertEqual(lire(texte), attendu, texte)

    def test_annonce_collee(self):
        def lire(texte):
            r = crm_lecture.lire(self.base, texte)
            return r["fiche"], r["avis"], " | ".join(r["alertes"])

        f, avis, _ = lire(
            "iPhone 13 128 Go écran cassé 80 €\nSeul l'écran est fissuré. Batterie 87 %."
        )
        self.assertEqual(avis, "Chiffré")
        self.assertEqual(
            [f[k] for k in ("modele", "stockage", "achat", "protection", "batterie")],
            ["iPhone 13", "128", 80, 4.7, "87"],
        )
        self.assertGreater(f["cible"], 0)
        # Prêt à enregistrer tel quel.
        f = self.lire(stock.sauver(self.base, MOI, f))
        self.assertEqual(f["statut"], "Piste")

        page = """Accueil
Téléphones portables
iPhone 13 Pro
iPhone 13 Pro 256 Go vitre avant cassée
120,00 €
126,70 €
Inclut la Protection acheteurs
Modèle
iPhone 13 Pro
Couleur
Bleu
Simlockage
Déverrouillé
État de la batterie
85 % - 89 %
Écran cassé, iCloud déconnecté. Acheté 1159 € neuf. Réparation 90 €.
Envoi à partir de 2,88 €
Dressing du membre
iPhone 11 64 Go bloqué iCloud
45,00 €"""
        f, avis, alertes = lire(page)
        self.assertEqual(
            [f[k] for k in ("modele", "stockage", "achat", "couleur", "sim", "batterie")],
            ["iPhone 13 Pro", "256", 120, "Bleu", "Déverrouillé", "85"],
        )
        self.assertEqual((avis, f["controles"]), ("Chiffré", ""))
        self.assertIn("demande quand même la preuve", alertes)

        # Seul le prix protégé est affiché.
        f, _, _ = lire("iPhone 12 64 Go écran HS\n84,70 € incl. Protection acheteurs")
        self.assertEqual(f["achat"], 80)
        # Verrouillé : à écarter, sans offre ni marge.
        f, avis, _ = lire("iPhone 12 bloqué iCloud 40€\nécran cassé")
        self.assertEqual((avis, f["controles"], f["cible"]), ("À écarter", "icloud:ko", 0))
        c = conseil.conseil(f | {"cible": 135})
        self.assertEqual(c["negociation"]["avis"], "À écarter")
        self.assertNotIn("questions", c)
        # Doutes : jamais de marge affichée.
        f, avis, _ = lire("iPhone 13 tombé dans l'eau ne s'allume plus 50€")
        self.assertEqual((avis, f["cible"]), ("À vérifier", 0))
        f, avis, _ = lire("Samsung Galaxy S21 128 Go écran cassé\n60 €")
        self.assertEqual((avis, f["modele"]), ("À vérifier", "Samsung Galaxy S21"))
        _, avis, alertes = lire("iPhone 13 écran cassé\n70 €\nModèle\niPhone 11")
        self.assertEqual(avis, "À vérifier")
        self.assertIn("la fiche dit iPhone 11", alertes)
        f, _, alertes = lire("iPhone 13 écran cassé, acheté 900 €, port 5 €")
        self.assertEqual(f["achat"], 0)
        self.assertIn("Prix non trouvé", alertes)
        _, avis, _ = lire("iPhone 13 écran cassé 90 €\npaiement paypal entre amis")
        self.assertEqual(avis, "À écarter")
        for texte in (None, "", "Vélo 80 €", "x" * 20001, "https://www.vinted.fr/items/12"):
            with self.assertRaises(ValueError):
                crm_lecture.lire(self.base, texte)

    def test_capacite_impossible_sans_cote(self):
        self.assertIsNone(expert.cote(self.base, "iPhone 13", 64)[0])
        self.assertGreater(expert.cote(self.base, "iPhone 13", 128)[0], 0)

    def test_ouvrir_sans_discord(self):
        import crm_seul

        with self.assertRaises(RuntimeError):
            crm_seul.proprietaire(self.base)
        stock.sauver(self.base, MOI, self.fiche)
        self.assertEqual(crm_seul.proprietaire(self.base), MOI)
        # Deux propriétaires : on ne devine pas, sauf si le service a déjà noté le bon.
        stock.sauver(self.base, MOI + 1, self.fiche)
        with self.assertRaises(RuntimeError):
            crm_seul.proprietaire(self.base)
        self.base.interne("crm_proprietaire", MOI)
        self.assertEqual(crm_seul.proprietaire(self.base), MOI)

    def test_conseil_sur_une_fiche_neuve(self):
        """Dans une fiche neuve, les montants non saisis arrivent vides."""
        vide = dict.fromkeys(stock.TEXTES, "") | dict.fromkeys(stock.SOMMES, "")
        c = conseil.conseil(vide | {"modele": "iPhone 13", "statut": "Piste"})
        self.assertEqual(c["negociation"]["avis"], "À chiffrer")
        for statut in stock.STATUTS:
            conseil.conseil(vide | {"modele": "iPhone 13", "statut": statut, "cible": "190"})

    def test_vieille_fiche_ne_bloque_pas_le_crm(self):
        ident = stock.sauver(self.base, MOI, dict(self.fiche, statut="À réparer"))
        with self.base.cnx() as db:
            db.execute(
                "UPDATE crm_fiche SET contenu=json_set(contenu,'$.controles','ancien:ok;son:ko')"
            )
            db.execute("UPDATE suivi SET vendu_le=1, prix_vente=NULL")
        self.assertEqual(self.lire(ident)["afaire"]["rang"], 0)
        crm_flux.donnees(self.base, MOI)
        piste = stock.sauver(self.base, MOI, self.fiche)
        with self.assertRaises(ValueError):
            conseil.creer_brouillon(self.base, MOI, piste)

    def test_date_d_entree_dans_l_etape(self):
        ident = stock.sauver(self.base, MOI, self.fiche)
        with self.base.cnx() as db:
            db.execute(
                "UPDATE crm_fiche SET contenu=json_set(contenu,'$.depuis',1000)"
            )
        stock.sauver(self.base, MOI, dict(self.lire(ident), achat=70))
        self.assertEqual(self.lire(ident)["depuis"], 1000)
        stock.sauver(self.base, MOI, dict(self.lire(ident), statut="Commandé"))
        self.assertGreater(self.lire(ident)["depuis"], time.time() - 60)

    def test_annonce_ne_promet_rien_de_non_verifie(self):
        a = conseil.annonce(dict(self.fiche, panne="Écran cassé"))
        self.assertEqual(a["titre"], "iPhone 13 128 Go")
        for mot in ("remplacé", "fonctionnel", "déconnecté", "Batterie :"):
            self.assertNotIn(mot, a["description"])
        self.assertIn("Capacité de la batterie", a["a_confirmer"])
        a = conseil.annonce(
            dict(
                self.fiche,
                travaux="écran OLED",
                batterie="88",
                controles="cameras:ok;son:ko;icloud:ok;efface:ok",
            )
        )
        self.assertIn("écran remplacé · batterie 88 %", a["titre"])
        # L'origine de la pièce n'est pas notée : l'annonce ne l'invente pas, elle la demande.
        self.assertNotIn("origine", a["description"])
        self.assertIn("Pièce d’origine ou compatible", a["a_confirmer"])
        self.assertIn("À savoir : défaut de son", a["description"])
        self.assertIn("téléphone effacé", a["description"])

    def test_annonce_respecte_les_regles_du_site(self):
        f = dict(
            self.fiche,
            travaux="écran remplacé",
            pieces_origine=conseil.PIECES[0],
            sim="Déverrouillé",
            couleur="Bleu",
            batterie="84",
        )
        a = conseil.annonce(f)
        self.assertIn("n’est pas d’origine", a["description"])
        self.assertIn("pièce inconnue", a["description"])
        self.assertIn("80 à 84 %", a["details"])
        self.assertNotIn("Couleur", a["a_confirmer"])
        tranches = [conseil.tranche_batterie(x) for x in ("100", "95", "94", "79", "")]
        self.assertEqual(
            tranches,
            ["95 à 100 %", "95 à 100 %", "90 à 94 %", "Moins de 80 %", "Inconnu"],
        )
        c = conseil.conseil(f | {"statut": "À vendre", "batterie": "72"})
        self.assertIn("sous 80 %", c["alertes"][0])
        self.assertTrue(c["photos"])
        # Offre impossible sur le site au-delà de 40 % de remise.
        trop = conseil.negociation(dict(self.fiche, achat=200, protection=10.7))
        self.assertIn("40 %", trop["detail"])
        self.assertLess(conseil.nego.REMISE_MAX, conseil.REMISE_VINTED)
        accord = conseil.negociation(dict(self.fiche, offre_recue=50))
        self.assertIn("ne réserve pas", accord["detail"])

    def test_delai_de_reclamation(self):
        f = dict(self.fiche, statut="À réparer", version=1, date=time.time())
        self.assertIn("2 jours pour réclamer", conseil.a_faire(f)[1])
        # Verrouillé à la réception : l'urgence, pas un rappel de contrôle.
        f["controles"] = "icloud:ko"
        self.assertEqual(conseil.a_faire(f)[0], 0)
        self.assertIn("réclame tout de suite", conseil.a_faire(f)[1])
        self.assertIn("teste tout avant de démonter", conseil.conseil(f)["alertes"][1])
        # Délai passé, ou achat fait ailleurs : on n'annonce pas un droit qui n'existe pas.
        vieux = f | {"date": time.time() - 5 * 86400}
        self.assertNotIn("Vinted", conseil.a_faire(vieux)[1])
        ailleurs = f | {"plateforme": "Leboncoin"}
        self.assertNotIn("Vinted", conseil.a_faire(ailleurs)[1])
        self.assertNotIn("Vinted", " ".join(conseil.conseil(ailleurs)["alertes"]))

    def test_annonce_garde_les_sigles(self):
        a = conseil.annonce(dict(self.fiche, controles="imei:ko;biometrie:ko;charge:ko"))
        self.assertIn("À savoir : IMEI bloqué, Face ID ou Touch ID", a["description"])
        self.assertIn(", problème de charge.", a["description"])

    def test_piece_a_commander(self):
        verifie = {"controles": "icloud:ok;imei:ok;mdm:ok"}

        def lire(**champs):
            f = self.fiche | {"statut": "À réparer", "panne": "Écran cassé", "travaux": "", "version": 1} | verifie | champs
            action = conseil.a_faire(f)
            return conseil.a_commander(f), action and action[1]

        self.assertEqual(lire(), ("Écran", "Écran à commander"))
        self.assertEqual(lire(panne="Écran"), ("Écran", "Écran à commander"))  # écrit par le calculateur
        self.assertEqual(lire(statut="Commandé"), ("", None))  # à vérifier avant de payer son écran
        self.assertEqual(lire(statut="Commandé", commande_piece="À commander")[0], "Écran")
        self.assertEqual(lire(panne="Batterie faible"), ("", None))
        self.assertEqual(lire(panne="Batterie faible", commande_piece="À commander"), ("Pièce", "Pièce à commander"))
        self.assertEqual(lire(panne="Vitre arrière cassée"), ("", None))
        self.assertEqual(lire(travaux="Écran remplacé"), ("", None))
        self.assertEqual(lire(commande_piece="Reçue"), ("", None))
        self.assertEqual(lire(controles="icloud:ko")[0], "")  # téléphone bloqué : rien à acheter
        self.assertIn("Vérifie le compte", lire(controles="")[1])
        ancien = time.time() - 9 * 86400
        self.assertEqual(lire(commande_piece="Commandée", depuis=ancien)[1], "Pièce commandée, à réparer depuis 9 jours")

    def test_mode_d_emploi_a_jour(self):
        """Chaque bouton ou champ cité dans MODE_EMPLOI_CRM.md existe, mot pour mot."""
        ici = Path(__file__).parent
        noms = ("atelier.html", "atelier.js", "atelier_flux.js", "expert_discord.py", "crm_stock.py", "service.py")
        ecrans = "".join((ici / n).read_text(encoding="utf-8") for n in noms).replace("&amp;", "&")
        texte = (ici.parent / "MODE_EMPLOI_CRM.md").read_text(encoding="utf-8")
        for nom in set(re.findall(r"« ([^»]+) »", texte)):
            self.assertIn(nom.removesuffix(" (€)"), ecrans)

    def test_brouillon_depuis_une_fiche(self):
        import base64

        f = dict(self.fiche, statut="À vendre")
        sans = stock.sauver(self.base, MOI, f)
        with self.assertRaisesRegex(ValueError, "photo"):
            conseil.creer_brouillon(self.base, MOI, sans)
        photo = base64.b64encode(PHOTO.read_bytes()).decode()
        volee = stock.sauver(
            self.base, MOI, f | {"ajouts": [photo], "controles": "imei:ko"}
        )
        with self.assertRaisesRegex(ValueError, "IMEI"):
            conseil.creer_brouillon(self.base, MOI, volee)
        ident = stock.sauver(self.base, MOI, f | {"ajouts": [photo]})
        with self.assertRaises(ValueError):
            conseil.creer_brouillon(self.base, 6, ident)
        ref = conseil.creer_brouillon(self.base, MOI, ident)
        d = brouillons.lire(ref)
        self.assertEqual(
            (d["statut"], d["prix"], len(d["photos"])), ("à relire", "206,00", 1)
        )
        fiche = self.lire(ident)
        self.assertEqual(fiche["brouillon"], "brouillon" + ref)
        self.assertEqual(fiche["publication"], "Brouillon")
        with self.assertRaises(ValueError):
            conseil.creer_brouillon(self.base, MOI, ident)
        liens = crm_flux.donnees(self.base, MOI)["liens"]
        self.assertEqual(liens["brouillon" + ref], ident)


class Journal(Socle):
    def test_changements_lisibles(self):
        ident = stock.sauver(self.base, MOI, self.fiche | {"relance": "2026-12-28"})
        f = self.lire(ident)
        stock.sauver(
            self.base,
            MOI,
            f | {"achat": 75.5, "statut": "À réparer", "relance": "", "batterie": "86", "controles": "icloud:ok"},
        )
        lignes = [x["detail"].replace("\xa0", " ") for x in crm_flux.historique(self.base, MOI, ident)]
        self.assertIn("Prix d’achat : 80 €", lignes[1])
        self.assertIn("Relance : 28/12/2026", lignes[1])
        for attendu in (
            "Étape : Piste → À réparer",
            "Prix d’achat : 80 € → 75,50 €",
            "Relance : 28/12/2026 → effacé",
            "Batterie : 86 %",
            "Contrôles mis à jour",
        ):
            self.assertIn(attendu, lignes[0])


class Depenses(Socle):
    def liste(self, qui=MOI):
        with self.base.cnx() as db:
            return crm_depenses.liste(db, qui)

    def test_ajout_suppression_et_retour(self):
        ident = crm_depenses.ajouter(
            self.base, MOI, {"motif": "  Kit de   tournevis ", "montant": "24,99", "jour": "2026-12-02"}
        )
        attendu = {"id": ident, "jour": "2026-12-02", "motif": "Kit de tournevis", "montant": 24.99, "supprimee": False}
        self.assertEqual(self.liste(), [attendu])
        self.assertEqual(self.liste(MOI + 1), [])
        with self.assertRaises(ValueError):
            crm_depenses.basculer(self.base, MOI + 1, ident, False)
        self.assertEqual((crm_depenses.total(self.base, MOI), crm_depenses.total(self.base, MOI + 1)), (24.99, 0))
        crm_depenses.basculer(self.base, MOI, ident, False)
        self.assertEqual(crm_depenses.total(self.base, MOI), 0)
        self.assertTrue(self.liste()[0]["supprimee"])
        with self.assertRaises(ValueError):  # double clic
            crm_depenses.basculer(self.base, MOI, ident, False)
        crm_depenses.basculer(self.base, MOI, ident, True)
        self.assertEqual(self.liste(), [attendu])
        crm_depenses.basculer(self.base, MOI, ident, False)
        with self.base.cnx() as db:
            db.execute("UPDATE crm_depense SET supprime=supprime-31*86400")
        stock.preparer(self.base)
        self.assertEqual(self.liste(), [])

    def test_meme_envoi_corrige(self):
        d = {"motif": "Colle", "montant": 10, "jour": "2026-01-02", "nonce": "a" * 32}
        ident = crm_depenses.ajouter(self.base, MOI, d)
        self.assertEqual(crm_depenses.ajouter(self.base, MOI, d), ident)
        with self.assertRaises(ValueError):
            crm_depenses.ajouter(self.base, MOI, d | {"montant": 12})
        crm_depenses.ajouter(self.base, MOI + 1, d)  # un autre propriétaire n'est pas gêné
        self.assertEqual(crm_depenses.total(self.base, MOI), 10)

    def test_saisies_refusees(self):
        bon = {"motif": "Colle", "montant": 5, "jour": "2026-12-02"}
        demain = (date.today() + timedelta(days=5)).isoformat()
        for faux in (
            {"motif": " "}, {"motif": "x" * 121}, {"montant": 0}, {"montant": -3}, {"montant": "nan"}, {"montant": ""},
            {"montant": 1e9}, {"jour": ""}, {"jour": "2026-13-40"}, {"jour": "02/12/2026"}, {"jour": demain},
        ):
            with self.subTest(faux), self.assertRaises((ValueError, ArithmeticError)):
                crm_depenses.ajouter(self.base, MOI, bon | faux)
        self.assertEqual(self.liste(), [])


class Navigateur(Socle):
    async def asyncSetUp(self):
        prise = socket.socket()
        prise.bind(("127.0.0.1", 0))
        port = prise.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        app = web.AppRunner(crm_local.application(self.base, MOI, port))
        await app.setup()
        self.addAsyncCleanup(app.cleanup)
        await web.SockSite(app, prise).start()
        pw = await async_playwright().start()
        self.addAsyncCleanup(pw.stop)
        nav = await pw.chromium.launch(channel="chrome", headless=True)
        self.addAsyncCleanup(nav.close)
        self.page = await nav.new_page(viewport={"width": 1360, "height": 850})
        self.page.set_default_timeout(5000)
        self.erreurs = []
        self.page.on("pageerror", lambda e: self.erreurs.append(str(e)))
        self.addCleanup(lambda: self.assertEqual(self.erreurs, []))

    async def ouvrir(self, onglet=0):
        await self.page.goto(self.url)
        await self.page.wait_for_selector(".hero")
        if onglet:
            await self.page.click(f"nav [data-tab='{onglet}']")

    async def attendre(self, condition):
        """Comme wait_for_function, que la politique de sécurité de la page interdit."""
        for _ in range(100):
            if await self.page.evaluate(condition):
                return
            await asyncio.sleep(0.05)
        self.fail("Jamais vrai : " + condition)

    async def valeur(self, nom):
        return await self.page.input_value(f"#form [name={nom}]")


class Serveur(Socle):
    """Le CRM n'obéit qu'à sa propre page, et refuse proprement une donnée absurde."""

    async def asyncSetUp(self):
        prise = socket.socket()
        prise.bind(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{prise.getsockname()[1]}"
        app = web.AppRunner(crm_local.application(self.base, MOI, prise.getsockname()[1]))
        await app.setup()
        self.addAsyncCleanup(app.cleanup)
        await web.SockSite(app, prise).start()
        self.ident = stock.sauver(self.base, MOI, self.fiche)
        self.web = await self.enterAsyncContext(aiohttp.ClientSession())
        self.entetes = {"Origin": self.url, "X-Atelier": (await self.donnees())["cles"]}

    async def donnees(self):
        async with self.web.get(self.url + "/donnees") as r:
            self.assertEqual(r.status, 200)
            return await r.json()

    async def poster(self, route, corps, **entetes):
        envoyes = {k: v for k, v in (self.entetes | entetes).items() if v is not None}
        async with self.web.post(self.url + route, json=corps, headers=envoyes) as r:
            return r.status

    async def test_une_autre_page_ne_peut_rien_faire(self):
        depense = {"motif": "Colle", "montant": "5", "jour": f"{date.today()}"}
        for change in (
            {"Origin": "https://exemple.fr"},
            {"Origin": None},
            {"X-Atelier": "faux"},
            {"X-Atelier": None},
            {"Host": "exemple.fr"},
            {"Sec-Fetch-Site": "cross-site"},
        ):
            with self.subTest(change):
                self.assertEqual(await self.poster("/depense", depense, **change), 403)
        for route in ("/donnees", "/livre?sens=ventes&annee=2026", "/archives"):
            for change in ({"Host": "exemple.fr"}, {"Sec-Fetch-Site": "cross-site"}):
                async with self.web.get(self.url + route, headers=change) as r:
                    self.assertEqual(r.status, 403, (route, change))
        self.assertEqual((await self.donnees())["depenses"], [])
        self.assertEqual(await self.poster("/depense", depense), 200)

    async def test_donnees_absurdes_refusees_sans_rien_changer(self):
        avant = (await self.donnees())["fiches"]
        geant = 10**30
        for route, corps in (
            ("/supprimer", {"id": {}, "version": 1}),
            ("/supprimer", {"id": geant, "version": 1}),
            ("/restaurer", {"id": geant}),
            ("/depense", {"id": geant}),
            ("/brouillon/100", "texte"),
            ("/fiche", self.fiche | {"id": {"a": 1}}),
            ("/fiche", self.fiche | {"id": 1.5}),
            ("/fiche", self.fiche | {"achat": float("1e308")}),
            ("/fiche", self.fiche | {"achat": -1}),
            ("/fiche", []),
            ("/lot", {"id": "s²", "avant": 1, "n": 1, "prix": 1}),
        ):
            with self.subTest(route=route, corps=corps):
                self.assertEqual(await self.poster(route, corps), 400)
        async with self.web.get(self.url + f"/photo/{geant}") as r:
            self.assertEqual(r.status, 400)
        self.assertEqual((await self.donnees())["fiches"], avant)


class Demo(unittest.IsolatedAsyncioTestCase):
    async def test_demo_sans_toucher_a_la_vraie_base(self):
        """Tous les onglets s'ouvrent, et rien ne sort du dossier temporaire."""
        self.enterContext(patch.object(brouillons, "DOSSIER", brouillons.DOSSIER))
        dossier = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        vraie = moteur.Base
        ouvertes = []
        self.enterContext(patch.object(moteur, "Base", lambda cfg, chemin: ouvertes.append(chemin) or vraie(cfg, chemin)))
        prise = socket.socket()
        prise.bind(("127.0.0.1", 0))
        port = prise.getsockname()[1]
        prise.close()
        ouvert = asyncio.Event()
        tache = asyncio.create_task(crm_demo.servir(dossier, port, lambda adresse: ouvert.set()))
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                await asyncio.wait_for(ouvert.wait(), 30)
            async with async_playwright() as pw:
                nav = await pw.chromium.launch(channel="chrome", headless=True)
                page, erreurs = await nav.new_page(), []
                page.on("pageerror", lambda e: erreurs.append(str(e)))
                await page.goto(f"http://127.0.0.1:{port}")
                await page.wait_for_selector(".hero")
                self.assertTrue(await page.is_visible("#demo"))
                self.assertFalse(await page.is_visible("#perime"))
                for onglet in range(await page.locator("nav [data-tab]").count()):
                    await page.click(f"nav [data-tab='{onglet}']")
                    await asyncio.sleep(0.1)
                    self.assertTrue(await page.locator("#vue .panel, #vue .card").count(), onglet)
                self.assertEqual(erreurs, [])
                await nav.close()
        finally:
            tache.cancel()
            await asyncio.gather(tache, return_exceptions=True)
        self.assertEqual([Path(c).parent for c in ouvertes], [dossier])
        self.assertEqual(brouillons.DOSSIER, dossier / "Brouillons")


class Interface(Navigateur):
    async def test_brouillon_en_attente_modifiable(self):
        """Sans Codex, l'annonce s'écrit à la main au lieu de rester bloquée."""
        brouillons.creer("77", [Path(PHOTO).read_bytes()], choix=brouillons.options("120", "", False))
        await self.ouvrir(7)
        await self.page.click("[data-draft]")
        await self.page.get_by_text("Tu peux l’écrire toi-même").wait_for()
        self.assertEqual(await self.page.input_value("#draftform [name=a_confirmer]"), "")
        await self.page.fill("#draftform [name=titre]", "iPhone 13")
        await self.page.fill("#draftform [name=description]", "Écran neuf")
        await self.page.click("#sauveDraft")
        await self.page.wait_for_selector("#draft", state="hidden")
        f = brouillons.lire("77")
        self.assertEqual((f["titre"], f["description"], f["prix"], f["statut"]), ("iPhone 13", "Écran neuf", "120,00", "à relire"))

    async def test_ecrans_a_commander(self):
        """Une boutique qui a tout passe devant, le port ne compte qu'une fois, et « Commandée » retire la fiche."""
        offres = [
            {"modele": m, "qualite": "OLED hard", "fournisseur": b, "prix_ttc": p, "port": port, "url": "https://exemple.test/" + b, "date": "2026-12-23", "notes": "", "rupture": False}
            for m, b, p, port in (("iPhone 13", "Alpha", 50, 3), ("iPhone 12", "Alpha", 40.5, 3), ("iPhone 13", "Beta", 30, 0), ("iPhone 13", "Gamma", 20, None))
        ]
        offres.append(offres[0] | {"prix_ttc": 1, "rupture": True})
        idents = [stock.sauver(self.base, MOI, self.fiche | {"modele": m, "statut": "À réparer", "panne": "Écran cassé", "controles": "icloud:ok;imei:ok;mdm:ok"}) for m in ("iPhone 13", "iPhone 12")]
        with patch.object(crm_local.expert_mobile, "ecrans", return_value=offres):
            await self.ouvrir(3)
            texte = " ".join((await self.page.inner_text("#achats")).split())
            self.assertIn("Écrans à commander · 2", texte)
            self.assertRegex(texte, r"Alpha 2 sur 2 90,50 € 3 € 93,50 € Beta 1 sur 2 30 € 0 € 30 € Gamma 1 sur 2 20 € à vérifier 20 €")
            self.assertEqual(await self.page.locator("#commande a").count(), 2)
            await self.page.click(f"#commande [data-id='{idents[0]}']")
            await self.page.click("#extras summary:has-text('Atelier')")
            await self.page.select_option("#form [name=commande_piece]", "Commandée")
            await self.page.click("#form .primary")
            await self.page.wait_for_selector("#achats h2:has-text('· 1')")
        with self.base.cnx() as db:
            self.assertIn("Pièce : Commandée", db.execute("SELECT detail FROM crm_journal ORDER BY id DESC").fetchone()[0])

    async def test_meme_plafond_que_le_serveur(self):
        p = self.page
        expert.regler(self.base, {"taux": 12.3, "reserve": 15, "protection": True})
        await self.ouvrir()
        await p.click("#new")
        await p.fill("#form [name=modele]", "iPhone 13")
        await p.locator("#form [name=modele]").blur()
        await self.attendre("document.querySelector('[name=cible]').value")
        await p.fill("#form [name=achat]", "80")
        self.assertEqual(await self.valeur("protection"), "4.7")
        self.assertEqual(await self.valeur("taux"), "12.3")
        await p.fill("#form [name=pieces]", "60")
        champs = "achat pieces port protection reserve cible objectif taux".split()
        f = {k: await self.valeur(k) or 0 for k in champs}
        c = expert.calcul(f)
        texte = (await p.inner_text("#simulation")).replace("\u202f", "")
        for v in (c["cout"], c["seuil"], c["marge"], c["maximum"]):
            self.assertIn(f"{v:.2f}".replace(".", ","), texte)
        # Le stockage change la cote, sauf si le prix a été saisi à la main.
        avant = await self.valeur("cible")
        await p.fill("#form [name=stockage]", "512")
        await p.locator("#form [name=stockage]").blur()
        await self.attendre(
            f"document.querySelector('[name=cible]').value!=='{avant}'"
        )
        await p.fill("#form [name=cible]", "123")
        await p.fill("#form [name=stockage]", "128")
        await p.locator("#form [name=stockage]").blur()
        await self.attendre(
            "document.querySelector('#cote').textContent.includes('190')"
        )
        self.assertEqual(await self.valeur("cible"), "123")
        # Main propre : la protection retirée ne revient pas.
        await p.fill("#form [name=protection]", "0")
        await p.fill("#form [name=achat]", "90")
        self.assertEqual(await self.valeur("protection"), "0")

    async def test_reglages_et_calculateur(self):
        p = self.page
        stock.sauver(self.base, MOI, self.fiche)
        await self.ouvrir(4)
        ligne = p.locator("#rows tr", has_text="iPhone 13 ·")
        avant = await ligne.inner_text()
        await p.fill("#reglages [name=taux]", "12.3")
        await p.check("#reglages [name=appliquer]")
        await p.click("#reglages .primary")
        await p.get_by_text("Réglages enregistrés.").wait_for()
        self.assertNotEqual(await ligne.inner_text(), avant)
        self.assertEqual(self.lire()["taux"], 12.3)
        cible = expert.catalogue(self.base)["iPhone 13"]
        budget = cible["cible"] * (1 - 0.123) - cible["ecran"] - 15 - 15 - 40
        attendu = f"{(budget - 0.7) / 1.05:.2f}"[:-1].replace(".", ",")
        self.assertIn(attendu, await ligne.inner_text())
        # Détailler reprend le même plafond, sans compter le port deux fois.
        await ligne.get_by_role("button").click()
        self.assertIn(attendu, await p.inner_text("#simulation"))
        self.assertEqual(
            (await self.valeur("port"), await self.valeur("frais")), ("5", "10")
        )

    async def test_import_ecran_casse(self):
        self.annonce(7, "iPhone 13 128 Go écran cassé", 80)
        self.annonce(8, "iPhone 13 ne s'allume plus", 40)
        self.annonce(9, "iPhone 13 vitre avant cassée 512", 90, stockage=512)
        p = self.page
        await self.ouvrir(6)
        await p.locator("[data-import]").first.wait_for()
        lignes = p.locator("#aRows tr", has_text="écran cassé")
        await lignes.locator("[data-import]").click()
        self.assertEqual(await self.valeur("pieces"), "60")
        self.assertEqual(await self.valeur("cible"), "190")
        self.assertEqual(await self.valeur("frais"), "10")  # joint et colis, comme dans les réglages
        self.assertIn("15,30", await p.inner_text("#simulation"))
        await p.keyboard.press("Escape")
        await p.locator("#aRows tr", has_text="allume").locator("[data-import]").click()
        self.assertEqual(await self.valeur("cible"), "")
        self.assertIn("à chiffrer", await p.inner_text("#simulation"))
        await p.locator("#cote", has_text="190").wait_for()
        self.assertEqual(await self.valeur("cible"), "")
        await p.keyboard.press("Escape")
        await p.locator("#aRows tr", has_text="512").locator("[data-import]").click()
        cote = expert.cote(self.base, "iPhone 13", 512)[0]
        self.assertGreater(cote, 190)
        await self.attendre(f"document.querySelector('[name=cible]').value==='{cote:g}'")

    async def test_cote_hors_service_et_prix_manuel(self):
        p=self.page
        await self.ouvrir()
        await p.click("#new")
        await p.fill("#form [name=modele]", "iPhone 13")
        await p.press("#form [name=modele]", "Tab")
        await self.attendre("document.querySelector('[name=cible]').value==='190'")
        await p.route("**/cote?*",lambda r:r.fulfill(status=500))
        await p.fill("#form [name=stockage]","256")
        await p.press("#form [name=stockage]","Tab")
        await p.locator("#cote",has_text="indisponible").wait_for()
        self.assertEqual(await self.valeur("cible"),"")
        self.assertIn("190",await p.inner_text("#cote"))
        await p.fill("#form [name=stockage]","512")
        await p.press("#form [name=stockage]","Tab")
        await p.locator("#cote",has_text="indisponible").wait_for()
        self.assertIn("190",await p.inner_text("#cote"))
        await p.unroute("**/cote?*")
        await p.fill("#form [name=cible]","154")
        await p.fill("#form [name=stockage]","128")
        await p.press("#form [name=stockage]","Tab")
        await p.locator("#cote",has_text="190").wait_for()
        self.assertEqual(await self.valeur("cible"),"154")
        await p.evaluate("""() => {
            document.querySelector('#fiche').close();
            window.temoin = {id:'test', modele:'iPhone 13', statut:'Piste', source:'Barème initial', cible:190};
            ouvrir(window.temoin);
        }""")
        await p.fill("#form [name=cible]","175")
        self.assertEqual(await p.evaluate("window.temoin.source"),"Barème initial")

    async def test_pieces_inconnues_jusqu_a_la_saisie(self):
        piste = {"modele": "iPhone 13", "achat": 60, "cible": 190, "objectif": 40, "pieces_inconnues": "oui"}
        stock.sauver(self.base, MOI, piste)
        p = self.page
        await self.ouvrir(1)
        self.assertIn("—", await p.locator("#rows tbody tr").inner_text())
        await p.locator("#rows tbody tr").click()
        self.assertEqual(await self.valeur("pieces"), "")
        await p.locator("#conseil", has_text="À chiffrer").wait_for()
        await p.fill("#form [name=note]", "Autre champ")
        await p.click("#save")
        await self.attendre("!document.querySelector('#fiche').open")
        self.assertEqual(self.lire()["pieces_inconnues"], "oui")
        await p.locator("#rows tbody tr").click()
        await p.fill("#form [name=pieces]", "0")  # rien à changer : c'est une réponse
        await p.locator("#conseil", has_text="Message au vendeur").wait_for()
        await p.click("#save")
        await self.attendre("!document.querySelector('#fiche').open")
        self.assertEqual(self.lire()["pieces_inconnues"], "")

    async def test_rattacher_un_achat(self):
        b, p = self.base, self.page
        b.ajouter_achat(MOI, "iPhone 13", 85, stockage=128)
        await self.ouvrir()
        await p.click("#new")
        await p.fill("#form [name=modele]", "iPhone 13")
        await p.locator("#form [name=modele]").blur()
        self.assertEqual(await self.valeur("stockage"), "128")
        await p.fill("#form [name=achat]", "80")
        await p.select_option("#form [name=statut]", "À réparer")
        await p.click("#save")
        await p.get_by_role("button", name="Compléter l’achat").click()
        self.assertEqual(await self.valeur("achat"), "85")
        await p.click("#save")
        await p.wait_for_selector("#fiche", state="hidden")
        self.assertEqual(len(b.suivi(MOI)), 1)
        self.assertEqual(b.bilan(MOI)["investi_stock"], 85)
        # Et un vrai second exemplaire reste possible.
        b.ajouter_achat(MOI, "iPhone 12", 40)
        await p.click("#refresh")
        await self.attendre("stock.length===2")
        await p.click("#new")
        await p.fill("#form [name=modele]", "iPhone 12")
        await p.select_option("#form [name=statut]", "À réparer")
        await p.click("#save")
        await p.get_by_role("button", name="C’est un autre exemplaire").click()
        await p.wait_for_selector("#fiche", state="hidden")
        self.assertEqual(len(b.suivi(MOI)), 3)

    async def test_conseils_controles_et_annonce(self):
        p = self.page
        await p.context.grant_permissions(["clipboard-read", "clipboard-write"])
        stock.sauver(self.base, MOI, self.fiche)
        await self.ouvrir(1)
        await p.locator("tr[data-id] button").first.click()
        await p.get_by_text("À négocier · 60").wait_for()
        await p.locator("[data-copier='#mNego']").click()
        await p.get_by_role("button", name="Copié").wait_for()
        colle = await p.evaluate("navigator.clipboard.readText()")
        self.assertIn("est-ce que 60\u00a0€ vous conviendrait", colle)
        # Le conseil suit la saisie.
        await p.fill("#form [name=achat]", "150")
        await p.get_by_text("Trop cher").wait_for()
        await p.click("#controles summary")
        await p.fill("[name=pieces]", "40")
        await p.fill("[name=cible]", "200")
        self.assertIn("Marge estimée", await p.inner_text("#simulation"))
        await p.locator("[data-controle=icloud][data-etat=ko]").click()
        self.assertNotIn("€", await p.inner_text("#simulation"))  # bloqué : plus aucune marge, tout de suite
        await p.get_by_text("n’achète pas").wait_for()
        await p.locator("[data-controle=icloud][data-etat=ok]").click()
        await p.locator("[data-controle=son][data-etat=ok]").click()
        self.assertIn("2 sur 14", await p.inner_text("#controles summary"))
        await p.fill("#form [name=achat]", "80")
        await p.set_input_files("#photos", PHOTO)
        await p.select_option("#form [name=statut]", "À vendre")
        await p.click("#save")
        await p.wait_for_selector("#fiche", state="hidden")
        await p.locator("tr[data-id] button").first.click()
        await p.click("#annoncer")
        await p.wait_for_selector("#draft[open]")
        self.assertEqual(
            await p.input_value("#draftform [name=titre]"), "iPhone 13 128 Go"
        )
        self.assertIn(
            "haut-parleurs", await p.input_value("#draftform [name=description]")
        )
        await p.locator("[data-champ=titre]").click()
        self.assertEqual(
            await p.evaluate("navigator.clipboard.readText()"), "iPhone 13 128 Go"
        )
        self.assertTrue(await p.locator("#draft").is_visible())

    async def test_service_perime_et_erreurs(self):
        p = self.page
        await self.ouvrir()
        self.assertTrue(await p.locator("#perime").is_hidden())
        with patch.object(crm_local, "code_change", return_value=True):
            await p.click("#refresh")
            await p.get_by_text("Redémarre-le").wait_for()
        with patch.object(crm_flux, "donnees", side_effect=RuntimeError("secret")):
            r = await p.request.get(self.url + "/donnees")
        self.assertEqual(r.status, 500)
        self.assertNotIn("secret", await r.text())
        for chemin in ("/archives?debut=" + "9" * 30, "/cote?modele=x&stockage=9"):
            self.assertEqual((await p.request.get(self.url + chemin)).status, 200)
        r = await p.request.get(self.url + "/cote?modele=iPhone+13&stockage=abc")
        self.assertEqual(r.status, 400)
        self.assertEqual(
            (await p.request.post(self.url + "/reglages", data={"taux": 5})).status, 403
        )
        depart = {
            Path(__file__): b"autre",
        }
        self.assertTrue(crm_local.code_change(depart))
        self.assertFalse(crm_local.code_change(crm_local.empreinte_code()))

    async def test_tableau_de_bord(self):
        p, b = self.page, self.base
        for i in range(8):
            stock.sauver(b, MOI, dict(self.fiche, statut="À réparer"))
        lot = b.ajouter_achat(MOI, "Lot RAM", 100, quantite=5)
        b.vendre(MOI, lot, 60, 0, 2)
        stock.sauver(b, MOI, dict(self.fiche, statut="Vendu", vente=200))
        await self.ouvrir()
        self.assertEqual(await p.locator(".tache").count(), 6)
        await p.click("#toutes")
        self.assertEqual(await p.locator(".tache").count(), 8)
        carte = p.locator(".card", has_text="Bénéfice du mois")
        gain = f"{b.bilan(MOI)['benefice']:.2f}".replace(".", ",")
        self.assertIn(gain, await carte.inner_text())
        await p.click("nav [data-tab='2']")
        ligne = p.locator("tr", has_text="Lot RAM").first
        self.assertIn("20", await ligne.inner_text())
        self.assertNotIn("sur 5", await ligne.inner_text())
        await p.click("nav [data-tab='0']")
        await p.locator(".tache").first.click()
        self.assertTrue(await p.locator("#fiche").is_visible())
        await p.locator("#extras summary", has_text="négociations").click()
        await p.select_option("#form [name=negociation]", "Offre envoyée")
        self.assertRegex(await self.valeur("relance"), r"^20\d\d-\d\d-\d\d$")

    async def test_demarrage_comme_dans_le_service(self):
        """Le chemin exact utilisé par le service Discord : démarrage, deuxième appel et port déjà pris."""
        from types import SimpleNamespace

        prise = socket.socket()
        prise.bind(("127.0.0.1", 0))
        port = prise.getsockname()[1]
        prise.close()
        bot = SimpleNamespace(base=self.base, proprietaire_id=MOI)
        with (
            patch.object(crm_local, "PORT", port),
            patch.object(crm_local.application, "__defaults__", (port, False)),
        ):
            await crm_local.demarrer(bot)
            self.addAsyncCleanup(bot.crm_runner.cleanup)
            await crm_local.demarrer(bot)
            await self.page.goto(f"http://127.0.0.1:{port}")
            await self.page.wait_for_selector(".hero")
            autre = SimpleNamespace(base=self.base, proprietaire_id=MOI)
            with self.assertRaises(OSError):
                await crm_local.demarrer(autre)
            self.assertFalse(hasattr(autre, "crm_runner"))
            # Lancé une deuxième fois sans Discord, il montre la page déjà ouverte.
            import crm_seul

            vues = []
            await asyncio.wait_for(crm_seul.servir(self.base, vues.append), 10)
            self.assertEqual(vues, [crm_local.URL])

    async def test_restaurer_depuis_le_journal(self):
        p = self.page
        stock.sauver(self.base, MOI, self.fiche)
        await self.ouvrir(1)
        await p.locator("tr[data-id] button").first.click()
        p.once("dialog", lambda d: asyncio.ensure_future(d.accept()))
        await p.click("#effacer")
        await p.wait_for_selector("#fiche", state="hidden")
        self.assertEqual(stock.liste(self.base, MOI), [])
        await p.click("nav [data-tab='10']")
        await p.click("[data-restaurer]")
        await p.get_by_text("Restaurée depuis la corbeille").wait_for()
        self.assertEqual(await p.locator("[data-restaurer]").count(), 0)
        self.assertEqual(self.lire()["modele"], "iPhone 13")

    async def test_service_relance_pendant_une_saisie(self):
        p = self.page
        await self.ouvrir()
        await p.evaluate("db.cles='ancien service'")
        await p.click("#new")
        await p.fill("#form [name=modele]", "iPhone 13")
        await p.click("#save")
        await self.attendre("!document.querySelector('#fiche').open")
        self.assertEqual([f["modele"] for f in stock.liste(self.base, MOI)], ["iPhone 13"])
        # un vrai refus reste un refus : pas de boucle
        await p.evaluate("window.fetch=async()=>new Response('{}',{status:403})")
        self.assertIn("Actualise", await p.evaluate("envoyer('/x',{}).catch(e=>e.message)"))

    async def test_longue_liste_affichee_par_morceaux(self):
        p = self.page
        with self.base.cnx() as db:
            db.executemany(
                "INSERT INTO suivi (user_id,modele,prix_achat,pieces,achete_le,quantite) VALUES (?,?,80,0,?,1)",
                [(MOI, f"iPhone 13 n{i}", time.time() - i) for i in range(450)],
            )
        await self.ouvrir(1)
        lignes = p.locator("#rows tbody tr")
        self.assertEqual((await lignes.count(), await p.inner_text("#combien")), (100, "450 fiches"))
        await p.click("#suite")
        self.assertEqual((await lignes.count(), await p.inner_text("#suite")), (400, "Afficher la suite (50 fiches)"))
        await p.click("#suite")
        self.assertEqual((await lignes.count(), await p.is_visible("#suite")), (450, False))
        # la recherche porte sur toutes les fiches, pas seulement sur celles affichées
        await p.fill("#q", "n449")
        self.assertEqual((await lignes.count(), await p.inner_text("#combien")), (1, "1 sur 450 fiches"))
        await p.fill("#q", "")
        self.assertEqual(await lignes.count(), 100)
        async with p.expect_download() as attente:
            await p.click("#csv")
        contenu = Path(await (await attente.value).path()).read_text(encoding="utf-8")
        self.assertEqual(contenu.count("iPhone 13 n"), 450)

    async def test_depenses_deduites_du_benefice(self):
        p = self.page
        stock.sauver(self.base, MOI, self.fiche | {"statut": "Vendu", "vente": 200, "protection": 5})
        await self.ouvrir()

        async def texte(ou):
            return (await p.inner_text(ou)).replace("\u202f", " ").replace("\xa0", " ")

        self.assertIn("50 €", await texte(".cards .card:first-child"))
        await p.click("nav [data-tab='2']")
        await p.fill("#depense [name=motif]", "<b>Kit</b> de tournevis")
        await p.fill("#depense [name=montant]", "12.35")
        await p.click("#depense button")
        await p.locator("[data-depense]").wait_for()
        self.assertIn("<b>Kit</b> de tournevis", await texte("#vue"))
        cartes = await texte(".cards")
        self.assertIn("37,65 €", cartes)
        self.assertIn("12,35 € de dépenses", cartes)
        self.assertIn("37,65 €", await texte(".bars"))
        await p.click("nav [data-tab='0']")
        self.assertIn("37,65 €", await texte(".cards .card:first-child"))
        await p.click("nav [data-tab='10']")
        self.assertIn("Dépense ajoutée", await texte("#vue"))
        self.assertEqual(await p.locator("tr[data-id^=depense]").count(), 0)
        await p.click("nav [data-tab='2']")
        await p.click("[data-depense]")
        await p.click("#vue details summary")
        self.assertIn("50 €", await texte(".cards .card:nth-child(2)"))
        await p.click("[data-garder]")
        await self.attendre("document.querySelector('.cards').innerText.includes('37,65')")

    async def test_coller_une_annonce(self):
        p = self.page
        await self.ouvrir()
        await p.click("#coller")
        await p.fill("#collage textarea", "Vélo de course 80 €")
        await p.click("#collage .primary")
        await p.get_by_text("Aucun téléphone reconnu").wait_for()
        lien = "https://www.vinted.fr/items/7712-iphone\n"
        await p.fill(
            "#collage textarea", lien + "iPhone 13 128 Go écran cassé 80 €\n<b id=x>gras</b>"
        )
        await p.keyboard.press("Control+Enter")
        await p.wait_for_selector("#fiche", state="visible")
        self.assertEqual(await self.valeur("achat"), "80")
        self.assertEqual(await self.valeur("reference"), "7712")
        self.assertEqual(await p.locator("#x").count(), 0)
        await p.locator("#conseil", has_text="À négocier").wait_for()
        await p.click("#save")
        await p.wait_for_selector("#fiche", state="hidden")
        self.assertEqual(self.lire()["statut"], "Piste")
        # Recollée avec Ctrl+V n'importe où : la fiche existante s'ouvre, sans doublon.
        await p.evaluate(
            """t=>{const d=new DataTransfer();d.setData('text',t);document.activeElement.blur();
            document.dispatchEvent(new ClipboardEvent('paste',{clipboardData:d,bubbles:true,cancelable:true}))}""",
            lien + "iPhone 13 128 Go écran cassé 60 €",
        )
        await p.get_by_text("Déjà dans ton CRM").wait_for()
        self.assertEqual(await self.valeur("achat"), "80")
        self.assertEqual(len(stock.liste(self.base, MOI)), 1)

    async def test_ecrans_le_moins_cher_port_compris(self):
        offres = [
            dict(
                modele="iPhone 13",
                qualite=q,
                fournisseur=f,
                prix_ttc=prix,
                port=port,
                url="https://exemple.test",
                date="2026-12-23",
                notes="",
                rupture=rupture,
            )
            for q, f, prix, port, rupture in (
                ("OLED hard", "PortCher", 40, 9, False),
                ("OLED hard", "Bon", 43, 3.49, False),
                ("OLED hard", "Inconnu", 30, None, False),
                ("OLED hard", "Vide", 10, 1, True),
                ("LCD", "SansPort", 20, None, False),
            )
        ]
        p = self.page
        with patch.object(expert, "ecrans", lambda: offres):
            await self.ouvrir(3)
            ligne = p.locator("#vue .panel").first.locator("tbody tr")
            texte = (await ligne.inner_text()).replace("\u00a0", " ")
            self.assertIn("46,49 €", texte)
            self.assertIn("Bon", texte)
            self.assertIn("SansPort · hors port", texte)
            await ligne.get_by_text("46,49").click()
            await p.wait_for_selector("#fiche", state="visible")
            self.assertEqual(await self.valeur("pieces"), "46.49")

    async def test_import_sans_total_garde_la_protection(self):
        self.annonce(1, "iPhone 13 écran cassé", 80)
        with self.base.cnx() as db:
            db.execute("UPDATE annonces SET total=NULL")
        await self.ouvrir(6)
        await self.page.locator("[data-import]").first.click()
        await self.attendre("document.querySelector('[name=achat]').value==='80'")
        self.assertEqual(await self.valeur("protection"), "4.7")

    async def test_onglet_garde_tri_et_petit_ecran(self):
        p = self.page
        for achat in (80, 20, 50):
            stock.sauver(self.base, MOI, dict(self.fiche, achat=achat))
        await self.ouvrir(1)
        await p.select_option("#tri", "marge")
        lignes = await p.locator("#rows tr[data-id]").all_inner_texts()
        marges = [t.split("190\u00a0€")[1].split("€")[0].strip() for t in lignes]
        self.assertEqual(marges, ["85,30", "55,30", "25,30"])
        await p.reload()
        await p.wait_for_selector("#tri")
        self.assertIn("Stock", await p.title())
        await p.set_viewport_size({"width": 390, "height": 800})
        for i in range(11):
            await p.evaluate(f"document.querySelector('nav [data-tab=\"{i}\"]').click()")
            largeur = await p.evaluate("document.body.scrollWidth")
            self.assertLessEqual(largeur, 390, f"onglet {i}")
        await p.evaluate("document.querySelector('nav [data-tab=\"4\"]').click()")
        plafond = p.locator("#rows tbody tr").nth(3).locator("td").nth(3)
        boite = await plafond.bounding_box()
        self.assertLess(boite["x"] + boite["width"], 390)

    async def test_erreur_dans_une_partie_repliee(self):
        p = self.page
        stock.sauver(self.base, MOI, self.fiche)
        await self.ouvrir(1)
        await p.locator("tr[data-id] button").first.click()
        await p.click("#controles summary")
        await p.fill("#form [name=batterie]", "140")
        await p.click("#controles summary")
        self.assertFalse(await p.locator("#form [name=batterie]").is_visible())
        await p.click("#save")
        self.assertTrue(await p.locator("#form [name=batterie]").is_visible())
        await p.fill("#form [name=batterie]", "90")
        await p.click("#save")
        await p.wait_for_selector("#fiche", state="hidden")
        self.assertEqual(self.lire()["batterie"], "90")

    async def test_ancien_service_sans_doublon_cache(self):
        """Page neuve avec un service plus ancien : bandeau, et pas de rattachement qui serait ignoré."""
        p = self.page
        self.base.ajouter_achat(MOI, "iPhone 13", 85, stockage=128)
        with patch.object(crm_local, "CONTRAT", 1):
            await self.ouvrir()
            await p.get_by_text("Redémarre-le").wait_for()
            vus = []

            async def refuser(d):
                vus.append(d.message)
                await d.dismiss()

            p.on("dialog", lambda d: asyncio.ensure_future(refuser(d)))
            await p.click("#new")
            await p.fill("#form [name=modele]", "iPhone 13")
            await p.select_option("#form [name=statut]", "À réparer")
            await p.click("#save")
            self.assertIn("déjà en stock", vus[0])
            self.assertTrue(await p.locator("#doublon").is_hidden())

    async def test_fermer_sans_perdre_la_saisie(self):
        p, vus = self.page, []

        async def repondre(d):
            vus.append(d.message)
            await (d.accept() if len(vus) > 1 else d.dismiss())

        p.on("dialog", lambda d: asyncio.ensure_future(repondre(d)))
        await self.ouvrir()
        await p.click("#new")
        await p.click("#fiche footer .ferme")
        await p.wait_for_selector("#fiche", state="hidden")
        self.assertEqual(vus, [])
        await p.click("#new")
        await p.fill("#form [name=panne]", "Écran")
        await p.click("#fiche footer .ferme")
        self.assertEqual(len(vus), 1)
        self.assertTrue(await p.locator("#fiche").is_visible())
        await p.click("#fiche footer .ferme")
        await p.wait_for_selector("#fiche", state="hidden")

    async def test_actualiser_garde_la_recherche(self):
        for m in ("iPhone 12", "iPhone 13"):
            stock.sauver(self.base, MOI, dict(self.fiche, modele=m))
        p = self.page
        await self.ouvrir(1)
        await p.fill("#q", "iphone 12")
        self.assertEqual(await p.locator("#rows tr[data-id]").count(), 1)
        async with p.expect_response("**/donnees"):
            await p.click("#refresh")
        await self.attendre("document.querySelector('#q').value==='iphone 12'")
        self.assertEqual(await p.locator("#rows tr[data-id]").count(), 1)


if __name__ == "__main__":
    unittest.main()
