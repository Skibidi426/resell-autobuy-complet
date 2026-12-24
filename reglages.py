"""Réglages live persistés hors secrets.

Les valeurs de `config.toml` restent la base. Un overlay `reglages.json`
(à côté du projet) enregistre uniquement les clés éditables depuis Discord.
Aucun jeton, cookie ou mot de passe n'est lu ni écrit ici.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FICHIER = ROOT / "reglages.json"
CLES = (
    "plafond_euros",
    "plafond_livre_euros",
    "budget_jour",
    "format_ram",
    "mots_exclus",
    "dry_run",
    "source_annonces",
)
SENSIBLES = {"dry_run", "source_annonces"}
FORMATS = {"any", "dimm", "sodimm"}
SOURCES = {"dossier", "vinted"}
SECRET = re.compile(
    r"token|secret|cookie|password|bearer|jeton|mot.?de.?passe|[\w-]{25,}",
    re.I,
)


def _chemin(fichier=None):
    return Path(fichier) if fichier is not None else FICHIER


def lire_overlay(fichier=None):
    chemin = _chemin(fichier)
    try:
        data = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: data[k] for k in CLES if k in data}


def fusionner(cfg, overlay=None, fichier=None):
    """Applique l'overlay sur une copie de cfg. N'ajoute aucune clé secrète."""
    out = dict(cfg)
    extra = lire_overlay(fichier) if overlay is None else dict(overlay)
    for cle in CLES:
        if cle in extra:
            out[cle] = extra[cle]
    out.setdefault("budget_jour", out.get("budget_jour", "50.00"))
    out.setdefault("mots_exclus", list(out.get("mots_exclus") or []))
    out.setdefault("plafond_livre_euros", out.get("plafond_euros"))
    out.setdefault("format_ram", "any")
    out.setdefault("source_annonces", "dossier")
    return out


def _cents(value):
    s = str(value).strip().replace(",", ".")
    if not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,2})?", s):
        raise ValueError("Montant invalide")
    a, _, b = s.partition(".")
    return int(a) * 100 + int(b.ljust(2, "0"))


def _montant(valeur, maximum=5000):
    texte = str(valeur).strip().removesuffix("€").strip().replace(",", ".")
    n = _cents(texte)
    if not 0 < n <= maximum:
        raise ValueError("Montant hors bornes")
    return f"{n // 100}.{n % 100:02d}"


def _mots(valeur):
    if isinstance(valeur, str):
        brut = [p.strip() for p in re.split(r"[,;\n]", valeur) if p.strip()]
    elif isinstance(valeur, (list, tuple)):
        brut = [str(p).strip() for p in valeur if str(p).strip()]
    else:
        raise ValueError("Liste de mots invalide")
    propres = []
    for mot in brut:
        if SECRET.search(mot) or len(mot) < 2 or len(mot) > 40:
            raise ValueError("Mot exclu invalide ou sensible")
        if mot.lower() not in {m.lower() for m in propres}:
            propres.append(mot)
    if len(propres) > 40:
        raise ValueError("Trop de mots exclus")
    return propres


def valider(mises_a_jour):
    if not isinstance(mises_a_jour, dict) or not mises_a_jour:
        raise ValueError("Aucun réglage")
    inconnu = set(mises_a_jour) - set(CLES)
    if inconnu:
        raise ValueError("Clé non autorisée")
    out = {}
    if "plafond_euros" in mises_a_jour:
        out["plafond_euros"] = _montant(mises_a_jour["plafond_euros"], 5000)
    if "plafond_livre_euros" in mises_a_jour:
        out["plafond_livre_euros"] = _montant(mises_a_jour["plafond_livre_euros"], 5000)
    if "budget_jour" in mises_a_jour:
        out["budget_jour"] = _montant(mises_a_jour["budget_jour"], 500000)
    if "format_ram" in mises_a_jour:
        brut = str(mises_a_jour["format_ram"]).strip().lower().replace("-", "")
        if brut in ("sodimm", "so dimm"):
            brut = "sodimm"
        if brut not in FORMATS:
            raise ValueError("format_ram doit être any, dimm ou sodimm")
        out["format_ram"] = brut
    if "mots_exclus" in mises_a_jour:
        out["mots_exclus"] = _mots(mises_a_jour["mots_exclus"])
    if "dry_run" in mises_a_jour:
        v = mises_a_jour["dry_run"]
        if isinstance(v, str):
            t = v.strip().lower()
            if t in ("1", "true", "oui", "simulation"):
                v = True
            elif t in ("0", "false", "non", "live", "reel", "réel"):
                v = False
        if type(v) is not bool:
            raise ValueError("dry_run doit être vrai ou faux")
        out["dry_run"] = v
    if "source_annonces" in mises_a_jour:
        src = str(mises_a_jour["source_annonces"]).strip().lower()
        if src not in SOURCES:
            raise ValueError("source_annonces doit être dossier ou vinted")
        out["source_annonces"] = src
    if "plafond_euros" in out and "plafond_livre_euros" in out:
        if _cents(out["plafond_euros"]) > _cents(out["plafond_livre_euros"]):
            raise ValueError("Le plafond livré doit couvrir le prix article")
    return out


def enregistrer(mises_a_jour, fichier=None, cfg=None):
    """Persiste l'overlay. Refuse toute clé hors liste blanche."""
    propres = valider(mises_a_jour)
    if cfg is None:
        try:
            from searcher import config as charger

            cfg = charger()
        except (OSError, ValueError):
            cfg = {
                "plafond_euros": "50.00",
                "plafond_livre_euros": "50.00",
                "budget_jour": "50.00",
            }
    actuel = fusionner(cfg, lire_overlay(fichier), fichier=fichier)
    actuel.update(propres)
    if _cents(actuel.get("plafond_euros", "50")) > _cents(
        actuel.get("plafond_livre_euros", actuel.get("plafond_euros", "50"))
    ):
        raise ValueError("Le plafond livré doit couvrir le prix article")
    overlay = lire_overlay(fichier)
    overlay.update(propres)
    chemin = _chemin(fichier)
    tmp = chemin.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(overlay, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(chemin)
    return overlay


def sensible(mises_a_jour):
    cles = set(mises_a_jour)
    if "dry_run" in cles and mises_a_jour.get("dry_run") is False:
        return True
    if str(mises_a_jour.get("source_annonces", "")).strip().lower() == "vinted":
        return True
    return bool(cles & SENSIBLES and (
        mises_a_jour.get("dry_run") is False
        or str(mises_a_jour.get("source_annonces", "")).lower() == "vinted"
    ))


def pause_active(root):
    return (Path(root) / "PAUSE").exists()


def pauser(root):
    Path(root).mkdir(parents=True, exist_ok=True)
    (Path(root) / "PAUSE").touch()


def reprendre(root):
    (Path(root) / "PAUSE").unlink(missing_ok=True)


def noter_alerte(root, texte):
    chemin = Path(root) / "alertes.json"
    try:
        data = json.loads(chemin.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            data = []
    except (OSError, ValueError, json.JSONDecodeError):
        data = []
    ligne = " ".join(str(texte).split())[:240]
    data.append(ligne)
    chemin.write_text(json.dumps(data[-20:], ensure_ascii=False), encoding="utf-8")
    return data[-20:]


def dernieres_alertes(root, n=5):
    chemin = Path(root) / "alertes.json"
    try:
        data = json.loads(chemin.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [str(x) for x in data[-n:]]
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    return []


def budget_restant_centimes(root, cfg):
    import pilote

    etat = pilote.charger(root)
    budget = cfg.get("budget_jour", etat.get("budget_euros", 50))
    try:
        total = _cents(budget)
    except (ValueError, TypeError):
        total = pilote.budget_centimes(etat)
    try:
        from achat import Achat

        depense = Achat(root, cfg, None).depense_journaliere()
    except Exception:
        depense = 0
    if depense is None:
        return None
    return max(0, total - depense)


def resume(root, cfg):
    etat_pause = pause_active(root) or (Path(root) / "STOP").exists()
    reste = budget_restant_centimes(root, cfg)
    reste_txt = "inconnu" if reste is None else f"{reste / 100:.2f} €"
    mots = cfg.get("mots_exclus") or []
    alertes = dernieres_alertes(root)
    latence_txt = "aucune"
    try:
        from searcher import database

        with database(root) as db:
            row = db.execute(
                "SELECT detection_ms, checkout_ms, total_ms FROM latences "
                "ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if row:
            latence_txt = (
                f"détection {row[0]:.0f} ms · checkout {row[1]:.0f} ms · "
                f"total {row[2]:.0f} ms"
            )
    except Exception:
        pass
    lignes = [
        f"**{'Pause' if etat_pause else 'En cours'}** · "
        f"{'Simulation' if cfg.get('dry_run', True) else 'ACHATS RÉELS'}",
        f"Source · `{cfg.get('source_annonces', 'dossier')}`",
        f"Plafond article · {cfg.get('plafond_euros')} € · "
        f"Plafond livré · {cfg.get('plafond_livre_euros', cfg.get('plafond_euros'))} €",
        f"Budget jour restant · {reste_txt} / {cfg.get('budget_jour', '50.00')} €",
        f"Format RAM · `{str(cfg.get('format_ram', 'any')).strip().lower()}`",
        "Mots exclus · " + (", ".join(mots) if mots else "aucun"),
        "Dernière latence · " + latence_txt,
        "Dernières alertes · " + (" | ".join(alertes) if alertes else "aucune"),
    ]
    return "\n".join(lignes)
