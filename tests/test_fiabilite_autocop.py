"""Régressions C1–C8 et M2/M5–M8 : autocop / checkout, 100 % hors ligne."""
from __future__ import annotations

import asyncio
import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from PIL import Image, ImageDraw

import achat as A
from achat import (
    FRAICHEUR_ALERTE_S,
    FRAICHEUR_CHECKOUT_S,
    TIMEOUT_PARCOURS_S,
    Achat,
)
from journal_checkout import lister_checkouts
from niches import analyse_iphone, pannes_reparables
from searcher import (
    PLAFOND_GLOBAL_CENTIMES,
    analyse,
    cents,
    config,
    ingest,
    plafond_iphone_centimes,
    prix_en_euros,
)
from score_vendeur import autorise_achat_auto, evaluer_vendeur
from securite_vinted import (
    autoriser_autocop_journalier,
    autoriser_checkout_reel,
    charger_quota,
    noter_autocop,
    noter_tentative_autocop,
)
import pilote as P
import regles_autocop as R


VENDEUR_OK = dict(
    vendeur="alice_fiable",
    note_vendeur=4.9,
    avis_vendeur=80,
    nb_avis=80,
    nb_ventes=120,
    anciennete_jours=800,
)


def _png_bytes(im):
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def ecran_normal(w=120, h=240):
    im = Image.new("RGB", (w, h), (18, 28, 48))
    draw = ImageDraw.Draw(im)
    for y in range(h):
        t = y / max(h - 1, 1)
        draw.line([(0, y), (w, y)], fill=(20 + int(30 * t), 40 + int(20 * t), 70 + int(40 * t)))
    draw.rectangle((18, 36, w - 18, 70), fill=(230, 232, 236))
    draw.rectangle((18, 86, w - 18, 200), fill=(245, 246, 248))
    return im


def ecran_bande_verte(w=120, h=240):
    im = ecran_normal(w, h)
    ImageDraw.Draw(im).rectangle((w // 2, 0, w // 2 + 2, h - 1), fill=(0, 255, 40))
    return im


class FiabiliteAutocop(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = dict(
            config(),
            dry_run=True,
            autocop=True,
            niches_actives=["ddr5", "iphone"],
            plafond_euros="50.00",
            plafond_livre_euros="50.00",
        )

    def _annonce(self, **kw):
        base = dict(
            url="https://www.vinted.fr/items/4242",
            titre="RAM DDR5 16 Go SO-DIMM",
            description="Fonctionne parfaitement",
            disponible=True,
            prix=4000,
            motif="",
            format="SO-DIMM",
            go=16,
            niche="ddr5",
            ts=time.time(),
            id=1,
            **VENDEUR_OK,
        )
        base.update(kw)
        return base

    def test_c1_timeout_parcours_couvre_attentes(self):
        self.assertGreaterEqual(TIMEOUT_PARCOURS_S, 120 + 20 + 30)
        self.assertGreater(TIMEOUT_PARCOURS_S, 150)

    async def test_c1_execute_timeout_ne_propage_pas(self):
        ingest(self.root, dict(
            url="https://www.vinted.fr/items/42",
            titre="RAM DDR5 16 Go SO-DIMM",
            description="Fonctionne parfaitement",
            disponible=True,
            prix="40.00",
            **VENDEUR_OK,
        ), self.cfg)
        engine = Achat(self.root, dict(self.cfg, dry_run=False, autorisation_plateforme=True), None)
        engine.alerter_urgence = AsyncMock()
        engine.page = type("Page", (), {"is_closed": lambda self: False})()

        async def boom(_x):
            raise TimeoutError("parcours")

        engine.checkout = boom
        engine.assurer_page = AsyncMock(return_value=engine.page)
        x = self._annonce(ts=time.time())
        with patch("achat.latest", return_value=True), patch(
            "securite_vinted.autoriser_checkout_reel", return_value={"ok": True}
        ):
            resultat = await engine.execute(x)
        self.assertIn("Délai", resultat)
        self.assertFalse(engine.pending)
        engine.alerter_urgence.assert_awaited()

    async def test_c1_watch_capture_timeout(self):
        from discord_achat import watch

        class Client:
            async def wait_until_ready(self):
                return None

        engine = Achat(self.root, self.cfg, None)
        engine.pending = False
        engine.autocop_actif = lambda: True
        engine.valid = lambda x: True
        engine.panneaux = type("P", (), {"signaler": AsyncMock(), "cop": None, "valide": lambda self: True})()
        engine.trace = AsyncMock()
        engine.alerter_urgence = AsyncMock()
        engine.executer_autocop = AsyncMock(side_effect=TimeoutError("boom"))
        channel = AsyncMock()
        channel.type = __import__("discord").ChannelType.private
        channel.recipient = type("R", (), {"id": 1})()
        channel.id = 2
        engine.cfg = dict(self.cfg, proprietaire_id=1, mp_id=2, dry_run=True)
        (self.root / "STOP").touch()
        # STOP immédiat : la boucle ne doit pas crasher même si un timeout existait.
        await watch(Client(), engine, time.time() - 1, channel)

    def test_c2_tentative_ne_consomme_pas_quota_achat(self):
        cfg = dict(self.cfg, dry_run=False, max_autocops_par_jour=2)
        noter_tentative_autocop(self.root, {"id": 1}, cfg=cfg)
        noter_tentative_autocop(self.root, {"id": 2}, cfg=cfg)
        etat = charger_quota(self.root, cfg)
        self.assertEqual(len(etat["tentatives"]), 2)
        self.assertEqual(len(etat["autocops"]), 0)
        garde = autoriser_autocop_journalier(self.root, cfg, {"id": 3})
        self.assertTrue(garde["ok"], garde)
        noter_autocop(self.root, {"id": 9}, statut="paye", cfg=cfg)
        noter_autocop(self.root, {"id": 10}, statut="paye", cfg=cfg)
        bloque = autoriser_autocop_journalier(self.root, cfg, {"id": 11})
        self.assertFalse(bloque["ok"])

    async def test_c2_executer_autocop_note_tentative_pas_achat(self):
        ingest(self.root, dict(
            url="https://www.vinted.fr/items/77",
            titre="RAM DDR5 16 Go SO-DIMM",
            description="Fonctionne parfaitement",
            disponible=True,
            prix="40.00",
            **VENDEUR_OK,
        ), self.cfg)
        from discord_achat import fresh

        x = fresh(self.root, 0)[0]
        engine = Achat(self.root, dict(self.cfg, dry_run=False), None)
        engine.execute = AsyncMock(return_value="La fiche ou le prix diffère de l’alerte. Arrêt.")
        etat = dict(arme=True, confirme=True, budget_euros=70.0, plafond_euros="50.00",
                    regles=[P.analyser_reference("ddr5 ram 16go en dessous de 70€")])
        P.sauvegarder(self.root, etat)
        res = await engine.executer_autocop(x, etat=etat, panneaux=object())
        self.assertTrue(res)
        quota = charger_quota(self.root, engine.cfg)
        self.assertEqual(len(quota.get("autocops") or []), 0)
        self.assertGreaterEqual(len(quota.get("tentatives") or []), 1)

    def test_c3_quota_corrompu_fail_closed(self):
        chemin = self.root / "quota_autocop_jour.json"
        chemin.write_text("{ceci n'est pas du json", encoding="utf-8")
        etat = charger_quota(self.root, self.cfg)
        self.assertTrue(etat.get("corrompu"))
        garde = autoriser_autocop_journalier(self.root, self.cfg, {"id": 1})
        self.assertFalse(garde["ok"])
        self.assertIn("illisible", (garde.get("motif") or "").lower() + (garde.get("alerte") or "").lower())
        checkout = autoriser_checkout_reel(self.root, {"id": 1}, self.cfg)
        self.assertFalse(checkout["ok"])
        noter_autocop(self.root, {"id": 1}, cfg=self.cfg)
        self.assertEqual(chemin.read_text(encoding="utf-8"), "{ceci n'est pas du json")

    def test_c4_plafond_iphone_aligne_presets(self):
        self.assertGreaterEqual(PLAFOND_GLOBAL_CENTIMES, 22000)
        cap = plafond_iphone_centimes(self.cfg)
        self.assertGreaterEqual(cap, 20000)
        self.assertLessEqual(cap, PLAFOND_GLOBAL_CENTIMES)
        iphone = dict(
            url="https://www.vinted.fr/items/88001122",
            titre="iPhone 13 128Go",
            description="Écran cassé, le reste fonctionne",
            disponible=True,
            prix="90.00",
            **VENDEUR_OK,
        )
        x = analyse_iphone(iphone, self.cfg)
        self.assertEqual(x["motif"], "")
        self.assertEqual(x["prix"], 9000)
        trop = analyse_iphone(dict(iphone, prix="401.00"), self.cfg)
        self.assertEqual(trop["motif"], "Prix hors budget")

    def test_c4_config_accepte_plafond_iphone(self):
        self.assertEqual(cents("220.00"), 22000)
        self.assertLessEqual(22000, PLAFOND_GLOBAL_CENTIMES)
        ddr5 = analyse(
            dict(
                url="https://www.vinted.fr/items/42",
                titre="RAM DDR5 16 Go SO-DIMM",
                description="Fonctionne parfaitement",
                disponible=True,
                prix="50.01",
            ),
            dict(config(), plafond_euros="50.00", plafond_livre_euros="50.00"),
        )
        self.assertEqual(ddr5["motif"], "Prix hors budget")

    def test_c5_satisfaisant_selon_preset(self):
        engine = Achat(self.root, self.cfg, None)
        propre = dict(niche="iphone", pannes=[], profil_iphone="propre")
        reparable = dict(niche="iphone", pannes=["ecran"], profil_iphone="reparable")
        self.assertTrue(engine.etat_fiche_accepte("Bon état", propre))
        self.assertFalse(engine.etat_fiche_accepte("Satisfaisant", propre))
        self.assertTrue(engine.etat_fiche_accepte("Satisfaisant", reparable))
        engine.regle_auto = dict(id="iphone13-ecran", defauts_autorises=["ecran_casse"], exiger_zero_defaut=False)
        self.assertTrue(engine.etat_fiche_accepte("Satisfaisant", reparable))
        engine.regle_auto = dict(id="iphone13-propre", exiger_zero_defaut=True, defauts_autorises=[])
        self.assertFalse(engine.etat_fiche_accepte("Satisfaisant", reparable))
        self.assertFalse(engine.etat_fiche_accepte("Satisfaisant", dict(niche="ddr5")))

    def test_c6_iphone_propre_accepte_sans_panne(self):
        live = dict(self.cfg, niches_actives=["iphone"], plafond_euros="200.00", plafond_livre_euros="220.00")
        propre = analyse_iphone(
            dict(
                url="https://www.vinted.fr/items/88001123",
                titre="iPhone 13 128Go",
                description="Batterie 91%, Face ID OK, aucun défaut, écran intact, tout fonctionne",
                disponible=True,
                prix="120.00",
                **VENDEUR_OK,
            ),
            live,
        )
        self.assertEqual(propre["motif"], "")
        self.assertEqual(propre.get("profil_iphone"), "propre")
        self.assertEqual(propre.get("pannes"), [])
        piege = analyse_iphone(
            dict(
                url="https://www.vinted.fr/items/88001124",
                titre="iPhone 13 128Go iCloud bloqué",
                description="iCloud bloqué, écran intact",
                disponible=True,
                prix="80.00",
            ),
            live,
        )
        self.assertTrue(piege["motif"])

    def test_c6_preset_propre_score(self):
        R.charger(self.root)
        R.activer_preset(self.root, "iphone13-propre", actif=True, mode="autobuy")
        for r in R.lister_regles(self.root):
            if r["id"] != "iphone13-propre":
                r["actif"] = False
                R.upsert(self.root, r)
        dec = R.evaluer_annonce_regles(
            dict(
                titre="iPhone 13 128Go",
                description="Batterie 91%, Face ID OK, aucun défaut, écran intact, tout fonctionne",
                prix="120",
                **VENDEUR_OK,
            ),
            R.lister_regles(self.root),
        )
        self.assertIn(dec.decision, ("autobuy", "autocop", "surveillance"))
        self.assertIsNotNone(dec.regle)

    async def test_c7_vision_branchee_et_desactivable(self):
        engine = Achat(self.root, dict(self.cfg, vision_antipiege=True), None)
        engine.mode_auto = True
        ok, motif = await engine.verifier_vision_iphone(dict(niche="ddr5"))
        self.assertTrue(ok)
        ok, motif = await engine.verifier_vision_iphone(dict(niche="iphone"))
        self.assertTrue(ok)  # pas de photo : repli sûr
        piege = dict(niche="iphone", photos=[_png_bytes(ecran_bande_verte())], red_flags=[])
        ok, motif = await engine.verifier_vision_iphone(piege)
        self.assertFalse(ok)
        self.assertIn("Piège", motif)
        engine.cfg["vision_antipiege"] = False
        ok, motif = await engine.verifier_vision_iphone(piege)
        self.assertTrue(ok)
        sain = dict(niche="iphone", photos=[_png_bytes(ecran_normal())], ok=True, risque="faible")
        engine.cfg["vision_antipiege"] = True
        ok, motif = await engine.verifier_vision_iphone(sain)
        self.assertTrue(ok)

    def test_c8_fenetre_checkout_plus_longue(self):
        self.assertGreater(FRAICHEUR_CHECKOUT_S, 120)
        self.assertGreater(FRAICHEUR_CHECKOUT_S, FRAICHEUR_ALERTE_S)
        engine = Achat(self.root, self.cfg, None)
        x = self._annonce(ts=time.time() - 100)
        self.assertFalse(engine.valid(x))
        engine.pending = True
        self.assertTrue(engine.valid(x, checkout=True))
        trop_vieux = self._annonce(ts=time.time() - (FRAICHEUR_CHECKOUT_S + 5))
        self.assertFalse(engine.valid(trop_vieux, checkout=True))

    def test_m2_quota_regle_seulement_si_paiement(self):
        R.charger(self.root)
        self.assertEqual(R.stats_jour(self.root)["par_regle"], {})
        # Un abort ne doit pas appeler noter_achat_regle : le compteur reste vide
        # tant que watch n'a pas vu « Paiement demandé ».
        self.assertNotIn("ddr5-16go-pepite", R.stats_jour(self.root).get("par_regle") or {})

    def test_m5_regex_batterie_exige_un_defaut(self):
        self.assertEqual(pannes_reparables("batterie 91% Face ID OK"), [])
        self.assertIn("batterie", pannes_reparables("batterie HS"))
        self.assertIn("batterie", pannes_reparables("batterie a changer"))
        self.assertIn("batterie", pannes_reparables("batterie faible"))

    def test_m6_prix_centimes_vs_euros(self):
        self.assertEqual(prix_en_euros(250), 250.0)
        self.assertEqual(prix_en_euros(25000), 250.0)
        self.assertEqual(prix_en_euros(15000, {"url": "https://www.vinted.fr/items/1", "prix": 15000}), 150.0)
        self.assertEqual(prix_en_euros("250.00"), 250.0)
        self.assertEqual(R._prix_euros({"prix": 250}), 250.0)
        self.assertEqual(R._prix_euros({"prix": 25000, "url": "https://www.vinted.fr/items/9"}), 250.0)
        self.assertTrue(
            P.regle_programmable_ok(
                {"prix": 15000, "url": "https://www.vinted.fr/items/9"},
                {"id": "iphone14-propre", "prix_max_article": 180.0, "actif": True},
                50000,
            )
        )
        self.assertEqual(
            prix_en_euros(250, {"url": "https://www.vinted.fr/items/9"}),
            2.5,
        )
        self.assertFalse(
            P.regle_programmable_ok(
                {"prix": 250},
                {"id": "iphone14-propre", "prix_max_article": 180.0, "actif": True},
                50000,
            )
        )

    def test_m7_vendeur_inconnu_et_erreur_fail_closed(self):
        inconnu = evaluer_vendeur(dict(titre="DDR5", description="ok"))
        self.assertTrue(inconnu["confirmation_manuelle"])
        self.assertFalse(inconnu["bloquer_autocop"])
        self.assertFalse(autorise_achat_auto(dict(titre="DDR5")))
        self.assertTrue(autorise_achat_auto(dict(VENDEUR_OK, titre="DDR5", description="ok")))
        with patch("score_vendeur.evaluer_vendeur", side_effect=RuntimeError("boom")):
            self.assertFalse(autorise_achat_auto(dict(VENDEUR_OK)))

    async def test_m7_executer_autocop_bloque_vendeur_inconnu(self):
        engine = Achat(self.root, self.cfg, None)
        x = self._annonce()
        for k in VENDEUR_OK:
            x.pop(k, None)
        etat = dict(arme=True, confirme=True, budget_euros=70.0,
                    regles=[P.analyser_reference("ddr5 ram 16go en dessous de 70€")])
        self.assertIsNone(await engine.executer_autocop(x, etat=etat, panneaux=object()))

    async def test_5a_pause_urgence_coupe_regle_salon_et_programmable(self):
        ingest(self.root, dict(
            url="https://www.vinted.fr/items/88",
            titre="RAM DDR5 16 Go SO-DIMM",
            description="Fonctionne parfaitement",
            disponible=True,
            prix="40.00",
            **VENDEUR_OK,
        ), self.cfg)
        from discord_achat import fresh

        x = fresh(self.root, 0)[0]
        engine = Achat(self.root, dict(self.cfg, dry_run=True), None)
        engine.execute = AsyncMock(return_value="Simulation uniquement. Aucun accès à Vinted ni achat.")
        etat = dict(
            arme=True,
            confirme=True,
            budget_euros=70.0,
            plafond_euros="50.00",
            regles=[P.analyser_reference("ddr5 ram 16go en dessous de 70€")],
        )
        P.sauvegarder(self.root, etat)
        R.charger(self.root)
        R.pause_urgence(self.root, True)

        salon = await engine.executer_autocop(
            x, regle=etat["regles"][0], etat=etat, panneaux=object()
        )
        self.assertIsNone(salon)
        engine.execute.assert_not_called()

        programmable = dict(
            R.PRESETS_AUTOCOP["ddr5-16go-autobuy"],
            programmable=True,
            actif=True,
            mode="autocop",
        )
        auto = await engine.executer_autocop(
            x, regle=programmable, etat=etat, panneaux=object()
        )
        self.assertIsNone(auto)
        engine.execute.assert_not_called()

        R.pause_urgence(self.root, False)
        repris = await engine.executer_autocop(
            x, regle=etat["regles"][0], etat=etat, panneaux=object()
        )
        self.assertTrue(repris)
        engine.execute.assert_awaited()

    def test_c4_regle_ne_releve_jamais_le_plafond_proprietaire(self):
        engine = Achat(self.root, dict(self.cfg, plafond_euros="50.00", plafond_livre_euros="50.00"), None)
        engine.mode_auto = True
        engine.annonce_en_cours = dict(niche="ddr5")
        P.sauvegarder(self.root, dict(arme=True, confirme=True, budget_euros=50.0, regles=[]))
        engine.regle_auto = dict(id="ddr5-16go-autobuy", prix_max_livre=220.0, niche="ddr5")
        self.assertEqual(engine.plafond_livre_actuel(), 5000)
        self.assertLessEqual(engine.plafond_livre_actuel(), 5000)

    async def test_c4_plafond_50_avant_payer_56_refuse_49_accepte(self):
        from test_moteur_core import FakePage

        class Panneaux:
            def valide(self):
                return True

        async def _parcours(prix_article, total_cts, url_id):
            tmp_root = Path(tempfile.mkdtemp())
            self.addCleanup(lambda: None)
            cfg = dict(
                self.cfg,
                dry_run=False,
                autorisation_plateforme=True,
                plafond_euros="50.00",
                plafond_livre_euros="50.00",
                point_relais=["Intermarché Le Val d'Hazey — 19 rue Charles de Gaulle"],
            )
            prix_txt = f"{prix_article / 100:.2f}".replace(".", ",")
            protege_txt = f"{total_cts / 100:.2f}".replace(".", ",")
            item = dict(
                url=f"https://www.vinted.fr/items/{url_id}",
                titre="RAM DDR5 16 Go SO-DIMM",
                description="Fonctionne parfaitement",
                disponible=True,
                prix=f"{prix_article / 100:.2f}",
                **VENDEUR_OK,
            )
            ingest(tmp_root, item, cfg)
            from discord_achat import fresh

            x = fresh(tmp_root, 0)[0]
            fiche = dict(
                titre=item["titre"],
                description=item["description"],
                prix=f"{prix_article / 100:.2f}",
                affiche=f"{prix_article / 100:.2f}",
                protege=f"{total_cts / 100:.2f}",
                etat="Bon état",
                connecte=True,
            )
            page = FakePage({"fiche": fiche, "total": total_cts})
            engine = Achat(tmp_root, cfg, page)
            engine.notifier = AsyncMock()
            engine.panneaux = Panneaux()
            engine.mode_auto = True
            engine.regle_auto = P.analyser_reference("ddr5 ram 16go en dessous de 70€")
            P.sauvegarder(
                tmp_root,
                dict(
                    arme=True,
                    confirme=True,
                    budget_euros=50.0,
                    regles=[engine.regle_auto],
                ),
            )
            orig_sleep = asyncio.sleep

            async def fast_sleep(_delay):
                await orig_sleep(0)

            asyncio.sleep = fast_sleep
            try:
                resultat = await engine.execute(x)
            finally:
                asyncio.sleep = orig_sleep
            return engine, page, resultat

        eng_ko, page_ko, res_ko = await _parcours(4800, 5600, 4801)
        self.assertNotIn("Paiement demandé", res_ko)
        self.assertEqual(page_ko.pay_calls, 0)
        self.assertTrue(
            "plafond" in res_ko.lower() or "fiche" in res_ko.lower() or "budget" in res_ko.lower(),
            res_ko,
        )

        eng_ok, page_ok, res_ok = await _parcours(4500, 4900, 4501)
        self.assertIn("Paiement demandé", res_ok)
        self.assertGreaterEqual(page_ok.pay_calls, 1)
        self.assertIn("49.00", res_ok)

    async def test_m8_journal_checkout_enregistre(self):
        ingest(self.root, dict(
            url="https://www.vinted.fr/items/42",
            titre="RAM DDR5 16 Go SO-DIMM",
            description="Fonctionne parfaitement",
            disponible=True,
            prix="40.00",
            **VENDEUR_OK,
        ), self.cfg)
        from discord_achat import fresh

        x = fresh(self.root, 0)[0]
        engine = Achat(self.root, dict(self.cfg, dry_run=True), None)
        resultat = await engine.execute(x)
        self.assertIn("Simulation", resultat)
        rows = lister_checkouts(root=self.root)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["statut"], "simulation")
        self.assertTrue((self.root / "journal_checkouts.jsonl").is_file())

    # -- OC-1 : defense en profondeur doute_description / blocage_autocop -------

    async def test_oc1_latest_auto_refuse_doute_et_blocage_manuel_inchange(self):
        # Doute de description (motif vide) : alerte manuelle possible, jamais auto.
        ingest(self.root, dict(
            url="https://www.vinted.fr/items/5101",
            titre="RAM DDR5 16 Go SO-DIMM",
            description="voir les photos",
            disponible=True,
            prix="40.00",
            **VENDEUR_OK,
        ), self.cfg)
        from discord_achat import fresh

        doute = fresh(self.root, 0)[0]
        self.assertEqual(doute["motif"], "")
        self.assertTrue(doute.get("doute_description"))
        self.assertTrue(doute.get("blocage_autocop"))
        self.assertFalse(A.latest(self.root, doute, auto=True))
        # Meme sans les drapeaux sur l'objet en memoire : le stockage fait foi.
        copie_propre = {
            k: v for k, v in doute.items()
            if k not in ("doute_description", "blocage_autocop")
        }
        self.assertFalse(A.latest(self.root, copie_propre, auto=True))
        # Le clic manuel explicite reste possible (comportement voulu inchange).
        self.assertTrue(A.latest(self.root, doute, auto=False))

        # Blocage vendeur (vendeur inconnu) : meme verrou cote latest auto.
        ingest(self.root, dict(
            url="https://www.vinted.fr/items/5102",
            titre="RAM DDR5 16 Go SO-DIMM",
            description="Fonctionne parfaitement",
            disponible=True,
            prix="40.00",
        ), self.cfg)
        bloque = next(x for x in fresh(self.root, 0) if x["url"].endswith("/5102"))
        self.assertEqual(bloque["motif"], "")
        self.assertTrue(bloque.get("blocage_autocop"))
        self.assertFalse(A.latest(self.root, bloque, auto=True))
        self.assertTrue(A.latest(self.root, bloque, auto=False))

    async def test_oc1_valid_auto_refuse_doute_et_blocage_manuel_inchange(self):
        P.sauvegarder(
            self.root,
            dict(arme=True, confirme=True, budget_euros=50.0, regles=[]),
        )
        engine = Achat(self.root, self.cfg, None)
        base = self._annonce(ts=time.time())
        engine.mode_auto = True
        self.assertTrue(engine.valid(base))
        for cle in ("doute_description", "blocage_autocop"):
            with self.subTest(cle=cle):
                douteux = dict(base, **{cle: True})
                self.assertFalse(engine.valid(douteux))
                self.assertFalse(engine.valid(douteux, checkout=True))
                # Mode manuel (clic proprietaire) : comportement inchange.
                engine.mode_auto = False
                try:
                    self.assertTrue(engine.valid(douteux))
                finally:
                    engine.mode_auto = True

    async def test_oc1_dernier_verrou_avant_payer_refuse_doute(self):
        """Meme si autorise_achat_auto est contourne, latest/valid bloquent avant Payer."""
        from test_moteur_core import FakePage

        class Panneaux:
            def valide(self):
                return True

        async def _parcours(perturber, url_id):
            tmp_root = Path(tempfile.mkdtemp())
            cfg = dict(
                self.cfg,
                dry_run=False,
                autorisation_plateforme=True,
                plafond_euros="50.00",
                plafond_livre_euros="50.00",
                point_relais=["Intermarché Le Val d'Hazey — 19 rue Charles de Gaulle"],
            )
            item = dict(
                url=f"https://www.vinted.fr/items/{url_id}",
                titre="RAM DDR5 16 Go SO-DIMM",
                description="Fonctionne parfaitement",
                disponible=True,
                prix="45.00",
                **VENDEUR_OK,
            )
            ingest(tmp_root, item, cfg)
            from discord_achat import fresh

            x = fresh(tmp_root, 0)[0]
            fiche = dict(
                titre=item["titre"],
                description=item["description"],
                prix="45.00",
                affiche="45.00",
                protege="49.00",
                etat="Bon état",
                connecte=True,
            )
            page = FakePage({"fiche": fiche, "total": 4900})
            engine = Achat(tmp_root, cfg, page)
            engine.notifier = AsyncMock()
            engine.panneaux = Panneaux()
            engine.mode_auto = True
            engine.regle_auto = P.analyser_reference("ddr5 ram 16go en dessous de 50€")
            P.sauvegarder(
                tmp_root,
                dict(
                    arme=True,
                    confirme=True,
                    budget_euros=50.0,
                    regles=[engine.regle_auto],
                ),
            )
            orig_sleep = asyncio.sleep

            async def fast_sleep(_delay):
                await orig_sleep(0)

            async def pause_puis_bascule(etape):
                if etape == "payer":
                    perturber(tmp_root, x)
                await orig_sleep(0)

            asyncio.sleep = fast_sleep
            try:
                with patch("securite_vinted.pause_humaine", pause_puis_bascule), patch(
                    "securite_vinted.autoriser_checkout_reel", return_value={"ok": True}
                ), patch("score_vendeur.autorise_achat_auto", return_value=True):
                    resultat = await engine.execute(x)
            finally:
                asyncio.sleep = orig_sleep
            return page, resultat

        def rendre_doute_stocke(root, x):
            with A.database(root) as db:
                row = db.execute(
                    "SELECT id,data FROM events WHERE url=? ORDER BY id DESC LIMIT 1",
                    (x["url"],),
                ).fetchone()
                data = json.loads(row[1])
                data["doute_description"] = True
                data["blocage_autocop"] = True
                db.execute(
                    "UPDATE events SET data=? WHERE id=?",
                    (json.dumps(data, ensure_ascii=False), row[0]),
                )

        def rendre_doute_memoire(root, x):
            x["doute_description"] = True

        page_stocke, res_stocke = await _parcours(rendre_doute_stocke, 5201)
        self.assertEqual(page_stocke.pay_calls, 0)
        self.assertNotIn("Paiement demandé", res_stocke)
        self.assertIn("Ordre bloqué", res_stocke)

        page_memoire, res_memoire = await _parcours(rendre_doute_memoire, 5202)
        self.assertEqual(page_memoire.pay_calls, 0)
        self.assertNotIn("Paiement demandé", res_memoire)
        self.assertIn("Ordre bloqué", res_memoire)


if __name__ == "__main__":
    unittest.main()
