"""Publication multi-comptes Vinted : comptes locaux, file échelonnée, mode sûr.

Chaque compte n'a qu'un alias, un profil Edge isolé, une niche, un quota
journalier, une pause min/max et un état. Aucun mot de passe, cookie ni
jeton n'est lu ni écrit. ``dry_run=True`` par défaut : la file est simulée
et journalisée, sans poster. Un signal captcha / vérification met le
compte en pause immédiatement ; aucun contournement n'est tenté.
"""
from __future__ import annotations

import json
import math
import random
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from fichiers import ecrire_json, lire_json

FICHIER_COMPTES = "comptes_vinted.json"
FICHIER_FILE = "file_publications.json"
JOURNAL_PUBLICATIONS = "journal_publications.jsonl"

ETATS = ("actif", "en_pause")
NICHES = ("ddr5", "iphone")
MODES_ASSIGNATION = ("round_robin", "niche")
STATUTS_FILE = (
    "en_attente",
    "en_cours",
    "simulee",
    "a_publier_manuellement",
    "publiee",
    "annulee",
    "bloquee",
)

ALIAS_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,47}$")
ID_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")

CLES_INTERDITES = frozenset(
    {
        "mot_de_passe",
        "motdepasse",
        "password",
        "passwd",
        "mdp",
        "cookie",
        "cookies",
        "token",
        "jeton",
        "secret",
        "session",
        "authorization",
        "auth",
        "csrf",
        "refresh_token",
        "access_token",
        "identifiant",
        "login",
        "email",
        "mail",
    }
)

SIGNAUX_VERIFICATION = (
    "captcha",
    "recaptcha",
    "hcaptcha",
    "verification",
    "vérification",
    "verifiez que vous etes humain",
    "vérifiez que vous êtes humain",
    "challenge",
    "2fa",
    "code de verification",
    "code de vérification",
    "confirmez votre identite",
    "confirmez votre identité",
)

VARIANTES_TITRE = (
    "",
    " — très bon état",
    " · envoi soigné",
    " (voir photos)",
    " — prêt à partir",
)

VARIANTES_DESCRIPTION = (
    "",
    " Envoi rapide et soigné.",
    " N'hésitez pas si vous avez une question.",
    " Article décrit fidèlement, photos réelles.",
    " Disponible, je réponds rapidement.",
)

PROFILS_RESERVES = (
    "edge-recherche",
    "microsoft/edge/user data",
    "microsoft\\edge\\user data",
    "resell-autobuy/edge",
    "resell-autobuy\\edge",
)

# Verrou anti-ban 5C : aucune publication Vinted réelle multi-comptes.
# Le compte principal d'achat ne doit jamais être exposé à un rythme de
# publication automatique. Mode simulation uniquement, jusqu'à nouveau feu vert.
PUBLICATION_MULTI_REELLE_AUTORISEE = False
MOTIF_PUBLICATION_SIMULATION = (
    "Publication réelle multi-comptes bloquée : mode simulation uniquement "
    "(anti-ban du compte principal)."
)


def publication_reelle_autorisee():
    """Toujours False tant que le verrou anti-ban multicompte est en place."""
    return bool(PUBLICATION_MULTI_REELLE_AUTORISEE)


def _racine(root: Any = None) -> Path:
    if root is not None:
        return Path(root)
    try:
        from searcher import ROOT, config

        cfg = config()
        return ROOT / ("simulation" if cfg.get("dry_run", True) else "local")
    except Exception:
        return Path(__file__).resolve().parent / "simulation"


def _maintenant(maintenant: Any = None) -> float:
    if maintenant is None:
        return time.time()
    if isinstance(maintenant, datetime):
        return maintenant.timestamp()
    return float(maintenant)


def _jour(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def _texte(valeur: Any, maxi: int = 180) -> str:
    return " ".join(str(valeur or "").split())[:maxi]


def _norm(texte: Any) -> str:
    return _texte(texte, 400).lower()


def _nombre(valeur: Any, defaut: float = 0.0) -> float:
    if valeur in (None, ""):
        return defaut
    try:
        n = float(str(valeur).strip().replace(",", ".").replace("€", ""))
    except (TypeError, ValueError):
        return defaut
    return n if math.isfinite(n) else defaut


def _entier(valeur: Any, defaut: int = 0) -> int:
    try:
        return int(valeur)
    except (TypeError, ValueError, OverflowError):
        return defaut


def _assurer_racine(root: Any = None) -> Path:
    base = _racine(root)
    base.mkdir(parents=True, exist_ok=True)
    return base


def _chemin_comptes(root: Any = None) -> Path:
    return _assurer_racine(root) / FICHIER_COMPTES


def _chemin_file(root: Any = None) -> Path:
    return _assurer_racine(root) / FICHIER_FILE


def _chemin_journal(root: Any = None) -> Path:
    return _assurer_racine(root) / JOURNAL_PUBLICATIONS


def _contient_secret(objet: Any, chemin: str = "") -> str:
    if isinstance(objet, dict):
        for cle, valeur in objet.items():
            nom = str(cle or "").strip().lower().replace("-", "_")
            if nom in CLES_INTERDITES or any(
                interdit in nom for interdit in ("password", "cookie", "token", "secret")
            ):
                return nom
            trouve = _contient_secret(valeur, nom)
            if trouve:
                return trouve
    elif isinstance(objet, (list, tuple)):
        for item in objet:
            trouve = _contient_secret(item, chemin)
            if trouve:
                return trouve
    return ""


def _refuser_secrets(objet: Any) -> None:
    trouve = _contient_secret(objet)
    if trouve:
        raise ValueError(
            "Secret interdit dans les comptes ou la file "
            f"({trouve}) : aucun mot de passe, cookie ni jeton n'est stocké."
        )


def _niche(valeur: Any) -> str:
    brut = _norm(valeur).replace(" ", "")
    if brut in ("ram", "ramddr5", "ddr", "ddr5", "memoire"):
        return "ddr5"
    if brut in ("iphone", "apple", "ios"):
        return "iphone"
    if brut in NICHES:
        return brut
    raise ValueError("Niche autorisée : ddr5 (RAM) ou iphone.")


def _etat(valeur: Any) -> str:
    brut = _norm(valeur).replace(" ", "_")
    if brut in ("actif", "active", "ok"):
        return "actif"
    if brut in ("en_pause", "pause", "paused"):
        return "en_pause"
    raise ValueError("État du compte : actif ou en_pause.")


def _alias(valeur: Any) -> str:
    alias = _texte(valeur, 48)
    if not ALIAS_OK.match(alias):
        raise ValueError("Alias de compte invalide.")
    return alias


def _id_article(valeur: Any) -> str:
    ident = _texte(valeur, 80)
    if not ident or not ID_OK.match(ident):
        raise ValueError("Identifiant d'article invalide.")
    return ident


def _resoudre_profil(root: Path, chemin: Any, alias: str) -> Path:
    brut = str(chemin or "").strip()
    if not brut:
        brut = str(Path("profils_edge") / alias)
    if "\x00" in brut or brut.startswith("~"):
        raise ValueError("Chemin de profil Edge invalide.")
    candidat = Path(brut)
    if not candidat.is_absolute():
        if any(part in {"..", ""} for part in candidat.parts):
            raise ValueError("Chemin de profil Edge invalide.")
        candidat = root / candidat
    try:
        resolu = candidat.expanduser().resolve()
    except OSError:
        resolu = candidat
    texte = str(resolu).lower()
    if any(reserve in texte for reserve in PROFILS_RESERVES):
        raise ValueError(
            "Le profil Edge du compte doit être distinct des profils "
            "Edge-Recherche, Edge personnel et du compte d'achat."
        )
    # Le dossier d'achat du projet se termine par Resell-Autobuy/Edge.
    if texte.rstrip("/\\").endswith("resell-autobuy/edge") or texte.rstrip("/\\").endswith(
        "resell-autobuy\\edge"
    ):
        raise ValueError(
            "Le compte personnel d'achat ne doit jamais servir à publier."
        )
    if resolu.name.lower() == "edge" and "profils_edge" not in texte:
        raise ValueError("Le profil Edge du compte doit être un dossier isolé dédié.")
    return resolu


def _compte_public(compte: dict[str, Any]) -> dict[str, Any]:
    return dict(
        alias=compte["alias"],
        profil_edge=compte["profil_edge"],
        niche=compte["niche"],
        quota_journalier_max=int(compte["quota_journalier_max"]),
        pause_min_minutes=int(compte["pause_min_minutes"]),
        pause_max_minutes=int(compte["pause_max_minutes"]),
        etat=compte["etat"],
        motif_pause=compte.get("motif_pause") or "",
    )


def _valider_compte(root: Path, data: dict[str, Any], existants: list[dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("Compte JSON attendu.")
    _refuser_secrets(data)
    alias = _alias(data.get("alias"))
    niche = _niche(data.get("niche") or data.get("niche_autorisee") or "ddr5")
    quota = _entier(data.get("quota_journalier_max", data.get("quota", 4)), 4)
    if quota < 1 or quota > 30:
        raise ValueError("Quota journalier max : entier entre 1 et 30.")
    pause_min = _entier(data.get("pause_min_minutes", data.get("pause_min", 20)), 20)
    pause_max = _entier(data.get("pause_max_minutes", data.get("pause_max", 50)), 50)
    if pause_min < 5 or pause_max > 240 or pause_min > pause_max:
        raise ValueError("Pause min/max : 5 à 240 minutes, min ≤ max.")
    etat = _etat(data.get("etat") or "actif")
    profil = _resoudre_profil(root, data.get("profil_edge") or data.get("profil"), alias)
    for autre in existants:
        if autre["alias"] == alias:
            continue
        try:
            autre_profil = Path(autre["profil_edge"]).expanduser().resolve()
        except OSError:
            autre_profil = Path(autre["profil_edge"])
        if autre_profil == profil:
            raise ValueError(
                f"Profil Edge déjà utilisé par le compte {autre['alias']} : "
                "chaque compte doit avoir un profil isolé distinct."
            )
    return dict(
        alias=alias,
        profil_edge=str(profil),
        niche=niche,
        quota_journalier_max=quota,
        pause_min_minutes=pause_min,
        pause_max_minutes=pause_max,
        etat=etat,
        motif_pause=_texte(data.get("motif_pause"), 160) if etat == "en_pause" else "",
    )


def _lire_comptes_brut(root: Any = None) -> list[dict[str, Any]]:
    chemin = _chemin_comptes(root)
    if not chemin.is_file():
        return []
    try:
        data = lire_json(chemin)
    except (OSError, ValueError, json.JSONDecodeError):
        return []
    if isinstance(data, dict):
        rows = data.get("comptes") or []
    else:
        rows = data
    if not isinstance(rows, list):
        return []
    comptes = []
    for item in rows:
        if isinstance(item, dict) and item.get("alias"):
            comptes.append(item)
    return comptes


def charger_comptes(root: Any = None) -> list[dict[str, Any]]:
    """Charge les comptes locaux. Fichier absent : liste vide. Aucun secret."""
    comptes = []
    for item in _lire_comptes_brut(root):
        try:
            _refuser_secrets(item)
            comptes.append(
                _compte_public(
                    dict(
                        alias=_alias(item.get("alias")),
                        profil_edge=str(item.get("profil_edge") or ""),
                        niche=_niche(item.get("niche") or "ddr5"),
                        quota_journalier_max=max(1, _entier(item.get("quota_journalier_max"), 4)),
                        pause_min_minutes=max(5, _entier(item.get("pause_min_minutes"), 20)),
                        pause_max_minutes=max(5, _entier(item.get("pause_max_minutes"), 50)),
                        etat=_etat(item.get("etat") or "actif"),
                        motif_pause=item.get("motif_pause") or "",
                    )
                )
            )
        except ValueError:
            continue
    return comptes


def definir_etat_compte(
    root: Any,
    alias: str,
    etat: str,
    motif: str = "",
) -> dict[str, Any]:
    """Active ou met en pause un compte de publication. Aucun secret."""
    base = _assurer_racine(root)
    alias = _alias(alias)
    etat = _etat(etat)
    comptes = _lire_comptes_brut(base)
    trouve = None
    for compte in comptes:
        if str(compte.get("alias")) == alias:
            compte["etat"] = etat
            compte["motif_pause"] = _texte(motif, 160) if etat == "en_pause" else ""
            trouve = compte
            break
    if trouve is None:
        raise ValueError("Compte introuvable.")
    _refuser_secrets(trouve)
    ecrire_json(_chemin_comptes(base), dict(comptes=comptes, mis_a_jour=time.time()), indent=2)
    return _compte_public(
        dict(
            alias=alias,
            profil_edge=str(trouve.get("profil_edge") or ""),
            niche=_niche(trouve.get("niche") or "ddr5"),
            quota_journalier_max=max(1, _entier(trouve.get("quota_journalier_max"), 4)),
            pause_min_minutes=max(5, _entier(trouve.get("pause_min_minutes"), 20)),
            pause_max_minutes=max(5, _entier(trouve.get("pause_max_minutes"), 50)),
            etat=etat,
            motif_pause=trouve.get("motif_pause") or "",
        )
    )


def enregistrer_compte(root: Any, compte: dict[str, Any]) -> dict[str, Any]:
    """Ajoute ou met à jour un compte. Refuse secrets et profils partagés."""
    base = _assurer_racine(root)
    existants = _lire_comptes_brut(base)
    propre = _valider_compte(base, compte or {}, existants)
    Path(propre["profil_edge"]).mkdir(parents=True, exist_ok=True)
    remplaces = [c for c in existants if str(c.get("alias")) != propre["alias"]]
    remplaces.append(propre)
    payload = dict(comptes=remplaces, mis_a_jour=time.time())
    _refuser_secrets(payload)
    ecrire_json(_chemin_comptes(base), payload, indent=2)
    return _compte_public(propre)


def _file_vide() -> dict[str, Any]:
    return dict(
        publications=[],
        round_robin=0,
        verrous={},
        dernieres_publications={},
        dry_run_defaut=True,
    )


def _charger_file(root: Any = None) -> dict[str, Any]:
    chemin = _chemin_file(root)
    if not chemin.is_file():
        return _file_vide()
    try:
        data = lire_json(chemin)
    except (OSError, ValueError, json.JSONDecodeError):
        return _file_vide()
    if not isinstance(data, dict):
        return _file_vide()
    _refuser_secrets(data)
    file = _file_vide()
    pubs = data.get("publications") or []
    file["publications"] = [p for p in pubs if isinstance(p, dict)]
    file["round_robin"] = _entier(data.get("round_robin"), 0)
    verrous = data.get("verrous") or {}
    file["verrous"] = verrous if isinstance(verrous, dict) else {}
    dernieres = data.get("dernieres_publications") or {}
    file["dernieres_publications"] = dernieres if isinstance(dernieres, dict) else {}
    file["dry_run_defaut"] = True
    return file


def _sauver_file(root: Any, file: dict[str, Any]) -> None:
    _refuser_secrets(file)
    ecrire_json(_chemin_file(root), file, indent=2)


def _journaliser(root: Any, ligne: dict[str, Any]) -> dict[str, Any]:
    _refuser_secrets(ligne)
    chemin = _chemin_journal(root)
    with chemin.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(ligne, ensure_ascii=False) + "\n")
    return ligne


def detecter_signal_verification(texte: Any) -> bool:
    """True si un texte évoque un captcha ou une vérification. Aucun contournement."""
    brut = _norm(texte)
    if not brut:
        return False
    return any(signal in brut for signal in SIGNAUX_VERIFICATION)


def signaler_verification(
    root: Any,
    alias: str,
    motif: str = "captcha",
    maintenant: Any = None,
) -> dict[str, Any]:
    """Met le compte en pause dès qu'un captcha ou une vérification apparaît."""
    base = _assurer_racine(root)
    alias = _alias(alias)
    comptes = _lire_comptes_brut(base)
    trouve = None
    for compte in comptes:
        if str(compte.get("alias")) == alias:
            compte["etat"] = "en_pause"
            compte["motif_pause"] = _texte(motif or "captcha", 160) or "captcha"
            trouve = compte
            break
    if trouve is None:
        raise ValueError("Compte introuvable.")
    ecrire_json(_chemin_comptes(base), dict(comptes=comptes, mis_a_jour=time.time()), indent=2)
    ts = _maintenant(maintenant)
    _journaliser(
        base,
        dict(
            type="pause_verification",
            alias=alias,
            motif=trouve["motif_pause"],
            horodatage=ts,
            contournement=False,
        ),
    )
    return _compte_public(
        dict(
            alias=alias,
            profil_edge=str(trouve.get("profil_edge") or ""),
            niche=_niche(trouve.get("niche") or "ddr5"),
            quota_journalier_max=max(1, _entier(trouve.get("quota_journalier_max"), 4)),
            pause_min_minutes=max(5, _entier(trouve.get("pause_min_minutes"), 20)),
            pause_max_minutes=max(5, _entier(trouve.get("pause_max_minutes"), 50)),
            etat="en_pause",
            motif_pause=trouve["motif_pause"],
        )
    )


def variantes_annonce(
    titre: Any,
    description: Any,
    alias: str,
    article_id: str,
) -> dict[str, str]:
    """Légères variantes naturelles pour éviter un doublon strict entre comptes."""
    titre_base = _texte(titre, 80) or "Article"
    desc_base = _texte(description, 800)
    graine = f"{alias}|{article_id}|{titre_base}"
    rng = random.Random(graine)
    suffixe_titre = rng.choice(VARIANTES_TITRE)
    suffixe_desc = rng.choice(VARIANTES_DESCRIPTION)
    titre_var = (titre_base + suffixe_titre).strip()
    if len(titre_var) > 100:
        titre_var = titre_var[:100].rstrip()
    if titre_var == titre_base and suffixe_titre == "":
        # Garantit une différence minimale sans dénaturer l'annonce.
        titre_var = (titre_base + " · envoi soigné")[:100]
    desc_var = (desc_base + suffixe_desc).strip()
    if desc_var == desc_base:
        desc_var = (desc_base + " Envoi rapide et soigné.").strip()
    return dict(titre=titre_var, description=desc_var)


def _publications_du_jour(file: dict[str, Any], alias: str, jour: str) -> int:
    n = 0
    for pub in file.get("publications") or []:
        if pub.get("alias") != alias:
            continue
        if pub.get("statut") in ("annulee", "bloquee"):
            continue
        ts = _nombre(pub.get("planifie_ts") or pub.get("horodatage"), 0.0)
        if ts and _jour(ts) == jour:
            n += 1
    return n


def _article_deja_pris(file: dict[str, Any], article_id: str) -> dict[str, Any] | None:
    verrou = (file.get("verrous") or {}).get(article_id)
    if isinstance(verrou, dict) and verrou.get("alias"):
        return verrou
    for pub in file.get("publications") or []:
        if pub.get("article_id") != article_id:
            continue
        if pub.get("statut") in ("en_attente", "en_cours", "simulee", "a_publier_manuellement", "publiee"):
            return pub
    return None


def _comptes_eligibles(
    comptes: list[dict[str, Any]],
    niche: str,
    mode: str,
) -> list[dict[str, Any]]:
    actifs = [c for c in comptes if c.get("etat") == "actif"]
    if mode == "niche":
        actifs = [c for c in actifs if c.get("niche") == niche]
    return actifs


def _choisir_compte(
    comptes: list[dict[str, Any]],
    file: dict[str, Any],
    niche: str,
    mode: str,
    jour: str,
) -> dict[str, Any]:
    eligibles = _comptes_eligibles(comptes, niche, mode)
    if not eligibles:
        raise ValueError("Aucun compte actif disponible pour cette niche.")
    avec_quota = [
        c
        for c in eligibles
        if _publications_du_jour(file, c["alias"], jour) < int(c["quota_journalier_max"])
    ]
    if not avec_quota:
        raise ValueError("Quota journalier atteint pour tous les comptes éligibles.")
    if mode == "niche":
        avec_quota.sort(key=lambda c: (_publications_du_jour(file, c["alias"], jour), c["alias"]))
        return avec_quota[0]
    idx = _entier(file.get("round_robin"), 0) % len(avec_quota)
    choisi = avec_quota[idx]
    file["round_robin"] = (idx + 1) % max(1, len(avec_quota))
    return choisi


def _pause_humaine(compte: dict[str, Any], article_id: str, maintenant: float) -> float:
    mini = int(compte["pause_min_minutes"])
    maxi = int(compte["pause_max_minutes"])
    rng = random.Random(f"{compte['alias']}|{article_id}|{int(maintenant)}")
    minutes = rng.randint(mini, maxi)
    # Léger décalage en secondes pour éviter un rythme trop mécanique.
    secondes = rng.randint(5, 50)
    return minutes * 60 + secondes


def _prochain_creneau(
    compte: dict[str, Any],
    file: dict[str, Any],
    article_id: str,
    maintenant: float,
) -> float:
    dernier = _nombre((file.get("dernieres_publications") or {}).get(compte["alias"]), 0.0)
    en_file = [
        _nombre(p.get("planifie_ts"), 0.0)
        for p in file.get("publications") or []
        if p.get("alias") == compte["alias"] and p.get("statut") in ("en_attente", "en_cours")
    ]
    if en_file:
        dernier = max(dernier, max(en_file))
    if dernier <= 0:
        return maintenant
    pause = _pause_humaine(compte, article_id, maintenant)
    return max(maintenant, dernier + pause)


def planifier_publication(
    root: Any,
    annonce: dict[str, Any],
    mode_assignation: str = "round_robin",
    maintenant: Any = None,
) -> dict[str, Any]:
    """Ajoute une annonce à la file, avec quota, pause humaine et anti-doublon."""
    if not isinstance(annonce, dict):
        raise ValueError("Annonce JSON attendue.")
    _refuser_secrets(annonce)
    base = _assurer_racine(root)
    ts = _maintenant(maintenant)
    mode = _norm(mode_assignation or annonce.get("mode_assignation") or "round_robin")
    if mode in ("rr", "round-robin", "roundrobin"):
        mode = "round_robin"
    if mode not in MODES_ASSIGNATION:
        raise ValueError("Assignation : round_robin ou niche.")
    titre = _texte(annonce.get("titre"), 100)
    if len(titre) < 3:
        raise ValueError("Titre d'annonce requis.")
    description = _texte(annonce.get("description"), 800)
    article_id = _id_article(
        annonce.get("article_id") or annonce.get("id") or annonce.get("inventaire_id")
    )
    niche = _niche(annonce.get("niche") or "ddr5")
    prix = _nombre(annonce.get("prix") or annonce.get("prix_conseille"), 0.0)
    if prix <= 0:
        raise ValueError("Prix d'annonce invalide.")
    comptes = charger_comptes(base)
    if not comptes:
        raise ValueError("Aucun compte Vinted enregistré.")
    file = _charger_file(base)
    pris = _article_deja_pris(file, article_id)
    if pris:
        raise ValueError(
            "Article déjà en file ou publié : publication simultanée "
            "sur deux comptes interdite."
        )
    jour = _jour(ts)
    compte = _choisir_compte(comptes, file, niche, mode, jour)
    if compte["niche"] != niche and mode == "niche":
        raise ValueError("Aucun compte actif pour cette niche.")
    variantes = variantes_annonce(titre, description, compte["alias"], article_id)
    creneau = _prochain_creneau(compte, file, article_id, ts)
    pub = dict(
        id=f"{article_id}-{compte['alias']}-{int(creneau)}",
        article_id=article_id,
        alias=compte["alias"],
        niche=niche,
        titre=variantes["titre"],
        description=variantes["description"],
        titre_origine=titre,
        prix=round(prix, 2),
        profil_edge=compte["profil_edge"],
        planifie_ts=creneau,
        planifie_iso=datetime.fromtimestamp(creneau).isoformat(timespec="seconds"),
        statut="en_attente",
        mode_assignation=mode,
        dry_run=True,
        horodatage=ts,
    )
    file["publications"].append(pub)
    file.setdefault("verrous", {})[article_id] = dict(
        alias=compte["alias"],
        statut="en_attente",
        depuis=ts,
    )
    _sauver_file(base, file)
    return pub


def prochaine_publication_prete(
    root: Any = None,
    maintenant: Any = None,
) -> dict[str, Any] | None:
    """Prochaine publication dont le créneau est atteint, compte actif, quota OK."""
    base = _assurer_racine(root)
    ts = _maintenant(maintenant)
    comptes = {c["alias"]: c for c in charger_comptes(base)}
    file = _charger_file(base)
    pretes = []
    for pub in file.get("publications") or []:
        if pub.get("statut") != "en_attente":
            continue
        if _nombre(pub.get("planifie_ts"), 0.0) > ts:
            continue
        compte = comptes.get(pub.get("alias"))
        if not compte or compte.get("etat") != "actif":
            continue
        jour = _jour(ts)
        deja = sum(
            1
            for p in file.get("publications") or []
            if p.get("alias") == compte["alias"]
            and p.get("statut") in ("simulee", "a_publier_manuellement", "publiee")
            and _jour(_nombre(p.get("execute_ts") or p.get("planifie_ts"), 0.0)) == jour
        )
        if deja >= int(compte["quota_journalier_max"]):
            continue
        pretes.append(pub)
    if not pretes:
        return None
    pretes.sort(key=lambda p: (_nombre(p.get("planifie_ts"), 0.0), p.get("alias") or ""))
    return dict(pretes[0])


def _appliquer_signal(
    root: Path,
    alias: str,
    signal: Any,
    maintenant: float,
) -> bool:
    if signal in (None, "", False):
        return False
    if signal is True or detecter_signal_verification(signal) or _norm(signal) in (
        "captcha",
        "verification",
        "vérification",
    ):
        signaler_verification(root, alias, motif=_texte(signal, 80) or "captcha", maintenant=maintenant)
        return True
    return False


def executer_file_publication(
    root: Any = None,
    dry_run: bool = True,
    maintenant: Any = None,
    signaux: dict[str, Any] | None = None,
    limite: int = 20,
) -> dict[str, Any]:
    """Exécute la file. ``dry_run=True`` par défaut : simule, journalise, ne poste pas.

    Même hors dry-run, ce module n'ouvre pas Edge et ne clique jamais Publier :
    il prépare uniquement les champs pour une publication manuelle dans le
    profil isolé du compte. Un captcha met le compte en pause.
    """
    if dry_run is None:
        dry_run = True
    demande_reelle = dry_run is False
    dry_run = bool(dry_run)
    # Verrou dur : même si l'appelant demande dry_run=False, on reste en simulation.
    if not publication_reelle_autorisee():
        dry_run = True
    base = _assurer_racine(root)
    ts = _maintenant(maintenant)
    signaux = signaux or {}
    traitees: list[dict[str, Any]] = []
    pauses: list[str] = []
    n = 0
    while n < max(1, int(limite)):
        pret = prochaine_publication_prete(base, maintenant=ts)
        if pret is None:
            break
        alias = str(pret.get("alias") or "")
        signal = signaux.get(alias) or pret.get("signal_verification")
        if _appliquer_signal(base, alias, signal, ts):
            pauses.append(alias)
            file = _charger_file(base)
            for pub in file["publications"]:
                if pub.get("id") == pret.get("id"):
                    pub["statut"] = "bloquee"
                    pub["motif"] = "captcha_ou_verification"
            _sauver_file(base, file)
            _journaliser(
                base,
                dict(
                    type="publication_bloquee",
                    alias=alias,
                    article_id=pret.get("article_id"),
                    motif="captcha_ou_verification",
                    dry_run=dry_run,
                    horodatage=ts,
                    poste=False,
                    contournement=False,
                ),
            )
            n += 1
            continue
        file = _charger_file(base)
        article_id = str(pret.get("article_id") or "")
        verrou = (file.get("verrous") or {}).get(article_id) or {}
        if verrou.get("alias") and verrou.get("alias") != alias and verrou.get("statut") == "en_cours":
            n += 1
            continue
        file.setdefault("verrous", {})[article_id] = dict(
            alias=alias, statut="en_cours", depuis=ts
        )
        for pub in file["publications"]:
            if pub.get("id") == pret.get("id"):
                pub["statut"] = "en_cours"
        _sauver_file(base, file)

        statut = "simulee" if dry_run else "a_publier_manuellement"
        resultat = dict(
            pret,
            statut=statut,
            dry_run=dry_run,
            poste=False,
            publication_auto=False,
            execute_ts=ts,
            execute_iso=datetime.fromtimestamp(ts).isoformat(timespec="seconds"),
            consigne=(
                MOTIF_PUBLICATION_SIMULATION
                if demande_reelle
                else "Simulation : aucune annonce n'a été postée."
            ),
            verrou_simulation=True,
        )
        file = _charger_file(base)
        for pub in file["publications"]:
            if pub.get("id") == pret.get("id"):
                pub["statut"] = statut
                pub["dry_run"] = dry_run
                pub["execute_ts"] = ts
                pub["poste"] = False
                pub["publication_auto"] = False
        file.setdefault("dernieres_publications", {})[alias] = ts
        file.setdefault("verrous", {})[article_id] = dict(
            alias=alias,
            statut=statut,
            depuis=ts,
        )
        _sauver_file(base, file)
        _journaliser(
            base,
            dict(
                type="publication",
                alias=alias,
                article_id=article_id,
                titre=resultat.get("titre"),
                prix=resultat.get("prix"),
                profil_edge=resultat.get("profil_edge"),
                dry_run=dry_run,
                poste=False,
                publication_auto=False,
                statut=statut,
                horodatage=ts,
                verrou_simulation=True,
                motif=MOTIF_PUBLICATION_SIMULATION if demande_reelle else "",
            ),
        )
        traitees.append(resultat)
        n += 1
    return dict(
        ok=True,
        dry_run=dry_run,
        traitees=traitees,
        n=len(traitees),
        pauses=pauses,
        poste=False,
        publication_auto=False,
        verrou_simulation=True,
        motif=MOTIF_PUBLICATION_SIMULATION if demande_reelle else "",
    )


def resume_multicompte(root: Any = None, maintenant: Any = None) -> dict[str, Any]:
    """État des comptes, quotas du jour et file d'attente."""
    base = _assurer_racine(root)
    ts = _maintenant(maintenant)
    jour = _jour(ts)
    comptes = charger_comptes(base)
    file = _charger_file(base)
    quotas = {}
    details = []
    for compte in comptes:
        utilise = _publications_du_jour(file, compte["alias"], jour)
        quotas[compte["alias"]] = dict(
            utilise=utilise,
            max=int(compte["quota_journalier_max"]),
            restant=max(0, int(compte["quota_journalier_max"]) - utilise),
        )
        details.append(
            dict(
                compte,
                quota_utilise=utilise,
                quota_restant=max(0, int(compte["quota_journalier_max"]) - utilise),
            )
        )
    pubs = list(file.get("publications") or [])
    en_attente = [p for p in pubs if p.get("statut") == "en_attente"]
    planning = sorted(
        en_attente,
        key=lambda p: (_nombre(p.get("planifie_ts"), 0.0), p.get("alias") or ""),
    )
    utilise_total = sum(int(q.get("utilise") or 0) for q in quotas.values())
    plafond_total = sum(int(q.get("max") or 0) for q in quotas.values())
    actifs = sum(1 for c in comptes if c.get("etat") == "actif")
    return dict(
        ok=True,
        dry_run=True,
        jour=jour,
        comptes=details,
        quotas_du_jour=quotas,
        file=pubs,
        planning=planning,
        en_attente=len(en_attente),
        prochaine=prochaine_publication_prete(base, maintenant=ts),
        prochain_creneau=planning[0] if planning else None,
        comptes_actifs=actifs,
        publications_du_jour=utilise_total,
        plafond_du_jour=plafond_total,
        publication_auto=False,
        compte_achat_interdit=True,
    )


def valider_planification(data: dict[str, Any]) -> dict[str, Any]:
    """Validation stricte du corps POST /api/multicompte/planifier."""
    if not isinstance(data, dict):
        raise ValueError("Corps JSON attendu.")
    _refuser_secrets(data)
    titre = _texte(data.get("titre"), 100)
    if len(titre) < 3:
        raise ValueError("Titre requis (3 caractères minimum).")
    article_id = data.get("article_id") or data.get("id")
    if not article_id:
        raise ValueError("article_id requis.")
    _id_article(article_id)
    if data.get("prix") in (None, "") and data.get("prix_conseille") in (None, ""):
        raise ValueError("Prix requis.")
    prix = _nombre(data.get("prix", data.get("prix_conseille")), 0.0)
    if prix <= 0 or prix > 100000:
        raise ValueError("Prix invalide.")
    niche = _niche(data.get("niche") or "ddr5")
    mode = data.get("mode_assignation") or "round_robin"
    return dict(
        titre=titre,
        description=_texte(data.get("description"), 800),
        article_id=str(article_id),
        prix=prix,
        niche=niche,
        mode_assignation=mode,
    )
