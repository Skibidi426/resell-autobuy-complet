"""Défauts trouvés à la relecture des modules objectifs, étiquettes, capital,
diagnostic, rentabilité et calendrier. Hors ligne, dossiers temporaires."""
import json
import sqlite3
import sys
import tempfile
import time
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import allocation_capital
import argus_vinted
import calendrier_publication
import commandes_objectifs_etiquettes
import crm
import diagnostic_iphone
import etiquettes_stock
import fiscalite_resell
import negociation_auto
import objectifs_resell
import publication_multicompte
import rapport_nuit
import rentabilite_horaire
import repricing_stock


def points(*echecs):
    return {cle: cle not in echecs for cle in diagnostic_iphone.POINTS}


class Corrections(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def diagnostic(self, *echecs, **champs):
        data = dict(modele="iPhone 13", batterie_pct=88, etat_cosmetique="bon", points=points(*echecs))
        return diagnostic_iphone.valider_diagnostic(dict(data, **champs))

    def test_annonce_dit_les_defauts_constates(self):
        for cle, texte in diagnostic_iphone.DEFAUTS_ANNONCE.items():
            with self.subTest(point=cle):
                fiche = self.diagnostic(cle)
                self.assertEqual(fiche["statut"], "pret_revente")
                self.assertIn(texte, fiche["texte_vinted"])
                self.assertNotIn("prêt à l'emploi", fiche["texte_vinted"])
        sain = self.diagnostic()["texte_vinted"]
        self.assertIn("prêt à l'emploi", sain)
        self.assertNotIn("À savoir", sain)

    def test_chaque_point_est_bloquant_ou_annonce(self):
        """Un point ajouté plus tard ne doit pas pouvoir échouer en silence."""
        couverts = set(diagnostic_iphone.POINTS_BLOQUANTS) | set(diagnostic_iphone.DEFAUTS_ANNONCE)
        self.assertEqual(set(diagnostic_iphone.POINTS) - couverts, {"nettoyage_complet"})

    def test_nombres_infinis_refuses(self):
        for cle in objectifs_resell.CLES_OBJECTIFS:
            for valeur in ("nan", "inf", "-inf", float("nan"), float("inf")):
                with self.subTest(cle=cle, valeur=valeur), self.assertRaises(ValueError):
                    objectifs_resell.definir_objectifs({cle: valeur}, root=self.root)
        with self.assertRaises(ValueError):
            self.diagnostic(batterie_pct="inf")
        payload = objectifs_resell.payload_progression(self.root)
        json.dumps(payload, allow_nan=False)

    def test_fichier_des_temps_jamais_choisi_par_l_adresse(self):
        ailleurs = self.root / "ailleurs.json"
        ailleurs.write_text(json.dumps({"lots": {"1": {"minutes": 999}}}), encoding="utf-8")
        vente = dict(id=1, titre="RAM DDR5", niche="ddr5", statut="vendu", prix_revente_reel_cts=6000, prix_achat_cts=3000)
        p = rentabilite_horaire.payload_horaire(self.root, query={"chemin": str(ailleurs)}, inventaire=[vente])
        self.assertEqual(p["global"]["minutes"], rentabilite_horaire.BAREME_MINUTES["ram_ddr5"])

    def test_lot_en_vente_pas_compte_comme_vendu(self):
        lot = dict(id=1, titre="RAM DDR5", niche="ddr5", prix_revente_reel_cts=6000, prix_achat_cts=3000)
        for statut, attendu in (("en_vente", 0), ("recu", 0), ("annule", 0), ("vendu", 1), ("", 1)):
            with self.subTest(statut=statut):
                p = rentabilite_horaire.payload_horaire(self.root, inventaire=[dict(lot, statut=statut)])
                self.assertEqual(p["global"]["nb_ventes"], attendu)

    def test_alerte_concentration_sur_le_stock_reel(self):
        def codes(*niches):
            stock = [dict(id=i, titre=n, niche=n, statut="recu", prix_achat_cts=10000) for i, n in enumerate(niches)]
            return [a["code"] for a in allocation_capital.calculer_allocation(stock, budget_libre=500)["alertes"]]

        self.assertIn("concentration", codes("iphone", "iphone", "iphone"))
        self.assertNotIn("concentration", codes("iphone", "iphone", "ddr5", "ddr5"))
        self.assertNotIn("concentration", codes("iphone"), "un seul achat n'est pas une concentration")

    def test_etiquette_sans_prix_cible(self):
        fiche = etiquettes_stock.fiche_depuis_lot(dict(id=3, titre="iPhone", prix_achat_cts=5000))
        self.assertIsNone(fiche["marge_nette_eur"])
        self.assertIn("<th>Marge nette estimée</th><td>—</td>", etiquettes_stock.generer_html_etiquette(fiche))
        self.assertEqual(commandes_objectifs_etiquettes._euros(fiche["marge_nette_eur"]), "—")
        self.assertEqual(commandes_objectifs_etiquettes._euros(1234.5), "1 234,50 €")

    def test_calendrier_en_francais(self):
        lot = dict(id=1, titre="iPhone 13", statut="recu", created_at=1)
        p = calendrier_publication.payload_calendrier(
            self.root, inventaire=[lot], maintenant=datetime(2026, 12, 25, 8, tzinfo=calendrier_publication.FUSEAU))
        self.assertEqual(p["creneaux"][0]["jour_semaine"], "vendredi")


class CoteArgus(unittest.TestCase):
    """La carte Argus restait vide : rien n'enregistrait les prix vus par le chercheur."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _vu(self, titre, euros, niche="iphone", **extra):
        crm.noter_flux(self.root, dict(titre=titre, prix=euros * 100, niche=niche, **extra))

    def test_flux_du_chercheur_alimente_l_argus(self):
        for prix in (300, 320, 340):
            self._vu("iPhone 13 128 Go", prix)
        self._vu("Corsair DDR5 32 Go", 80, niche="ddr5", go=32)
        cotes = {(m["modele"], m["capacite_go"]): m for m in argus_vinted.resume(self.root)["modeles"]}
        self.assertEqual(set(cotes), {("iPhone 13", 128), ("DDR5 32 Go", 32)})
        self.assertEqual(cotes["iPhone 13", 128]["echantillon"], 3)
        self.assertEqual(cotes["iPhone 13", 128]["mediane_cts"], 32000)

    def test_doublons_lots_pannes_et_vieilles_annonces_ecartes(self):
        for _ in range(3):
            self._vu("iPhone 13 128 Go", 300, url="https://www.vinted.fr/items/1")
        self._vu("Lot de 3 iPhone 13 128 Go", 900)
        self._vu("iPhone 13 128 Go écran cassé", 90)
        self._vu("iPhone 13 128 Go bloqué iCloud", 50)
        self._vu("iPhone 13 128 Go", 999)
        with closing(sqlite3.connect(self.root / "crm.sqlite")) as db, db:
            db.execute("UPDATE flux_annonces SET ts=? WHERE prix_cts=99900", (time.time() - 40 * 86400,))
        modeles = argus_vinted.resume(self.root)["modeles"]
        self.assertEqual([(m["echantillon"], m["mediane_cts"]) for m in modeles], [(1, 30000)])

    def test_base_locale_et_flux_reunis(self):
        argus_vinted.enregistrer_annonce(self.root, "iPhone 13", 128, "bon", 200, parti_vite=True)
        self._vu("iPhone 13 128 Go", 300)
        [cote] = argus_vinted.resume(self.root)["modeles"]
        self.assertEqual((cote["echantillon"], cote["mediane_cts"], cote["p25_vente_rapide_cts"]), (2, 25000, 20000))


class DateDeVente(unittest.TestCase):
    """La vente gardait la date de la dernière modification : une note corrigée la changeait de mois."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _a(self, *date):
        return patch("crm._maintenant", return_value=datetime(*date, 12, tzinfo=fiscalite_resell.FUSEAU).timestamp())

    def _nb(self, mois):
        return fiscalite_resell.calculer_fiscalite(root=self.root, periode=mois)["nb_ventes"]

    def test_note_corrigee_ne_deplace_pas_la_vente(self):
        with self._a(2026, 10, 2):
            d = crm.ajouter_inventaire(self.root, dict(titre="DDR5", niche="ddr5", prix_achat_cts=4000))
        with self._a(2026, 11, 20):
            crm.modifier_inventaire(self.root, d["id"], dict(statut="vendu", prix_revente_reel_cts=8000))
        with self._a(2026, 12, 5):
            crm.modifier_inventaire(self.root, d["id"], dict(notes="facture classée"))
        self.assertEqual((self._nb("2026-11"), self._nb("2026-12")), (1, 0))

    def test_ancienne_base_et_vente_annulee(self):
        with self._a(2026, 11, 20):
            d = crm.ajouter_inventaire(self.root, dict(titre="DDR5", niche="ddr5", statut="vendu", prix_revente_reel_cts=8000))
        # Base créée par une version sans la colonne : elle est ajoutée, la date connue est gardée.
        with closing(sqlite3.connect(self.root / "crm.sqlite")) as db, db:
            db.execute("ALTER TABLE inventaire DROP COLUMN vendu_at")
        self.assertEqual(self._nb("2026-11"), 1)
        with self._a(2026, 12, 5):
            crm.modifier_inventaire(self.root, d["id"], dict(notes="x"))
        self.assertEqual((self._nb("2026-11"), self._nb("2026-12")), (1, 0))
        # Remise en vente puis revendue : c'est la nouvelle vente qui compte.
        with self._a(2026, 12, 6):
            r = crm.modifier_inventaire(self.root, d["id"], dict(statut="en_vente"))
            self.assertIsNone(r["vendu_at"])
            self.assertEqual(self._nb("2026"), 0)  # le prix saisi ne suffit pas
            crm.modifier_inventaire(self.root, d["id"], dict(statut="vendu"))
        self.assertEqual((self._nb("2026-11"), self._nb("2026-12")), (0, 1))

    def test_plafond_selon_l_annee(self):
        for annee, plafond in (("2025", 188700.0), ("2026", 203100.0)):
            r = fiscalite_resell.calculer_fiscalite(operations=[], periode=annee)
            self.assertEqual(r["plafond_micro_bic"]["plafond_eur"], plafond)


class NombresEtStatuts(unittest.TestCase):
    def test_nombres_infinis_ignores(self):
        for module in (publication_multicompte, fiscalite_resell, repricing_stock, rapport_nuit):
            for valeur in ("inf", "-inf", "nan", float("inf"), float("nan")):
                with self.subTest(module=module.__name__, valeur=valeur):
                    self.assertEqual(module._nombre(valeur, 7.0), 7.0)
        for valeur in ("inf", "nan", "-3"):
            with self.assertRaises(ValueError):
                negociation_auto._euros(valeur)
        self.assertEqual(repricing_stock._entier(float("inf"), 4), 4)
        self.assertEqual(repricing_stock._entier("12,9 €"), 12)

    def test_negociation_sans_ia_quand_elle_est_coupee(self):
        demande = (dict(titre="DDR5 32 Go", prix_affiche=80), [], dict(decision="contre_offre", contre_offre=75, prix_plancher=70))
        with patch.object(negociation_auto, "_appeler_chatgpt", return_value="Bonjour, 75 € et envoi le lendemain.") as appel:
            with patch("searcher.config", return_value=dict(ia_active=False)):
                r = negociation_auto.generer_reponse_chatgpt(*demande, message_acheteur="70 € ?")
            self.assertEqual((r["llm"], appel.called), (False, False))
            with patch("searcher.config", return_value=dict(ia_active=True)):
                negociation_auto.generer_reponse_chatgpt(*demande, message_acheteur="70 € ?")
            self.assertTrue(appel.called)

    def test_annonce_jamais_dite_publiee_sans_l_etre(self):
        with tempfile.TemporaryDirectory() as d:
            publication_multicompte.enregistrer_compte(d, dict(alias="ram", niche="ddr5"))
            publication_multicompte.planifier_publication(d, dict(titre="DDR5 32 Go", article_id="7", prix=80))
            r = publication_multicompte.executer_file_publication(d, dry_run=False)
            self.assertFalse(r["poste"])
            self.assertTrue(r["dry_run"])
            self.assertTrue(r.get("verrou_simulation"))
            [pub] = publication_multicompte.resume_multicompte(d)["file"]
            self.assertEqual(pub["statut"], "simulee")
            self.assertIn(pub["statut"], publication_multicompte.STATUTS_FILE)
            # L'article reste réservé : il ne part pas sur un second compte.
            with self.assertRaises(ValueError):
                publication_multicompte.planifier_publication(d, dict(titre="DDR5 32 Go", article_id="7", prix=80))


if __name__ == "__main__":
    unittest.main()
