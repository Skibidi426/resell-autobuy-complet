"""Livres des ventes et des achats : mêmes chiffres que l'écran et que le bilan Discord."""

import csv
import io
import random
from datetime import datetime
from pathlib import Path

import crm_depenses
import crm_export
import crm_stock as stock
import expert_mobile as expert
from tests_crm import MOI, Navigateur, Socle

ANNEE = datetime.now().year


def nombre(texte):
    return round(float(texte.replace(",", ".")) * 100)


class Livre(Socle):
    def livre(self, sens="ventes", annee=ANNEE):
        texte = crm_export.livre(self.base, MOI, sens, annee)
        self.assertTrue(texte.startswith("\ufeff"))
        lignes = list(csv.reader(io.StringIO(texte[1:], newline=""), delimiter=";"))
        self.assertEqual({len(x) for x in lignes}, {len(lignes[0])})
        return lignes

    def vendre(self, **changements):
        return stock.sauver(self.base, MOI, self.fiche | {"statut": "Vendu", "vente": 200, "protection": 5} | changements)

    def dater(self, ident, champ, *quand):
        with self.base.cnx() as db:
            sid = db.execute("SELECT suivi_id FROM crm_fiche WHERE id=?", (ident,)).fetchone()[0]
            db.execute(f"UPDATE suivi SET {champ}=? WHERE id=?", (datetime(*quand).timestamp(), sid))

    def test_benefices_egaux_au_bilan(self):
        hasard = random.Random(4)
        for i in range(25):
            self.vendre(
                modele=f"iPhone {11 + i % 6}",
                achat=hasard.randrange(2000, 20000) / 100,
                pieces=hasard.randrange(0, 9000) / 100,
                frais=hasard.randrange(0, 700) / 100,
                boost=hasard.randrange(0, 300) / 100,
                vente=hasard.randrange(9000, 40000) / 100,
                taux=hasard.choice((0, 12.3)),
                recu_vendeur=hasard.choice((0, 10.55)),
            )
        lignes = self.livre()
        self.assertEqual(len(lignes), 27)
        total = lignes[-1]
        for colonne in range(4, 11):
            self.assertEqual(sum(nombre(x[colonne]) for x in lignes[1:-1]), nombre(total[colonne]), lignes[0][colonne])
        for x in lignes[1:]:
            self.assertEqual(nombre(x[4]) - sum(map(nombre, x[5:10])), nombre(x[10]))
        self.assertEqual(nombre(total[10]), round(self.base.bilan(MOI)["benefice"] * 100))
        realise = sum(round(f["calcul"]["realise"] * 100) for f in stock.liste(self.base, MOI))
        self.assertEqual(nombre(total[10]), realise)

    def test_vente_partielle_d_un_lot(self):
        with self.base.cnx() as db:
            sid = db.execute(
                "INSERT INTO suivi (user_id,modele,prix_achat,pieces,achete_le,quantite) VALUES (?,?,?,?,?,?)",
                (MOI, "Barrettes 8 Go", 100, 10, datetime(ANNEE, 1, 2).timestamp(), 3),
            ).lastrowid
        stock.vendre_lot(self.base, MOI, {"id": f"s{sid}", "avant": 3, "n": 1, "prix": 60})
        ventes, achats = self.livre(), self.livre("achats")
        self.assertEqual([x[3] for x in ventes[1:]], ["1", "1"])
        self.assertEqual(nombre(ventes[-1][10]), round(self.base.bilan(MOI)["benefice"] * 100))
        # le lot coupé en deux ne compte ni un objet ni un euro de trop
        self.assertEqual((achats[-1][3], achats[-1][4], achats[-1][9]), ("3", "100,00", "110,00"))

    def test_annee_vide_et_pistes_ignorees(self):
        stock.sauver(self.base, MOI, self.fiche)
        self.assertEqual(self.livre("achats")[1:], [["Total", "", "", "0"] + ["0,00"] * 6 + [""]])
        self.assertEqual(self.livre()[1:], [["Total", "", "", "0"] + ["0,00"] * 7])
        self.assertEqual(crm_export.annees(stock.liste(self.base, MOI)), [])

    def test_une_autre_personne_n_est_jamais_dedans(self):
        stock.sauver(self.base, MOI + 1, self.fiche | {"statut": "Vendu", "vente": 200})
        self.assertEqual(len(self.livre()), 2)

    def test_31_decembre_23_h_59(self):
        ident = self.vendre()
        self.dater(ident, "achete_le", ANNEE - 1, 11, 3)
        self.dater(ident, "vendu_le", ANNEE - 1, 12, 31, 23, 59, 59)
        self.assertEqual(self.livre(annee=ANNEE - 1)[1][0], f"31/12/{ANNEE - 1}")
        self.assertEqual(len(self.livre()), 2)
        self.dater(ident, "vendu_le", ANNEE, 1, 1)
        self.assertEqual(self.livre()[1][0], f"01/01/{ANNEE}")
        self.assertEqual(len(self.livre("achats", ANNEE - 1)), 3)
        self.assertEqual(crm_export.annees(stock.liste(self.base, MOI)), [ANNEE, ANNEE - 1])

    def test_formules_accents_et_vie_privee(self):
        self.vendre(modele='=HYPERLINK("http://x";"é")', acheteur="ACHETEUR", vendeur="VENDEUR", contact="CONTACT", note="NOTE")
        self.vendre(modele="+33 6", stockage="128")
        self.vendre(modele="Écran\nfêlé ; « propre »")
        for sens in ("ventes", "achats"):
            articles = {x[1] for x in self.livre(sens)}
            self.assertIn('\'=HYPERLINK("http://x";"é")', articles)
            self.assertIn("'+33 6", articles)
            self.assertIn("Écran fêlé ; « propre »", articles)
            texte = crm_export.livre(self.base, MOI, sens, ANNEE)
            self.assertFalse([x for x in ("ACHETEUR", "VENDEUR", "CONTACT", "NOTE") if x in texte])

    def test_depenses_generales_deduites(self):
        self.vendre()
        crm_depenses.ajouter(self.base, MOI, {"motif": "Colle", "montant": "6,50", "jour": f"{ANNEE}-01-02"})
        crm_depenses.ajouter(self.base, MOI, {"motif": "Loupe", "montant": "9", "jour": f"{ANNEE - 1}-01-02"})
        jetee = crm_depenses.ajouter(self.base, MOI, {"motif": "Erreur", "montant": "99", "jour": f"{ANNEE}-01-02"})
        crm_depenses.basculer(self.base, MOI, jetee, False)
        lignes = self.livre()
        self.assertEqual((lignes[-2][0], lignes[-2][-1]), ("Dépenses générales", "-6,50"))
        self.assertEqual((lignes[-1][0], lignes[-1][-1]), ("Bénéfice net", "43,50"))

    def test_parties_au_hasard(self):
        """Achats, ventes Discord ou CRM, parts de lot, retours, annulations : CRM, livre et bilan au même centime."""
        refus = 0
        for graine in range(5):
            h = random.Random(graine)
            moi = 100 + graine
            for _ in range(40):
                fiches, geste = stock.liste(self.base, moi), h.choice("ccllvvvppprsst")
                f = h.choice(fiches) if fiches else None
                somme = h.randrange(1000, 30000) / 100
                try:
                    if geste == "c":
                        stock.sauver(self.base, moi, self.fiche | {"statut": "À vendre", "achat": somme, "taux": 12.3})
                    elif geste == "l":
                        self.base.ajouter_achat(moi, "Lot", somme, somme / 7, quantite=h.randrange(1, 6))
                    elif geste == "t":
                        expert.regler(self.base, {"taux": h.choice((0, 12.3))})
                    elif f and geste == "v":
                        stock.sauver(self.base, moi, f | {"statut": "Vendu", "vente": somme})
                    elif f and geste == "r":
                        stock.sauver(self.base, moi, f | {"statut": "À vendre", "retour": True})
                    elif fiches:
                        sid = h.choice(self.base.suivi(moi))["id"]
                        if geste == "p":
                            self.base.vendre(moi, sid, somme, h.choice((0, 2.5)), h.choice((None, 1, 2)))
                        else:
                            self.base.supprimer_suivi(moi, sid)
                except ValueError:
                    refus += 1
                fiches, bilan = stock.liste(self.base, moi), self.base.bilan(moi)
                realise = sum(expert.montant(abs(x)) * (1 if x >= 0 else -1) for x in (f["calcul"].get("realise", 0) for f in fiches))
                self.assertEqual(realise, round(bilan["benefice"] * 100), (graine, geste))
                investi = sum(round((f["achat"] + f["port"] + f["protection"] + f["pieces"]) * 100) for f in fiches if f["statut"] != "Vendu")
                self.assertEqual(investi, round(bilan["investi_stock"] * 100), (graine, geste))
            if bilan["vendus"]:
                total = list(csv.reader(io.StringIO(crm_export.ventes(self.base, moi, ANNEE)), delimiter=";"))[-1]
                self.assertEqual(nombre(total[10]), realise)
        self.assertLess(refus, 120)

    def test_livre_inconnu(self):
        for sens, annee in (("autre", 2026), ("ventes", "1999"), ("ventes", "2026; DROP"), ("ventes", "")):
            with self.assertRaises(ValueError):
                crm_export.livre(self.base, MOI, sens, annee)


class Bouton(Navigateur):
    async def test_telecharger_depuis_l_onglet_ventes(self):
        p = self.page
        await self.ouvrir(2)
        self.assertEqual(await p.locator("#annee").count(), 0)  # rien à exporter
        stock.sauver(self.base, MOI, self.fiche | {"statut": "Vendu", "vente": 200, "protection": 5})
        await self.ouvrir(2)
        for sens in ("ventes", "achats"):
            async with p.expect_download() as attente:
                await p.click(f"[data-livre={sens}]")
            fichier = await attente.value
            self.assertEqual(fichier.suggested_filename, f"{sens}-{ANNEE}.csv")
            contenu = Path(await fichier.path()).read_text(encoding="utf-8")
            self.assertEqual(contenu.count("iPhone 13"), 1)


if __name__ == "__main__":
    import unittest

    unittest.main()
