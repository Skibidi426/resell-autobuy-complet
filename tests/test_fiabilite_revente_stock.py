"""Fiabilité du circuit revente : annonces, repricing, argus, bilan, pièces, budget,
objectifs et étiquettes.

Bases et fichiers dans des dossiers temporaires. Aucun appel à une IA, à Vinted ou à
Discord. Les tests de volume comptent les lectures de base, jamais les secondes.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock
from unittest.mock import AsyncMock

import crm
from allocation_capital import calculer_allocation, payload_allocation
from argus_vinted import argus_dynamique, enregistrer_annonce, resume, simuler_backtest
from etiquettes_stock import (
    LotIntrouvable,
    charger_lot,
    fiche_depuis_lot,
    payload_html_lot,
    trouver_lot_par_code,
)
from objectifs_resell import FUSEAU, calculer_progression, payload_progression
from rapport_nuit import fenetre_bilan, formater_bilan_discord, generer_bilan
from repricing_stock import analyser_repricing_et_alertes, analyser_stock
from stock_pieces import calculer_pmp, chemin_stockage, enregistrer_mouvement, payload_stock
from studio_revente import (
    creer_brouillon_vinted,
    dossier_brouillon,
    estimer_courbe_prix_revente,
    generer_annonce_revente,
    lister_brouillons,
    optimiser_photo_naturelle,
    preparer_brouillon_edge,
)

NAN = float("nan")
INF = float("inf")
JOUR = 86400.0
PIEGE = 'RAM DDR5 16 Go <script>alert("x")</script> & \'fin\'\n\n=2+3 🔥'
_CONNECTER = sqlite3.connect


def _paris(*date):
    return datetime(*date, tzinfo=FUSEAU).timestamp()


def _json_strict(valeur):
    """Le navigateur refuse NaN et Infinity : aucune réponse ne doit en contenir."""
    return json.dumps(valeur, ensure_ascii=False, allow_nan=False)


class _Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        ia = mock.patch(
            "connecteur_ia._appeler_modele", side_effect=AssertionError("appel à une IA interdit")
        )
        ia.start()
        self.addCleanup(ia.stop)

    def compter_connexions(self):
        """Compteur des ouvertures de base SQLite."""
        patch = mock.patch("sqlite3.connect", side_effect=_CONNECTER)
        compteur = patch.start()
        self.addCleanup(patch.stop)
        return compteur

    def verrouiller_crm(self):
        """Occupe la base CRM comme le ferait un autre programme en pleine écriture."""
        verrou = _CONNECTER(self.root / "crm.sqlite", isolation_level=None)
        self.addCleanup(verrou.close)
        verrou.execute("BEGIN EXCLUSIVE")

        def vite(chemin, *args, **kwargs):
            kwargs["timeout"] = 0.02
            return _CONNECTER(chemin, *args, **kwargs)

        patch = mock.patch("sqlite3.connect", side_effect=vite)
        patch.start()
        self.addCleanup(patch.stop)

    def abimer_bases(self):
        (self.root / "simulation").mkdir(exist_ok=True)
        for chemin in (self.root / "crm.sqlite", self.root / "simulation" / "argus_vinted.db"):
            chemin.write_bytes(b"ceci n'est pas une base sqlite " * 60)


class StudioRevente(_Base):
    def test_prix_illisibles_reviennent_au_prix_calcule(self):
        attendu = generer_annonce_revente(titre="DDR5 16 Go")["prix_conseille"]
        self.assertGreater(attendu, 0)
        for cle in ("prix_conseille", "prix_revente_estime_cts", "prix_achat_cts"):
            for valeur in (NAN, INF, -INF, "nan", "inf", "abc"):
                with self.subTest(cle=cle, valeur=valeur):
                    out = generer_annonce_revente({"titre": "DDR5 16 Go", cle: valeur})
                    self.assertEqual(out["prix_conseille"], attendu)
                    _json_strict(out)

    def test_estimation_nulle_ou_negative_ignoree(self):
        attendu = generer_annonce_revente(titre="DDR5 16 Go")["prix_conseille"]
        for valeur in ("0", "0.0", 0.0, -100):
            with self.subTest(valeur=valeur):
                out = generer_annonce_revente(titre="DDR5 16 Go", prix_revente_estime_cts=valeur)
                self.assertEqual(out["prix_conseille"], attendu)

    def test_centimes_ecrits_avec_une_virgule_flottante(self):
        out = generer_annonce_revente(
            titre="DDR5 16 Go", prix_revente_estime_cts="7000.0", prix_achat_cts="4000.0"
        )
        self.assertEqual(out["prix_conseille"], 70.0)

    def test_montant_avec_separateur_de_milliers(self):
        for texte in ("1 234,50", "1\u202f234,50 €", "1\xa0234,50"):
            with self.subTest(texte=texte):
                out = generer_annonce_revente(titre="DDR5 16 Go", prix_conseille=texte)
                self.assertEqual(out["prix_conseille"], 1234.5)
                courbe = estimer_courbe_prix_revente("ddr5", "DDR5 16 Go", "bon état", texte)
                self.assertEqual(courbe["cout_total"], 1234.5)

    def test_capacite_ecrite_avec_son_unite(self):
        reference = generer_annonce_revente(titre="RAM", go=32)
        for valeur in ("32 Go", "32go", "32.0", 32.0, " 32\n"):
            with self.subTest(valeur=valeur):
                out = generer_annonce_revente(titre="RAM", go=valeur)
                self.assertEqual(out["titre"], reference["titre"])
                self.assertEqual(out["prix_conseille"], reference["prix_conseille"])
        for valeur in (NAN, INF, -4, "x\ny", 10**30):
            with self.subTest(valeur=valeur):
                out = generer_annonce_revente(titre="RAM", go=valeur)
                self.assertNotRegex(out["titre"].lower(), r"nan|inf|-4|\n|\d{5}")

    def test_modele_piege_reste_sur_une_ligne(self):
        out = generer_annonce_revente(
            titre="iPhone", niche="iphone", modele="iPhone 13\n\nFaux paragraphe\t" + "z" * 5000
        )
        self.assertNotIn("\n", out["titre"])
        self.assertLessEqual(len(out["titre"]), 80)
        self.assertNotIn("\n\nFaux paragraphe", out["description"])
        self.assertLess(len(out["description"]), 2000)

    def test_courbe_de_prix_sans_nan_ni_marge_inventee(self):
        gratuit = estimer_courbe_prix_revente("ddr5", "DDR5 16 Go", "bon état", 0)
        for valeur in (NAN, INF, -INF, -5):
            with self.subTest(valeur=valeur):
                out = estimer_courbe_prix_revente("ddr5", "DDR5 16 Go", "bon état", valeur, valeur)
                self.assertEqual(out, gratuit)
                _json_strict(out)

    def test_emoji_coupe_en_deux_ne_bloque_pas_le_brouillon(self):
        out = creer_brouillon_vinted(self.root, dict(titre="DDR5 16 Go", notes="testé \ud83d ok"))
        fiche = dossier_brouillon(self.root, out["id"]) / "annonce.json"
        self.assertTrue(fiche.is_file())
        self.assertEqual([b["id"] for b in lister_brouillons(self.root)], [out["id"]])

    def test_brouillon_supprime_pendant_la_lecture_de_la_liste(self):
        garde = creer_brouillon_vinted(self.root, dict(titre="DDR5 16 Go"))["id"]
        parti = creer_brouillon_vinted(self.root, dict(titre="DDR5 32 Go"))["id"]
        stat = Path.stat

        def stat_course(chemin, *args, **kwargs):
            if chemin.name == parti:
                shutil.rmtree(chemin, ignore_errors=True)
            return stat(chemin, *args, **kwargs)

        with mock.patch.object(Path, "stat", stat_course):
            self.assertEqual([b["id"] for b in lister_brouillons(self.root)], [garde])

    def test_photo_illisible_donne_un_message_clair(self):
        faux = self.root / "faux.jpg"
        faux.write_bytes(b"pas une image")
        with self.assertRaisesRegex(ValueError, "(?i)photo"):
            optimiser_photo_naturelle(faux, self.root / "sortie.jpg")

    def test_photo_naturelle_garde_la_rotation_du_telephone(self):
        from PIL import Image

        brut = self.root / "photo.jpg"
        exif = Image.Exif()
        exif[274] = 6  # appareil tenu à la verticale
        Image.new("RGB", (400, 300), "navy").save(brut, exif=exif)
        out = optimiser_photo_naturelle(brut, self.root / "sortie.jpg")
        self.assertLess(out["largeur"], out["hauteur"])

    def test_jamais_de_publication_automatique(self):
        out = generer_annonce_revente(titre=PIEGE)
        self.assertFalse(out["publication_auto"])
        self.assertFalse(preparer_brouillon_edge(out, action_explicite=True)["publication_auto"])
        with self.assertRaises(ValueError):
            preparer_brouillon_edge(out)


class Repricing(_Base):
    def _article(self, **champs):
        return dict(
            dict(id=1, statut="en_vente", prix_achat_cts=4000, prix_revente_estime_cts=8000, created_at=1000.0),
            **champs,
        )

    def test_reglages_infinis_reviennent_aux_valeurs_par_defaut(self):
        maintenant = 1000.0 + 30 * JOUR
        normal = analyser_repricing_et_alertes([self._article()], maintenant=maintenant)
        for cle in ("jours_stagnation", "jours_retard_colis"):
            with self.subTest(cle=cle):
                out = analyser_repricing_et_alertes(
                    [self._article()], maintenant=maintenant, **{cle: INF}
                )
                self.assertEqual(out["propositions_repricing"], normal["propositions_repricing"])

    def test_cout_negatif_n_enleve_pas_de_capital(self):
        out = analyser_repricing_et_alertes(
            [self._article(prix_achat_cts=-500), self._article(id=2)], maintenant=2000.0
        )
        self.assertEqual(out["capital_immobilise_eur"], 40.0)

    def test_prix_absurdes_sans_plantage(self):
        for valeur in (NAN, INF, "nan", "x", -5, 0, None):
            with self.subTest(valeur=valeur):
                article = self._article(prix_achat_cts=valeur, prix_revente_estime_cts=valeur)
                _json_strict(analyser_repricing_et_alertes([article], maintenant=2000.0))

    def test_base_occupee_non_confondue_avec_un_stock_vide(self):
        self.assertEqual(analyser_stock(self.root)["source"], "vide")
        crm.ajouter_inventaire(self.root, dict(titre="DDR5 16 Go", prix_achat_cts=4000))
        self.verrouiller_crm()
        out = analyser_stock(self.root)
        self.assertEqual(out["source"], "crm_illisible")
        self.assertEqual(out["propositions_repricing"], [])


class Argus(_Base):
    def test_prix_et_capacite_invalides_refuses(self):
        for champs in (
            dict(prix=INF),
            dict(prix="inf"),
            dict(prix=NAN),
            dict(prix_cts=INF),
            dict(prix=10, capacite_go=INF),
            dict(prix=1e30),
        ):
            with self.subTest(champs=champs), self.assertRaises(ValueError):
                enregistrer_annonce(self.root, "iPhone 13", **champs)

    def test_prix_lu_au_centime_pres(self):
        for prix, attendu in ((19.99, 1999), ("1\u202f200,50 €", 120050), ("1 200", 120000)):
            with self.subTest(prix=prix):
                self.assertEqual(enregistrer_annonce(self.root, "iPhone 13", prix=prix)["prix_cts"], attendu)

    def test_base_abimee_donne_un_resultat_vide(self):
        self.abimer_bases()
        self.assertEqual(resume(self.root), dict(modeles=[], backtest=None))
        cote = argus_dynamique(self.root, "iPhone 13", 128)
        self.assertEqual((cote["echantillon"], cote["mediane_cts"]), (0, None))
        self.assertEqual(simuler_backtest(self.root, [])["total"], 0)

    def _remplir_flux(self, root, nombre):
        with crm.database(root) as db:
            db.executemany(
                "INSERT INTO flux_annonces(niche,titre,prix_cts,go,euro_par_go,score,vendeur,decision,"
                "raison,detection_ms,checkout_ms,total_ms,url,ts) VALUES('iphone',?,?,0,0,'','v','deal','',0,0,0,?,?)",
                [
                    (f"iPhone 13 128 Go n{i}", 15000 + i, f"https://www.vinted.fr/items/{i}", time.time() - i)
                    for i in range(nombre)
                ],
            )

    def test_flux_lu_meme_si_le_dossier_contient_un_diese(self):
        for nom in ("lot #1", "100% resell", "lot%20deux"):
            with self.subTest(nom=nom):
                racine = self.root / nom
                racine.mkdir()
                self._remplir_flux(racine, 6)
                self.assertEqual([m["echantillon"] for m in resume(racine)["modeles"]], [6])
                self.assertEqual(simuler_backtest(racine, [])["total"], 6)

    def test_backtest_ne_relit_pas_la_base_pour_chaque_annonce(self):
        regles = [dict(id="r1", nom="r1", niche="iphone", prix_max_article=150.0)]
        petit, grand = self.root / "petit", self.root / "grand"
        for racine, nombre in ((petit, 5), (grand, 60)):
            racine.mkdir()
            self._remplir_flux(racine, nombre)
            enregistrer_annonce(racine, "iPhone 13", 128, prix=150)
        compteur = self.compter_connexions()
        simuler_backtest(petit, regles)
        peu = compteur.call_count
        compteur.reset_mock()
        out = simuler_backtest(grand, regles)
        self.assertEqual(out["total"], 60)
        self.assertEqual(compteur.call_count, peu)


class BilanDeNuit(_Base):
    MAINTENANT = _paris(2026, 7, 2, 8)

    def _depuis(self, valeur):
        return fenetre_bilan(depuis=valeur, maintenant=self.MAINTENANT)

    def test_heure_utc_lue_comme_utc(self):
        attendu = datetime.fromisoformat("2026-07-01T22:00:00+00:00").timestamp()
        for valeur in (
            "2026-07-01T22:00:00Z",
            "2026-07-01T22:00:00.000Z",
            "2026-07-02T00:00:00+02:00",
            attendu * 1000,  # horodatage JavaScript
            str(int(attendu * 1000)),
        ):
            with self.subTest(valeur=valeur):
                bilan = generer_bilan(root=self.root, depuis=valeur, maintenant=self.MAINTENANT)
                self.assertEqual(bilan["depuis_iso"], "2026-07-01T22:00:00Z")
                self.assertEqual(bilan["heures"], 8.0)

    def test_date_impossible_ramene_a_la_fenetre_par_defaut(self):
        defaut = self._depuis(None)
        for valeur in (INF, NAN, "inf", "9999-12-31", "0001-01-01", 1e300, "abc"):
            with self.subTest(valeur=valeur):
                self.assertEqual(self._depuis(valeur), defaut)
        self.assertEqual(fenetre_bilan(heures=INF, maintenant=self.MAINTENANT), defaut)

    def test_nuit_du_changement_d_heure(self):
        # Du 28/03/2026 22 h au 29/03/2026 08 h : 9 heures réelles, pas 10.
        fin = _paris(2026, 3, 29, 8)
        debut = datetime.fromtimestamp(_paris(2026, 3, 28, 22), FUSEAU).isoformat()
        bilan = generer_bilan(root=self.root, depuis=debut, maintenant=fin)
        self.assertEqual(bilan["heures"], 9.0)

    def test_fichier_de_sante_abime(self):
        for texte in (
            '{"erreurs_consecutives":"abc","watchdog":["x"],"session_checkout_perso":"x","alertes":[1]}',
            '{"watchdog":{"scans":"abc"},"alertes":{"captcha":"x"}}',
            '{"watchdog":{"scans":Infinity},"erreurs_consecutives":NaN}',
        ):
            with self.subTest(texte=texte):
                (self.root / "sante_systeme.json").write_text(texte, encoding="utf-8")
                with mock.patch("watchdog_resell.snapshot", side_effect=OSError("état illisible")):
                    bilan = generer_bilan(root=self.root, maintenant=self.MAINTENANT)
                self.assertEqual(bilan["watchdog"]["scans"], 0)
                self.assertEqual(bilan["watchdog"]["erreurs_consecutives"], 0)

    def _annonces(self, nombre, titre="RAM DDR5 32 Go"):
        with _CONNECTER(self.root / "ram.sqlite") as db:
            db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY,url TEXT,data TEXT,ts REAL,ms REAL)")
            for i in range(nombre):
                url = f"https://www.vinted.fr/items/{i}"
                item = dict(
                    url=url, titre=titre, prix=2000 + i, niche="ddr5", go=32, vendeur=f"v{i}",
                    avis_vendeur=50, note_vendeur=4.9,
                )
                db.execute(
                    "INSERT INTO events(url,data,ts,ms) VALUES(?,?,?,?)",
                    (url, json.dumps(item), self.MAINTENANT - 60 - i, 100),
                )
        db.close()

    def test_vendeur_examine_une_seule_fois_par_annonce(self):
        import score_vendeur

        self._annonces(12)
        with mock.patch.object(
            score_vendeur, "evaluer_vendeur", wraps=score_vendeur.evaluer_vendeur
        ) as examen:
            bilan = generer_bilan(root=self.root, maintenant=self.MAINTENANT)
        self.assertEqual(bilan["annonces"]["total"], 12)
        self.assertTrue(bilan["meilleures_affaires"])
        self.assertEqual(examen.call_count, 12)

    def test_titre_vendeur_sans_lien_deguise_dans_discord(self):
        self._annonces(1, titre="[Vinted officiel](http://piege.example) **RAM** DDR5 32 Go")
        bilan = generer_bilan(root=self.root, maintenant=self.MAINTENANT)
        self.assertTrue(bilan["meilleures_affaires"])
        texte = "\n".join(champ.value for champ in formater_bilan_discord(bilan).fields)
        self.assertIn("Vinted officiel", texte)
        self.assertNotIn("](", texte)
        self.assertNotIn(" **RAM**", texte)


class BilanDiscord(unittest.IsolatedAsyncioTestCase):
    async def _lancer(self, bilan):
        import discord
        from discord import app_commands
        from rapport_nuit import enregistrer_commandes

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        interaction = NS(
            user=NS(id=7),
            channel_id=21,
            guild=NS(id=1),
            guild_id=1,
            response=NS(defer=AsyncMock(), send_message=AsyncMock(), is_done=lambda: False),
            followup=NS(send=AsyncMock()),
        )
        with tempfile.TemporaryDirectory() as racine, mock.patch("rapport_nuit.generer_bilan", bilan):
            enregistrer_commandes(client, 7, Path(racine), lambda: dict(proprietaire_id=7))
            await client.tree.get_command("bilan").callback(interaction)
        await client.close()
        return interaction

    async def test_bilan_calcule_hors_de_la_boucle_discord(self):
        fils = []

        def bilan(**kwargs):
            fils.append(threading.current_thread())
            return generer_bilan(**kwargs)

        interaction = await self._lancer(bilan)
        interaction.response.defer.assert_awaited_once()
        self.assertTrue(interaction.response.defer.await_args.kwargs["ephemeral"])
        self.assertIsNot(fils[0], threading.current_thread())
        self.assertIn("embed", interaction.followup.send.await_args.kwargs)

    async def test_bilan_en_panne_repond_quand_meme(self):
        interaction = await self._lancer(mock.Mock(side_effect=sqlite3.OperationalError("verrou")))
        envoi = interaction.followup.send.await_args
        self.assertIn("indisponible", envoi.args[0])
        self.assertTrue(envoi.kwargs["ephemeral"])


class StockPieces(_Base):
    def _entree(self, quantite=1, prix=10, **champs):
        return enregistrer_mouvement(
            dict(dict(type="entree", modele="iPhone 13", piece="batterie", quantite=quantite, prix=prix), **champs),
            root=self.root,
        )

    def test_prix_et_quantites_invalides_n_ecrivent_rien(self):
        for champs in (
            dict(prix=NAN),
            dict(prix=INF),
            dict(prix="nan"),
            dict(prix="1e400"),
            dict(quantite=INF),
            dict(quantite=2.7),
            dict(seuil_alerte=INF),
            dict(type="ajustement", quantite=None, delta=INF),
            dict(type="ajustement", quantite=None, delta=1.5),
        ):
            with self.subTest(champs=champs):
                with self.assertRaises(ValueError):
                    self._entree(**champs)
                self.assertFalse(chemin_stockage(self.root).exists())
        with self.assertRaises(ValueError):
            calculer_pmp(1, 5, 1, INF)

    def test_quantite_entiere_ecrite_autrement_acceptee(self):
        self.assertEqual(self._entree(quantite=2.0)["article"]["quantite"], 2)
        self.assertEqual(self._entree(quantite="3")["article"]["quantite"], 5)

    def test_valeur_du_stock_exacte_au_centime(self):
        entrees = [
            (9, 3957), (9, 7299), (4, 2985), (5, 5313), (8, 7432),
            (9, 3722), (10, 7490), (1, 4434), (4, 6592), (7, 3894),
        ]
        for quantite, cts in entrees:
            out = self._entree(quantite=quantite, prix=cts / 100)
        paye = sum(q * c for q, c in entrees) / 100
        self.assertEqual(round(out["article"]["valeur_eur"], 2), paye)
        self.assertEqual(round(out["stock"]["valeur_immobilisee_eur"], 2), paye)

    def test_total_egal_a_la_somme_des_lignes_affichees(self):
        # Prix moyen de 8,3333… € : deux lignes à 16,67 € font 33,34 €, pas 33,33 €.
        for piece in ("batterie", "vitre_arriere"):
            self._entree(quantite=1, prix=10, piece=piece)
            self._entree(quantite=2, prix=7.5, piece=piece)
            enregistrer_mouvement(
                dict(type="sortie", modele="iPhone 13", piece=piece, quantite=1), root=self.root
            )
        stock = payload_stock(self.root)
        lignes = [a["valeur_eur"] for a in stock["articles"]]
        self.assertEqual(lignes, [16.67, 16.67])
        self.assertEqual(stock["valeur_immobilisee_eur"], 33.34)

    def test_seuil_zero_previent_seulement_en_rupture(self):
        out = self._entree(quantite=1, seuil_alerte=0)
        self.assertEqual(out["stock"]["alertes"], [])
        out = enregistrer_mouvement(
            dict(type="sortie", modele="iPhone 13", piece="batterie", quantite=1), root=self.root
        )
        self.assertEqual([a["niveau"] for a in out["stock"]["alertes"]], ["rupture"])

    def test_fichier_abime_jamais_ecrase(self):
        fichier = chemin_stockage(self.root)
        fichier.parent.mkdir(parents=True, exist_ok=True)
        for contenu in ('{"articles": {"iPhone 13|batt', "[1, 2]"):
            with self.subTest(contenu=contenu):
                fichier.write_text(contenu, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "abîmé"):
                    self._entree()
                self.assertEqual(fichier.read_text(encoding="utf-8"), contenu)
                self.assertEqual(payload_stock(self.root)["articles"], [])

    def test_nombres_infinis_deja_enregistres(self):
        fichier = chemin_stockage(self.root)
        fichier.parent.mkdir(parents=True, exist_ok=True)
        fichier.write_text(
            '{"articles":{"iPhone 13|batterie":{"quantite":Infinity,"pmp_eur":3},'
            '"iPhone 13|vitre_arriere":{"quantite":2,"pmp_eur":Infinity,"seuil_alerte":Infinity}}}',
            encoding="utf-8",
        )
        out = payload_stock(self.root)
        self.assertEqual(out["valeur_immobilisee_eur"], 0.0)
        _json_strict(out)


class AllocationCapital(_Base):
    def test_montants_et_dates_infinis(self):
        for champs in (
            dict(statut="en_vente", prix_achat_cts=INF),
            dict(statut="en_vente", cout_total_cts=INF),
            dict(statut="en_vente", created_at=INF),
            dict(statut="vendu", prix_achat_cts=10, prix_revente_reel_cts=20, vendu_at=INF),
            dict(statut="vendu", prix_achat_cts=10, prix_revente_reel_cts=20, vendu_at="inf"),
        ):
            with self.subTest(champs=champs):
                article = dict(dict(id=1, niche="ddr5", created_at=5.0), **champs)
                _json_strict(calculer_allocation([article], maintenant=1000.0 * JOUR))

    def test_budget_avec_separateur_de_milliers(self):
        for texte in ("1\u202f200,50", "1 200,50 €", "1\xa0200,50"):
            with self.subTest(texte=texte):
                out = calculer_allocation([], budget_libre=texte, capital_total=texte)
                self.assertEqual(out["tresorerie"]["budget_libre_eur"], 1200.5)

    def test_inventaire_illisible_annonce(self):
        def codes():
            return [a["code"] for a in payload_allocation(self.root)["alertes"]]

        self.assertNotIn("inventaire_illisible", codes())
        crm.ajouter_inventaire(self.root, dict(titre="DDR5 16 Go", prix_achat_cts=4000))
        self.assertNotIn("inventaire_illisible", codes())
        self.verrouiller_crm()
        self.assertEqual(codes()[0], "inventaire_illisible")


class Objectifs(_Base):
    MAINTENANT = _paris(2026, 6, 15, 12)

    def _vente(self, prix, achat=0, quand=None, **champs):
        return dict(
            dict(
                statut="vendu", prix_revente_reel_cts=prix, prix_achat_cts=achat,
                vendu_at=self.MAINTENANT if quand is None else quand,
            ),
            **champs,
        )

    def _calcul(self, objectifs, ventes, maintenant=None):
        return calculer_progression(objectifs, ventes, maintenant=maintenant or self.MAINTENANT)

    def test_montants_infinis_et_objectifs_illisibles(self):
        for champs in (dict(prix_revente_reel_cts=INF), dict(cout_total_cts=INF), dict(marge_realisee_cts=INF)):
            with self.subTest(champs=champs):
                _json_strict(self._calcul(dict(objectif_profit_net=100), [self._vente(1000, **champs)]))
        for but in (NAN, INF, "nan", "x"):
            with self.subTest(but=but):
                out = self._calcul(
                    dict(objectif_profit_net=but, objectif_ca=but, objectif_flips=but, objectif_roi_pct=but),
                    [self._vente(1000)],
                )
                self.assertIsNone(out["progression"]["profit_net_pct"])
                _json_strict(out)

    def test_ventes_restantes_calculees_au_centime(self):
        # 10,00 € en trois ventes : il manque 20,00 €, donc exactement six ventes.
        ventes = [self._vente(333), self._vente(333), self._vente(334)]
        plan = self._calcul(dict(objectif_profit_net=30), ventes)["plan_action"]
        self.assertEqual(plan["flips_restants"], 6)
        plan = self._calcul(dict(objectif_profit_net=30.01), ventes)["plan_action"]
        self.assertEqual(plan["flips_restants"], 7)

    def test_message_adapte_a_la_situation(self):
        def texte(but, ventes):
            return self._calcul(dict(objectif_profit_net=but), ventes)["plan_action"]["texte"]

        self.assertIn("Aucun objectif", texte(0, [self._vente(1000)]))
        self.assertIn("ne dégagent pas de profit", texte(30, [self._vente(100, achat=500)]))
        self.assertIn("réaliser au moins un flip", texte(30, []))

    def test_mois_annee_et_heure_d_ete(self):
        cas = (
            ((2026, 1, 1, 0, 0, 1), (2025, 12, 31, 23, 59, 59)),  # année
            ((2026, 3, 1, 0, 0, 1), (2026, 2, 28, 23, 59, 59)),  # février
            ((2026, 4, 1, 0, 0, 1), (2026, 3, 31, 23, 59, 59)),  # heure d'été
            ((2026, 11, 1, 0, 0, 1), (2026, 10, 31, 23, 59, 59)),  # heure d'hiver
        )
        for dedans, dehors in cas:
            with self.subTest(dedans=dedans):
                ventes = [self._vente(1000, quand=_paris(*dedans)), self._vente(5000, quand=_paris(*dehors))]
                out = self._calcul({}, ventes, maintenant=_paris(*dedans) + JOUR)
                self.assertEqual((out["realise"]["flips"], out["realise"]["ca_eur"]), (1, 10.0))
                out = self._calcul({}, ventes, maintenant=_paris(*dehors))
                self.assertEqual((out["realise"]["flips"], out["realise"]["ca_eur"]), (1, 50.0))

    def test_vente_sans_date_ne_plante_pas(self):
        for quand in ("", "abc", 0, NAN):
            with self.subTest(quand=quand):
                _json_strict(self._calcul({}, [self._vente(1000, quand=quand)]))

    def test_base_occupee_annoncee(self):
        self.assertNotIn("illisibles", payload_progression(self.root)["plan_action"]["texte"])
        crm.ajouter_inventaire(self.root, dict(titre="DDR5 16 Go", prix_achat_cts=4000))
        self.verrouiller_crm()
        self.assertIn("illisibles", payload_progression(self.root)["plan_action"]["texte"])


class Etiquettes(_Base):
    def test_montants_illisibles_ou_en_euros(self):
        for champs, attendu in (
            (dict(prix_achat="40,50"), 40.5),
            (dict(prix_achat=19.99), 19.99),
            (dict(prix_achat_cts="4000.0"), 40.0),
            (dict(prix_achat_cts=NAN), 0.0),
            (dict(prix_achat_cts=INF), 0.0),
            (dict(prix_achat=NAN), 0.0),
            (dict(prix_achat_cts=-5), 0.0),
            (dict(prix_achat_cts="x"), 0.0),
        ):
            with self.subTest(champs=champs):
                fiche = fiche_depuis_lot(dict(champs, id=1))
                self.assertEqual(fiche["cout_achat_eur"], attendu)
                _json_strict(fiche)

    def test_date_jamais_inventee(self):
        for date, attendu in (("2026-03-05", "05/03/2026"), ("2026-12-31T23:59:00", "31/12/2026")):
            with self.subTest(date=date):
                self.assertTrue(fiche_depuis_lot(dict(id=1, date_entree=date))["date_entree"].startswith(attendu))
        self.assertEqual(fiche_depuis_lot(dict(id=1, date_entree="bientôt"))["date_entree"], "—")

    def test_numero_de_serie_jamais_invente(self):
        for notes in ("IMEI bloqué", "coque Disneyland", "vu sur snapchat"):
            with self.subTest(notes=notes):
                self.assertFalse(fiche_depuis_lot(dict(id=1, notes=notes))["identifiant"])
        for notes, attendu in (
            ("IMEI: 490154203237518", "490154203237518"),
            ("S/N F2LXK1ABCD", "F2LXK1ABCD"),
            ("n° série: C8PXY12Z", "C8PXY12Z"),
        ):
            with self.subTest(notes=notes):
                self.assertIn(attendu, fiche_depuis_lot(dict(id=1, notes=notes))["identifiant"])

    def test_codes_sans_lot(self):
        crm.ajouter_inventaire(self.root, dict(titre="DDR5 16 Go"))
        self.assertEqual(trouver_lot_par_code(self.root, "rsl-1")["id"], 1)
        for code in ("RSL-0000", "RSL-9999", "RSL-" + "9" * 30, "ABC"):
            with self.subTest(code=code):
                self.assertIsNone(trouver_lot_par_code(self.root, code))
        with self.assertRaises(LotIntrouvable):
            charger_lot(self.root, "9" * 30)
        with self.assertRaises(ValueError):
            charger_lot(self.root, INF)

    def test_base_occupee_donne_un_message_clair(self):
        crm.ajouter_inventaire(self.root, dict(titre="DDR5 16 Go"))
        self.verrouiller_crm()
        for appel in (
            lambda: charger_lot(self.root, 1),
            lambda: trouver_lot_par_code(self.root, "RSL-1"),
            lambda: trouver_lot_par_code(self.root, "ABC"),
        ):
            with self.assertRaisesRegex(ValueError, "(?i)inventaire illisible"):
                appel()

    def test_textes_pieges_dans_la_page_imprimable(self):
        lot = crm.ajouter_inventaire(
            self.root, dict(titre=PIEGE, notes='"><img src=x onerror=alert(1)>', prix_achat_cts=4000)
        )
        page = payload_html_lot(self.root, lot["id"])[0]
        self.assertNotIn("<script>alert", page)
        self.assertNotIn("<img src=x", page)
        self.assertIn("overflow-wrap:anywhere", page)

    def test_recherche_sans_preparer_toutes_les_fiches(self):
        with crm.database(self.root) as db:
            db.executemany(
                "INSERT INTO inventaire(niche,titre,statut,created_at,updated_at) VALUES('ddr5',?,'achete',1,1)",
                [(f"DDR5 n{i}",) for i in range(30)],
            )
        with mock.patch("etiquettes_stock.fiche_depuis_lot", wraps=fiche_depuis_lot) as fiche:
            self.assertIsNone(trouver_lot_par_code(self.root, "AUTRE-CODE"))
        self.assertEqual(fiche.call_count, 0)


class EtatsDeLaBase(_Base):
    def _tout_lire(self):
        ecrans = dict(
            repricing=analyser_stock(self.root),
            allocation=payload_allocation(self.root),
            objectifs=payload_progression(self.root),
            bilan=generer_bilan(root=self.root),
            argus=resume(self.root),
            pieces=payload_stock(self.root),
        )
        _json_strict(ecrans)
        return ecrans

    def test_base_absente_vide_puis_abimee(self):
        vide = self._tout_lire()
        self.assertEqual(vide["repricing"]["propositions_repricing"], [])
        (self.root / "crm.sqlite").unlink(missing_ok=True)
        (self.root / "crm.sqlite").touch()
        self.assertEqual(self._tout_lire()["objectifs"]["realise"], vide["objectifs"]["realise"])
        self.abimer_bases()
        self.assertEqual(self._tout_lire()["objectifs"]["realise"], vide["objectifs"]["realise"])

    def test_ancienne_base_sans_date_de_vente(self):
        with _CONNECTER(self.root / "crm.sqlite") as db:
            db.execute(
                "CREATE TABLE inventaire(id INTEGER PRIMARY KEY AUTOINCREMENT,niche TEXT,titre TEXT,url TEXT,"
                "vendeur TEXT,prix_achat_cts INTEGER,frais_vinted_cts INTEGER,cout_reparation_cts INTEGER,"
                "prix_revente_estime_cts INTEGER,prix_revente_reel_cts INTEGER,statut TEXT,notes TEXT,"
                "created_at REAL,updated_at REAL)"
            )
            db.execute(
                "INSERT INTO inventaire(niche,titre,prix_achat_cts,prix_revente_reel_cts,statut,created_at,updated_at)"
                " VALUES('ddr5','DDR5 16 Go',4000,7000,'vendu',?,?)",
                (time.time() - JOUR, time.time()),
            )
        db.close()
        ecrans = self._tout_lire()
        self.assertEqual(ecrans["objectifs"]["realise"]["ca_eur"], 70.0)
        self.assertEqual(ecrans["repricing"]["source"], "crm")

    def test_meme_nombre_de_lectures_quel_que_soit_le_volume(self):
        def lectures(nombre):
            with crm.database(self.root) as db:
                db.executemany(
                    "INSERT INTO inventaire(niche,titre,prix_achat_cts,statut,created_at,updated_at)"
                    " VALUES('ddr5',?,4000,'en_vente',1,1)",
                    [(f"DDR5 n{i}",) for i in range(nombre)],
                )
            with mock.patch("sqlite3.connect", side_effect=_CONNECTER) as compteur:
                self._tout_lire()
            return compteur.call_count

        self.assertEqual(lectures(3), lectures(200))


if __name__ == "__main__":
    unittest.main()
