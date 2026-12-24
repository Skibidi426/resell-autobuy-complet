import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from service_panneaux import diffuser, dernier
from articles_autop import Articles, analyser, EXEMPLE
from searcher import config
from session_discord import reserver

class Service(unittest.IsolatedAsyncioTestCase):
    async def test_alertes(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            inbox=root/"entree"
            inbox.mkdir()
            cfg=dict(config(),dry_run=True,autocop=False)
            ch=SimpleNamespace(send=AsyncMock())
            panel=Articles(SimpleNamespace(root=root,owner=1),ch,lambda *_:True)
            panel.path.write_text(json.dumps(analyser(EXEMPLE)),encoding="utf-8")
            def envoyer(prix, desc):
                article=dict(titre="iPhone 14 Pro", description=desc, prix=prix, disponible=True,
                             url="https://www.vinted.fr/items/12345-test")
                (inbox/"article.json").write_text(json.dumps(article),encoding="utf-8")
            cursor=dernier(root)
            for price,desc,count in [
                ("201","parfait état",0),("199.99","parfait état",1),
                ("199.99","parfait état",1),("180","batterie à changer",1),
                ("179.99","batterie à changer",2)]:
                envoyer(price,desc)
                cursor=await diffuser(root,cfg,panel,cursor)
                self.assertEqual(ch.send.await_count,count)
                self.assertEqual(cursor,dernier(root))
            self.assertIn("https://www.vinted.fr/items/12345",ch.send.await_args.args[0])
            self.assertFalse((root/"autopilote.json").exists())
            await diffuser(root,cfg,panel,dernier(root))
            self.assertEqual(ch.send.await_count,2)

    def test_verrou(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d, patch('session_discord.ROOT',Path(d)):
            with reserver(Path(d)):
                with self.assertRaises(SystemExit):
                    reserver(Path(d))
            with reserver(Path(d)):
                pass

if __name__=="__main__":
    unittest.main()
