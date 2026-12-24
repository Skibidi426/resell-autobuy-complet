"""Surveillance locale sans accès réseau."""

import json
import logging
import re
import sqlite3
import time
import tomllib
import unicodedata
from contextlib import closing, contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def cents(value):
    s = str(value).strip().replace(",", ".")
    if not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,2})?", s):
        raise ValueError("Montant invalide")
    a, _, b = s.partition(".")
    return int(a) * 100 + int(b.ljust(2, "0"))


def config():
    c = tomllib.loads((ROOT / "config.toml").read_text("utf-8-sig"))
    if (
        type(c["dry_run"]) is not bool
        or type(c["notifications"]) is not bool
        or not 0 < cents(c["plafond_euros"]) <= 5000
        or not 100 <= c["intervalle_ms"] <= 5000
        or not 1024 <= c["port"] <= 65535
        or not set(c["formats"]) <= {"DIMM", "SO-DIMM"}
        or not set(c["capacites"]) <= {16, 32}
    ):
        raise ValueError("Configuration invalide")
    # Extensions facultatives : salon autocop, point relais, alerte bancaire.
    if "autocop" in c and type(c["autocop"]) is not bool:
        raise ValueError("Configuration invalide")
    if "alerte_bancaire" in c and type(c["alerte_bancaire"]) is not bool:
        raise ValueError("Configuration invalide")
    if "point_relais" in c and (
        type(c["point_relais"]) is not list
        or any(type(x) is not str for x in c["point_relais"])
        or len(c["point_relais"]) > 20
        or any(not x.strip() or len(x) > 200 for x in c["point_relais"])
    ):
        raise ValueError("Configuration invalide")
    return c


def canonical(url):
    m = re.fullmatch(
        r"https://(?:www\.)?vinted\.fr/items/([1-9][0-9]{0,17})(?:-[\w%-]+)?/?(?:[?#].*)?",
        str(url),
    )
    if not m:
        raise ValueError("Lien Vinted France invalide")
    return "https://www.vinted.fr/items/" + m[1]


def clean(s):
    return (
        "".join(
            x
            for x in unicodedata.normalize("NFKD", s.lower())
            if not unicodedata.combining(x)
        )
        .replace("×", "x")
        .replace(" ", " ")
    )


BAD = re.compile(
    r"\b(?:hs\b|h\.s|casse|defect|abim|panne|incomplet|pour pieces|a reparer|instable|erreur|"
    r"ne (?:s['’])?(?:fonctionne|marche|demarre|reconn|allume)|(?:fonctionne|marche)\w* (?:pas|plus|mal)|"
    r"non test|pas test|jamais test|non fonction|non reconnu|non detect|grille|plie|probleme|"
    r"untested|broken|faulty|not working|as is|en l.etat|vide|boite seule|emballage seul|sans ram|"
    r"(?:une?|1) (?:seule? |sur |/ ?)|pas de (?:barrette|ram|memoire)|(?:boite|emballage) uniquement|"
    r"uniquement (?:la boite|l.emballage)|dummy|factice|photo seule|adaptateur|dissipateur|"
    r"recherche|j.achete|reserve|vendu\b|a l.unite|par barrette|separement|prix unitaire|"
    r"carte (?:mere|graphique)|ssd\b|rtx|processeur|ordinateur complet|pc complet|pc gamer|"
    r"(?:lp|g)ddr|ddr[ -]?[1-4]|pc[1-4]\b|rdimm|ecc\b)"
)
KIT = re.compile(
    r"(?<!\d)(\d{1,3})\s*(?:x|\*|barrettes? de|modules? de)\s*(\d{1,3})\s*g[ob]\b"
)
REV = re.compile(r"(?<!\d)(\d{1,3})\s*g[ob]\s*[x*]\s*(\d{1,3})\b")


def analyse(d, cfg):
    if not isinstance(d, dict) or any(
        not isinstance(d.get(k), str) or not d[k].strip() or len(d[k]) > n
        for k, n in (("titre", 250), ("description", 5000))
    ):
        raise ValueError("Titre et description requis")
    item = dict(
        url=canonical(d.get("url")),
        titre=d["titre"].strip(),
        description=d["description"].strip(),
        prix=cents(d.get("prix")),
        disponible=d.get("disponible"),
        format="",
        go=0,
        motif="",
    )
    if type(item["disponible"]) is not bool:
        raise ValueError("Disponibilité requise")
    t = clean(item["titre"] + " " + item["description"])
    if not item["disponible"]:
        item["motif"] = "Indisponible"
    elif not 0 < item["prix"] <= cents(cfg["plafond_euros"]):
        item["motif"] = "Prix hors budget"
    elif not re.search(r"\bddr[ -]?5\b", t) or BAD.search(t):
        item["motif"] = "Type, état ou pertinence"
    else:
        mobile = bool(re.search(r"\bso[ -]?dimms?\b", t))
        desktop = bool(
            re.search(r"\bu?[ -]?dimms?\b", re.sub(r"\bso[ -]?dimms?\b", "", t))
        )
        fmt = ("SO-DIMM" if mobile else "DIMM") if mobile != desktop else ""
        kits = {(int(a), int(b)) for a, b in KIT.findall(t)}
        kits.update((int(b), int(a)) for a, b in REV.findall(t))
        rest = REV.sub(" ", KIT.sub(" ", t))
        sizes = {int(s) for s in re.findall(r"(?<!\d)(\d{1,5})\s*g[ob]\b", rest)}
        counts = {int(n) for n in re.findall(r"\b(\d+)\s*(?:barrettes?|modules?)\b", t)}
        if len(kits) == 1:
            count, unit = kits.pop()
            total = count * unit
            valid = (
                count in (1, 2, 4)
                and unit in (4, 8, 16, 32)
                and sizes <= {total}
                and counts <= {count}
            )
        else:
            valid = not kits and len(sizes) == 1 and counts <= {1}
            total = next(iter(sizes), 0)
        if re.search(r"\d\s*(?:g[ob])?\s*\+|\b\d+\s*[x*]\s*\d+|[x*]\s*[24]\b", rest):
            valid = False
        item.update(format=fmt, go=total if valid else 0)
        if fmt not in cfg["formats"]:
            item["motif"] = "Format absent, ambigu ou exclu"
        elif not valid or total not in cfg["capacites"]:
            item["motif"] = "Capacité ambiguë ou exclue"
    return item


@contextmanager
def database(root):
    root.mkdir(exist_ok=True, parents=True)
    with closing(sqlite3.connect(root / "ram.sqlite", timeout=5)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,url TEXT,data TEXT,ts REAL,ms REAL)"
        )
        db.execute("CREATE INDEX IF NOT EXISTS by_url ON events(url,id)")
        db.execute("CREATE INDEX IF NOT EXISTS by_time ON events(ts)")
        yield db


def ingest(root, d, cfg, start=None):
    start = start or time.perf_counter()
    x = analyse(d, cfg)
    if x["motif"] == "Prix hors budget" and cfg.get("autocop"):
        import pilote
        state = pilote.charger(root)
        if state.get("arme") and state.get("confirme") and "plafond_euros" in state:
            candidate = analyse(d, dict(cfg, plafond_euros=state["plafond_euros"]))
            if not candidate["motif"]:
                x["auto_eligible"] = candidate
    data = json.dumps(x, ensure_ascii=False)
    with database(root) as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute(
            "SELECT data FROM events WHERE url=? ORDER BY id DESC LIMIT 1", (x["url"],)
        ).fetchone()
        if old and old[0] == data:
            return False
        db.execute(
            "INSERT INTO events(url,data,ts,ms) VALUES(?,?,?,?)",
            (x["url"], data, time.time(), (time.perf_counter() - start) * 1000),
        )
    return True


def scan(root, cfg):
    inbox = root / "entree"
    inbox.mkdir(exist_ok=True, parents=True)
    for f in sorted(inbox.glob("*.json"), key=lambda p: p.name):
        if (root / "STOP").exists():
            break
        try:
            start = time.perf_counter()
            if f.stat().st_size > 65536:
                raise ValueError("Fichier trop grand")
            ingest(root, json.loads(f.read_text("utf-8-sig")), cfg, start)
            f.replace(f.with_suffix(".traite"))
        except (ValueError, RecursionError) as e:
            logging.warning("Import rejeté (%s)", type(e).__name__)
            f.replace(f.with_suffix(".erreur"))


def run(root, cfg):
    logging.basicConfig(
        filename=root / "erreurs.log",
        level=logging.WARNING,
        format="%(asctime)s %(message)s",
    )
    while not (root / "STOP").exists():
        try:
            scan(root, cfg)
        except (sqlite3.Error, OSError):
            logging.exception("Lecture du dossier interrompue")
        time.sleep(cfg["intervalle_ms"] / 1000)


if __name__ == "__main__":
    cfg = config()
    folder = ROOT / ("simulation" if cfg["dry_run"] else "local")
    folder.mkdir(exist_ok=True)
    try:
        run(folder, cfg)
    except KeyboardInterrupt:
        pass
