"""Lot Réparation R1–R4 : grille unique, prix max à payer, modèles Pro / Plus, donneurs.

Lecture seule de ``regles_autocop`` (appelant de ``filtre_iphone.cout_reparation``).
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import couts_reparation
import filtre_iphone
import niches
import regles_autocop
from reparation_crm import (
    BENEFICE_NET_CIBLE,
    PLAFOND_DONNEUR_PCT,
    TAUX_RECUPERATION_DONNEUR,
    calculer_fiche,
    classer_donneur,
    collecter_opportunites,
    prix_max_a_payer,
    valeur_donneur,
    vider_cache_analyse,
)
from searcher import config, database

# Clés de ``calculer_fiche`` avant ce lot : aucune ne doit disparaître.
CLES_FICHE = (
    "id",
    "source",
    "titre",
    "modele",
    "statut",
    "url",
    "historique",
    "pannes",
    "pannes_libelles",
    "pieces",
    "pieces_en_stock",
    "prix_achat_eur",
    "prix_achat_inconnu",
    "cout_pieces_eur",
    "frais_annexes_eur",
    "frais_vinted_eur",
    "frais_port_eur",
    "cout_total_eur",
    "temps_minutes",
    "temps_heures",
    "prix_revente_eur",
    "cote_marche_eur",
    "taux_urssaf",
    "urssaf_eur",
    "benefice_net_eur",
    "marge_nette_pct",
    "euro_par_heure",
    "score_risque",
    "niveau_risque",
    "niveau_risque_libelle",
    "facteurs_risque",
    "icloud",
    "a_eviter",
)

MODELES_PRO_PLUS = (
    ("iPhone 11 Pro", "iPhone 11 Pro 64Go écran cassé"),
    ("iPhone 11 Pro Max", "iPhone 11 Pro Max 256Go"),
    ("iPhone 12 Pro", "iPhone 12 Pro 128Go batterie HS"),
    ("iPhone 12 Pro Max", "iPhone 12 Pro Max 128Go"),
    ("iPhone 13 Pro", "iPhone 13 Pro 128Go écran cassé"),
    ("iPhone 13 Pro Max", "iPhone 13 Pro Max 256Go"),
    ("iPhone 14 Plus", "iPhone 14 Plus 128Go"),
    ("iPhone 14 Pro", "iPhone 14 Pro 128Go écran cassé"),
    ("iPhone 14 Pro Max", "iPhone 14 Pro Max 256Go"),
    ("iPhone 15 Plus", "iPhone 15 Plus 128Go"),
    ("iPhone 15 Pro", "iPhone 15 Pro 256Go"),
    ("iPhone 15 Pro Max", "iPhone 15 Pro Max 256Go"),
)


def _annonce(titre, description="", prix="90.00", **extra):
    return dict(
        url=extra.pop("url", "https://www.vinted.fr/items/424242"),
        titre=titre,
        description=description or titre,
        disponible=True,
        prix=prix,
        **extra,
    )


def _live():
    return dict(config(), dry_run=True, niches_actives=["iphone"])


class GrilleUnique(unittest.TestCase):
    """R1 : une seule grille de prix, celle de ``couts_reparation``."""

    def test_meme_prix_du_filtre_et_de_la_grille_pour_tout(self):
        for nom in filtre_iphone.MODELES:
            for defaut in filtre_iphone.DEFAUTS:
                avec_defaut = nom in couts_reparation.COUTS_PIECES
                attendu = couts_reparation.cout_pieces(nom, [defaut])
                cout, detail = filtre_iphone.cout_reparation(nom, [defaut])
                with self.subTest(modele=nom, defaut=defaut):
                    self.assertTrue(avec_defaut)
                    self.assertIsInstance(cout, float)
                    self.assertIsInstance(detail, list)
                    self.assertEqual(cout, attendu)
                    self.assertEqual(detail, [(defaut, attendu)] if attendu else [])
                    for defaut_lu, prix in detail:
                        self.assertIsInstance(defaut_lu, str)
                        self.assertIsInstance(prix, float)

    def test_prix_de_reference_des_trois_sources(self):
        for nom, panne, defaut, attendu in (
            ("iPhone 13", "ecran", "ecran_casse", 72.0),
            ("iPhone 15", "ecran", "ecran_casse", 105.0),
            ("iPhone 14", "dos", "dos_casse", 40.0),
            ("iPhone 13", "batterie", "batterie_faible", 30.0),
        ):
            with self.subTest(modele=nom, panne=panne):
                self.assertEqual(couts_reparation.cout_pieces(nom, [defaut]), attendu)
                self.assertEqual(filtre_iphone.cout_reparation(nom, [defaut]), (attendu, [(defaut, attendu)]))
                self.assertEqual(niches.cout_pieces(nom, [panne]), (attendu, [(panne, attendu)]))

    def test_plus_de_grille_dupliquee(self):
        for attribut in ("_ECRAN", "_FAMILLE", "COUT_FIXE"):
            self.assertFalse(hasattr(filtre_iphone, attribut), attribut)
        for nom, table in niches.COUTS_IPHONE.items():
            self.assertEqual(set(table), {"revente", "stockage_base"}, nom)

    def test_niches_lit_la_grille_unique(self):
        for nom in filtre_iphone.MODELES:
            grille = couts_reparation.COUTS_PIECES[nom]
            attendu = [grille["ecran"], grille["vitre_arriere"], grille["batterie"]]
            total, detail = niches.cout_pieces(nom, ["ecran", "dos", "batterie"])
            with self.subTest(modele=nom):
                self.assertEqual(total, round(sum(attendu), 2))
                self.assertEqual(
                    detail,
                    [("ecran", attendu[0]), ("dos", attendu[1]), ("batterie", attendu[2])],
                )
        # Modèle hors liste : rien, sans exception (comportement d'avant).
        self.assertEqual(niches.cout_pieces("iPhone 99", ["ecran"]), (0.0, []))

    def test_valeurs_de_la_grille_de_reference_inchangees(self):
        self.assertEqual(couts_reparation.cout_pieces("iPhone 13", ["ecran_casse"]), 72.0)
        self.assertEqual(couts_reparation.cout_pieces("iPhone 15", ["ecran_casse"]), 105.0)
        self.assertEqual(couts_reparation.cout_pieces("iPhone 14", ["dos_casse"]), 40.0)
        self.assertEqual(couts_reparation.cout_pieces("iPhone 13", ["face_id_hs", "pour_pieces"]), 120.0)
        self.assertEqual(couts_reparation.cout_pieces("iPhone 13", ["ecran_non_officiel"]), 25.2)
        # Un défaut répété ne compte qu'une fois ; un défaut inconnu ne compte pas.
        self.assertEqual(couts_reparation.cout_pieces("iPhone 13", ["ecran_casse", "ecran_casse", "x"]), 72.0)


class RetrocompatibiliteReglesAutocop(unittest.TestCase):
    """R1 : l'appel de ``regles_autocop._ligne_iphone`` garde sa forme."""

    def test_signature_et_structure_de_retour(self):
        cout, detail = filtre_iphone.cout_reparation("iPhone 13", ["ecran_casse"])
        self.assertIsInstance(cout, float)
        self.assertEqual(cout, 72.0)
        self.assertIsInstance(detail, list)
        self.assertEqual(len(detail), 1)
        defaut, prix = detail[0]
        self.assertIsInstance((defaut, prix), tuple)
        self.assertEqual((defaut, prix), ("ecran_casse", 72.0))

    def test_modele_inconnu_ne_leve_pas_d_exception(self):
        reference = filtre_iphone.cout_reparation("iPhone 13", ["ecran_casse", "batterie_faible"])
        for modele in (None, "", "iPhone 99", "Galaxy S21", 0):
            with self.subTest(modele=modele):
                self.assertEqual(
                    filtre_iphone.cout_reparation(modele, ["ecran_casse", "batterie_faible"]),
                    reference,
                )
        self.assertEqual(filtre_iphone.cout_reparation("iPhone 13", []), (0.0, []))
        self.assertEqual(filtre_iphone.cout_reparation("iPhone 13", None), (0.0, []))
        self.assertEqual(filtre_iphone.cout_reparation("iPhone 13", ["inconnu"]), (0.0, []))

    def test_ligne_iphone_de_regles_autocop_fonctionne(self):
        ligne = regles_autocop._ligne_iphone("iPhone 13", ["ecran_casse"])
        self.assertEqual(ligne["cout"], 72.0)
        self.assertEqual(ligne["revente"], filtre_iphone.prix_revente_conseille("iPhone 13"))
        self.assertEqual(ligne["prix_max"], round(ligne["revente"] - ligne["cout"] - ligne["marge"], 2))
        self.assertIsInstance(ligne["ligne"], str)
        self.assertIn("prix max conseillé", ligne["ligne"])
        # Le prix max conseillé baisse de 7 € pour un écran d'iPhone 13 (65 → 72 €).
        self.assertEqual(ligne["prix_max"], round(ligne["revente"] - ligne["marge"] - 72.0, 2))


class PrixMaxAPayer(unittest.TestCase):
    """R2 : prix d'achat maximum pour garder le bénéfice net cible."""

    def test_trois_exemples_de_reference(self):
        self.assertEqual(prix_max_a_payer("iPhone 13", ["ecran_casse"]), 68)
        self.assertEqual(prix_max_a_payer("iPhone 13 Pro", ["ecran_casse"]), 118)
        self.assertEqual(prix_max_a_payer("iPhone 12", ["ecran_casse"]), 24)

    def test_euros_entiers_arrondis_vers_le_bas(self):
        for modele, pannes in (
            ("iPhone 11", ["ecran_casse"]),
            ("iPhone 14 Pro Max", ["ecran_casse", "dos_casse"]),
            ("iPhone 15", ["batterie_faible", "connecteur_charge"]),
            ("iPhone 13 mini", ["pour_pieces"]),
        ):
            with self.subTest(modele=modele, pannes=pannes):
                plafond = prix_max_a_payer(modele, pannes)
                self.assertIsInstance(plafond, int)
                self.assertGreaterEqual(plafond, 0)
                # Au plafond : bénéfice cible atteint ; un euro de plus : non.
                a_cible = calculer_fiche(
                    modele=modele, pannes=pannes, prix_achat=plafond, taux_urssaf=0.0
                )
                self.assertGreaterEqual(a_cible["benefice_net_eur"], BENEFICE_NET_CIBLE)
                self.assertEqual(a_cible["prix_max_a_payer_eur"], plafond)
                if plafond > 0:
                    trop = calculer_fiche(
                        modele=modele, pannes=pannes, prix_achat=plafond + 1, taux_urssaf=0.0
                    )
                    self.assertLess(trop["benefice_net_eur"], BENEFICE_NET_CIBLE)

    def test_jamais_negatif(self):
        self.assertEqual(prix_max_a_payer("iPhone 11", list(filtre_iphone.DEFAUTS)), 0)
        self.assertEqual(prix_max_a_payer("iPhone 13", ["ecran_casse"], benefice_net_cible=10_000), 0)
        self.assertEqual(prix_max_a_payer("iPhone 13", ["ecran_casse"], prix_revente=10), 0)
        self.assertIsInstance(prix_max_a_payer("iPhone 11", list(filtre_iphone.DEFAUTS)), int)

    def test_urssaf_et_revente_prudente_par_defaut(self):
        zero = prix_max_a_payer("iPhone 13", ["ecran_casse"], taux_urssaf=0.0)
        self.assertGreater(zero, prix_max_a_payer("iPhone 13", ["ecran_casse"], taux_urssaf=0.123))
        # La cote prudente sert par défaut, jamais la cote marché.
        prudente = filtre_iphone.prix_revente("iPhone 13")
        self.assertEqual(zero, prix_max_a_payer("iPhone 13", ["ecran_casse"], prix_revente=prudente))
        marche = filtre_iphone.prix_revente_conseille("iPhone 13")
        self.assertGreater(
            prix_max_a_payer("iPhone 13", ["ecran_casse"], prix_revente=marche), zero
        )
        self.assertEqual(
            prix_max_a_payer("iPhone 13", ["ecran_casse"], stockage_go=256),
            prix_max_a_payer("iPhone 13", ["ecran_casse"], prix_revente=225),
        )

    def test_rejets(self):
        with self.assertRaises(ValueError):
            prix_max_a_payer("iPhone 16", ["ecran_casse"])
        with self.assertRaises(ValueError):
            prix_max_a_payer("iPhone 13", ["ecran_casse"], benefice_net_cible=-1)
        with self.assertRaises(ValueError):
            prix_max_a_payer("iPhone 13", ["ecran_casse"], benefice_net_cible="abc")
        with self.assertRaises(ValueError):
            prix_max_a_payer("iPhone 13", ["ecran_casse"], prix_revente=-5)
        with self.assertRaises(ValueError):
            prix_max_a_payer("iPhone 13", ["ecran_casse"], taux_urssaf="abc")

    def test_fiche_expose_le_prix_max_sans_perdre_une_cle(self):
        fiche = calculer_fiche(
            modele="iPhone 13",
            pannes=["ecran_casse"],
            prix_achat=120,
            prix_revente=190,
            taux_urssaf=0.0,
        )
        for cle in CLES_FICHE:
            self.assertIn(cle, fiche, cle)
        self.assertEqual(fiche["benefice_net_cible_eur"], BENEFICE_NET_CIBLE)
        self.assertEqual(fiche["prix_max_a_payer_eur"], 68)
        self.assertIsInstance(fiche["prix_max_a_payer_eur"], int)
        # Sans prix d'achat (annonce sans prix) : le plafond reste calculé.
        sans_prix = calculer_fiche(
            modele="iPhone 13", pannes=["ecran_casse"], prix_achat=None, taux_urssaf=0.0
        )
        self.assertTrue(sans_prix["prix_achat_inconnu"])
        self.assertIsNone(sans_prix["benefice_net_eur"])
        self.assertEqual(sans_prix["prix_max_a_payer_eur"], 68)
        # Frais annexes fixes : le plafond en tient compte.
        fixes = calculer_fiche(
            modele="iPhone 13",
            pannes=["ecran_casse"],
            prix_achat=120,
            prix_revente=190,
            frais_annexes=10,
            taux_urssaf=0.0,
        )
        self.assertEqual(fixes["prix_max_a_payer_eur"], 190 - 72 - 10 - 40)


class ModelesProPlus(unittest.TestCase):
    """R3 : les 19 modèles de la liste sont reconnus."""

    def test_les_12_modeles_pro_pro_max_plus_sont_reconnus(self):
        self.assertEqual(len(MODELES_PRO_PLUS), 12)
        for attendu, titre in MODELES_PRO_PLUS:
            with self.subTest(titre=titre):
                self.assertEqual(niches.modele_iphone(titre), attendu)
                self.assertIn(attendu, niches.MODELES_IPHONE)

    def test_pro_max_distingue_de_pro_et_du_modele_simple(self):
        self.assertEqual(niches.modele_iphone("iPhone 14 Pro Max 128Go"), "iPhone 14 Pro Max")
        self.assertEqual(niches.modele_iphone("iPhone 14 Pro 128Go"), "iPhone 14 Pro")
        self.assertEqual(niches.modele_iphone("iPhone 14 ProMax"), "iPhone 14 Pro Max")
        self.assertEqual(niches.modele_iphone("IPHONE 15 PRO MAX"), "iPhone 15 Pro Max")
        self.assertEqual(niches.modele_iphone("iPhone 14 128Go"), "iPhone 14")
        self.assertEqual(niches.modele_iphone("iPhone 12 et iPad Pro"), "iPhone 12")
        self.assertEqual(niches.modele_iphone("iPhone 13 mini 128Go"), "iPhone 13 mini")

    def test_hors_liste_11_15_restent_refuses(self):
        for titre in (
            "iPhone 16 Pro",
            "iPhone 16",
            "iPhone X",
            "iPhone SE 2020",
            "iPhone 14 mini",
            "iPhone 13 Plus",
            "iPhone 13 max",
            "Téléphone Samsung",
        ):
            with self.subTest(titre=titre):
                self.assertIsNone(niches.modele_iphone(titre))
        self.assertEqual(len(niches.MODELES_IPHONE), 19)

    def test_analyse_iphone_pro_max(self):
        annonce = _annonce(
            "iPhone 14 Pro Max 128Go écran cassé",
            "Écran cassé, tout le reste fonctionne, batterie 90 %",
            prix="150.00",
        )
        # 150 € d'achat, 158 € d'écran et 15 € de frais provisionnés.
        premier = niches.analyse_iphone(annonce, _live())
        self.assertEqual(premier["budget_reparation_cts"], 32300)
        self.assertIn("Hors budget", premier["motif"])
        limite = niches.analyse_iphone(annonce, dict(_live(), budget_reparation_cts=32299))
        self.assertIn("Hors budget", limite["motif"])
        x = niches.analyse_iphone(annonce, dict(_live(), budget_reparation_cts=32300))
        self.assertEqual(x["motif"], "")
        self.assertEqual(x["modele"], "iPhone 14 Pro Max")
        self.assertEqual(x["pannes"], ["ecran"])
        self.assertEqual(x["cout_piece_cts"], 15800)
        self.assertEqual(x["revente_estimee_cts"], 43000)
        self.assertEqual(x["marge_cts"], 43000 - 15000 - 15800)
        self.assertEqual(x["modele_filtre"], "iPhone 14 Pro Max")

    def test_rejets_durs_inchanges_pour_les_modeles_pro(self):
        motif = "iPhone bloqué, HS carte mère ou oxydé"
        for titre in (
            "iPhone 14 Pro Max iCloud bloqué",
            "iPhone 13 Pro Max compte Apple bloqué",
            "iPhone 15 Pro MDM entreprise",
            "iPhone 12 Pro IMEI blacklisté",
            "iPhone 11 Pro Max carte mère HS",
            "iPhone 14 Plus oxydé tombé dans l'eau",
            "iPhone 15 Plus ne s'allume plus",
        ):
            with self.subTest(titre=titre):
                x = niches.analyse_iphone(_annonce(titre, prix="50.00"), _live())
                self.assertEqual(x["motif"], motif)
                self.assertEqual(x["cout_piece_cts"], 0)
        # Les rejets durs passent avant la reconnaissance du modèle.
        x = niches.analyse_iphone(_annonce("iPhone 16 carte mère HS", prix="50.00"), _live())
        self.assertEqual(x["motif"], motif)

    def test_couts_iphone_coherent_pour_studio_revente(self):
        for nom in filtre_iphone.MODELES:
            with self.subTest(modele=nom):
                table = niches.COUTS_IPHONE[nom]
                self.assertEqual(table["revente"], filtre_iphone.REVENTE[nom]["base"])
                self.assertEqual(table["stockage_base"], filtre_iphone.REVENTE[nom]["stockage"])
        self.assertEqual(niches.REGISTRE["iphone"]["modeles"],
                         [m for m in filtre_iphone.MODELES if m not in niches.MODELES_IGNORES])
        self.assertIs(niches.REGISTRE["iphone"]["couts"], niches.COUTS_IPHONE)


class Donneurs(unittest.TestCase):
    """R4 : téléphones donneurs de pièces."""

    def _classe(self, texte, **extra):
        return classer_donneur(_annonce(texte, **extra))

    def test_carte_mere_morte_icloud_propre_est_donneur(self):
        for texte in (
            "iPhone 13 carte mère morte, pas bloqué iCloud",
            "iPhone 13 carte mère HS, iCloud débloqué",
            "iPhone 13 ne s'allume plus, sans iCloud",
            "iPhone 14 Pro Max pour pièces, pas bloqué iCloud",
            "iPhone 12 vendu HS, iCloud OK",
            "iPhone 13 ne démarre plus, icloud ok",
        ):
            with self.subTest(texte=texte):
                d = self._classe(texte)
                self.assertEqual(d["classe"], "donneur", d["motif"])
                self.assertTrue(d["donneur"])
                self.assertFalse(d["a_verifier"])
                self.assertEqual(d["icloud"], "ok")
                self.assertEqual(d["exclusions"], [])
                self.assertTrue(d["signaux"])
                self.assertGreater(d["valeur_pieces_eur"], 0)
                self.assertEqual(len(d["pieces"]), 5)
                self.assertIsInstance(d["prix_max_donneur_eur"], int)

    def test_jamais_donneur_si_bloque_vole_blackliste_mdm_clone(self):
        cas = (
            ("iPhone 13 carte mère morte, iCloud bloqué", "iCloud / FMI bloqué"),
            ("iPhone 13 pour pièces, verrouillage d'activation", "verrouillage d'activation"),
            ("iPhone 13 pour pièces, compte Apple bloqué", "compte Apple bloqué"),
            ("iPhone 13 pour pièces, téléphone volé", "volé, perdu ou trouvé"),
            ("iPhone 13 carte mère HS, IMEI blacklisté", "IMEI blacklisté"),
            ("iPhone 13 pour pièces, MDM entreprise", "MDM (entreprise)"),
            ("iPhone 13 carte mère morte, bloqué opérateur", "simlock / bloqué opérateur"),
            ("iPhone 13 pour pièces, réplique clone", "clone ou contrefaçon"),
            ("iPhone 13 carte mère HS, tombé dans l'eau, sans iCloud", "pièces non fiables"),
        )
        for texte, exclusion in cas:
            with self.subTest(texte=texte):
                d = self._classe(texte)
                self.assertEqual(d["classe"], "exclu", d)
                self.assertFalse(d["donneur"])
                self.assertFalse(d["a_verifier"])
                self.assertTrue(any(exclusion in e for e in d["exclusions"]), d["exclusions"])
                self.assertEqual(d["valeur_pieces_eur"], 0.0)
                self.assertEqual(d["prix_max_donneur_eur"], 0)

    def test_pas_bloque_icloud_n_est_pas_pris_pour_un_blocage(self):
        self.assertNotIn("icloud", filtre_iphone.red_flags("iPhone 13 pas bloqué iCloud"))
        self.assertNotIn("icloud", filtre_iphone.red_flags("iPhone 13 iCloud débloqué, sans iCloud"))
        self.assertEqual(self._classe("iPhone 13 pas bloqué iCloud")["classe"], "")
        self.assertEqual(self._classe("iPhone 13 pas bloqué iCloud")["exclusions"], [])
        # « Pas pour pièces » n'est pas un signe de donneur.
        self.assertEqual(self._classe("iPhone 13 pas pour pièces, pas bloqué iCloud")["classe"], "")

    def test_icloud_inconnu_est_a_verifier(self):
        for texte in ("iPhone 13 carte mère morte", "iPhone 13 ne s'allume plus", "iPhone 13 pour pièces"):
            with self.subTest(texte=texte):
                d = self._classe(texte)
                self.assertEqual(d["classe"], "a_verifier")
                self.assertTrue(d["a_verifier"])
                self.assertFalse(d["donneur"])
                self.assertEqual(d["icloud"], "inconnu")

    def test_hs_d_une_piece_n_est_pas_un_donneur(self):
        for texte in (
            "iPhone 13 écran HS",
            "iPhone 13 batterie HS",
            "iPhone 13 caméra HS, pas bloqué iCloud",
            "iPhone 13 l'écran ne s'allume plus, iCloud OK",
        ):
            with self.subTest(texte=texte):
                self.assertEqual(self._classe(texte)["classe"], "")
        self.assertEqual(self._classe("iPhone 13 téléphone HS, iCloud débloqué")["classe"], "donneur")

    def test_valeur_prudente_des_pieces(self):
        entiere = valeur_donneur("iPhone 13")
        self.assertEqual(entiere["valeur_brute_eur"], 222.0)  # 72 + 30 + 36 + 32 + 52
        self.assertEqual(entiere["valeur_pieces_eur"], 111.0)  # 50 % de la grille
        self.assertTrue(all(p["recupere"] for p in entiere["pieces"]))

        casse = valeur_donneur("iPhone 13", ["ecran_casse"])
        self.assertEqual(casse["valeur_brute_eur"], 150.0)
        self.assertEqual(casse["valeur_pieces_eur"], 75.0)
        self.assertEqual([p["piece"] for p in casse["pieces"] if not p["recupere"]], ["ecran"])

        faible = valeur_donneur("iPhone 13", ["batterie_faible"])
        self.assertEqual(faible["valeur_brute_eur"], 192.0)
        self.assertEqual(faible["valeur_pieces_eur"], 96.0)
        pct = valeur_donneur("iPhone 13", batterie_pct=70)
        self.assertEqual([p["piece"] for p in pct["pieces"] if not p["recupere"]], ["batterie"])

        # Plafond : un téléphone mort ne vaut pas plus qu'une fraction de la cote.
        petit = valeur_donneur("iPhone 11")
        self.assertEqual(petit["valeur_brute_eur"], 166.0)
        self.assertEqual(petit["plafond_eur"], 63.0)
        self.assertEqual(petit["valeur_pieces_eur"], 63.0)
        self.assertEqual(TAUX_RECUPERATION_DONNEUR, 0.5)
        self.assertEqual(PLAFOND_DONNEUR_PCT, 60.0)

    def test_aucun_achat_declenche(self):
        motif = "iPhone bloqué, HS carte mère ou oxydé"
        for texte in (
            "iPhone 13 carte mère morte, pas bloqué iCloud",
            "iPhone 13 ne s'allume plus, iCloud débloqué",
        ):
            with self.subTest(texte=texte):
                x = niches.analyse_iphone(_annonce(texte, prix="30.00"), _live())
                self.assertEqual(x["motif"], motif)
                self.assertEqual(x["marge_cts"], 0)
                # Même verdict par l'entrée commune à toutes les niches.
                self.assertEqual(niches.analyser(_annonce(texte, prix="30.00"), _live())["motif"], motif)

    def test_fiche_de_la_liste_porte_le_donneur(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        vider_cache_analyse()
        self.addCleanup(vider_cache_analyse)
        root = Path(tmp.name)
        items = [
            _annonce(
                "iPhone 13 carte mère morte",
                "Pas bloqué iCloud, vendu pour pièces",
                prix=6000,
                niche="iphone",
                url="https://www.vinted.fr/items/1",
            ),
            _annonce(
                "iPhone 13 128Go écran cassé",
                "Écran cassé, iCloud débloqué, fonctionne encore",
                prix=9000,
                niche="iphone",
                url="https://www.vinted.fr/items/2",
            ),
            _annonce(
                "iPhone 13 carte mère HS iCloud bloqué",
                prix=4000,
                niche="iphone",
                url="https://www.vinted.fr/items/3",
            ),
        ]
        with database(root) as db:
            for item in items:
                db.execute(
                    "INSERT INTO events(url, data, ts, ms) VALUES (?,?,?,?)",
                    (item["url"], json.dumps(item, ensure_ascii=False), 1.0, 12.0),
                )
        payload = collecter_opportunites(root, cfg={"taux_urssaf": 0.0})
        fiches = {f["url"]: f for f in payload["opportunites"]}
        self.assertEqual(len(fiches), 3, list(fiches))

        donneur = fiches["https://www.vinted.fr/items/1"]
        for cle in CLES_FICHE:
            self.assertIn(cle, donneur, cle)
        self.assertEqual(donneur["donneur"]["classe"], "donneur")
        self.assertEqual(donneur["pannes"], ["pour_pieces"])
        # Carte mère morte : jamais présenté comme une réparation rentable.
        self.assertIn("carte_mere", donneur["red_flags"])
        self.assertTrue(donneur["a_eviter"])
        self.assertGreaterEqual(donneur["score_risque"], 70)
        # Un donneur ne se révise pas : plafond = valeur des pièces, pas 94 €.
        self.assertEqual(donneur["prix_max_a_payer_eur"], donneur["donneur"]["prix_max_donneur_eur"])
        self.assertEqual(donneur["prix_max_a_payer_eur"], 62)

        sain = fiches["https://www.vinted.fr/items/2"]
        self.assertEqual(sain["pannes"], ["ecran_casse"])
        self.assertEqual(sain["donneur"]["classe"], "")
        self.assertFalse(sain["donneur"]["donneur"])
        self.assertEqual(sain["prix_max_a_payer_eur"], 68)

        bloque = fiches["https://www.vinted.fr/items/3"]
        self.assertEqual(bloque["donneur"]["classe"], "exclu")
        self.assertFalse(bloque["donneur"]["donneur"])
        self.assertEqual(payload["kpis"]["nb_donneurs"], 1)


if __name__ == "__main__":
    unittest.main()
