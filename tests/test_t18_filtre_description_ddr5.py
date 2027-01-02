"""T18 : lecture de description DDR5, verrous autocop, prix nul, Réparation."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from diagnostic_iphone import POINTS, enregistrer_diagnostic
from reparation_crm import calculer_fiche, collecter_opportunites
from score_vendeur import autorise_achat_auto
from searcher import analyse, config, ingest
import regles_autocop as R

ROOT = Path(__file__).resolve().parents[1]
STATIC_JS = ROOT / "static" / "app.js"

VENDEUR_OK = dict(
    vendeur="alice_fiable",
    note_vendeur=4.9,
    avis_vendeur=80,
    nb_avis=80,
    nb_ventes=120,
    anciennete_jours=800,
)

CFG = dict(
    config(),
    dry_run=True,
    format_ram="any",
    plafond_euros="50.00",
    plafond_livre_euros="50.00",
)


def _ram(**kw):
    base = dict(
        url="https://www.vinted.fr/items/4242",
        titre="RAM DDR5 16 Go SO-DIMM",
        description="Fonctionne parfaitement",
        disponible=True,
        prix="40.00",
        **VENDEUR_OK,
    )
    base.update(kw)
    return base


def _points(**kw):
    data = {cle: True for cle in POINTS}
    data.update(kw)
    return data


class LectureDdr5Branchee(unittest.TestCase):
    def test_refus_ecrans_bleus_pin_tordu_et_non_funziona(self):
        for description in (
            "provoque des écrans bleus",
            "un pin est tordu",
            "non funziona",
        ):
            with self.subTest(description=description):
                item = analyse(_ram(description=description), CFG)
                self.assertTrue(item["motif"], item)
                self.assertIn("Panne ou piège lu dans la description", item["motif"])
                self.assertFalse(autorise_achat_auto(item))

    def test_comme_neuve_fonctionne_sans_probleme_passe(self):
        item = analyse(_ram(description="comme neuve, fonctionne sans problème"), CFG)
        self.assertEqual(item["motif"], "")
        self.assertFalse(item.get("doute_description"))
        self.assertTrue(autorise_achat_auto(item))

    def test_doute_alerte_sans_paiement_auto(self):
        item = analyse(_ram(description="voir les photos"), CFG)
        self.assertEqual(item["motif"], "")
        self.assertTrue(item.get("doute_description"))
        self.assertTrue(item.get("blocage_autocop"))
        self.assertIn("À vérifier avant de cliquer", item.get("raison_downgrade") or "")
        self.assertFalse(autorise_achat_auto(item))
        self.assertFalse(
            autorise_achat_auto(dict(VENDEUR_OK, titre="DDR5", doute_description=True))
        )

    def test_lire_en_erreur_fail_closed(self):
        with patch("lecture_description.lire", side_effect=RuntimeError("panne lecture")):
            item = analyse(_ram(), CFG)
        self.assertTrue(item["motif"])
        self.assertIn("illisible", item["motif"].lower())
        self.assertTrue(item.get("blocage_autocop"))
        self.assertTrue(item.get("doute_description"))
        self.assertFalse(autorise_achat_auto(item))


class ConservationRaisonDowngrade(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_enrichir_annonce_conserve_raison_deja_posee(self):
        deja = "À vérifier avant de cliquer : voir les photos"
        item = R.enrichir_annonce(
            self.root,
            dict(
                titre="RAM DDR5 16 Go SO-DIMM",
                description="voir les photos",
                prix=4000,
                raison_downgrade=deja,
            ),
        )
        self.assertEqual(item["raison_downgrade"], deja)
        self.assertEqual(item.get("alerte_vague"), deja)

        iphone = R.enrichir_annonce(
            self.root,
            dict(
                titre="iPhone 13 128 Go",
                description="Tout fonctionne, batterie 90 %. Roulé dessus par une voiture.",
                prix=18000,
                niche="iphone",
                raison_downgrade="À lire : « Roulé dessus par une voiture. »",
            ),
        )
        self.assertIn("À lire", iphone["raison_downgrade"])

    def test_ingest_conserve_raison_downgrade_doute_ddr5(self):
        ingest(self.root, _ram(description="voir les photos"), CFG)
        from searcher import database

        with database(self.root) as db:
            data = json.loads(db.execute("SELECT data FROM events").fetchone()[0])
        self.assertEqual(data["motif"], "")
        self.assertTrue(data.get("doute_description"))
        self.assertIn("À vérifier avant de cliquer", data.get("raison_downgrade") or "")


class PrixNulRefuse(unittest.TestCase):
    def test_prix_zero_refuse_sans_bonne_affaire_ni_autocop(self):
        for prix in ("0", "0.00", 0):
            with self.subTest(prix=prix):
                item = analyse(_ram(prix=prix), CFG)
                self.assertEqual(item["motif"], "Prix nul ou négatif")
                self.assertFalse(item.get("score_affaire"))
                self.assertIsNone(item.get("prix_par_go"))
                self.assertFalse(autorise_achat_auto(item) and not item["motif"])

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        ingest(root, _ram(prix="0"), dict(CFG, autocop=True))
        from searcher import database

        with database(root) as db:
            data = json.loads(db.execute("SELECT data FROM events").fetchone()[0])
        self.assertEqual(data["motif"], "Prix nul ou négatif")
        self.assertFalse(data.get("auto_eligible"))
        self.assertFalse(data.get("score_affaire"))


class ReparationsEtFiltreJs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_diagnostic_a_reprendre_sans_prix_achat_inconnu(self):
        connu = calculer_fiche(
            modele="iPhone 13",
            pannes=["face_id_hs"],
            prix_achat=120,
            prix_revente=310,
            frais_annexes=10,
            texte="Face ID HS",
            flags=[],
            taux_urssaf=0.0,
        )
        inconnu = calculer_fiche(
            modele="iPhone 13",
            pannes=["face_id_hs"],
            prix_achat=None,
            prix_revente=310,
            texte="Face ID HS",
            flags=[],
            taux_urssaf=0.0,
        )
        self.assertIsNone(inconnu["prix_achat_eur"])
        self.assertTrue(inconnu["prix_achat_inconnu"])
        self.assertIsNone(inconnu["benefice_net_eur"])
        self.assertIsNone(inconnu["euro_par_heure"])
        self.assertGreater(connu["benefice_net_eur"], 0)

        enregistrer_diagnostic(
            dict(
                id="diagiphone0001",
                modele="iPhone 13",
                imei="490154203237518",
                batterie_pct=95,
                etat_cosmetique="excellent",
                points=_points(face_id=False),
            ),
            root=self.root,
        )
        payload = collecter_opportunites(
            self.root, cfg={"taux_urssaf": 0.0}, query={"source": "stock"}
        )
        fiches = [f for f in payload["opportunites"] if f.get("prix_achat_inconnu")]
        self.assertTrue(fiches, payload["opportunites"])
        for fiche in fiches:
            self.assertIsNone(fiche["prix_achat_eur"])
            self.assertIsNone(fiche["benefice_net_eur"])
        connus = [
            float(f["benefice_net_eur"])
            for f in payload["opportunites"]
            if f.get("benefice_net_eur") is not None
        ]
        self.assertEqual(
            payload["kpis"]["benefice_net_cumule_eur"],
            round(sum(connus), 2),
        )
        faux_zero = calculer_fiche(
            modele="iPhone 13",
            pannes=["face_id_hs"],
            prix_achat=0,
            prix_revente=310,
            texte="Face ID HS",
            flags=[],
            taux_urssaf=0.0,
        )
        self.assertGreater(faux_zero["benefice_net_eur"], connu["benefice_net_eur"])
        self.assertNotEqual(fiches[0]["benefice_net_eur"], faux_zero["benefice_net_eur"])

    def test_filtre_js_reconnait_modele_sans_mot_iphone_dans_le_titre(self):
        node = shutil.which("node")
        self.assertTrue(node, "node est requis pour valider le filtre JS")
        js = STATIC_JS.read_text(encoding="utf-8")
        self.assertIn("function detecterModeleTelephone", js)
        self.assertIn("x.modele", js)
        script = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[1], 'utf8');
const debut = src.indexOf('function detecterModeleTelephone');
const fin = src.indexOf('function queryReparation');
if (debut < 0 || fin < 0) { console.error('fonctions introuvables'); process.exit(2); }
const sansAccent = s => String(s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
eval(src.slice(debut, fin));
const cas = [
  [{ titre: 'Écran cassé 128 Go', modele: 'iPhone 13', notes: 'écran cassé' }, true],
  [{ titre: 'Batterie HS', modele_iphone: 'iPhone 12', notes: 'batterie HS' }, true],
  [{ titre: 'i Phone 13 écran cassé', notes: 'écran cassé' }, true],
  [{ niche: 'iphone', titre: 'Téléphone cassé', notes: 'écran cassé' }, true],
  [{ titre: 'DDR5 16Go écran cassé', niche: 'ddr5' }, false],
  [{ titre: 'Chargeur USB cassé' }, false],
];
for (const [item, attendu] of cas) {
  const obtenu = estTelephoneAReparer(item);
  if (Boolean(obtenu) !== attendu) {
    console.error(JSON.stringify({ item, obtenu, attendu }));
    process.exit(3);
  }
}
"""
        proc = subprocess.run(
            [node, "-e", script, str(STATIC_JS)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)


if __name__ == "__main__":
    unittest.main()
