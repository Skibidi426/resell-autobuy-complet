"""Part du forfait ChatGPT déjà utilisée, lue par la voie officielle de codex (app-server, account/rateLimits/read). Ne consomme aucun message."""
import json
import subprocess
import sys
import threading
import time

import pont


def lire(limite_s: float = 40) -> dict:
    """{"ok", "pourcent", "fenetre_min", "retour", "semaine", "forfait"} ; ok=False si codex ne répond pas."""
    recu, pret = {}, threading.Event()
    p = subprocess.Popen([*pont._codex(), "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=pont._dossier_vide(),
                         creationflags=pont.CREATE_NO_WINDOW | pont.BELOW_NORMAL)

    def ecouter():
        for l in p.stdout:
            try:
                d = json.loads(l)
            except ValueError:
                continue
            if d.get("id") == 2:
                recu.update(d)
                pret.set()

    threading.Thread(target=ecouter, daemon=True).start()
    try:
        for m in ({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "atelier", "title": "Atelier", "version": "1"}}}, {"method": "initialized"},
                  {"id": 2, "method": "account/rateLimits/read"}):
            p.stdin.write(json.dumps({"jsonrpc": "2.0", **m}).encode() + b"\n")
            p.stdin.flush()
        pret.wait(limite_s)
    except OSError:
        pass
    finally:
        p.kill()
        p.wait(10)
    limites = (recu.get("result") or {}).get("rateLimits") or {}
    court = next((l for l in (limites.get("primary"), limites.get("secondary")) if l and l.get("windowDurationMins") == 300), None)
    long_ = next((l for l in (limites.get("primary"), limites.get("secondary")) if l and (l.get("windowDurationMins") or 0) > 1440), None)
    if not court:
        return {"ok": False}
    return {"ok": True, "pourcent": court["usedPercent"], "retour": (court.get("resetsAt") or 0) * 1000, "semaine": long_ and long_["usedPercent"]}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    t = time.time()
    print(json.dumps(lire(), ensure_ascii=False), round(time.time() - t, 1), "s")
