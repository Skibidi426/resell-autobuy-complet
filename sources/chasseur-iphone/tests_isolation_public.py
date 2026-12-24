import threading
import unittest
from unittest.mock import patch
import vinted

class Isolation(unittest.TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "subprocess.Popen", "webbrowser.open",
                       "chrome_local.Chrome.ouvrir", "autocop.Achat.lancer"):
            self.enterContext(patch(target, side_effect=AssertionError(target)))
        self.enterContext(patch.object(vinted, "session_bloquee", threading.Event()))
        self.enterContext(patch.object(vinted, "_derniere_requete", 0))
        self.enterContext(patch.object(vinted, "PAUSE_MIN", 0))
        self.mock = self.enterContext(patch("urllib.request.urlopen"))
        page = self.mock.return_value.__enter__.return_value
        page.headers = {}
        page.read.return_value = b"test"

    def test_public(self):
        for url in (vinted.url_recherche("DDR5", 1), vinted.url_annonce(42)):
            self.assertEqual(vinted.telecharger(url), "test")
            req = self.mock.call_args.args[0]
            self.assertEqual(req.get_method(), "GET")
            self.assertEqual(req.host, "www.vinted.fr")
            self.assertIsNone(req.data)
            self.assertLessEqual({k.lower() for k,v in req.header_items()},
                {"accept","accept-language","accept-encoding","user-agent"})
        self.assertEqual(self.mock.call_count, 2)

    def test_stop(self):
        vinted.session_bloquee.set()
        with self.assertRaises(vinted.BlocageVinted):
            vinted._lire_page(vinted.url_annonce(42))
        self.mock.assert_not_called()
