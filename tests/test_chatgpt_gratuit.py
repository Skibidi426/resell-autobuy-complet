"""ChatGPT gratuit : Edge dédié, rythme humain, repli local. Aucun réseau réel."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

import chatgpt_gratuit as G
import connecteur_ia
import negociation_auto
import studio_revente
from assistant_ram import Handler, Serveur
from searcher import config


class FauxPilote:
    def __init__(self, **etat):
        self.etat = dict(
            url="https://chatgpt.com/",
            pret=True,
            captcha=False,
            limite=False,
            reponse="Je peux vous le laisser à 54 €. Envoi dès le lendemain.",
        )
        self.etat.update(etat)
        self.envoyes = []
        self.ouvert = False
        self.ferme = False
        self.cookies_lus = False

    def ouvrir(self):
        self.ouvert = True

    def fermer(self):
        self.ferme = True

    def url(self):
        return self.etat["url"]

    def session_prete(self):
        return bool(self.etat["pret"])

    def captcha_visible(self):
        return bool(self.etat["captcha"])

    def limite_atteinte(self):
        return bool(self.etat["limite"])

    def envoyer(self, texte, delai=90):
        self.envoyes.append(texte)
        if self.etat.get("erreur"):
            raise RuntimeError("panne")
        return self.etat["reponse"]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dossier = Path(tmp.name)
        self.env = patch.dict(
            os.environ,
            {
                "AUTOBUY_IA_REGLAGES": str(self.dossier / "ia_reglages.json"),
                "AUTOBUY_CHATGPT_ETAT": str(self.dossier / "chatgpt_gratuit_etat.json"),
                "AUTOBUY_CHATGPT_SANS_NAVIGATEUR": "1",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.pilote = FauxPilote()
        self._usine = G._pilote_factory
        self._dormir = G._dormir
        self._alea = G._alea
        G._pilote_factory = lambda: self.pilote
        G._dormir = lambda *_a, **_k: None
        G._alea = lambda a, b: a
        self.addCleanup(self._restaurer)

    def _restaurer(self):
        G._pilote_factory = self._usine
        G._dormir = self._dormir
        G._alea = self._alea
        G._processus = None

    def activer(self, pret=True):
        G.enregistrer_activation(True)
        if pret:
            G._noter_etat(connexion="connecte", captcha=False, limite_distante=False)


class IsolationEtEcran(Base):
    def test_profil_distinct_des_profils_vinted(self):
        p = G.profil()
        self.assertIn("chatgpt", p.name.lower())
        self.assertTrue(G.verifier_isolation_profil(p))
        import edge_projet

        with self.assertRaises(G.ChatGPTGratuitIndisponible):
            G.verifier_isolation_profil(edge_projet.PROFIL)

    def test_interpreter_ecran_sans_cookie(self):
        self.assertEqual(
            G.interpreter_ecran(dict(texte="Verify you are human", boutons=[], motDePasse=False, composer=False)),
            "captcha",
        )
        self.assertEqual(
            G.interpreter_ecran(dict(texte="You've reached your usage limit", boutons=[], composer=True)),
            "limite",
        )
        self.assertEqual(
            G.interpreter_ecran(dict(texte="Welcome", boutons=["Log in", "Sign up"], motDePasse=False, composer=False)),
            "connexion_requise",
        )
        self.assertEqual(
            G.interpreter_ecran(dict(texte="Ask anything", boutons=[], motDePasse=False, composer=True)),
            "connecte",
        )

    def test_source_sans_cookies_ni_api_interne(self):
        source = Path(G.__file__).read_text(encoding="utf-8")
        for interdit in (
            "document.cookie",
            "context.cookies",
            "cookies()",
            "backend-api",
            "backend.chatgpt",
            "accessToken",
            "session-token",
            "__Secure-next-auth",
        ):
            self.assertNotIn(interdit, source)
        self.assertNotIn("captcha solver", source.lower())
        self.assertIn("innerText", source)

    def test_extraire_json_markdown(self):
        data = G.extraire_json('Voici:\n```json\n{"titre":"A","description":"B","prix_euros":null}\n```')
        self.assertEqual(data["titre"], "A")


class ActivationEtStatut(Base):
    def test_defaut_desactive_messages_francais(self):
        st = G.statut()
        self.assertFalse(st["chatgpt_gratuit"])
        self.assertEqual(st["connexion"], "desactive")
        self.assertIn("désactivé", st["message"].lower())
        self.assertFalse(st["pret"])

    def test_activation_puis_connexion_requise(self):
        st = G.enregistrer_activation(True)
        self.assertTrue(st["chatgpt_gratuit"])
        self.assertEqual(st["connexion"], "connexion_requise")
        self.assertIn("connexion", st["message"].lower())
        self.assertTrue(st["connexion_manuelle"])
        self.assertEqual(G.fusionner_cfg({})["ia_fournisseur"], "chatgpt_gratuit")

    def test_statut_public_sans_secret(self):
        self.activer()
        blob = json.dumps(G.statut())
        self.assertNotIn("cookie", blob.lower())
        self.assertNotIn("token", blob.lower())
        self.assertNotIn("password", blob.lower())
        self.assertTrue(G.statut()["pret"])
        self.assertIn("prêt", G.statut()["message"].lower())


class AppelsEtRepli(Base):
    def test_demande_ok_rythme_et_fermeture(self):
        self.activer()
        texte = G.demander("Réponds court", "Bonjour")
        self.assertIn("54", texte)
        self.assertEqual(len(self.pilote.envoyes), 1)
        self.assertTrue(self.pilote.ferme)
        with self.assertRaises(G.ChatGPTGratuitIndisponible) as ctx:
            G.demander("encore", "x")
        self.assertIn("rafale", str(ctx.exception).lower() + G.MSG_RYTHME.lower())

    def test_non_connecte_repli(self):
        self.activer(pret=False)
        self.pilote.etat["pret"] = False
        with self.assertRaises(G.ChatGPTGratuitIndisponible) as ctx:
            G.demander("x", "y")
        self.assertIn("connexion", str(ctx.exception).lower())
        self.assertEqual(self.pilote.envoyes, [])

    def test_captcha_sans_envoi(self):
        self.activer()
        self.pilote.etat["captcha"] = True
        with self.assertRaises(G.ChatGPTGratuitIndisponible) as ctx:
            G.demander("x", "y")
        self.assertIn("vérification", str(ctx.exception).lower())
        self.assertEqual(self.pilote.envoyes, [])
        self.assertEqual(G.statut()["connexion"], "captcha")

    def test_limite_distante_sans_envoi(self):
        self.activer()
        self.pilote.etat["limite"] = True
        with self.assertRaises(G.ChatGPTGratuitIndisponible):
            G.demander("x", "y")
        self.assertEqual(self.pilote.envoyes, [])
        self.assertEqual(G.statut()["connexion"], "limite")

    def test_quota_horaire_local(self):
        self.activer()
        maintenant = 1_000_000.0
        G._noter_etat(appels=[maintenant - 10] * G.MAX_PAR_HEURE, dernier_appel=maintenant - 100, connexion="connecte")
        with patch.object(G, "_horloge", return_value=maintenant):
            with self.assertRaises(G.ChatGPTGratuitIndisponible) as ctx:
                G.demander("x", "y")
        self.assertIn("limite", str(ctx.exception).lower())

    def test_sans_navigateur_si_pas_de_faux_pilote(self):
        self.activer()
        G._pilote_factory = None
        with self.assertRaises(G.ChatGPTGratuitIndisponible):
            G.demander("x", "y")


class AnnoncesEtNegociation(Base):
    def test_polir_annonce_chatgpt_gratuit(self):
        self.activer()
        self.pilote.etat["reponse"] = json.dumps(
            dict(
                titre="DDR5 16 Go DIMM",
                description="Barrette DDR5 16 Go, vendue comme indiqué dans le brouillon d'origine.",
                prix_euros=None,
            )
        )
        cfg = dict(ia_active=False)
        poli = connecteur_ia.polir_annonce_ia(
            dict(titre="DDR5 16 Go DIMM", description="Barrette DDR5 16 Go, vendue comme indiqué dans le brouillon d'origine."),
            cfg,
        )
        self.assertTrue(poli["ia"])
        self.assertEqual(poli["source"], "ia")
        self.assertIn("DDR5", poli["titre"])

    def test_polir_annonce_repli_si_deconnecte(self):
        G.enregistrer_activation(True)
        self.pilote.etat["pret"] = False
        brouillon = dict(titre="DDR5 16 Go", description="Barrette DDR5 16 Go en l'état, photos réelles.")
        poli = connecteur_ia.polir_annonce_ia(brouillon, dict(ia_active=False))
        self.assertFalse(poli["ia"])
        self.assertEqual(poli["source"], "deterministe")
        self.assertIn("connexion", (poli.get("ia_info") or "").lower())

    def test_studio_utilise_chatgpt_gratuit(self):
        self.activer()
        self.pilote.etat["reponse"] = json.dumps(
            dict(
                titre="iPhone 13 128 Go",
                description="iPhone 13 128 Go. Photos réelles de l'article. Envoi soigné et protégé.",
                prix_euros=None,
            )
        )
        annonce = studio_revente.generer_annonce_revente(
            dict(titre="iPhone 13 128 Go", niche="iphone", notes="Photos réelles")
        )
        self.assertIn("iPhone 13", annonce["titre"])
        self.assertFalse(annonce.get("publication_auto"))

    def test_negociation_chatgpt_gratuit(self):
        self.activer()
        self.pilote.etat["reponse"] = "Je peux vous le laisser à 54 €. Envoi dès le lendemain."
        with patch("searcher.config", return_value=dict(ia_active=False)):
            genere = negociation_auto.generer_reponse_chatgpt(
                dict(titre="RAM DDR5", prix_affiche=60, cote="vente"),
                [],
                dict(cote="vente", prix_plancher=50, prix_max_dur=60, message_local="Je peux à 54 €."),
                message_acheteur="Tu peux faire 50 ?",
            )
        self.assertTrue(genere["llm"])
        self.assertEqual(genere["source"], "chatgpt")
        self.assertIn("54", genere["message"])
        self.assertFalse(genere["envoye"])
        self.assertNotIn("chatgpt", genere["message"].lower())

    def test_negociation_repli_si_limite(self):
        self.activer()
        self.pilote.etat["limite"] = True
        genere = negociation_auto.generer_reponse_chatgpt(
            dict(titre="RAM DDR5", prix_affiche=60, cote="vente"),
            [],
            dict(cote="vente", prix_plancher=50, message_local="Je peux vous le laisser à 54 €."),
            message_acheteur="Dernier prix ?",
        )
        self.assertTrue(genere["fallback"])
        self.assertFalse(genere["llm"])
        self.assertIn("54", genere["message"])

    def test_second_avis_n_utilise_pas_chatgpt_gratuit(self):
        self.activer()
        with patch.object(G, "demander") as demande:
            avis = connecteur_ia.second_avis_ia(dict(titre="x", description="court"), "autobuy")
            demande.assert_not_called()
        self.assertFalse(avis["ia"])
        self.assertIn("local", avis["avis"].lower())

    def test_ia_payante_inchangee_si_gratuit_coupe(self):
        G.enregistrer_activation(False)
        with patch.object(connecteur_ia, "_cfg_active", return_value=True), patch.object(
            connecteur_ia, "_lire_coffre", return_value=None
        ):
            poli = connecteur_ia.polir_annonce_ia(dict(titre="DDR5 16 Go", description="Testée, sans boîte."))
        self.assertEqual(poli["source"], "deterministe")


class RoutesCrm(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = patch.dict(
            os.environ,
            {
                "AUTOBUY_IA_REGLAGES": str(self.root / "ia_reglages.json"),
                "AUTOBUY_CHATGPT_ETAT": str(self.root / "etat.json"),
                "AUTOBUY_CHATGPT_SANS_NAVIGATEUR": "1",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.origin = f"http://127.0.0.1:{self.httpd.server_port}"
        self.httpd.instance = "test"
        self.httpd.root = self.root
        self.httpd.cfg = dict(config(), port=self.httpd.server_port)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def _req(self, method, path, data=None):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=8)
        headers = {"Host": f"127.0.0.1:{self.httpd.server_port}"}
        body = None
        if method != "GET":
            headers["Origin"] = self.httpd.origin
            headers["Content-Type"] = "application/json"
            body = json.dumps(data or {}).encode()
        conn.request(method, path, body=body, headers=headers)
        rep = conn.getresponse()
        brut = rep.read()
        conn.close()
        return rep.status, brut

    def test_statut_et_activation_francais(self):
        code, body = self._req("GET", "/api/ia/statut")
        self.assertEqual(code, 200)
        data = json.loads(body)
        self.assertIn("chatgpt_gratuit", data)
        self.assertFalse(data["chatgpt_gratuit"].get("chatgpt_gratuit"))
        code, body = self._req("POST", "/api/ia/chatgpt-gratuit", dict(actif=True))
        self.assertEqual(code, 200)
        data = json.loads(body)
        self.assertTrue(data["chatgpt_gratuit"])
        self.assertIn("connexion", data["message"].lower())
        self.assertNotIn("cookie", body.decode().lower())
        code, body = self._req("GET", "/api/ia/chatgpt-gratuit")
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(body)["chatgpt_gratuit"])

    def test_connexion_exige_action_explicite(self):
        self._req("POST", "/api/ia/chatgpt-gratuit", dict(actif=True))
        code, body = self._req("POST", "/api/ia/chatgpt-gratuit/connexion", dict(action_explicite=False))
        self.assertEqual(code, 400)
        G._pilote_factory = lambda: FauxPilote()
        self.addCleanup(lambda: setattr(G, "_pilote_factory", None))
        code, body = self._req("POST", "/api/ia/chatgpt-gratuit/connexion", dict(action_explicite=True))
        self.assertEqual(code, 202)
        self.assertIn("connexion", json.loads(body)["message"].lower())
        self.assertNotIn("déjà ouvert", json.loads(body)["message"].lower())

    def test_tableau_affiche_chatgpt_gratuit(self):
        code, body = self._req("GET", "/")
        self.assertEqual(code, 200)
        html = body.decode("utf-8")
        self.assertIn("ChatGPT gratuit", html)
        self.assertIn("chatgpt-gratuit-actif", html)
        self.assertIn("Ouvrir ChatGPT dans Edge", html)
        self.assertIn("Edge-ChatGPT", html)


if __name__ == "__main__":
    unittest.main()
