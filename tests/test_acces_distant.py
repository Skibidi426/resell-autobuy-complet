"""Accès distant sécurisé du CRM : jeton, limitation des échecs, écoute, statut mobile."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import acces_distant as A
from assistant_ram import Handler, Serveur
from searcher import ROOT, config

JETON = "jeton-de-test-" + "x" * 32
MAUVAIS = "mauvais-jeton-" + "y" * 32


class BaseHttp(unittest.TestCase):
    acces = True
    extra_cfg: dict = {}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.projet = self.root / "projet"
        self.projet.mkdir()
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.origin = f"http://127.0.0.1:{self.httpd.server_port}"
        self.httpd.instance = "test"
        self.httpd.root = self.root
        cfg = dict(config(), port=self.httpd.server_port)
        if self.acces:
            cfg["crm_acces_distant"] = True
        cfg.update(self.extra_cfg)
        self.httpd.cfg = cfg
        self.httpd.worker = NS(is_alive=lambda: True)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)
        self.limiteur = A.LimiteurEchecs()
        for p in (
            patch.object(A, "LIMITEUR", self.limiteur),
            patch.object(A, "_racine_projet", lambda: self.projet),
            patch.dict(os.environ, {"CRM_ACCES_JETON": JETON}),
        ):
            p.start()
            self.addCleanup(p.stop)

    def _stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def req(self, method, path, body=None, jeton=None, distant=False, host=None, entetes=None):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        headers = {"Host": host or f"127.0.0.1:{self.httpd.server_port}"}
        if distant:
            headers["X-Forwarded-For"] = "100.64.0.7"
        if jeton is not None:
            headers["Authorization"] = f"Bearer {jeton}"
        payload = None
        if body is not None:
            payload = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if method != "GET":
            headers["Origin"] = self.httpd.origin
        headers.update(entetes or {})
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        infos = dict(status=resp.status, www=resp.getheader("WWW-Authenticate"), retry=resp.getheader("Retry-After"))
        conn.close()
        return infos, data


class DesactiveParDefaut(BaseHttp):
    acces = False

    def test_config_git_sans_acces_distant(self):
        self.assertIsNot(config().get("crm_acces_distant"), True)
        self.assertEqual(A.adresse_ecoute(config()), "127.0.0.1")

    def test_local_inchange(self):
        infos, data = self.req("GET", "/api/crm/overview")
        self.assertEqual(infos["status"], 200)
        infos, _ = self.req("POST", "/api/crm/inventaire", dict(titre="Deal", prix_achat_cts=2500, prix_revente_estime_cts=4000))
        self.assertEqual(infos["status"], 201)

    def test_sans_activation_aucun_controle_meme_avec_entete_proxy(self):
        infos, _ = self.req("GET", "/api/mobile/statut", distant=True)
        self.assertEqual(infos["status"], 200)

    def test_hote_etranger_toujours_refuse(self):
        infos, _ = self.req("GET", "/api/crm/overview", host="evil.example:80")
        self.assertEqual(infos["status"], 403)


class Authentification(BaseHttp):
    def test_distant_sans_jeton_refuse(self):
        infos, data = self.req("GET", "/api/mobile/statut", distant=True)
        self.assertEqual(infos["status"], 401)
        self.assertIn("Bearer", infos["www"] or "")
        self.assertNotIn(JETON.encode(), data)

    def test_distant_mauvais_jeton_refuse(self):
        infos, _ = self.req("GET", "/api/mobile/statut", distant=True, jeton=MAUVAIS)
        self.assertEqual(infos["status"], 401)

    def test_distant_bon_jeton_accepte(self):
        infos, data = self.req("GET", "/api/mobile/statut", distant=True, jeton=JETON)
        self.assertEqual(infos["status"], 200)
        self.assertTrue(json.loads(data)["lecture_seule"])

    def test_flux_mobile_distant_avec_jeton_et_projection_limitee(self):
        route = "/api/mobile/annonces?plateforme=leboncoin"
        infos, _ = self.req("GET", route, distant=True)
        self.assertEqual(infos["status"], 401)
        annonce = dict(id=8, titre="Annonce de test", plateforme="leboncoin",
                       niche="ddr5", prix=20.0, url="https://www.leboncoin.fr/ad/informatique/123")
        flux = {"annonces": [{**annonce, "description": "Détail hors du contrat mobile"}],
                "tresorerie": {"budget": 100}}
        with patch("flux_crm.payload_flux_annonces", return_value=flux) as lire:
            infos, data = self.req("GET", route, distant=True, jeton=JETON)
        self.assertEqual(infos["status"], 200)
        self.assertEqual(json.loads(data), {"annonces": [annonce]})
        lire.assert_called_once_with(self.root, self.httpd.cfg, {
            "plateforme": "leboncoin", "limit": 25, "admissibles": True,
        })

    def test_flux_mobile_refuse_un_filtre_invalide(self):
        infos, _ = self.req(
            "GET", "/api/mobile/annonces?plateforme=ailleurs", distant=True, jeton=JETON,
        )
        self.assertEqual(infos["status"], 400)

    def test_local_direct_sans_jeton_inchange(self):
        infos, _ = self.req("GET", "/api/crm/overview")
        self.assertEqual(infos["status"], 200)
        infos, _ = self.req("POST", "/api/crm/inventaire", dict(titre="Deal", prix_achat_cts=2500, prix_revente_estime_cts=4000))
        self.assertEqual(infos["status"], 201)

    def test_schema_autre_que_bearer_refuse(self):
        infos, _ = self.req("GET", "/api/mobile/statut", distant=True, entetes={"Authorization": f"Basic {JETON}"})
        self.assertEqual(infos["status"], 401)

    def test_hote_inconnu_refuse_meme_avec_jeton(self):
        infos, _ = self.req("GET", "/api/mobile/statut", distant=True, jeton=JETON, host="evil.example")
        self.assertEqual(infos["status"], 403)

    def test_comparaison_temps_constant(self):
        self.assertTrue(A.jeton_egal(JETON, JETON))
        self.assertFalse(A.jeton_egal(JETON[:-1], JETON))
        self.assertFalse(A.jeton_egal(JETON + "a", JETON))
        self.assertFalse(A.jeton_egal(None, JETON))
        self.assertFalse(A.jeton_egal("", ""))
        with patch.object(A.hmac, "compare_digest", wraps=A.hmac.compare_digest) as espion:
            A.jeton_egal(MAUVAIS, JETON)
        self.assertEqual(espion.call_count, 1)

    def test_limitation_des_echecs(self):
        for _ in range(A.MAX_ECHECS):
            infos, _ = self.req("GET", "/api/mobile/statut", distant=True, jeton=MAUVAIS)
            self.assertEqual(infos["status"], 401)
        infos, _ = self.req("GET", "/api/mobile/statut", distant=True, jeton=JETON)
        self.assertEqual(infos["status"], 429)
        self.assertTrue(int(infos["retry"]) > 0)
        # Le CRM local reste utilisable pendant le blocage.
        infos, _ = self.req("GET", "/api/crm/overview")
        self.assertEqual(infos["status"], 200)

    def test_blocage_expire(self):
        horloge = [1000.0]
        lim = A.LimiteurEchecs(horloge=lambda: horloge[0])
        for _ in range(A.MAX_ECHECS):
            lim.echec("1.2.3.4")
        self.assertGreater(lim.bloque("1.2.3.4"), 0)
        horloge[0] += A.BLOCAGE_S + 1
        self.assertEqual(lim.bloque("1.2.3.4"), 0)

    def test_succes_remet_le_compteur(self):
        lim = A.LimiteurEchecs()
        for _ in range(A.MAX_ECHECS - 1):
            lim.echec("a")
        lim.succes("a")
        lim.echec("a")
        self.assertEqual(lim.bloque("a"), 0)


class ActionsSensibles(BaseHttp):
    def test_autobuy_distant_refuse(self):
        infos, data = self.req("POST", "/api/crm/autobuy", {"id": 1}, distant=True, jeton=JETON)
        self.assertEqual(infos["status"], 403)
        self.assertIn("sensible", json.loads(data)["error"])

    def test_reglages_et_autocop_distants_refuses(self):
        for chemin in ("/api/crm/reglages", "/api/autocop/pause", "/api/autocop/regles", "/controle", "/ajout"):
            infos, _ = self.req("POST", chemin, {"autocop": True}, distant=True, jeton=JETON)
            self.assertEqual(infos["status"], 403, chemin)

    def test_ecriture_distante_refusee_en_lecture_seule(self):
        infos, data = self.req(
            "POST", "/api/crm/inventaire",
            dict(titre="Deal", prix_achat_cts=2500, prix_revente_estime_cts=4000),
            distant=True, jeton=JETON,
        )
        self.assertEqual(infos["status"], 403)
        self.assertIn("lecture seule", json.loads(data)["error"])
        infos, data = self.req("GET", "/api/crm/inventaire")
        self.assertEqual(json.loads(data), [])

    def test_lecture_distante_autorisee(self):
        infos, _ = self.req("GET", "/api/crm/overview", distant=True, jeton=JETON)
        self.assertEqual(infos["status"], 200)


class LectureSeuleDesactivee(BaseHttp):
    extra_cfg = {"crm_distant_lecture_seule": False}

    def test_sensible_toujours_refuse(self):
        infos, _ = self.req("POST", "/api/crm/autobuy", {"id": 1}, distant=True, jeton=JETON)
        self.assertEqual(infos["status"], 403)
        infos, _ = self.req("POST", "/api/crm/reglages", {"autocop": True}, distant=True, jeton=JETON)
        self.assertEqual(infos["status"], 403)


class HotesAutorises(BaseHttp):
    extra_cfg = {"crm_hotes_autorises": ["pnl26.tailnet.ts.net"]}

    def test_hote_tailscale_accepte_avec_jeton(self):
        port = self.httpd.server_port
        infos, _ = self.req("GET", "/api/mobile/statut", distant=True, jeton=JETON, host=f"pnl26.tailnet.ts.net:{port}")
        self.assertEqual(infos["status"], 200)

    def test_hote_tailscale_refuse_sans_jeton(self):
        port = self.httpd.server_port
        infos, _ = self.req("GET", "/api/mobile/statut", distant=True, host=f"pnl26.tailnet.ts.net:{port}")
        self.assertEqual(infos["status"], 401)


class Jeton(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.projet = Path(tmp.name)
        p = patch.dict(os.environ, {}, clear=False)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("CRM_ACCES_JETON", None)

    def test_genere_une_fois_hors_git(self):
        j1 = A.charger_jeton(self.projet)
        self.assertGreaterEqual(len(j1), A.LONGUEUR_MIN_JETON)
        self.assertEqual(A.charger_jeton(self.projet), j1)
        self.assertEqual((self.projet / A.FICHIER_JETON).read_text(encoding="utf-8").strip(), j1)

    def test_jeton_trop_court_refuse(self):
        (self.projet / A.FICHIER_JETON).write_text("court", encoding="utf-8")
        self.assertIsNone(A.charger_jeton(self.projet))

    def test_fichier_ignore_par_git(self):
        lignes = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("/crm_acces_jeton", lignes)


class Ecoute(unittest.TestCase):
    def test_defaut_boucle_locale(self):
        self.assertEqual(A.adresse_ecoute({}), "127.0.0.1")

    def test_autre_adresse_ignoree_sans_authentification(self):
        self.assertEqual(A.adresse_ecoute({"crm_ecoute": "100.64.0.1"}), "127.0.0.1")

    def test_autre_adresse_acceptee_avec_authentification(self):
        cfg = {"crm_ecoute": "100.64.0.1", "crm_acces_distant": True}
        self.assertEqual(A.adresse_ecoute(cfg), "100.64.0.1")

    def test_toutes_interfaces_refusees(self):
        for valeur in ("0.0.0.0", "::", "pas-une-ip", ""):
            cfg = {"crm_ecoute": valeur, "crm_acces_distant": True}
            self.assertEqual(A.adresse_ecoute(cfg), "127.0.0.1", valeur)

    def test_detection_proxy(self):
        h = NS(client_address=("127.0.0.1", 5), headers={})
        self.assertTrue(A.requete_locale_directe(h))
        h = NS(client_address=("127.0.0.1", 5), headers={"X-Forwarded-For": "100.64.0.2"})
        self.assertFalse(A.requete_locale_directe(h))
        h = NS(client_address=("192.168.1.20", 5), headers={})
        self.assertFalse(A.requete_locale_directe(h))
        h = NS(client_address=("::1", 5), headers={})
        self.assertTrue(A.requete_locale_directe(h))


class StatutMobile(BaseHttp):
    acces = False

    def test_statut_lecture_seule_sans_creation(self):
        avant = sorted(p.name for p in self.root.iterdir())
        infos, data = self.req("GET", "/api/mobile/statut")
        self.assertEqual(infos["status"], 200)
        statut = json.loads(data)
        for cle in ("bot", "autocop", "veille", "heartbeat"):
            self.assertIn(cle, statut)
        self.assertTrue(statut["bot"]["actif"])
        self.assertFalse(statut["autocop"]["arme"])
        self.assertFalse(statut["autocop"]["actions_distantes_autorisees"])
        self.assertIn("active", statut["veille"])
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), avant)

    def test_statut_reflete_veille_et_arret(self):
        import time

        (self.root / "veille_watchdog.json").write_text(
            json.dumps({"active": True, "heartbeat": time.time(), "dernier_heartbeat": "2027-01-01T00:00:00+00:00", "redemarrages": 2}),
            encoding="utf-8",
        )
        (self.root / "STOP").touch()
        _, data = self.req("GET", "/api/mobile/statut")
        statut = json.loads(data)
        self.assertTrue(statut["veille"]["active"])
        self.assertEqual(statut["veille"]["redemarrages"], 2)
        self.assertTrue(statut["bot"]["arret"])


if __name__ == "__main__":
    unittest.main()
