"""Verdict IA Grok (xAI CLI) pour les candidats iPhone. Ne declenche rien tout seul."""
from __future__ import annotations

import json
import unicodedata
import re
import sqlite3
import shutil
import subprocess
import time
from contextlib import closing
from pathlib import Path

GRADES = ("achète pas", "moyen", "pépite", "pépite 100%")
FICHIER = "ia_verdict.json"
DEFAUTS = {
    "ia_actif": True,
    "seuil_ia": 30.0,
    "achat_auto_pepite_100": True,
    "timeout_ia": 45,
}


def defauts():
    return dict(DEFAUTS)


def charger(root):
    cfg = defauts()
    chemin = Path(root) / FICHIER
    if chemin.exists():
        try:
            data = json.loads(chemin.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if isinstance(data, dict):
            for k in DEFAUTS:
                if k in data:
                    cfg[k] = data[k]
    cfg["ia_actif"] = bool(cfg["ia_actif"])
    cfg["achat_auto_pepite_100"] = bool(cfg["achat_auto_pepite_100"])
    cfg["seuil_ia"] = float(cfg["seuil_ia"])
    cfg["timeout_ia"] = max(5, int(cfg["timeout_ia"]))
    return cfg


def sauver(root, changements):
    cfg = charger(root)
    for k in DEFAUTS:
        if k in changements:
            cfg[k] = changements[k]
    if float(cfg["seuil_ia"]) < 0:
        raise ValueError("seuil_ia negatif")
    Path(root).mkdir(parents=True, exist_ok=True)
    (Path(root) / FICHIER).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return charger(root)


_ACCESSOIRE_IA = re.compile(
    r"halter|hoesje|protector|protectores|verpackung|originalkarton|karton|wallet|kartenhalter|"
    r"power ?bank|batterie|batteria|chargeur|cargador|caricatore|cavo|cabo|cable|coque|case|cover|"
    r"hulle|funda|verre|tempered|vitre|film|support|magsafe|connecteur|sacs?|pochettes?|smartwatch|"
    r"ecouteur|ecran|screen|dos blanc|pour iphone|for iphone|fur iphone|^(?:boite)\b|\bboite\b.*\bvide\b",
    re.I,
)


def _telephone(annonce, rent):
    if not annonce:
        return True
    titre = unicodedata.normalize("NFKD", str(annonce.get("titre") or ""))
    titre = "".join(ch for ch in titre if not unicodedata.combining(ch))
    if "iphone" not in titre.lower():
        return False
    if _ACCESSOIRE_IA.search(titre):
        return False
    prix = rent.get("prix")
    try:
        if prix is not None and float(prix) < 20:
            return False
    except (TypeError, ValueError):
        return False
    return True


def est_candidat(rent, cfg=None, annonce=None):
    cfg = cfg or defauts()
    if not cfg.get("ia_actif", True):
        return False
    if not isinstance(rent, dict):
        return False
    if rent.get("statut") == "confirmee":
        return False
    if rent.get("statut") == "rejet":
        motifs = " ".join(str(m) for m in (rent.get("motifs") or []))
        if "profit" not in motifs:
            return False
    profit = rent.get("profit")
    if profit is None:
        return False
    if float(profit) < float(cfg["seuil_ia"]):
        return False
    motifs = " ".join(str(m) for m in (rent.get("motifs") or []))
    if rent.get("suspect") or "annonce suspecte" in motifs:
        return False
    if ("modele" in rent and not rent.get("modele")) or ("stockage_go" in rent and rent.get("stockage_go") in (None, "", 0)):
        return False
    return _telephone(annonce, rent)


def cle(annonce):
    url = str((annonce or {}).get("url") or "").split("?")[0].rstrip("/")
    m = re.search(r"/items/(\d+)", url)
    if m:
        return "vinted:" + m.group(1)
    titre = re.sub(r"\W+", "", str((annonce or {}).get("titre") or "").lower())
    return f"t:{titre}|{(annonce or {}).get('prix')}"


def _db(root):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(root / "ia_verdicts.sqlite")
    db.execute("CREATE TABLE IF NOT EXISTS verdicts (cle TEXT PRIMARY KEY, grade TEXT, justification TEXT, erreur TEXT, ts REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS etat (k TEXT PRIMARY KEY, v TEXT)")
    return db


def lire_cache(root, annonce):
    with closing(_db(root)) as db:
        row = db.execute("SELECT grade, justification, erreur FROM verdicts WHERE cle=?", (cle(annonce),)).fetchone()
    if not row:
        return None
    return {"grade": row[0], "justification": row[1], "erreur": row[2], "cache": True}


def ecrire_cache(root, annonce, resultat):
    with closing(_db(root)) as db, db:
        db.execute(
            "INSERT OR REPLACE INTO verdicts VALUES (?,?,?,?,?)",
            (cle(annonce), resultat.get("grade"), resultat.get("justification"), resultat.get("erreur"), time.time()),
        )


def quota_bloque(root):
    with closing(_db(root)) as db:
        row = db.execute("SELECT v FROM etat WHERE k='quota_jusqua'").fetchone()
    if not row:
        return False
    try:
        return float(row[0]) > time.time()
    except ValueError:
        return False


def marquer_quota(root, secondes=1800):
    with closing(_db(root)) as db, db:
        db.execute("INSERT OR REPLACE INTO etat VALUES ('quota_jusqua', ?)", (str(time.time() + secondes),))


def parser(texte):
    if not texte:
        return None
    brut = str(texte).strip()
    m = re.search(r"\{.*\}", brut, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    grade = str(data.get("grade") or data.get("verdict") or "").strip().lower()
    grade = grade.replace("pepite", "pépite").replace("achete", "achète")
    grade = re.sub(r"\s+", " ", grade)
    if grade in ("pepite 100%", "pépite 100 %", "pepite 100 %"):
        grade = "pépite 100%"
    if grade not in GRADES:
        return None
    just = str(data.get("justification") or data.get("raison") or "").strip()[:400]
    return {"grade": grade, "justification": just}


def prompt(annonce, rent):
    return (
        "Tu es un expert en revente et reparation d'iPhone. "
        "Evalue cette annonce et reponds uniquement par un JSON strict "
        '{"grade":"...","justification":"..."} '
        "ou grade est exactement l'une de ces valeurs, de la moins bonne a la meilleure : "
        '"achète pas", "moyen", "pépite", "pépite 100%". '
        "pépite 100% signifie que tu es certain. Justification courte en francais.\n"
        f"Titre: {annonce.get('titre') or ''}\n"
        f"Description: {str(annonce.get('description') or '')[:1500]}\n"
        f"Prix demande: {rent.get('prix')}\n"
        f"Modele: {rent.get('modele')} {rent.get('stockage_go')} Go\n"
        f"Revente estimee: {rent.get('revente')}\n"
        f"Profit estime: {rent.get('profit')}\n"
        f"Pannes: {', '.join((rent.get('classification') or {}).get('pannes') or [])}\n"
    )


def _quota(texte):
    t = (texte or "").lower()
    return any(s in t for s in ("usage limit", "5-hour limit", "hit your", "quota", "rate limit", "limit reached", "exhausted", "429", "too many requests", "out of extra usage"))


def _chemin_grok():
    trouve = shutil.which("grok")
    if trouve:
        return Path(trouve)
    for nom in ("grok.exe", "grok"):
        candidat = Path.home() / ".grok" / "bin" / nom
        if candidat.exists():
            return candidat
    return Path.home() / ".grok" / "bin" / "grok.exe"


def _non_connecte(texte):
    t = (texte or "").lower()
    return any(s in t for s in ("not signed in", "not logged in", "grok login", "xai_api_key", "unauthorized", "authentication"))


def appeler_grok(prompt_txt, timeout):
    exe = _chemin_grok()
    cmd = [
        str(exe),
        "-p",
        prompt_txt,
        "--output-format",
        "plain",
        "--no-memory",
        "--no-subagents",
        "--disable-web-search",
        "--max-turns",
        "1",
    ]
    try:
        p = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"erreur": "timeout"}
    except OSError as exc:
        return {"erreur": f"grok indisponible: {exc}"}
    sortie = (p.stdout or "") + "\n" + (p.stderr or "")
    if _non_connecte(sortie):
        return {"erreur": "grok non connecte"}
    if _quota(sortie):
        return {"erreur": "quota"}
    parsed = parser(p.stdout or "")
    if not parsed:
        return {"erreur": "reponse illisible"}
    return parsed


# Alias de compatibilité pour les tests existants.
appeler_claude = appeler_grok


def evaluer_candidat(root, annonce, rent, appel=None):
    cfg = charger(root)
    if not est_candidat(rent, cfg, annonce):
        return None
    cache = lire_cache(root, annonce)
    if cache:
        return cache
    if quota_bloque(root):
        return {"grade": None, "justification": "", "erreur": "quota", "reporte": True}
    appel = appel or appeler_claude
    res = appel(prompt(annonce, rent), cfg["timeout_ia"])
    if res.get("erreur") == "quota":
        marquer_quota(root)
    err = str(res.get("erreur") or "")
    if err in ("quota", "timeout", "grok non connecte") or err.startswith(("grok indisponible", "claude indisponible")):
        return res
    ecrire_cache(root, annonce, res)
    return res


def action(resultat, cfg):
    if not resultat or resultat.get("erreur") or not resultat.get("grade"):
        return "aucune"
    grade = resultat["grade"]
    if grade == "pépite 100%" and cfg.get("achat_auto_pepite_100", True):
        return "achat_et_ping"
    if grade in ("pépite 100%", "pépite"):
        return "ping"
    return "journal"


def message(resultat, rent, annonce):
    grade = (resultat or {}).get("grade") or "indisponible"
    titre = {
        "pépite 100%": "🔥 Pépite 100%",
        "pépite": "🔥 Pépite",
    }.get(grade, "Verdict IA")
    lignes = [
        titre,
        f"{rent.get('modele') or 'modele ?'} · {rent.get('stockage_go') or '?'} Go",
        f"Prix demande : {rent.get('prix')}",
        f"Revente estimee : {rent.get('revente')}",
        f"Profit prevu : {rent.get('profit')}",
        f"ROI : {rent.get('roi')}",
        f"Prix max acceptable : {rent.get('prix_max')}",
        f"Score : {rent.get('score')}/100 · confiance {rent.get('confiance')}/100",
        f"Verdict IA : {grade}",
        f"Justification : {(resultat or {}).get('justification') or ''}",
        str((annonce or {}).get("url") or ""),
    ]
    return "\n".join(lignes)


def journal(root, limite=50):
    with closing(_db(root)) as db:
        rows = db.execute("SELECT cle, grade, justification, erreur, ts FROM verdicts ORDER BY ts DESC LIMIT ?", (limite,)).fetchall()
    return [{"cle": a, "grade": b, "justification": c, "erreur": d, "ts": e} for a, b, c, d, e in rows]
