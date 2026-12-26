"""Annonces de revente prêtes à poster : Vinted / Leboncoin, paliers de prix, checklist photo, API, Discord."""
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import annonces_revente as AR
import atelier_crm as A
import crm
from assistant_ram import Handler, Serveur
from diagnostic_iphone import POINTS, enregistrer_diagnostic

IMEI = "356938035643809"
PRIVES = ("kevin", "grossiste", "négocié", "pénible", "ajout automatique", "80 €", "54,90", IMEI,
          "resell", "marge", "fournisseur", "achat-revente", "sav", "rma", "cassé")


def qc(**etats):
    return {"points": {c: {"etat": e} for c, e in etats.items()}}


FICHE = dict(
    modele="iPhone 12", stockage_go=128, titre="iPhone 12 128 Go écran cassé",
    notes="Ajout automatique, payé 80 € à Kevin. client pénible", imei=IMEI, vendeur="kevin93",
    prix_achat_cts=8000, revient_cts=14960, prix_marche_cts=20000,
    pieces=[dict(type="ecran", etat="neuve_compatible", fournisseur="Grossiste X", note="négocié", cout_cts=5490),
            dict(type="batterie", etat="neuve_origine", etat_sav="rma_envoye", fournisseur="Grossiste X")],
    qc=qc(icloud="valide", tactile="valide", charge="valide", biometrie="valide"),
)


class Generation(unittest.TestCase):
    def test_vinted_et_leboncoin(self):
        a = AR.generer_annonce_complete(FICHE)
        for site in ("vinted", "leboncoin"):
            self.assertLessEqual(len(a[site]["titre"]), 80)
            self.assertIn("iPhone 12 128 Go", a[site]["titre"])
            self.assertIn("écran neuf", a[site]["titre"])
        self.assertIn("protection acheteur Vinted", a["vinted"]["description"])
        self.assertIn("Envoi soigné", a["vinted"]["description"])
        lbc = a["leboncoin"]["description"]
        for attendu in ("• Modèle : iPhone 12 128 Go", "• Pièces neuves posées :", "Écran : pièce neuve compatible",
                        "Face ID / Touch ID fonctionnel", "iCloud et Localiser désactivés",
                        "Remise en main propre possible", "envoi sécurisé avec le paiement Leboncoin"):
            self.assertIn(attendu, lbc)
        self.assertIs(a["publication_auto"], False)
        self.assertEqual(a["genre"], "iphone")

    def test_titre_toujours_80_au_plus(self):
        for modele in ("iPhone 15 Pro Max", "iPhone 13 mini", "iPhone 12"):
            a = AR.generer_annonce_complete(dict(FICHE, modele=modele, stockage_go=1024))
            for site in ("vinted", "leboncoin"):
                self.assertLessEqual(len(a[site]["titre"]), 80)
        self.assertLessEqual(len(AR._titre_public("mot " * 60, {})), 80)

    def test_piece_en_sav_jamais_annoncee(self):
        a = AR.generer_annonce_complete(FICHE)
        texte = json.dumps([a["vinted"], a["leboncoin"]], ensure_ascii=False)
        self.assertNotIn("Batterie", texte)
        self.assertNotIn("batterie neuve", a["vinted"]["titre"])

    def test_modele_inconnu_ne_recopie_pas_le_titre_saisi(self):
        a = AR.generer_annonce_complete(dict(FICHE, modele="<img src=x onerror=alert(1)> kevin"))
        self.assertEqual(a["vinted"]["titre"], "iPhone 128 Go · écran neuf · testé")


class AntiFuite(unittest.TestCase):
    def test_aucune_donnee_privee_dans_les_textes(self):
        for fiche in (FICHE, dict(FICHE, qc=qc()), dict(FICHE, etat_cosmetique="excellent", sante_batterie_pct=91)):
            a = AR.generer_annonce_complete(fiche)
            publie = json.dumps([a["vinted"], a["leboncoin"]], ensure_ascii=False).lower()
            for prive in PRIVES:
                with self.subTest(prive=prive):
                    self.assertNotIn(prive.lower(), publie)

    def test_nettoyer_texte_public(self):
        prives = {"textes": ["Kevin Durand", IMEI], "montants_cts": [8000, 5490]}
        texte = "\n".join([
            "iPhone 12 128 Go propre",
            "Acheté chez Kevin",
            "IMEI 35 693803 564380 9",
            "Prix d'achat 80 €",
            "Pièce à 54,90 €",
            "Bonne marge prévue",
            "Revente resell",
            "SAV en cours, RMA envoyé",
            "Contact fournisseur",
            "Note interne : négocié",
            "Envoi soigné",
        ])
        propre = AR.nettoyer_texte_public(texte, prives)
        self.assertEqual(propre, "iPhone 12 128 Go propre\nEnvoi soigné")
        self.assertEqual(AR.fuites(propre, prives), [])
        self.assertTrue(AR.fuites("Durand", prives))

    def test_titre_saisi_seulement_en_entier(self):
        # « iPhone » et « écran » du titre saisi sont des mots publics : ils restent.
        a = AR.generer_annonce_complete(FICHE)
        self.assertIn("Écran", a["leboncoin"]["description"])


class GardeFouQc(unittest.TestCase):
    def test_bloquant_manquant(self):
        for manque in ("icloud", "tactile", "charge"):
            etats = dict(icloud="valide", tactile="valide", charge="valide")
            etats[manque] = "defaut" if manque == "icloud" else ""
            a = AR.generer_annonce_complete(dict(FICHE, qc=qc(**etats)))
            with self.subTest(manque=manque):
                self.assertIs(a["pret_a_publier"], False)
                self.assertEqual(len(a["qc_manquants"]), 1)
        a = AR.generer_annonce_complete(dict(FICHE, qc=qc(icloud="a_revoir", tactile="valide", charge="valide")))
        self.assertIs(a["pret_a_publier"], False)
        a = AR.generer_annonce_complete(dict(FICHE, qc={}))
        self.assertEqual(len(a["qc_manquants"]), 3)

    def test_tout_valide(self):
        a = AR.generer_annonce_complete(FICHE)
        self.assertIs(a["pret_a_publier"], True)
        self.assertEqual(a["qc_manquants"], [])
        self.assertIn("testé", a["vinted"]["titre"])

    def test_piece_en_panne(self):
        a = AR.generer_annonce_complete(dict(FICHE, piece_en_panne=True))
        self.assertIs(a["pret_a_publier"], False)


class Paliers(unittest.TestCase):
    def test_calcul_exact_en_centimes(self):
        p = AR.paliers_prix(20000, 14960, 0.0, premium=True)
        self.assertEqual([x["prix_cts"] for x in p["paliers"]], [18500, 20000, 21000])
        self.assertEqual([x["marge_nette_cts"] for x in p["paliers"]], [3540, 5040, 6040])
        self.assertEqual([x["roi_pct"] for x in p["paliers"]], [24, 34, 40])
        for x in p["paliers"]:
            self.assertEqual(x["prix_cts"] % 500, 0)
            self.assertIs(x["alerte_marge"], False)
        self.assertEqual((p["rapide"]["prix_cts"], p["equilibre"]["prix_cts"], p["patient"]["prix_cts"]), (18500, 20000, 21000))

    def test_patient_sans_premium_reste_au_marche(self):
        p = AR.paliers_prix(23700, 10000, premium=False)
        self.assertEqual([x["prix_cts"] for x in p["paliers"]], [22000, 23500, 23500])

    def test_cotisations_et_alerte_marge(self):
        p = AR.paliers_prix(20000, 16000, 0.123)
        self.assertEqual(p["equilibre"]["cotisations_cts"], 2460)
        self.assertEqual(p["equilibre"]["marge_nette_cts"], 20000 - 16000 - 2460)
        self.assertIs(p["equilibre"]["alerte_marge"], True)
        self.assertIs(p["patient"]["alerte_marge"], True)
        p = AR.paliers_prix(20000, 17000)
        self.assertEqual(p["equilibre"]["marge_nette_cts"], 3000)
        self.assertIs(p["equilibre"]["alerte_marge"], False)  # seuil : sous 30 € seulement
        p = AR.paliers_prix(None, 1000)
        self.assertIsNone(p["rapide"]["prix_cts"])
        self.assertIs(p["rapide"]["alerte_marge"], False)

    def test_paliers_dans_l_annonce(self):
        a = AR.generer_annonce_complete(dict(FICHE, pieces=[dict(type="batterie", etat="neuve_origine")]))
        self.assertIs(a["paliers_prix"]["premium_patient"], True)
        self.assertEqual(a["paliers_prix"]["patient"]["prix_cts"], 21000)


class Checklist(unittest.TestCase):
    def test_iphone(self):
        c = AR.generer_annonce_complete(FICHE)["checklist_photos"]
        self.assertEqual(len(c), 6)
        textes = " ".join(x["texte"] for x in c)
        for attendu in ("accueil", "caméras", "tranches", "État de la batterie", "masquant l'IMEI", "boîte"):
            self.assertIn(attendu, textes)

    def test_ram(self):
        a = AR.generer_annonce_complete(dict(genre="ram", generation="ddr4", capacite_go=32, format="sodimm",
                                            prix_marche_cts=5000, revient_cts=2000, testee=True,
                                            notes="acheté 20 € chez kevin", prix_achat_cts=2000))
        self.assertEqual(a["genre"], "ram")
        self.assertEqual(len(a["checklist_photos"]), 6)
        textes = " ".join(x["texte"] for x in a["checklist_photos"])
        for attendu in ("Étiquette", "Contacts dorés", "Recto", "Verso", "MemTest", "antistatique"):
            self.assertIn(attendu, textes)
        self.assertEqual(a["vinted"]["titre"], "RAM DDR4 32 Go SODIMM · testée")
        self.assertLessEqual(len(a["leboncoin"]["titre"]), 80)
        publie = json.dumps([a["vinted"], a["leboncoin"]], ensure_ascii=False).lower()
        self.assertNotIn("kevin", publie)
        self.assertNotIn("20 €", publie)
        self.assertIs(a["pret_a_publier"], True)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def deal(self, **champs):
        d = dict(niche="iphone", titre="iPhone 12 128 Go écran cassé", statut="recu", prix_achat_cts=8000,
                 frais_vinted_cts=470, cout_reparation_cts=6400, prix_revente_estime_cts=20000,
                 notes="Ajout automatique, payé 80 € à Kevin", vendeur="kevin93")
        return crm.ajouter_inventaire(self.root, {**d, **champs})["id"]

    def tel(self, ident):
        return next(t for t in A.payload_atelier(self.root)["telephones"] if t["id"] == ident)

    def corps(self, ident, **champs):
        t = self.tel(ident)
        return dict(id=ident, version=t["version"], empreinte=t["empreinte"], **champs)

    def piece(self, ident, **champs):
        base = dict(type="ecran", etat="neuve_compatible", cout_cts=5490, fournisseur="Grossiste X", note="négocié")
        return A.ajouter_piece(self.root, self.corps(ident, **{**base, **champs}))["telephone"]

    def qc(self, ident, **points):
        return A.noter_qc(self.root, self.corps(ident, points=points))


class Route(Base):
    def setUp(self):
        super().setUp()
        self.httpd = Serveur(("127.0.0.1", 0), Handler)
        self.httpd.origin = f"http://127.0.0.1:{self.httpd.server_port}"
        self.httpd.instance, self.httpd.root = "test", self.root
        self.httpd.cfg = dict(port=self.httpd.server_port, taux_urssaf=0.0)
        self.httpd.worker = SimpleNamespace(is_alive=lambda: True)
        fil = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        fil.start()
        self.addCleanup(fil.join, 10)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def get(self, chemin):
        with closing(HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=10)) as conn:
            conn.request("GET", chemin, headers={"Host": self.httpd.origin[7:]})
            r = conn.getresponse()
            self.csp = r.getheader("Content-Security-Policy") or ""
            return r.status, json.loads(r.read() or b"{}")

    def test_200_puis_qc_valide(self):
        ident = self.deal()
        self.piece(ident)
        code, a = self.get(f"/api/reparations/atelier/{ident}/annonce-complete")
        self.assertEqual(code, 200)
        self.assertIn("script-src 'self'", self.csp)
        for cle in ("vinted", "leboncoin", "paliers_prix", "checklist_photos", "pret_a_publier", "qc_manquants"):
            self.assertIn(cle, a)
        self.assertIs(a["pret_a_publier"], False)
        self.assertEqual(len(a["qc_manquants"]), 3)
        self.qc(ident, icloud=True, tactile=True, charge=True)
        code, a = self.get(f"/api/reparations/atelier/{ident}/annonce-complete")
        self.assertEqual((code, a["pret_a_publier"], a["qc_manquants"]), (200, True, []))
        self.assertIn("Écran : pièce neuve compatible", a["leboncoin"]["description"])
        publie = json.dumps([a["vinted"], a["leboncoin"]], ensure_ascii=False).lower()
        for prive in PRIVES:
            self.assertNotIn(prive.lower(), publie)
        paliers = a["paliers_prix"]["paliers"]
        self.assertEqual(len(paliers), 3)
        for p in paliers:
            self.assertEqual(p["prix_cts"] % 500, 0)
            self.assertIsInstance(p["marge_nette_cts"], int)

    def test_diagnostic_14_points_compte(self):
        ident = self.deal()
        enregistrer_diagnostic(dict(modele="iPhone 12", batterie_pct=88, etat_cosmetique="excellent",
                                   reference_lot=str(ident), points={p: True for p in POINTS}), root=self.root)
        a = A.annonce_complete(self.root, str(ident))
        self.assertIs(a["pret_a_publier"], True)
        self.assertIn("Santé de la batterie : 88 %", a["vinted"]["description"])
        self.assertIs(a["paliers_prix"]["premium_patient"], True)

    def test_404_et_400(self):
        self.assertEqual(self.get("/api/reparations/atelier/999/annonce-complete")[0], 404)
        self.assertEqual(self.get("/api/reparations/atelier/abc/annonce-complete")[0], 400)
        self.assertEqual(self.get("/api/reparations/atelier/0/annonce-complete")[0], 400)
        self.assertEqual(self.get("/api/reparations/atelier/inconnu")[0], 404)

    def test_annonce_existante_inchangee(self):
        ident = self.deal()
        self.assertEqual(self.get(f"/api/reparations/atelier/annonce?id={ident}")[0], 400)  # avant « Testé »
        A.changer_etape(self.root, self.corps(ident, etape="teste"))
        code, a = self.get(f"/api/reparations/atelier/annonce?id={ident}")
        self.assertEqual(code, 200)
        self.assertIn("publication_auto", a)
        self.assertNotIn("paliers_prix", a)

    def test_lecture_seule(self):
        ident = self.deal()
        avant = self.tel(ident)["empreinte"]
        self.get(f"/api/reparations/atelier/{ident}/annonce-complete")
        self.assertEqual(self.tel(ident)["empreinte"], avant)

    def test_ram(self):
        ident = self.deal(niche="ddr4", titre="Kit RAM DDR4 32 Go SODIMM 3200", prix_achat_cts=2000, frais_vinted_cts=0)
        code, a = self.get(f"/api/reparations/atelier/{ident}/annonce-complete")
        self.assertIn(code, (200, 404))
        if code == 200:
            self.assertEqual(a["genre"], "ram")
            self.assertIn("DDR4", a["vinted"]["titre"])


class Discord(Base):
    def test_embed(self):
        import recap_reparation as RR

        ident = self.deal()
        annonce, erreur = RR.annonce_pour_discord(self.root, ident)
        self.assertIsNone(erreur)
        carte = RR.embed_annonce(annonce)
        noms = [f.name for f in carte.fields]
        self.assertIn("💶 Prix conseillés", noms)
        self.assertIn("🔎 Points bloquants", noms)
        self.assertIn("📋 Vinted · à copier", noms)
        self.assertIn("📋 Leboncoin · à copier", noms)
        self.assertIn("📸 Photos qui font vendre", noms)
        prix = next(f.value for f in carte.fields if f.name == "💶 Prix conseillés")
        for libelle in ("Rapide", "Conseillé", "Patient"):
            self.assertIn(libelle, prix)
        vinted = next(f.value for f in carte.fields if f.name == "📋 Vinted · à copier")
        self.assertIn("iPhone 12 128 Go", vinted)
        self.assertNotIn("kevin", vinted.lower())
        self.assertIn("incomplet", carte.description)

    def test_choix_par_defaut(self):
        import recap_reparation as RR

        self.assertIsNone(RR.choisir_telephone_annonce(self.root)[0])
        reparation = self.deal()
        A.changer_etape(self.root, self.corps(reparation, etape="en_reparation"))
        pret = self.deal(titre="iPhone 13 128 Go")
        A.changer_etape(self.root, self.corps(pret, etape="teste"))
        self.assertEqual(RR.choisir_telephone_annonce(self.root)[0], pret)
        self.assertEqual(RR.choisir_telephone_annonce(self.root, reparation)[0], reparation)
        annonce, erreur = RR.annonce_pour_discord(self.root, 999)
        self.assertIsNone(annonce)
        self.assertTrue(erreur)

    def test_commande_enregistree(self):
        import discord
        from discord import app_commands
        import rapport_nuit

        client = discord.Client(intents=discord.Intents.none())
        client.tree = app_commands.CommandTree(client)
        rapport_nuit.enregistrer_commandes(client, 1, lambda: self.root, lambda: {})
        commande = client.tree.get_command("annonce")
        self.assertIsNotNone(commande)
        self.assertEqual([p.name for p in commande.parameters], ["id"])
        self.assertFalse(commande.parameters[0].required)


class Interface(unittest.TestCase):
    def test_panneau_dans_iife_sans_inline(self):
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        html = (ROOT / "tableau.html").read_text(encoding="utf-8")
        self.assertIn('id="at-annonce-complete"', html)
        self.assertIn("Préparer l'annonce (Vinted / LBC)", html)
        debut = js.index("function dessinerAnnonceComplete")
        self.assertLess(debut, js.rindex("})();"))
        self.assertIn("/annonce-complete", js)
        self.assertIn("Copier l'annonce", js)
        self.assertNotIn("onclick=", html.lower())
        debut_bloc = js.index("/* Annonce complète prête à copier")
        bloc = js[debut_bloc:js.index("   Argus & réparation", debut_bloc)]
        self.assertNotIn("innerHTML", bloc)
        self.assertNotIn("onclick", bloc)


if __name__ == "__main__":
    unittest.main()
