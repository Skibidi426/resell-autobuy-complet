"""Pré-analyse de l'onglet Réparation : pas de pool de processus quand finir sur place est plus court."""
from __future__ import annotations

import unittest
from unittest import mock

import reparation_crm
from reparation_crm import _analyse_etat, _prechauffer_analyses, _texte_analyse, vider_cache_analyse


def _annonces(n=48):
    """Annonces iPhone sans ``red_flags`` stockés : toutes passent par l'analyse complète."""
    textes = (
        "Écran cassé, Face ID OK, iCloud débloqué, batterie 84%.",
        "Très bon état, batterie 91 %, aucun défaut.",
        "Bloqué iCloud, pour pièces.",
        "Vitre arrière fissurée, caméra floue, batterie 79%.",
    )
    return [
        dict(titre=f"iPhone 13 128 Go #{i}", description=textes[i % len(textes)], prix=14000 + i)
        for i in range(n)
    ]


def _cle(item):
    titre, description, prix = _texte_analyse(item)
    return (titre, description, float(prix or 0))


class PrechauffageSansPoolInutile(unittest.TestCase):
    def setUp(self):
        vider_cache_analyse()
        self.addCleanup(vider_cache_analyse)
        self.items = _annonces()
        # Référence : analyse directe, une annonce après l'autre.
        self.attendu = {_cle(item): _analyse_etat(item) for item in self.items}
        vider_cache_analyse()

    def test_volume_rapide_reste_dans_le_processus_et_donne_les_memes_resultats(self):
        with mock.patch.object(reparation_crm, "_BUDGET_SEQUENTIEL_S", 1e9), mock.patch.object(
            reparation_crm.os, "cpu_count", return_value=4
        ), mock.patch("concurrent.futures.ProcessPoolExecutor") as pool:
            _prechauffer_analyses(self.items)
        pool.assert_not_called()
        self.assertEqual(len(reparation_crm._CACHE_ANALYSE), len(self.attendu))
        for cle, slim in self.attendu.items():
            self.assertEqual(reparation_crm._CACHE_ANALYSE.get(cle), slim, cle)

    def test_volume_lent_garde_le_pool(self):
        with mock.patch.object(reparation_crm, "_BUDGET_SEQUENTIEL_S", 0.0), mock.patch.object(
            reparation_crm.os, "cpu_count", return_value=4
        ), mock.patch("concurrent.futures.ProcessPoolExecutor", side_effect=RuntimeError("pool")) as pool:
            _prechauffer_analyses(self.items)
        pool.assert_called_once_with(max_workers=4)
        # Les deux lots d'étalonnage sont déjà au cache, identiques à l'analyse directe.
        self.assertEqual(len(reparation_crm._CACHE_ANALYSE), 16)
        for cle, slim in reparation_crm._CACHE_ANALYSE.items():
            self.assertEqual(slim, self.attendu[cle], cle)

    def test_lots_restants_distribues_une_seule_fois(self):
        from concurrent.futures import Future

        def simuler_enfant(fonction, lot):
            resultat = Future()
            with mock.patch.object(reparation_crm, "_CACHE_ANALYSE", {}):
                resultat.set_result(fonction(lot))
            return resultat

        with mock.patch.object(reparation_crm, "_BUDGET_SEQUENTIEL_S", 0.0), mock.patch.object(
            reparation_crm.os, "cpu_count", return_value=4
        ), mock.patch("concurrent.futures.ProcessPoolExecutor") as pool:
            envoi = pool.return_value.__enter__.return_value.submit
            envoi.side_effect = simuler_enfant
            _prechauffer_analyses(self.items)
        distribues = [item for appel in envoi.call_args_list for item in appel.args[1]]
        self.assertEqual(distribues, self.items[16:])
        self.assertEqual(reparation_crm._CACHE_ANALYSE, self.attendu)

    def test_petit_volume_inchange(self):
        with mock.patch("concurrent.futures.ProcessPoolExecutor") as pool:
            _prechauffer_analyses(self.items[:31])
        pool.assert_not_called()
        self.assertEqual(reparation_crm._CACHE_ANALYSE, {})

    def test_flags_stockes_toujours_reutilises(self):
        items = [dict(item, red_flags=["icloud"]) for item in self.items]
        with mock.patch("concurrent.futures.ProcessPoolExecutor") as pool:
            _prechauffer_analyses(items)
        pool.assert_not_called()
        self.assertEqual(reparation_crm._CACHE_ANALYSE, {})


if __name__ == "__main__":
    unittest.main()
