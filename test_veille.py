import multiprocessing as mp
import socket
import statistics
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from assistant_ram import check, enqueue, history, serve
from searcher import analyse, cents, config, ingest, scan

ITEM = dict(
    url="https://www.vinted.fr/items/123456789-test?x=1",
    titre="DDR5 2x8 Go DIMM",
    description="Kit testé et fonctionnel",
    disponible=True,
    prix="44",
)
C = dict(
    config(),
    dry_run=True,
    formats=["DIMM", "SO-DIMM"],
    capacites=[16, 32],
    plafond_euros="50",
    intervalle_ms=250,
    notifications=False,
)


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_formats(self):
        for title, go in [
            ("DDR5 16Go DIMM", 16),
            ("DDR-5 32 GB SO-DIMM", 32),
            ("DDR5 32 Go (2 × 16 Go) UDIMM", 32),
            ("DDR5 8GB x 2 sodimm", 16),
            ("DDR5 4x8 Go DIMM", 32),
            ("DDR5 2 barrettes de 8 Go DIMM", 16),
            ("DDR5 16Go", 16),
            ("Barrette RAM DDR5 16 Go", 16),
        ]:
            with self.subTest(title=title):
                x = analyse(dict(ITEM, titre=title, prix="50,00"), C)
                self.assertEqual((x["motif"], x["go"]), ("", go))
        for c in [dict(C, formats=["SO-DIMM"]), dict(C, capacites=[32])]:
            self.assertTrue(analyse(ITEM, c)["motif"])

    def test_rejets(self):
        for title in [
            "DDR4 16Go DIMM",
            "DDR5 64Go DIMM",
            "GDDR5 16Go DIMM",
            "DDR5 2x8Go 32Go DIMM",
            "DDR5 16Go DIMM SO-DIMM",
            "DDR5 16Go + 8Go DIMM",
            "DDR5 2x32Go DIMM",
            "DDR5 1x16Go et 2x16Go DIMM",
        ]:
            with self.subTest(title=title):
                self.assertTrue(analyse(dict(ITEM, titre=title), C)["motif"])
        for desc in [
            "HS",
            "boîte vide",
            "non testées",
            "cassée",
            "ne fonctionne plus",
            "vendu séparément",
            "carte mère",
            "recherche",
            "prix par barrette",
            "défectueux",
            "emballage seul",
            "PC gamer",
            "une sur deux fonctionne",
            "pas de RAM",
            "boîte uniquement",
            "pour pièces",
            "en panne",
        ]:
            with self.subTest(desc=desc):
                self.assertTrue(analyse(dict(ITEM, description=desc), C)["motif"])
        for x in [dict(prix="50.01"), dict(disponible=False), dict(prix=0)]:
            self.assertTrue(analyse(dict(ITEM, **x), C)["motif"])

    def test_entrees(self):
        for bad in ["-3", True, "nan", "5.002", "1e1", None]:
            with self.assertRaises(ValueError):
                cents(bad)
        for x in [
            dict(url="https://www.vinted.fr.invalid/items/123"),
            dict(disponible="true"),
            dict(description=""),
            dict(titre=None),
        ]:
            with self.assertRaises(ValueError):
                analyse(dict(ITEM, **x), C)

    def test_doublons(self):
        with ThreadPoolExecutor(5) as pool:
            self.assertEqual(
                sum(pool.map(lambda _: ingest(self.root, ITEM, C), range(12))), 1
            )
        self.assertFalse(
            ingest(self.root, dict(ITEM, url="https://vinted.fr/items/123456789"), C)
        )
        ingest(self.root, dict(ITEM, disponible=False), C)
        self.assertEqual([x["latest"] for x in history(self.root)], [True, False])

    def test_controle(self):
        ingest(self.root, ITEM, C)
        self.assertTrue(
            history(self.root, cfg=dict(C, formats=["SO-DIMM"]))[0]["motif"]
        )
        d = dict(ITEM, id=1, port="4.50", protection="1,50", total="50")
        self.assertTrue(check(self.root, C, d)["ok"])
        self.assertFalse(check(self.root, C, dict(d, port="4.51", total="50.01"))["ok"])
        for change in [
            dict(total="49"),
            dict(disponible=False),
            dict(prix=41),
            dict(titre="DDR5 32Go DIMM"),
            dict(port=""),
        ]:
            with self.assertRaises(ValueError):
                check(self.root, C, dict(d, **change))
        ingest(self.root, dict(ITEM, prix=45), C)
        with self.assertRaises(ValueError):
            check(self.root, C, d)

    def test_fichiers(self):
        enqueue(self.root, ITEM)
        f = self.root / "entree" / "0.json"
        f.write_text("{")
        with self.assertLogs(level="WARNING"):
            scan(self.root, C)
        self.assertTrue(f.with_suffix(".erreur").exists())
        self.assertEqual(len(history(self.root)), 1)

    def test_perf(self):
        times = []
        for i in range(100):
            start = time.perf_counter()
            ingest(self.root, dict(ITEM, url=f"https://vinted.fr/items/{1000 + i}"), C)
            times.append(1000 * (time.perf_counter() - start))
        print(
            "100 écritures SQLite incluses, médiane %.2f ms, p95 %.2f ms"
            % (statistics.median(times), sorted(times)[94])
        )

    def test_edge(self):
        self.browser_scenario(True)

    def test_edge_assistance(self):
        self.browser_scenario(False)

    def browser_scenario(self, dry):
        from playwright.sync_api import expect, sync_playwright

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        proc = mp.Process(
            target=serve, args=(self.root, dict(C, port=port, dry_run=dry), False)
        )
        proc.start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel="msedge", headless=True)
                page = browser.new_page()
                page.set_default_timeout(6000)
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.route(
                    "**/*",
                    lambda r: (
                        r.continue_()
                        if r.request.url.startswith(origin + "/")
                        else r.abort()
                    ),
                )
                page.route(
                    origin + "/api/systeme/ci",
                    lambda r: r.fulfill(json={"etat": "rouge", "url": "https://example.invalid/ci"}),
                )
                page.goto(origin, timeout=45000)
                page.locator(".flux-raw-details > summary").click(timeout=45000)
                page.get_by_text("Searcher local actif", exact=False).wait_for(timeout=45000)
                page.get_by_role("link", name="Voir sur GitHub").wait_for(timeout=45000)
                t = time.perf_counter()
                if dry:
                    page.click("#demo")
                else:
                    enqueue(self.root, ITEM)
                page.wait_for_selector("#list article")
                print(
                    "Import → affichage Edge %.0f ms"
                    % ((time.perf_counter() - t) * 1000)
                )
                # La bannière CI a son propre lien, hors des cartes de la veille.
                liens = page.locator('#list article a[href^="http"]')
                expect(liens).to_have_count(0 if dry else 1)
                if not dry:
                    self.assertEqual(
                        liens.get_attribute("href"),
                        "https://www.vinted.fr/items/123456789",
                    )
                    self.assertEqual(
                        liens.get_attribute("target"), "_blank"
                    )
                page.locator("#toast").get_by_text("nouvelle", exact=False).wait_for()
                page.click("#list article button")
                for k, v in dict(
                    titre=ITEM["titre"],
                    description=ITEM["description"],
                    prix="44",
                    port="4",
                    protection="2",
                    total="50",
                ).items():
                    page.fill(f"#verify [name={k}]", v)
                page.check("#verify [name=disponible]")
                page.click("#verify button")
                page.get_by_text(
                    "Simulation validée" if dry else "Dans le budget", exact=False
                ).wait_for()
                page.click("#close")
                page.context.set_offline(True)
                page.get_by_text("reconnexion automatique", exact=False).wait_for()
                page.context.set_offline(False)
                page.wait_for_selector("#list article")
                enqueue(self.root, dict(ITEM, disponible=False))
                page.wait_for_selector("#list article", state="detached")
                page.click("#hist")
                page.get_by_text("Indisponible", exact=False).wait_for()
                page.click("#stop")
                proc.join(5)
                self.assertEqual(proc.exitcode, 0)
                self.assertEqual(errors, [])
                browser.close()
        finally:
            (self.root / "STOP").touch()
            proc.join(8)
            if proc.is_alive():
                proc.terminate()
                proc.join()


if __name__ == "__main__":
    unittest.main(verbosity=2)
