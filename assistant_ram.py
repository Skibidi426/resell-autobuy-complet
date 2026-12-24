"""Tableau local, supervision du Searcher et aide au contrôle."""

import json
import logging
import multiprocessing as mp
import os
import subprocess
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from searcher import (
    JOURNAL,
    ROOT,
    analyse,
    cents,
    config,
    database,
    plafond_livre_centimes,
    run,
)


def reevaluate(data, cfg):
    item = json.loads(data)
    if not cfg:
        return item
    amount = item["prix"]
    item["prix"] = f"{amount // 100}.{amount % 100:02d}"
    return analyse(item, cfg)


def check(root, cfg, d):
    with database(root) as db:
        row = db.execute(
            "SELECT id,data FROM events WHERE url=(SELECT url FROM events WHERE id=?) ORDER BY id DESC LIMIT 1",
            (int(d["id"]),),
        ).fetchone()
    if not row or row[0] != int(d["id"]):
        raise ValueError("Annonce modifiée, recharge la fiche.")
    old = reevaluate(row[1], cfg)
    current = analyse(dict(d, url=old["url"]), cfg)
    if old["motif"] or current["motif"]:
        raise ValueError(current["motif"] or old["motif"])
    if any(current[k] != old[k] for k in ("prix", "format", "go")):
        raise ValueError("Prix ou caractéristiques modifiés. Réimporte la fiche.")
    delivery, protection = cents(d["port"]), cents(d["protection"])
    total = current["prix"] + delivery + protection
    if total != cents(d["total"]):
        raise ValueError("Le total affiché ne correspond pas au calcul.")
    return dict(total=total, ok=total <= plafond_livre_centimes(cfg))


def history(root, before=0, cfg=None):
    with database(root) as db:
        rows = db.execute(
            """SELECT id,data,ts,ms,NOT EXISTS
          (SELECT 1 FROM events b WHERE b.url=a.url AND b.id>a.id)
          FROM events a WHERE id<? ORDER BY id DESC LIMIT 100""",
            (before or 2**63 - 1,),
        ).fetchall()
    return [
        dict(
            reevaluate(data, cfg) if latest else json.loads(data),
            id=i,
            ts=t,
            ms=round(ms, 2),
            latest=bool(latest),
        )
        for i, data, t, ms, latest in rows
    ]


def enqueue(root, data):
    folder = root / "entree"
    folder.mkdir(exist_ok=True, parents=True)
    file = folder / f"{time.time_ns()}-{uuid.uuid4().hex}.tmp"
    file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    file.rename(file.with_suffix(".json"))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, obj, code=200):
        html = isinstance(obj, bytes)
        body = obj if html else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header(
            "Content-Type",
            ("text/html" if html else "application/json") + "; charset=utf-8",
        )
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def dispatch(self):
        s = self.server
        if self.headers.get("Host") != s.origin[7:]:
            return self.reply({}, 403)
        if self.command == "GET":
            if self.path == "/":
                return self.reply((ROOT / "tableau.html").read_bytes())
            if self.path.startswith("/etat/"):
                before = int(self.path[6:])
                with database(s.root) as db:
                    version = (
                        db.execute("SELECT max(id) FROM events").fetchone()[0] or 0
                    )
                token = f"{s.instance}-{version}"
                if self.headers.get("X-Version") == token and not before:
                    rows = None
                else:
                    rows = history(s.root, before, s.cfg)
                    for row in rows:
                        row.pop("description", None)
                return self.reply(
                    dict(
                        rows=rows,
                        token=token,
                        dry=s.cfg["dry_run"],
                        notify=s.cfg["notifications"],
                        budget=plafond_livre_centimes(s.cfg),
                        alive=s.worker.is_alive(),
                        errors=sum(1 for _ in (s.root / "entree").glob("*.erreur")),
                    )
                )
            return self.reply({}, 404)
        if (
            self.headers.get("Origin") != s.origin
            or self.headers.get("Content-Type") != "application/json"
        ):
            return self.reply({}, 403)
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= 65536:
            return self.reply({}, 413)
        d = json.loads(self.rfile.read(size))
        if not isinstance(d, dict):
            raise ValueError()
        if self.path == "/stop":
            (s.root / "STOP").touch()
            return self.reply({"stop": True})
        if (s.root / "STOP").exists() or not s.worker.is_alive():
            return self.reply({"error": "Searcher arrêté"}, 503)
        if self.path == "/ajout":
            x = analyse(d, s.cfg)
            enqueue(
                s.root,
                dict(
                    url=x["url"],
                    titre=x["titre"],
                    description=x["description"],
                    prix=d["prix"],
                    disponible=x["disponible"],
                ),
            )
            return self.reply({"motif": x["motif"]})
        if self.path == "/controle":
            return self.reply(check(s.root, s.cfg, d))
        self.reply({}, 404)

    def do_GET(self):
        try:
            self.dispatch()
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError) as e:
            self.reply({"error": str(e)[:120] or "Valeurs incorrectes"}, 400)
        except (ConnectionError, TimeoutError):
            logging.warning("Client déconnecté")
        except Exception:
            logging.exception("Erreur locale")
            self.reply({"error": "Erreur interne, voir le journal"}, 500)

    do_POST = do_GET


class Serveur(ThreadingHTTPServer):
    # Sous Windows, SO_REUSEADDR laisserait deux tableaux écouter le même port.
    allow_reuse_address = os.name != "nt"


def serve(root, cfg, open_edge=True, ready=None):
    root.mkdir(exist_ok=True, parents=True)
    logging.basicConfig(filename=root / "erreurs.log", **JOURNAL)
    with Serveur(("127.0.0.1", cfg["port"]), Handler) as s:
        s.origin = f"http://127.0.0.1:{s.server_port}"
        s.instance = uuid.uuid4().hex
        s.root, s.cfg, s.timeout = root, cfg, 0.2
        stop = root / "STOP"
        stop.unlink(missing_ok=True)
        s.worker = mp.Process(target=run, args=(root, cfg))
        s.worker.start()
        if ready is not None:
            ready.set()
        try:
            print("Tableau", s.origin, "• Ctrl+C pour quitter", flush=True)
            if open_edge:
                edge = next(
                    (
                        Path(os.getenv(k, "."))
                        / "Microsoft/Edge/Application/msedge.exe"
                        for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")
                        if (
                            Path(os.getenv(k, "."))
                            / "Microsoft/Edge/Application/msedge.exe"
                        ).is_file()
                    ),
                    None,
                )
                if edge:
                    subprocess.Popen([str(edge), s.origin])
            while not stop.exists():
                s.handle_request()
        except KeyboardInterrupt:
            pass
        finally:
            stop.touch()
            s.worker.join(7)
            if s.worker.is_alive():
                s.worker.terminate()
                s.worker.join()


if __name__ == "__main__":
    cfg = config()
    serve(ROOT / ("simulation" if cfg["dry_run"] else "local"), cfg)
