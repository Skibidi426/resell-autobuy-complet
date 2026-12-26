"""Boucle Nuit #13 : parcours complet d'un iPhone 13 réparé puis revendu, et audit d'intégration.

Cycle exercé de bout en bout sur une base SQLite temporaire et un serveur CRM local :
détection (radar, anti-arnaque, guides), contrôle sur place, négociation et conversion
en stock, IMEI, panier et commande fournisseur, réception du colis, contrôle qualité,
annonce Vinted / Leboncoin, vente, suivi d'expédition et cash en transit, bilan
prévu vs réel et livre de police. Aucun achat réel, aucun message envoyé.
"""
from __future__ import annotations

import inspect
import json
import re
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace as NS

import annonces_revente
import anti_arnaque
import atelier_crm
import controle_terrain
import guides_reparation
from assistant_ram import Handler, Serveur
from searcher import config, database

RACINE = Path(__file__).resolve().parents[1]
IMEI_OK = "490154203237518"
URL_BONNE = "https://www.vinted.fr/items/130013"
NOTE_INTERNE = "Ajouté depuis la négociation"


class ParcoursCompletResell(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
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

    def req(self, method, path, body=None):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=20)
        headers = {"Host": "127.0.0.1:%d" % self.httpd.server_port}
        data = None
        if method != "GET":
            headers["Origin"] = self.httpd.origin
            headers["Content-Type"] = "application/json"
            data = json.dumps(body if body is not None else {}).encode("utf-8")
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        brut = resp.read()
        conn.close()
        try:
            return resp.status, json.loads(brut or b"{}")
        except ValueError:
            return resp.status, brut.decode("utf-8", "replace")

    def ok(self, method, path, body=None, codes=(200, 201)):
        code, rep = self.req(method, path, body)
        self.assertIn(code, codes, (method, path, rep))
        return rep

    def evenement(self, url, titre, description, prix):
        item = dict(url=url, titre=titre, description=description, prix=prix, disponible=True, niche="iphone")
        with database(self.root) as db:
            db.execute(
                "INSERT INTO events(url, data, ts, ms) VALUES(?,?,?,?)",
                (url, json.dumps(item), 1798000000.0, 0),
            )

    def telephone(self, ident):
        a = self.ok("GET", "/api/reparations/atelier?vendus=tous")
        for t in list(a.get("telephones") or []) + list(a.get("vendus") or []):
            if t["id"] == ident:
                return t
        self.fail("téléphone %s absent de l'atelier" % ident)

    def vente_suivie(self, ident):
        s = self.ok("GET", "/api/ventes/suivi")
        for v in list(s.get("ventes") or []) + list(s.get("ventes_a_suivre") or []):
            if v["id"] == ident:
                return v
        self.fail("vente %s absente du suivi" % ident)

    def test_cycle_complet_iphone_13(self):
        # 1. Détection et filtrage : radar, anti-arnaque, guides (temps et €/h).
        self.evenement(URL_BONNE, "iPhone 13 128 Go écran cassé",
                       "écran cassé, fonctionne, Face ID OK, iCloud ok, batterie 86%", 15000)
        self.evenement("https://www.vinted.fr/items/130014", "iPhone 13 bloqué iCloud écran cassé",
                       "compte iCloud bloqué", 4000)
        radar = self.ok("GET", "/api/radar/pepites")
        titres = [p["titre"] for p in radar["pepites"]]
        self.assertIn("iPhone 13 128 Go écran cassé", titres)
        self.assertFalse(any("iCloud" in t for t in titres), titres)
        pepite = next(p for p in radar["pepites"] if p["url"] == URL_BONNE)
        self.assertEqual(pepite["modele"], "iPhone 13")
        self.assertGreater(pepite["marge_nette_cts"], 0)
        self.assertGreater(pepite["temps_estime_min"], 0)
        self.assertGreater(pepite["rentabilite_horaire_cts"], 0)
        self.assertEqual(pepite["risque"]["niveau"], "vert")
        bonne = anti_arnaque.evaluer_risque_annonce(
            "iPhone 13 128 Go écran cassé", "écran cassé, Face ID OK, iCloud ok", prix_cts=15000)
        piege = anti_arnaque.evaluer_risque_annonce(
            "iPhone 13 128 Go écran cassé", "écran cassé, contactez-moi sur WhatsApp pour un paiement hors plateforme",
            prix_cts=14000)
        self.assertEqual(bonne["niveau"], "vert")
        self.assertEqual(piege["niveau"], "rouge")
        self.assertTrue(piege["signaux"])
        guide = guides_reparation.estimer_intervention(pepite["pannes"], pepite["marge_nette_cts"])
        self.assertGreater(guide["temps_estime_min"], 0)
        self.assertGreater(guide["rentabilite_horaire_cts"], 0)
        self.assertIsInstance(guide["rentabilite_horaire_cts"], int)

        # 2. Vérification sur place avec un IMEI Luhn valide.
        self.assertTrue(controle_terrain.imei_valide(IMEI_OK))
        terrain = self.ok("POST", "/api/terrain/verifier", dict(
            modele="iPhone 13", prix_convenu_euros="140", pannes_prevues=["ecran"],
            imei=IMEI_OK, stockage_go=128))
        self.assertTrue(terrain["imei_valide"])
        self.assertIn(terrain["verdict"], ("ACHETER", "RENEGOCIER", "STOP"))
        self.assertNotEqual(terrain["verdict"], "STOP")
        self.assertFalse(anti_arnaque.contient_mot_interne(terrain.get("phrase_vendeur") or ""))
        mauvais = self.ok("POST", "/api/terrain/verifier", dict(
            modele="iPhone 13", prix_convenu_euros="140", pannes_prevues=["ecran"], imei="490154203237519"))
        self.assertFalse(mauvais["imei_valide"])
        self.assertEqual(mauvais["verdict"], "STOP")

        # 3. Négociation suivie puis conversion en stock.
        self.ok("POST", "/api/nego/suivi", dict(
            titre="iPhone 13 128 Go écran cassé", description="écran cassé, iCloud ok",
            prix=150, url=URL_BONNE, enregistrer=True))
        n = self.ok("GET", "/api/nego/suivi")["negos"][0]
        self.assertEqual(n["statut_suivi"], "a_envoyer")
        for message in [n.get("message") or ""]:
            self.assertFalse(anti_arnaque.contient_mot_interne(message), message)
        n = self.ok("PATCH", "/api/nego/suivi/%d" % n["id"], dict(
            version=n["version"], empreinte=n["empreinte"], statut="envoyee"))["nego"]
        n = self.ok("PATCH", "/api/nego/suivi/%d" % n["id"], dict(
            version=n["version"], empreinte=n["empreinte"], contre_offre_vendeur_euros="135"))["nego"]
        plan = self.ok("POST", "/api/nego/calculer", dict(
            titre="iPhone 13 128 Go écran cassé", prix=150, contre_offre_vendeur_euros="135"))
        self.assertIn(plan["verdict_contre_offre"]["verdict"], ("accepter", "contre_proposer", "abandonner"))
        n = self.ok("PATCH", "/api/nego/suivi/%d" % n["id"], dict(
            version=n["version"], empreinte=n["empreinte"], statut="acceptee"))["nego"]
        conv = self.ok("POST", "/api/nego/suivi/%d/convertir" % n["id"], {})
        self.assertFalse(conv["deja_converti"])
        self.assertFalse(conv["envoi_automatique"])
        sid = conv["stock_id"]
        self.assertEqual(conv["prix_achat_centimes"], 13500)
        encore = self.ok("POST", "/api/nego/suivi/%d/convertir" % n["id"], {})
        self.assertTrue(encore["deja_converti"])
        self.assertEqual(encore["stock_id"], sid)

        # 4. Achat en stock, IMEI, catalogue fournisseur, panier et commande 1 clic.
        deal = self.ok("PATCH", "/api/crm/inventaire/%d" % sid, {"imei": "49 015420-323751-8"})
        self.assertEqual(deal["imei"], IMEI_OK)
        code, refus = self.req("PATCH", "/api/crm/inventaire/%d" % sid, {"imei": "490154203237519"})
        self.assertEqual(code, 400, refus)
        import fournisseurs_pieces as F
        F.enregistrer(self.root, dict(modele="iPhone 13", type="ecran_oled", qualite="neuve_compatible",
                                     fournisseur="Mobilax", prix_cts=6490, delai_jours=3))
        F.enregistrer_fiche(self.root, dict(nom="Mobilax", frais_port_cts=590, franco_cts=0))
        catalogue = self.ok("GET", "/api/reparations/fournisseurs")
        self.assertTrue(any(f["nom"] == "Mobilax" for f in catalogue["fournisseurs"]))
        panier = self.ok("GET", "/api/reparations/fournisseurs/panier")
        pan = next(x for x in panier["paniers"] if x["nom"] == "Mobilax")
        self.assertEqual([t["id"] for t in pan["telephones"]], [sid])
        self.assertEqual(pan["total_cts"], pan["sous_total_cts"] + pan["port_cts"])
        demande = dict(fournisseur=pan["cle"], mode=panier["mode"], choix=",".join(map(str, panier["choix"])),
                       empreinte=pan["empreinte"], telephones=pan["telephones"])
        commande = self.ok("POST", "/api/reparations/fournisseurs/panier/commander", demande)
        self.assertEqual((commande["nb_pieces"], commande["telephones"], commande["deja"]), (1, [sid], False))
        self.assertEqual(self.telephone(sid)["etape"], "piece_commandee")

        # 5. Réception du colis en 1 clic puis contrôle qualité 10 points.
        colis = self.ok("GET", "/api/reparations/fournisseurs/commandes-en-cours")["colis"]
        self.assertEqual(len(colis), 1)
        recu = self.ok("POST", "/api/reparations/fournisseurs/commandes/recevoir",
                       {k: colis[0][k] for k in ("cle", "version", "empreinte")})
        self.assertEqual((recu["nb_recues"], recu["nb_anomalies"]), (1, 0))
        self.assertEqual(self.ok("GET", "/api/reparations/fournisseurs/commandes-en-cours")["colis"], [])
        t = self.telephone(sid)
        self.assertEqual(t["etape"], "en_reparation")
        self.assertEqual(len(atelier_crm.POINTS_QC), 10)
        self.ok("POST", "/api/reparations/atelier/qc", dict(
            id=sid, version=t["version"], empreinte=t["empreinte"],
            points={k: True for k in atelier_crm.POINTS_QC}, batterie_pct=100))
        qc = self.telephone(sid)["qc"]
        self.assertEqual(qc["score"], 10)
        self.assertTrue(all(p["etat"] == "valide" for p in qc["points"].values()))
        for etape in ("teste", "en_vente"):
            t = self.telephone(sid)
            self.ok("POST", "/api/reparations/atelier/etape", dict(
                id=sid, version=t["version"], empreinte=t["empreinte"], etape=etape))
        self.assertEqual(self.telephone(sid)["etape"], "en_vente")

        # 6. Annonce Vinted et Leboncoin sans fuite (ni IMEI, ni note interne, ni fournisseur).
        annonce = self.ok("GET", "/api/reparations/atelier/%d/annonce-complete" % sid)
        for site in ("vinted", "leboncoin"):
            texte = annonce[site]["titre"] + "\n" + annonce[site]["description"]
            self.assertIn("iPhone 13 128 Go", annonce[site]["titre"])
            self.assertIn("écran neuf", annonce[site]["titre"])
            self.assertLessEqual(len(annonce[site]["titre"]), 80)
            self.assertIn("Écran : pièce neuve compatible", annonce[site]["description"])
            for prive in (IMEI_OK, NOTE_INTERNE, "Mobilax", "135 €", "64,90"):
                self.assertNotIn(prive, texte, (site, prive))
            self.assertEqual(annonces_revente.fuites(texte), [])
        self.assertEqual(len(annonce["paliers_prix"]["paliers"]), 3)

        # 7. Vente, suivi du colis, cash en transit déduit puis rendu.
        t = self.telephone(sid)
        self.ok("POST", "/api/reparations/atelier/etape", dict(
            id=sid, version=t["version"], empreinte=t["empreinte"], etape="vendu",
            prix_vente_cts=31000, plateforme_vente="vinted"))
        avant = self.ok("GET", "/api/tresorerie/resume")
        self.assertEqual(avant["cash_en_transit_cts"], 0)
        for statut in ("a_expedier", "en_transit", "livre"):
            v = self.vente_suivie(sid)
            corps = dict(statut=statut, version=v["version"], empreinte=v["empreinte"])
            if statut == "en_transit":
                corps["numero_suivi"] = "XY123456789FR"
            self.ok("PATCH", "/api/ventes/%d/expedition" % sid, corps)
            treso = self.ok("GET", "/api/tresorerie/resume")
            self.assertEqual(treso["cash_en_transit_cts"], 31000, statut)
            self.assertEqual(treso["nb_ventes_en_transit"], 1, statut)
            self.assertEqual(treso["cash_disponible_cts"], avant["cash_disponible_cts"] - 31000, statut)
        v = self.vente_suivie(sid)
        self.assertEqual(v["numero_suivi"], "XY123456789FR")
        self.ok("PATCH", "/api/ventes/%d/expedition" % sid,
                dict(statut="encaisse", version=v["version"], empreinte=v["empreinte"]))
        apres = self.ok("GET", "/api/tresorerie/resume")
        self.assertEqual(apres["cash_en_transit_cts"], 0)
        self.assertEqual(apres["cash_disponible_cts"], avant["cash_disponible_cts"])

        # 8. Bilan prévu vs réel et livre de police.
        bilan = self.ok("GET", "/api/reparations/atelier/prevu-reel")
        self.assertEqual((bilan["nb_vendus"], bilan["nb_compares"]), (1, 1))
        self.assertEqual(bilan["par_modele"][0]["cle"], "iPhone 13")
        self.assertEqual(bilan["total"]["prevu_cts"], 7200)
        self.assertEqual(bilan["total"]["reel_cts"], 7080)  # 64,90 EUR de pièce + 5,90 EUR de port
        self.assertEqual(bilan["total"]["ecart_cts"], -120)
        code, livre = self.req("GET", "/api/compta/livre-police.csv")
        self.assertEqual(code, 200)
        lignes = [l.split(";") for l in livre.lstrip("\ufeff").splitlines() if l.strip()]
        entete = lignes[0]
        ligne = next(l for l in lignes[1:] if l[entete.index("reference_ou_imei")] == IMEI_OK)
        self.assertEqual(ligne[entete.index("plateforme_vente")], "Vinted")
        self.assertEqual(ligne[entete.index("prix_achat_eur")], "135,00")
        self.assertEqual(ligne[entete.index("prix_vente_eur")], "310,00")
        self.assertNotIn(NOTE_INTERNE, livre)
        self.assertNotIn("Mobilax", livre)
        self.assertNotIn("notes", entete)


def _commandes_enregistrees(root):
    import discord
    import style_discord
    import studio_revente
    import rapport_nuit
    import commandes_multicompte_nego
    import commandes_fiscalite_colis
    import commandes_pieces_tendances
    import commandes_litiges_backup
    import commandes_objectifs_etiquettes
    import commandes_capital_diagnostic
    import commandes_planning_horaire

    client = discord.Client(intents=discord.Intents(guilds=True))
    guild = discord.Object(id=4242)
    owner, rg, cg = 1, (lambda: root), (lambda: {})
    for enregistrer in (
        lambda: style_discord.enregistrer_commandes(client, owner, guild),
        lambda: studio_revente.enregistrer_commandes(client, owner, rg, guild),
        lambda: rapport_nuit.enregistrer_commandes(client, owner, rg, cg, guild),
        lambda: commandes_multicompte_nego.enregistrer_commandes(client, owner, rg, cg, guild),
        lambda: commandes_fiscalite_colis.enregistrer_commandes(client, owner, rg, cg, guild),
        lambda: commandes_pieces_tendances.enregistrer_commandes(client, owner, rg, cg, guild),
        lambda: commandes_litiges_backup.enregistrer_commandes(client, owner, rg, cg, guild),
        lambda: commandes_objectifs_etiquettes.enregistrer_commandes(client, owner, rg, cg, guild),
        lambda: commandes_capital_diagnostic.enregistrer_commandes(client, owner, rg, cg, guild),
        lambda: commandes_planning_horaire.enregistrer_commandes(client, owner, rg, cg, guild),
    ):
        enregistrer()
    return client.tree.get_commands(guild=guild)


class AuditIntegration(unittest.TestCase):
    def test_commandes_slash_uniques_conformes_et_reservees_au_proprietaire(self):
        import discord

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            commandes = _commandes_enregistrees(Path(d))
        noms = [c.name for c in commandes]
        self.assertEqual(len(noms), len(set(noms)), noms)
        for attendu in ("bilan", "pepites", "nego", "terrain", "annonce", "reparation", "tresorerie"):
            self.assertIn(attendu, noms)
        for c in commandes:
            with self.subTest(commande=c.name):
                self.assertRegex(c.name, r"^[-_a-z0-9]{1,32}$")
                self.assertTrue(1 <= len(c.description) <= 100, c.description)
                self.assertFalse(isinstance(c, discord.app_commands.Group) and not c.commands)
        # Chaque module qui déclare une commande slash vérifie le propriétaire avant de répondre.
        for module in ("rapport_nuit", "radar_pepites", "controle_terrain", "assistant_nego",
                       "tresorerie_resell", "recap_reparation", "style_discord", "studio_revente",
                       "commandes_multicompte_nego", "commandes_fiscalite_colis",
                       "commandes_pieces_tendances", "commandes_litiges_backup",
                       "commandes_objectifs_etiquettes", "commandes_capital_diagnostic",
                       "commandes_planning_horaire"):
            source = (RACINE / (module + ".py")).read_text(encoding="utf-8")
            with self.subTest(module=module):
                self.assertIn("est_proprietaire_discord", source)
                self.assertIn("REFUS_PROPRIETAIRE", source)

    def test_tableau_sans_javascript_inline(self):
        html = (RACINE / "tableau.html").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"<[^>]+\son[a-z]+\s*=", html, re.I))
        for balise in re.findall(r"<script\b[^>]*>", html, re.I):
            self.assertIn("src=", balise, balise)
        self.assertNotIn("javascript:", html.lower())

    def test_titre_annonce_garde_le_vocabulaire_public_des_pieces(self):
        fiche = dict(
            genre="iphone", modele="iPhone 13", stockage_go=128, titre="iPhone 13 128 Go écran cassé",
            notes="Ajouté depuis la négociation n°1 (prix négocié).",
            pieces=[dict(type="ecran", etat="neuve_compatible", etat_sav="ok", en_chemin=False,
                         fournisseur="Mobilax", note="Écran OLED", cout_cts=6490)],
            prix_marche_cts=31000,
        )
        a = annonces_revente.generer_annonce_complete(fiche)
        self.assertEqual(a["vinted"]["titre"], "iPhone 13 128 Go · écran neuf")
        self.assertIn("- Écran : pièce neuve compatible", a["leboncoin"]["description"])
        # Une note privée reste filtrée.
        privee = annonces_revente.generer_annonce_complete(dict(
            fiche, pieces=[dict(type="ecran", etat="neuve_compatible", note="Écran OLED Durand")] ))
        self.assertNotIn("Durand", json.dumps(privee, ensure_ascii=False))

