"""Boucle nuit 6 : suivi IMEI (Luhn), plateforme de vente, livre de police, cash libre, stabilité HTTP."""
from __future__ import annotations

import json
import socket
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace as NS

import atelier_crm
import crm
import studio_revente
import tresorerie_resell
from assistant_nego import calculer_plan_nego
from assistant_ram import Handler, Serveur
from searcher import config

IMEI_OK = "490154203237518"
IMEI_OK_2 = "356938035643809"
IMEI_LUHN_KO = "490154203237519"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.origin = "http://127.0.0.1:%d" % self.httpd.server_port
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

    def req(self, method, path, body=None, **modifs):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        headers = {"Host": "127.0.0.1:%d" % self.httpd.server_port}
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
        conn.close()
        try:
            return resp.status, json.loads(brut or b"{}")
        except ValueError:
            return resp.status, brut.decode("utf-8", "replace")

    def creer(self, **champs):
        base = dict(niche="iphone", titre="iPhone 12 64 Go", statut="recu", prix_achat_cts=9000)
        base.update(champs)
        code, rep = self.req("POST", "/api/crm/inventaire", base)
        return code, rep


class Migration(unittest.TestCase):
    def test_migration_additive_sur_base_existante(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            db = sqlite3.connect(root / "crm.sqlite")
            db.execute(
                "CREATE TABLE inventaire(id INTEGER PRIMARY KEY, niche TEXT, titre TEXT, url TEXT, vendeur TEXT,"
                " prix_achat_cts INTEGER, frais_vinted_cts INTEGER, cout_reparation_cts INTEGER,"
                " prix_revente_estime_cts INTEGER, prix_revente_reel_cts INTEGER, statut TEXT, notes TEXT,"
                " created_at REAL, updated_at REAL)"
            )
            db.execute("INSERT INTO inventaire(niche, titre, statut) VALUES ('iphone', 'Ancien', 'recu')")
            db.commit()
            db.close()
            deals = crm.lister_inventaire(root)
            self.assertEqual(deals[0]["imei"], "")
            self.assertEqual(deals[0]["plateforme_vente"], "")
            db = sqlite3.connect(root / "crm.sqlite")
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            db.close()


class Imei(Base):
    def test_luhn_valide_espaces_et_tirets_nettoyes(self):
        code, rep = self.creer(imei="49 015420-323751-8")
        self.assertEqual(code, 201, rep)
        self.assertEqual(rep["imei"], IMEI_OK)

    def test_luhn_invalide_et_longueurs_refusees_400(self):
        for mauvais in (IMEI_LUHN_KO, IMEI_OK[:14], IMEI_OK + "0", "49015420323751A", "abcdefghijklmno"):
            with self.subTest(imei=mauvais):
                code, rep = self.creer(imei=mauvais)
                self.assertEqual(code, 400, rep)
                self.assertIn("IMEI invalide : 15 chiffres requis et clé de contrôle Luhn valide", rep["error"])
        self.assertEqual(crm.lister_inventaire(self.root), [])

    def test_doublon_imei_appareil_actif_409_mais_vendu_libere(self):
        code, a = self.creer(imei=IMEI_OK)
        self.assertEqual(code, 201)
        code, rep = self.creer(titre="iPhone 12 bis", imei=IMEI_OK)
        self.assertEqual(code, 409, rep)
        code, b = self.creer(titre="iPhone 13", imei=IMEI_OK_2)
        self.assertEqual(code, 201)
        code, rep = self.req("PATCH", "/api/crm/inventaire/%d" % b["id"], {"imei": IMEI_OK})
        self.assertEqual(code, 409, rep)
        # Même appareil : réécrire son propre IMEI n'est pas un doublon.
        code, rep = self.req("PATCH", "/api/crm/inventaire/%d" % a["id"], {"imei": IMEI_OK})
        self.assertEqual(code, 200, rep)
        code, rep = self.req("PATCH", "/api/crm/inventaire/%d" % a["id"], {"statut": "vendu", "prix_revente_reel_cts": 15000})
        self.assertEqual(code, 200, rep)
        code, rep = self.creer(titre="iPhone 12 ter", imei=IMEI_OK)
        self.assertEqual(code, 201, rep)

    def test_plateforme_vente_liste_fermee(self):
        code, a = self.creer()
        self.assertEqual(code, 201)
        for bonne in ("vinted", "leboncoin", "backmarket", "main_propre", "autre", ""):
            code, rep = self.req("PATCH", "/api/crm/inventaire/%d" % a["id"], {"plateforme_vente": bonne})
            self.assertEqual(code, 200, rep)
            self.assertEqual(rep["plateforme_vente"], bonne)
        code, rep = self.req("PATCH", "/api/crm/inventaire/%d" % a["id"], {"plateforme_vente": "ebay"})
        self.assertEqual(code, 400, rep)
        self.assertIn("Plateforme de vente inconnue", rep["error"])

    def test_version_perimee_refusee_409(self):
        code, a = self.creer()
        version = a.get("version") or 0
        code, rep = self.req("PATCH", "/api/crm/inventaire/%d" % a["id"], {"imei": IMEI_OK, "version": version})
        self.assertEqual(code, 200, rep)
        code, rep = self.req("PATCH", "/api/crm/inventaire/%d" % a["id"], {"imei": "", "version": version})
        self.assertEqual(code, 409, rep)
        self.assertEqual(crm.lister_inventaire(self.root)[0]["imei"], IMEI_OK)

    def test_recherche_par_imei(self):
        self.creer(imei=IMEI_OK)
        self.creer(titre="iPhone 13", imei=IMEI_OK_2)
        code, rep = self.req("GET", "/api/crm/inventaire?q=0154203")
        self.assertEqual(code, 200)
        self.assertEqual([d["imei"] for d in rep], [IMEI_OK])
        code, rep = self.req("GET", "/api/crm/inventaire?imei=356938%20035643809")
        self.assertEqual([d["imei"] for d in rep], [IMEI_OK_2])
        code, rep = self.req("GET", "/api/crm/inventaire?q=49-0154")
        self.assertEqual([d["imei"] for d in rep], [IMEI_OK])

    def test_imei_jamais_dans_les_annonces_de_revente(self):
        code, a = self.creer(imei=IMEI_OK, statut="en_reparation", notes="RAS")
        self.assertEqual(code, 201, a)
        with crm.database(self.root) as db:
            db.execute("UPDATE inventaire SET etape='teste' WHERE id=?", (a["id"],))
        annonce = atelier_crm.annonce(self.root, a["id"])
        texte = json.dumps(annonce, ensure_ascii=False)
        self.assertNotIn(IMEI_OK, texte)
        self.assertNotIn("imei\"", texte.lower().replace(" ", ""))
        deal = crm.lister_inventaire(self.root)[0]
        studio = studio_revente.generer_annonce_revente(dict(deal))
        self.assertNotIn(IMEI_OK, json.dumps(studio, ensure_ascii=False))

    def test_livre_police_imei_et_plateforme(self):
        code, a = self.creer(imei=IMEI_OK, plateforme_vente="backmarket", statut="vendu", prix_revente_reel_cts=16000)
        self.assertEqual(code, 201, a)
        code, b = self.creer(titre="Sans IMEI")
        self.assertEqual(code, 201)
        csv_texte = tresorerie_resell.livre_police_csv(self.root)
        lignes = [l.split(";") for l in csv_texte.lstrip("\ufeff").splitlines()]
        entete = lignes[0]
        i_ref, i_plat = entete.index("reference_ou_imei"), entete.index("plateforme_vente")
        par_ref = {l[i_ref]: l for l in lignes[1:]}
        self.assertIn(IMEI_OK, par_ref)
        self.assertEqual(par_ref[IMEI_OK][i_plat], "Back Market")
        self.assertIn("CRM-%d" % b["id"], par_ref)
        self.assertEqual(par_ref["CRM-%d" % b["id"]][i_plat], "")
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)
        conn.request("GET", "/api/compta/livre-police.csv", headers={"Host": "127.0.0.1:%d" % self.httpd.server_port})
        resp = conn.getresponse()
        corps = resp.read().decode("utf-8")
        conn.close()
        self.assertEqual(resp.status, 200)
        self.assertIn(IMEI_OK, corps)
        self.assertIn("Back Market", corps)

    def test_vente_atelier_enregistre_la_plateforme(self):
        code, a = self.creer(statut="en_vente")
        self.assertEqual(code, 201)
        fiche = None
        with crm.database(self.root) as db:
            item = db.execute("SELECT * FROM inventaire WHERE id=?", (a["id"],)).fetchone()
            fiche = atelier_crm.fiche(item, [], 0, time.time(), [])
        code, rep = self.req("POST", "/api/reparations/atelier/etape", {
            "id": a["id"], "etape": "vendu", "prix_vente_cts": 17000, "plateforme_vente": "main_propre",
            "version": fiche["version"], "empreinte": fiche["empreinte"],
        })
        self.assertEqual(code, 200, rep)
        self.assertEqual(rep["telephone"]["plateforme_vente"], "main_propre")
        self.assertEqual(rep["telephone"]["plateforme_vente_libelle"], "Main propre")


class CashLibre(Base):
    def test_indicateur_financable_puis_manque(self):
        demande = {"titre": "iPhone 12 écran cassé", "prix_annonce_euros": "90"}
        code, plan = self.req("POST", "/api/nego/calculer", demande)
        self.assertEqual(code, 200, plan)
        t = plan["tresorerie"]
        self.assertEqual(t["budget_prochain_achat_cts"], 23000)
        self.assertEqual(t["financable_offre"], plan["offre_ouverture_centimes"] <= 23000)
        self.assertEqual(t["manque_offre_cts"], max(0, plan["offre_ouverture_centimes"] - 23000))
        # Capital réduit à 20 € : l'offre dépasse le cash libre.
        reglages = tresorerie_resell.lire_reglages(self.root)
        tresorerie_resell.enregistrer_reglages(self.root, dict(
            capital_initial_cts=2000, version=reglages["version"], empreinte=reglages["empreinte"]))
        code, plan = self.req("POST", "/api/nego/calculer", demande)
        t = plan["tresorerie"]
        self.assertEqual(t["budget_prochain_achat_cts"], 2000)
        self.assertFalse(t["financable_offre"])
        self.assertEqual(t["manque_offre_cts"], plan["offre_ouverture_centimes"] - 2000)
        self.assertGreater(t["manque_offre_cts"], 0)

    def test_appel_pur_sans_base_inchange(self):
        plan = calculer_plan_nego("iPhone 12 écran cassé", "", prix_annonce_euros="90")
        self.assertNotIn("tresorerie", plan)

    def test_flux_live_porte_le_badge(self):
        from flux_crm import payload_flux_annonces

        p = payload_flux_annonces(self.root, self.httpd.cfg, {})
        self.assertIn("tresorerie", p)
        self.assertEqual(p["tresorerie"]["budget_prochain_achat_cts"], 23000)


class StabiliteHttp(Base):
    def _brut(self, entetes, corps, pause=0.05):
        s = socket.create_connection(("127.0.0.1", self.httpd.server_port), timeout=10)
        try:
            s.sendall(entetes.encode("latin-1"))
            time.sleep(pause)
            s.sendall(corps)
            morceaux = []
            while True:
                try:
                    bloc = s.recv(65536)
                except ConnectionAbortedError:
                    raise
                if not bloc:
                    break
                morceaux.append(bloc)
            return b"".join(morceaux)
        finally:
            s.close()

    def test_refus_precoces_sans_winerror_10053(self):
        port = self.httpd.server_port
        corps = json.dumps({"titre": "iPhone 12 écran cassé", "prix": 90, "bourrage": "x" * 3000}).encode()
        cas = {
            "sans Origin": "POST /api/nego/calculer HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nContent-Type: application/json\r\n" % port,
            "Origin étranger": "POST /api/colis/enregistrer HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nOrigin: http://evil.example\r\nContent-Type: application/json\r\n" % port,
            "Host étranger": "POST /api/crm/inventaire HTTP/1.1\r\nHost: evil.example\r\nContent-Type: application/json\r\n",
            "texte brut": "POST /api/nego/suivi HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nOrigin: %s\r\nContent-Type: text/plain\r\n" % (port, self.httpd.origin),
        }
        for _ in range(15):
            for nom, debut in cas.items():
                with self.subTest(cas=nom):
                    entetes = debut + "Content-Length: %d\r\n\r\n" % len(corps)
                    rep = self._brut(entetes, corps)
                    self.assertIn(b" 403 ", rep.split(b"\r\n", 1)[0])

    def test_corps_trop_gros_toujours_refuse_413(self):
        port = self.httpd.server_port
        entetes = ("POST /api/crm/inventaire HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nOrigin: %s\r\n"
                   "Content-Type: application/json\r\nContent-Length: 70000\r\n\r\n") % (port, self.httpd.origin)
        s = socket.create_connection(("127.0.0.1", port), timeout=10)
        try:
            s.sendall(entetes.encode("latin-1"))
            s.settimeout(5)
            rep = s.recv(65536)
        finally:
            s.close()
        self.assertIn(b" 413 ", rep.split(b"\r\n", 1)[0])


if __name__ == "__main__":
    unittest.main()
