"""Réglages supplémentaires persistés dans config.toml sans toucher aux secrets."""
from __future__ import annotations

import json
import re
from pathlib import Path

CLES = {
    "leboncoin_actif": "bool",
    "leboncoin_intervalle_s": "int",
    "leboncoin_sonde_restreint_s": "int",
    "leboncoin_lent_min_s": "int",
    "leboncoin_lent_max_s": "int",
    "leboncoin_recherches_par_cycle": "int",
    "budget_jour": "montant",
    "antispam_max_par_minute": "int",
    "plateformes_autobuy": "texte",
    "canal_discord": "texte",
    "pilote_arme": "bool",
}


def _toml_path():
    return Path(__file__).resolve().parent / "config.toml"


def lire_extra(cfg=None):
    cfg = cfg or {}
    out = {}
    for cle in CLES:
        if cle in cfg:
            out[cle] = cfg[cle]
    out.setdefault("leboncoin_actif", False)
    out.setdefault("leboncoin_intervalle_s", 90)
    out.setdefault("leboncoin_sonde_restreint_s", 7200)
    out.setdefault("leboncoin_lent_min_s", 180)
    out.setdefault("leboncoin_lent_max_s", 300)
    out.setdefault("leboncoin_recherches_par_cycle", 0)
    out.setdefault("antispam_max_par_minute", 5)
    out.setdefault("plateformes_autobuy", "vinted")
    out.setdefault("canal_discord", "")
    return out


def _valider(cle, valeur):
    kind = CLES[cle]
    if kind == "bool":
        if not isinstance(valeur, bool):
            raise ValueError(f"{cle} doit être un booléen.")
        return "true" if valeur else "false"
    if kind == "int":
        if isinstance(valeur, bool) or not isinstance(valeur, int):
            raise ValueError(f"{cle} doit être un entier.")
        if cle == "leboncoin_intervalle_s" and not 60 <= valeur <= 600:
            raise ValueError("Cadence Leboncoin hors bornes (60 à 600 s).")
        if cle == "leboncoin_sonde_restreint_s" and not 1800 <= valeur <= 86400:
            raise ValueError("Sonde Leboncoin hors bornes (1800 à 86400 s).")
        if cle in ("leboncoin_lent_min_s", "leboncoin_lent_max_s") and not 180 <= valeur <= 3600:
            raise ValueError("Mode lent Leboncoin hors bornes (180 à 3600 s).")
        if cle == "leboncoin_recherches_par_cycle" and not 0 <= valeur <= 12:
            raise ValueError("Recherches Leboncoin par cycle hors bornes (0 à 12).")
        if cle == "antispam_max_par_minute" and not 0 <= valeur <= 60:
            raise ValueError("Anti-spam hors bornes (0 à 60).")
        return str(valeur)
    if kind == "montant":
        try:
            n = float(str(valeur).replace(",", "."))
        except (TypeError, ValueError):
            raise ValueError(f"{cle} invalide.")
        if not 0 < n <= 10000:  # refuse aussi nan et inf
            raise ValueError(f"{cle} hors bornes.")
        return f'"{n:.2f}"'
    texte = str(valeur).strip()
    if len(texte) > 80 or any(c in texte for c in "\n\r\""):
        raise ValueError(f"{cle} invalide.")
    if cle == "plateformes_autobuy" and texte.lower() not in ("vinted", "aucune"):
        raise ValueError("Seul Vinted peut être autorisé pour l'autobuy.")
    return json.dumps(texte, ensure_ascii=False)


def valider(mises, cfg=None):
    """Refuse tout le lot si une valeur est incorrecte, avant la première écriture."""
    for cle, valeur in mises.items():
        _valider(cle, valeur)
    if not {"leboncoin_lent_min_s", "leboncoin_lent_max_s"} & set(mises):
        return
    apres = {**lire_extra(cfg), **mises}
    if apres["leboncoin_lent_min_s"] > apres["leboncoin_lent_max_s"]:
        raise ValueError("Mode lent Leboncoin : le minimum dépasse le maximum.")


def ecrire_toml(mises, chemin=None):
    chemin = Path(chemin) if chemin else _toml_path()
    texte = chemin.read_text(encoding="utf-8")
    for cle, valeur in mises.items():
        if cle not in CLES or cle == "pilote_arme":
            if cle != "pilote_arme":
                raise ValueError("Clé non autorisée.")
            continue
        rendu = _valider(cle, valeur)
        motif = re.compile(rf"(?m)^{re.escape(cle)}\s*=.*$")
        if motif.search(texte):
            texte = motif.sub(f"{cle} = {rendu}", texte, count=1)
        else:
            if not texte.endswith("\n"):
                texte += "\n"
            texte += f"{cle} = {rendu}\n"
    chemin.write_text(texte, encoding="utf-8")
    return True
