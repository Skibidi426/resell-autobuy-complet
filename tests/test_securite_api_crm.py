"""Sécurité de l'API CRM : verrous d'écriture, fichiers JSON abîmés, manifestes de
sauvegarde, codes HTTP 404/409, contrôle Host/Origin sur chaque route d'écriture."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import crm
import dossier_litige
import suivi_colis
from assistant_ram import Handler, Serveur
from backup_crm import (
    MANIFESTE,
    _lister_snapshots,
    creer_snapshot,
    est_fichier_autorise,
    lister_backups,
    payload_backups,
    payload_creer_backup,
    rotation_snapshots,
    verifier_snapshot,
)
from compta_export import _totaux
from searcher import config
from serveur_crm import routes_post

COLIS = {"transporteur": "autre", "numero": "AB0000000123", "titre": "Colis test"}
ABIME = '{"colis": [{"id": "a1", "titre": "resté ouvert'
DEAL = dict(
    niche="ddr5",
    titre="Barrette DDR5",
    url="https://www.vinted.fr/items/42",
    vendeur="bob",
    prix_achat_cts=4000,
    frais_vinted_cts=270,
    cout_reparation_cts=130,
    prix_revente_estime_cts=5500,
    statut="achete",
)

# Chaque route d'écriture du CRM, avec un corps quelconque (un 403 arrive avant).
ROUTES_ECRITURE = (
    "/api/colis/enregistrer",
    "/api/litiges/enregistrer",
    "/api/systeme/backups/creer",
    "/api/fiscalite/taux",
    "/api/objectifs/definir",
    "/api/pieces/mouvement",
    "/api/crm/inventaire",
)


def _fichiers(dossier):
    return sorted(str(p.relative_to(dossier)) for p in Path(dossier).rglob("*") if p.is_file())


def _racine_avec_base(racine):
    with crm.database(racine) as db:
        db.execute(
            "INSERT INTO inventaire(niche, titre, statut, created_at, updated_at) "
            "VALUES ('ddr5', 'DDR5 16Go', 'en_vente', 1, 1)"
        )
    return racine


class ColisDossier(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.colis = self.root / "suivi_colis.json"
        self.litiges = self.root / "dossiers_litige.json"

    def test_24_colis_en_parallele_sont_tous_gardes(self):
        depart = threading.Event()
        erreurs = []

        def travailleur(i):
            try:
                depart.wait(timeout=60)
                suivi_colis.enregistrer_colis(
                    dict(COLIS, numero=f"AB{i:010d}"), chemin=self.colis
                )
            except Exception as exc:  # noqa: BLE001 - on veut tout relever
                erreurs.append(repr(exc))

        fils = [threading.Thread(target=travailleur, args=(i,)) for i in range(24)]
        for fil in fils:
            fil.start()
        depart.set()
        for fil in fils:
            fil.join(timeout=30)
        self.assertEqual(erreurs, [])
        self.assertEqual(len(suivi_colis.charger_colis(chemin=self.colis)["colis"]), 24)

    def test_fichier_colis_abime_refuse_et_restent_intact(self):
        self.colis.write_text(ABIME, encoding="utf-8")
        with self.assertRaises(suivi_colis.FichierColisIllisible) as prise:
            suivi_colis.enregistrer_colis(COLIS, chemin=self.colis)
        self.assertIsInstance(prise.exception, ValueError)
        self.assertEqual(prise.exception.code_http, 409)
        self.assertEqual(self.colis.read_text(encoding="utf-8"), ABIME)

    def test_colis_introuvable_est_une_erreur_404(self):
        with self.assertRaises(suivi_colis.ColisIntrouvable) as prise:
            suivi_colis.enregistrer_colis(dict(COLIS, id="absent"), chemin=self.colis)
        self.assertIsInstance(prise.exception, ValueError)
        self.assertEqual(prise.exception.code_http, 404)
        self.assertFalse(self.colis.exists())

    def test_colis_trop_grand_est_une_valeur_invalide(self):
        with self.assertRaises(ValueError):
            suivi_colis.valider_colis(dict(COLIS, deal_id=float("inf")))

    def test_fichier_litiges_abime_refuse_et_restent_intact(self):
        self.litiges.write_text('{"dossiers": [{"id": "a1"', encoding="utf-8")
        avant = self.litiges.read_text(encoding="utf-8")
        with self.assertRaises(dossier_litige.FichierLitigesIllisible) as prise:
            dossier_litige.enregistrer_dossier({"titre": "x"}, chemin=self.litiges)
        self.assertIsInstance(prise.exception, ValueError)
        self.assertEqual(prise.exception.code_http, 409)
        self.assertEqual(self.litiges.read_text(encoding="utf-8"), avant)

    def test_fichier_litiges_dans_un_mauvais_format_refuse(self):
        self.litiges.write_text('{"version": 1, "dossiers": "oups"}', encoding="utf-8")
        with self.assertRaises(dossier_litige.FichierLitigesIllisible):
            dossier_litige.enregistrer_dossier({"titre": "x"}, chemin=self.litiges)
        self.assertIn('"oups"', self.litiges.read_text(encoding="utf-8"))

    def test_dossier_introuvable_est_une_erreur_404(self):
        with self.assertRaises(dossier_litige.DossierIntrouvable) as prise:
            dossier_litige.trouver_dossier("aucun", chemin=self.litiges)
        self.assertIsInstance(prise.exception, ValueError)
        self.assertEqual(prise.exception.code_http, 404)

    def test_poids_trop_grand_est_une_valeur_invalide(self):
        with self.assertRaises(ValueError):
            dossier_litige._poids_grammes(float("inf"))


class Sauvegardes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = _racine_avec_base(self.base / "crm")
        self.dest = self.base / "snapshots"

    def _manifeste(self, snap):
        return Path(snap["dossier"]) / MANIFESTE

    def test_rotation_ne_laisse_jamais_une_sauvegarde_a_moitie_effacee(self):
        for i in range(3):
            creer_snapshot(self.root, dest=self.dest)
        plus_vieille = sorted(p for p in self.dest.iterdir() if p.is_dir())[0]
        avec = _fichiers(plus_vieille)
        with (plus_vieille / "crm.sqlite").open("rb"):
            restants = rotation_snapshots(self.dest, 1)
            # Fichier ouvert : Windows refuse le renommage, la sauvegarde reste entière.
            self.assertEqual(_fichiers(plus_vieille), avec)
            self.assertTrue((plus_vieille / MANIFESTE).is_file())
            self.assertEqual([p.name for p in restants], [plus_vieille.name, restants[-1].name])
        with (plus_vieille / MANIFESTE).open("rb"):
            self.assertEqual([p.name for p in rotation_snapshots(self.dest, 1)], [p.name for p in _lister_snapshots(self.dest)])
            self.assertTrue(plus_vieille.exists())
        rotation_snapshots(self.dest, 1)
        self.assertFalse(plus_vieille.exists())
        self.assertEqual(
            sorted(p.name for p in self.dest.iterdir()),
            [p.name for p in _lister_snapshots(self.dest)],
        )
        self.assertEqual(len(_lister_snapshots(self.dest)), 1)

    def test_liste_coherente_pendant_une_rotation(self):
        for _ in range(4):
            creer_snapshot(self.root, dest=self.dest)

        vus = []

        def lecteur(arret):
            while not arret.is_set():
                for fiche in payload_backups(
                    self.root, dict(config(), dry_run=True), dest=self.dest
                )["snapshots"]:
                    vus.append((fiche["nom"], fiche["integrite_ok"]))

        arret = threading.Event()
        fil = threading.Thread(target=lecteur, args=(arret,), daemon=True)
        fil.start()
        try:
            payload_creer_backup(self.root, dict(config(), dry_run=True), dest=self.dest, garder=2)
        finally:
            arret.set()
            fil.join(timeout=30)
        self.assertTrue(vus)
        self.assertTrue(all(ok for _, ok in vus), [v for v in vus if not v[1]])
        self.assertEqual(len(_lister_snapshots(self.dest)), 2)

    def test_fichier_de_zero_octet_ne_bloque_pas_les_sauvegardes(self):
        (self.root / "journal_checkouts.jsonl").write_text("", encoding="utf-8")
        for _ in range(2):
            snap = creer_snapshot(self.root, dest=self.dest)
            self.assertTrue(snap["ok"])
            vide = [e for e in snap["fichiers"] if e["nom"] == "journal_checkouts.jsonl"]
            self.assertEqual([e["taille"] for e in vide], [0])

    def test_manifeste_qui_n_est_pas_un_dictionnaire(self):
        snap = creer_snapshot(self.root, dest=self.dest)
        attendu = dict(ok=False, erreurs=["manifeste invalide"], fichiers=[], sqlite="absent")
        for brut in ("[]", '"texte"', "null"):
            with self.subTest(brut=brut):
                self._manifeste(snap).write_text(brut, encoding="utf-8")
                self.assertEqual(verifier_snapshot(snap["dossier"]), attendu)
                fiche = lister_backups(self.root, dest=self.dest)["snapshots"][0]
                self.assertEqual((fiche["integrite_ok"], fiche["erreurs"]), (False, ["manifeste invalide"]))
        for brut in ('{"fichiers": "abc"}', '{"fichiers": [7]}'):
            with self.subTest(brut=brut):
                self._manifeste(snap).write_text(brut, encoding="utf-8")
                controle = verifier_snapshot(snap["dossier"])
                self.assertFalse(controle["ok"])
                self.assertTrue(controle["erreurs"])

    def test_taille_incohrente_dans_le_manifeste_ne_plante_pas(self):
        snap = creer_snapshot(self.root, dest=self.dest)
        chemin = self._manifeste(snap)
        manifeste = json.loads(chemin.read_text(encoding="utf-8"))
        manifeste["fichiers"][0]["taille"] = "abc"
        manifeste["taille_totale"] = "abc"
        manifeste["nb_fichiers"] = "abc"
        chemin.write_text(json.dumps(manifeste), encoding="utf-8")
        controle = verifier_snapshot(snap["dossier"])
        self.assertFalse(controle["ok"])
        self.assertTrue(any("taille divergente" in e for e in controle["erreurs"]))
        self.assertTrue(any("nb_fichiers" in e for e in controle["erreurs"]))
        fiche = lister_backups(self.root, dest=self.dest)["snapshots"][0]
        self.assertEqual((fiche["taille_totale"], fiche["nb_fichiers"]), (0, 0))

    def test_manifeste_vide_ou_fichier_retire_n_est_pas_integre(self):
        snap = creer_snapshot(self.root, dest=self.dest)
        chemin = self._manifeste(snap)
        original = chemin.read_text(encoding="utf-8")
        manifeste = json.loads(original)
        manifeste["fichiers"] = []
        chemin.write_text(json.dumps(manifeste), encoding="utf-8")
        controle = verifier_snapshot(snap["dossier"])
        self.assertFalse(controle["ok"])

        chemin.write_text(original, encoding="utf-8")
        (Path(snap["dossier"]) / "crm.sqlite").unlink()
        controle = verifier_snapshot(snap["dossier"])
        self.assertFalse(controle["ok"])
        self.assertTrue(any("manquant" in e for e in controle["erreurs"]))

        manifeste["fichiers"] = [e for e in json.loads(original)["fichiers"] if e["nom"] != "crm.sqlite"]
        chemin.write_text(json.dumps(manifeste), encoding="utf-8")
        controle = verifier_snapshot(snap["dossier"])
        self.assertFalse(controle["ok"])

    def test_fichier_hors_manifeste_n_est_pas_integre(self):
        snap = creer_snapshot(self.root, dest=self.dest)
        self.assertTrue(verifier_snapshot(snap["dossier"])["ok"])
        (Path(snap["dossier"]) / "crm.sqlite-journal").write_text("", encoding="utf-8")
        self.assertTrue(verifier_snapshot(snap["dossier"])["ok"])
        (Path(snap["dossier"]) / "supplement.json").write_text("{}", encoding="utf-8")
        controle = verifier_snapshot(snap["dossier"])
        self.assertFalse(controle["ok"])
        self.assertTrue(any("hors manifeste" in e for e in controle["erreurs"]))

    def test_garder_hors_1_a_100_est_refuse(self):
        cfg = dict(config(), dry_run=True)
        for mauvais in (0, -5, 101, True, False, "abc", "5.5"):
            with self.subTest(garder=mauvais):
                with self.assertRaises(ValueError):
                    payload_creer_backup(self.root, cfg, dest=self.dest, garder=mauvais)
                with self.assertRaises(ValueError):
                    payload_creer_backup(self.root, cfg, dest=self.dest, data={"garder": mauvais})
                with self.assertRaises(ValueError):
                    creer_snapshot(self.root, dest=self.dest, garder=mauvais)
        self.assertEqual(_fichiers(self.dest), [])
        snap = payload_creer_backup(self.root, cfg, dest=self.dest)
        self.assertEqual(snap["garder"], 10)
        snap = payload_creer_backup(self.root, cfg, dest=self.dest, data={"garder": 1})
        self.assertEqual(snap["garder"], 1)

    def test_fichiers_metier_des_sous_dossiers_sont_sauvegardes(self):
        attendus = (
            "fiscalite.json",
            "objectifs_resell.json",
            "diagnostics_iphone.json",
            "temps_lots.json",
        )
        presents = []
        for dossier in ("simulation", "local"):
            for nom in attendus:
                cible = self.root / dossier / nom
                cible.parent.mkdir(parents=True, exist_ok=True)
                cible.write_text("{}", encoding="utf-8")
                presents.append(f"{dossier}/{nom}")
                self.assertTrue(est_fichier_autorise(cible, racine=self.root), str(cible))
        snap = creer_snapshot(self.root, dest=self.dest)
        self.assertTrue(set(presents) <= {e["nom"] for e in snap["fichiers"]})

    def test_sauvegarde_sans_aucun_fichier_est_refusee(self):
        vide = self.base / "vide"
        vide.mkdir()
        cfg = dict(config(), dry_run=True)
        appels = (
            lambda: creer_snapshot(vide, dest=self.dest),
            lambda: payload_creer_backup(vide, cfg, dest=self.dest),
        )
        for appel in appels:
            with self.assertRaises(ValueError) as prise:
                appel()
            self.assertIn("Rien à sauvegarder", str(prise.exception))
        self.assertEqual(_fichiers(self.dest), [])


class Compta(unittest.TestCase):
    def test_achats_annules_hors_des_totaux(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        crm.ajouter_inventaire(root, dict(DEAL))
        crm.ajouter_inventaire(
            root,
            dict(DEAL, url="https://www.vinted.fr/items/43", statut="annule", prix_achat_cts=90000),
        )
        totaux = _totaux(crm.lister_inventaire(root))
        self.assertEqual((totaux["achats"], totaux["frais"], totaux["pieces"]), (4000, 270, 130))
        self.assertEqual(totaux["nb"], 1)


class ReponseHttp(unittest.TestCase):
    """Un ValueError muni d'un code_http répond ce code ; les autres restent à 400."""

    def test_erreur_avec_code_http_repond_ce_code(self):
        handler = NS(reply=Mock(), command="POST")
        for erreur, code in (
            (suivi_colis.ColisIntrouvable("Colis introuvable"), 404),
            (suivi_colis.FichierColisIllisible("suivi_colis.json illisible"), 409),
            (dossier_litige.FichierLitigesIllisible("dossiers_litige.json illisible"), 409),
        ):
            with self.subTest(code=code):
                handler.reply.reset_mock()
                with patch("serveur_crm._routes_post", side_effect=erreur):
                    self.assertTrue(routes_post(handler, "/api/colis/enregistrer", {}))
                handler.reply.assert_called_once_with({"error": str(erreur)}, code)

    def test_methode_autre_que_post_est_refusee(self):
        handler = NS(reply=Mock(), command="DELETE")
        with patch("serveur_crm._routes_post") as route:
            self.assertTrue(routes_post(handler, "/api/systeme/backups/creer", {}))
        route.assert_not_called()
        handler.reply.assert_called_once_with({"error": "Méthode non autorisée"}, 405)

    def test_value_error_sans_code_remonte(self):
        handler = NS(reply=Mock(), command="POST")
        with patch("serveur_crm._routes_post", side_effect=ValueError("Corps JSON attendu")):
            with self.assertRaises(ValueError):
                routes_post(handler, "/api/colis/enregistrer", {})
        handler.reply.assert_not_called()


class RoutesHttp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = _racine_avec_base(Path(tmp.name))
        (self.root / "config.toml").write_text("secret=1\n", encoding="utf-8")
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.origin = f"http://127.0.0.1:{self.httpd.server_port}"
        self.httpd.instance = "test"
        self.httpd.root = self.root
        self.httpd.cfg = dict(config(), port=self.httpd.server_port)
        self.httpd.worker = NS(is_alive=lambda: True)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)

    def _req(self, method, path, body=None, **modifs):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        headers = {"Host": f"127.0.0.1:{self.httpd.server_port}"}
        data = None
        if method != "GET":
            headers["Origin"] = self.httpd.origin
            headers["Content-Type"] = "application/json"
            data = json.dumps(body if body is not None else {}).encode("utf-8")
        for cle, valeur in modifs.items():
            nom = cle.replace("_", "-").title()
            if valeur is None:
                headers.pop(nom, None)
            else:
                headers[nom] = valeur
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        brut = resp.read()
        ctype = resp.getheader("Content-Type")
        conn.close()
        return resp.status, brut, ctype

    def _ecrit(self, chemin, corps=None, **modifs):
        return self._req("POST", chemin, corps, **modifs)[0]

    def test_route_ecriture_refusee_sans_origin_origine_etrangere_host_etranger_ou_texte_brut(self):
        refus = (
            ("sans Origin", {"Origin": None}),
            ("Origin étranger", {"Origin": "http://evil.example"}),
            ("Host étranger", {"Host": "evil.example:1234"}),
            ("text/plain", {"Content_Type": "text/plain"}),
        )
        for chemin in ROUTES_ECRITURE:
            for nom, modifs in refus:
                with self.subTest(route=chemin, cas=nom):
                    avant = _fichiers(self.root)
                    self.assertEqual(self._ecrit(chemin, COLIS, **modifs), 403)
                    self.assertEqual(_fichiers(self.root), avant)

    def test_json_coupé_est_une_mauvaise_requete(self):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        corps = b'{"transporteur": "autre", "numero": '
        conn.request(
            "POST",
            "/api/colis/enregistrer",
            body=corps,
            headers={
                "Host": f"127.0.0.1:{self.httpd.server_port}",
                "Origin": self.httpd.origin,
                "Content-Type": "application/json",
                "Content-Length": str(len(corps)),
            },
        )
        resp = conn.getresponse()
        code = resp.status
        resp.read()
        conn.close()
        self.assertEqual(code, 400)
        self.assertEqual(_fichiers(self.root), ["config.toml", "crm.sqlite"])

    def test_colis_valide_est_enregistre(self):
        code, body, ctype = self._req("POST", "/api/colis/enregistrer", COLIS)
        self.assertEqual(code, 200)
        self.assertIn("application/json", ctype)
        self.assertTrue(json.loads(body)["ok"])
        cible = self.root / "simulation" / "suivi_colis.json"
        self.assertEqual(len(suivi_colis.charger_colis(self.root)["colis"]), 1)
        self.assertEqual(
            json.loads(cible.read_text(encoding="utf-8"))["colis"][0]["numero"], COLIS["numero"]
        )

    def test_colis_introuvable_repond_404(self):
        self.assertEqual(self._ecrit("/api/colis/enregistrer", dict(COLIS, id="absent")), 404)

    def test_fichier_colis_abime_repond_409_et_n_efface_rien(self):
        cible = self.root / "simulation" / "suivi_colis.json"
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_text(ABIME, encoding="utf-8")
        code, body, _ = self._req("POST", "/api/colis/enregistrer", COLIS)
        self.assertEqual(code, 409)
        self.assertIn("error", json.loads(body))
        self.assertEqual(cible.read_text(encoding="utf-8"), ABIME)

    def test_fichier_litiges_abime_repond_409_et_n_efface_rien(self):
        cible = self.root / "simulation" / "dossiers_litige.json"
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_text('{"dossiers": [{"id": "a1"', encoding="utf-8")
        code, _, _ = self._req("POST", "/api/litiges/enregistrer", {"titre": "x"})
        self.assertEqual(code, 409)
        self.assertIn('"a1"', cible.read_text(encoding="utf-8"))

    def test_methode_autre_que_post_ne_cree_pas_de_sauvegarde(self):
        for methode in ("DELETE", "PATCH"):
            with self.subTest(methode=methode):
                code, body, _ = self._req(methode, "/api/systeme/backups/creer")
                self.assertEqual(code, 405)
                self.assertIn("error", json.loads(body))
                self.assertFalse((self.root / "sauvegardes").exists())

    def test_garder_invalide_repond_400_et_ne_touche_pas_aux_sauvegardes(self):
        for mauvais in (0, -5, True, False, 101):
            with self.subTest(garder=mauvais):
                code, _, _ = self._req("POST", "/api/systeme/backups/creer", {"garder": mauvais})
                self.assertEqual(code, 400)
        self.assertFalse((self.root / "sauvegardes").exists())
        code, body, _ = self._req("POST", "/api/systeme/backups/creer", {})
        self.assertEqual(code, 201)
        self.assertEqual(json.loads(body)["garder"], 10)

    def test_nombre_infini_repond_400(self):
        corps = json.dumps(dict(COLIS, deal_id=float("inf"))).encode("utf-8")
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        conn.request(
            "POST",
            "/api/colis/enregistrer",
            body=corps,
            headers={
                "Host": f"127.0.0.1:{self.httpd.server_port}",
                "Origin": self.httpd.origin,
                "Content-Type": "application/json",
            },
        )
        resp = conn.getresponse()
        code = resp.status
        resp.read()
        conn.close()
        self.assertEqual(code, 400)


if __name__ == "__main__":
    unittest.main()
