"""Sécurité anti-ban Vinted : quota quotidien, cadence humaine, pauses.

Aucun contournement de captcha, 3D Secure, Cloudflare ou DataDome.
Les délais sont désactivés sous pytest pour garder la suite rapide.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import time
from datetime import datetime, timedelta, tzinfo
from pathlib import Path

from fichiers import ecrire_json, lire_json

LOG = logging.getLogger("securite_vinted")


def _dernier_dimanche(annee, mois):
    """Dernier dimanche du mois (règle UE)."""
    if mois == 12:
        jour = datetime(annee + 1, 1, 1) - timedelta(days=1)
    else:
        jour = datetime(annee, mois + 1, 1) - timedelta(days=1)
    return jour - timedelta(days=(jour.weekday() + 1) % 7)


def _offset_paris_utc(utc_naif):
    """CET UTC+1 / CEST UTC+2 selon le dernier dimanche de mars et d'octobre."""
    debut = _dernier_dimanche(utc_naif.year, 3).replace(hour=1, minute=0, second=0, microsecond=0)
    fin = _dernier_dimanche(utc_naif.year, 10).replace(hour=1, minute=0, second=0, microsecond=0)
    if debut <= utc_naif < fin:
        return timedelta(hours=2)
    return timedelta(hours=1)


class FuseauParisRepli(tzinfo):
    """Europe/Paris sans base IANA : Windows sans le paquet tzdata."""

    def utcoffset(self, dt):
        if dt is None:
            return timedelta(hours=1)
        local = dt.replace(tzinfo=None)
        if _offset_paris_utc(local - timedelta(hours=2)) == timedelta(hours=2):
            return timedelta(hours=2)
        return timedelta(hours=1)

    def dst(self, dt):
        if dt is None:
            return timedelta(0)
        return timedelta(hours=1) if self.utcoffset(dt) == timedelta(hours=2) else timedelta(0)

    def tzname(self, dt):
        if dt is not None and self.utcoffset(dt) == timedelta(hours=2):
            return "CEST"
        return "CET"

    def fromutc(self, dt):
        if dt.tzinfo is not self:
            raise ValueError("fromutc: fuseau inattendu")
        utc = dt.replace(tzinfo=None)
        return (utc + _offset_paris_utc(utc)).replace(tzinfo=self)


def charger_fuseau_paris():
    """Tente ZoneInfo('Europe/Paris'), sinon repli CET/CEST sans tzdata."""
    try:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    except Exception:
        return FuseauParisRepli()
    try:
        return ZoneInfo("Europe/Paris")
    except (ZoneInfoNotFoundError, ModuleNotFoundError, KeyError):
        LOG.warning("Fuseau Europe/Paris indisponible, repli CET/CEST sans tzdata")
        return FuseauParisRepli()


FUSEAU = charger_fuseau_paris()
FICHIER_QUOTA = "quota_autocop_jour.json"
MAX_AUTOCOPS_DEFAUT = 2
MAX_AUTOCOPS_MIN = 0
MAX_AUTOCOPS_MAX = 10
COOLDOWN_CHECKOUT_S = 180
MAX_CHECKOUTS_HEURE = 2
MAX_CHECKOUTS_JOUR = 2
JITTER_UI_MS = (180, 480)
JITTER_PAYER_MS = (350, 850)
PAUSE_CAPTCHA_S = 900
CONFIRMATION_LIMITE_S = 600

PROFIL_HUMAIN_ANTI_BAN = dict(
    nom="profil_humain_anti_ban",
    jitter_ui_ms=JITTER_UI_MS,
    jitter_payer_ms=JITTER_PAYER_MS,
    cooldown_checkout_s=COOLDOWN_CHECKOUT_S,
    max_checkouts_par_heure=MAX_CHECKOUTS_HEURE,
    max_checkouts_par_jour=MAX_CHECKOUTS_JOUR,
    max_autocops_par_jour=MAX_AUTOCOPS_DEFAUT,
)

# Forçage tests : None = auto (pytest → jitter off).
_JITTER_FORCE: bool | None = None
_RNG = random.Random()


def definir_jitter(actif: bool | None) -> None:
    """Active, coupe ou remet en auto les micro-délais (tests)."""
    global _JITTER_FORCE
    _JITTER_FORCE = actif


def jitter_actif() -> bool:
    if _JITTER_FORCE is not None:
        return bool(_JITTER_FORCE)
    if os.environ.get("AUTOBUY_JITTER") == "0":
        return False
    if os.environ.get("AUTOBUY_JITTER") == "1":
        return True
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    return True


def borner_limite_autocop(valeur, defaut=MAX_AUTOCOPS_DEFAUT) -> int:
    try:
        n = int(str(valeur).strip())
    except (TypeError, ValueError):
        n = int(defaut)
    return max(MAX_AUTOCOPS_MIN, min(MAX_AUTOCOPS_MAX, n))


def _maintenant(maintenant=None) -> datetime:
    if maintenant is None:
        return datetime.now(FUSEAU)
    if isinstance(maintenant, datetime):
        if maintenant.tzinfo is None:
            return maintenant.replace(tzinfo=FUSEAU)
        return maintenant.astimezone(FUSEAU)
    return datetime.fromtimestamp(float(maintenant), FUSEAU)


def jour_local(maintenant=None) -> str:
    return _maintenant(maintenant).date().isoformat()


def _ts(maintenant=None) -> float:
    return _maintenant(maintenant).timestamp()


def chemin_quota(root) -> Path:
    return Path(root) / FICHIER_QUOTA


def _etat_vide(jour, cfg=None) -> dict:
    cfg = cfg or {}
    return dict(
        jour=jour,
        fuseau="Europe/Paris",
        max_autocops_par_jour=borner_limite_autocop(
            cfg.get("max_autocops_par_jour", MAX_AUTOCOPS_DEFAUT)
        ),
        max_checkouts_par_jour=borner_limite_autocop(
            cfg.get("max_autocops_par_jour", cfg.get("max_checkouts_par_jour", MAX_AUTOCOPS_DEFAUT))
        ),
        autocops=[],
        checkouts=[],
        tentatives=[],
        pause_jusqu=0.0,
        pause_motif="",
        dernier_checkout_ts=0.0,
        corrompu=False,
        erreur_quota="",
    )


def _quota_corrompu(jour, cfg, motif) -> dict:
    etat = _etat_vide(jour, cfg)
    etat["corrompu"] = True
    etat["erreur_quota"] = str(motif or "Quota autocop illisible")
    LOG.error("%s — achats automatiques bloqués (fail-closed)", etat["erreur_quota"])
    return etat


def charger_quota(root, cfg=None, maintenant=None) -> dict:
    """Lit le compteur du jour. Fichier absent → état vide. Illisible → fail-closed."""
    jour = jour_local(maintenant)
    cfg = cfg or {}
    chemin = chemin_quota(root)
    etat = _etat_vide(jour, cfg)
    try:
        brut = lire_json(chemin)
    except FileNotFoundError:
        return etat
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return _quota_corrompu(jour, cfg, "Quota autocop illisible ou JSON corrompu")
    if not isinstance(brut, dict):
        return _quota_corrompu(jour, cfg, "Quota autocop invalide (objet JSON attendu)")
    if str(brut.get("jour") or "") != jour:
        # Nouveau jour local : on conserve seulement la limite confirmée.
        limite = brut.get("max_autocops_par_jour", etat["max_autocops_par_jour"])
        etat["max_autocops_par_jour"] = borner_limite_autocop(limite)
        etat["max_checkouts_par_jour"] = etat["max_autocops_par_jour"]
        return etat
    etat["max_autocops_par_jour"] = borner_limite_autocop(
        brut.get("max_autocops_par_jour", etat["max_autocops_par_jour"])
    )
    etat["max_checkouts_par_jour"] = etat["max_autocops_par_jour"]
    etat["autocops"] = [x for x in (brut.get("autocops") or []) if isinstance(x, dict)]
    etat["checkouts"] = [x for x in (brut.get("checkouts") or []) if isinstance(x, dict)]
    etat["tentatives"] = [x for x in (brut.get("tentatives") or []) if isinstance(x, dict)]
    try:
        etat["pause_jusqu"] = float(brut.get("pause_jusqu") or 0)
    except (TypeError, ValueError):
        etat["pause_jusqu"] = 0.0
    etat["pause_motif"] = str(brut.get("pause_motif") or "")
    try:
        etat["dernier_checkout_ts"] = float(brut.get("dernier_checkout_ts") or 0)
    except (TypeError, ValueError):
        etat["dernier_checkout_ts"] = 0.0
    return etat


def sauver_quota(root, etat) -> None:
    if isinstance(etat, dict) and etat.get("corrompu"):
        LOG.error("Refus d'écraser un quota autocop corrompu")
        return
    chemin = chemin_quota(root)
    Path(root).mkdir(parents=True, exist_ok=True)
    ecrire_json(chemin, etat, indent=2)


def quota_est_corrompu(root, cfg=None, maintenant=None) -> bool:
    return bool(charger_quota(root, cfg, maintenant).get("corrompu"))


def max_tentatives_jour(cfg=None) -> int:
    cfg = cfg or {}
    try:
        n = int(cfg.get("max_tentatives_autocop_jour", 6))
    except (TypeError, ValueError):
        n = 6
    return max(0, min(30, n))


def limite_autocop_jour(root, cfg=None, maintenant=None) -> int:
    etat = charger_quota(root, cfg, maintenant)
    if cfg and cfg.get("max_autocops_par_jour") is not None and not chemin_quota(root).exists():
        return borner_limite_autocop(cfg.get("max_autocops_par_jour"))
    return borner_limite_autocop(etat.get("max_autocops_par_jour"))


def definir_limite_autocop(root, valeur, cfg=None, maintenant=None) -> int:
    """Applique une limite déjà confirmée. Bornée 0..10.

    La même valeur borne aussi les checkouts réels du jour, pour éviter
    qu'un plafond checkout figé à 2 contredise une limite MP à 3 ou 1.
    """
    limite = borner_limite_autocop(valeur)
    etat = charger_quota(root, cfg, maintenant)
    etat["max_autocops_par_jour"] = limite
    etat["max_checkouts_par_jour"] = limite
    sauver_quota(root, etat)
    if isinstance(cfg, dict):
        cfg["max_autocops_par_jour"] = limite
        cfg["max_checkouts_par_jour"] = limite
    return limite


def _annonce_id(annonce) -> str:
    if isinstance(annonce, dict):
        if annonce.get("id") not in (None, ""):
            return str(annonce.get("id"))
        url = str(annonce.get("url") or "")
        if "/items/" in url:
            return url.rsplit("/items/", 1)[-1].split("-", 1)[0].split("?", 1)[0]
        return url
    return str(annonce or "")


def _vendeur(annonce) -> str:
    if not isinstance(annonce, dict):
        return ""
    return str(annonce.get("vendeur") or annonce.get("seller") or "").strip().lower()


def autoriser_autocop_journalier(root, cfg=None, annonce=None, maintenant=None) -> dict:
    """Blocage dur dès que le quota du jour est atteint."""
    etat = charger_quota(root, cfg, maintenant)
    limite = borner_limite_autocop(etat.get("max_autocops_par_jour"))
    utilises = len(etat.get("autocops") or [])
    if etat.get("corrompu"):
        alerte = etat.get("erreur_quota") or "Quota autocop illisible — achats bloqués"
        return dict(
            ok=False,
            autorise=False,
            utilises=utilises,
            limite=limite,
            motif=alerte,
            alerte=alerte,
            corrompu=True,
        )
    pause = etat_pause(root, cfg, maintenant)
    if pause.get("active"):
        return dict(
            ok=False,
            autorise=False,
            utilises=utilises,
            limite=limite,
            motif=pause.get("motif") or "Pause anti-ban active.",
            alerte=pause.get("motif") or "Pause anti-ban active.",
        )
    if utilises >= limite:
        alerte = (
            f"Quota quotidien atteint ({utilises}/{limite}) — protection anti-ban active"
        )
        return dict(
            ok=False,
            autorise=False,
            utilises=utilises,
            limite=limite,
            motif=alerte,
            alerte=alerte,
        )
    tentatives = list(etat.get("tentatives") or [])
    plafond_tentatives = max_tentatives_jour(cfg)
    if plafond_tentatives and len(tentatives) >= plafond_tentatives:
        alerte = (
            f"Plafond de tentatives autocop atteint ({len(tentatives)}/"
            f"{plafond_tentatives}) — protection anti-ban active"
        )
        return dict(
            ok=False,
            autorise=False,
            utilises=utilises,
            limite=limite,
            motif=alerte,
            alerte=alerte,
        )
    return dict(
        ok=True,
        autorise=True,
        utilises=utilises,
        limite=limite,
        motif="",
        alerte="",
        annonce_id=_annonce_id(annonce),
    )


def noter_tentative_autocop(root, annonce=None, cfg=None, maintenant=None) -> dict:
    """Trace une tentative sans consommer le quota d'achats du jour."""
    etat = charger_quota(root, cfg, maintenant)
    if etat.get("corrompu"):
        return etat
    etat.setdefault("tentatives", []).append(
        dict(
            ts=_ts(maintenant),
            iso=_maintenant(maintenant).isoformat(),
            annonce_id=_annonce_id(annonce),
            statut="tentative",
        )
    )
    sauver_quota(root, etat)
    return etat


def noter_autocop(root, annonce=None, statut="tente", cfg=None, maintenant=None) -> dict:
    etat = charger_quota(root, cfg, maintenant)
    if etat.get("corrompu"):
        return etat
    etat.setdefault("autocops", []).append(
        dict(
            ts=_ts(maintenant),
            iso=_maintenant(maintenant).isoformat(),
            annonce_id=_annonce_id(annonce),
            statut=str(statut or "tente"),
        )
    )
    sauver_quota(root, etat)
    return etat


def etat_pause(root, cfg=None, maintenant=None) -> dict:
    etat = charger_quota(root, cfg, maintenant)
    maintenant_ts = _ts(maintenant)
    jusqu = float(etat.get("pause_jusqu") or 0)
    active = jusqu > maintenant_ts
    return dict(
        active=active,
        jusqu=jusqu,
        motif=etat.get("pause_motif") or "",
        reste_s=max(0.0, jusqu - maintenant_ts) if active else 0.0,
    )


def signaler_pause_antibot(root, motif, cfg=None, maintenant=None, duree_s=PAUSE_CAPTCHA_S) -> dict:
    """Pause immédiate. Ne jamais contourner captcha / 3DS / 429 / Cloudflare."""
    etat = charger_quota(root, cfg, maintenant)
    etat["pause_jusqu"] = _ts(maintenant) + max(30.0, float(duree_s))
    etat["pause_motif"] = str(motif or "Pause anti-ban")
    sauver_quota(root, etat)
    LOG.warning("Pause anti-ban : %s", etat["pause_motif"])
    return etat_pause(root, cfg, maintenant)


def detecter_signal_antibot(texte="", statut=None) -> str | None:
    """Nom du signal, sans aucune tentative de le résoudre."""
    if statut in (429, "429"):
        return "http_429"
    if statut in (403, "403"):
        return "http_403"
    bas = str(texte or "").lower()
    if not bas:
        return None
    if "captcha" in bas or "datadome" in bas or "captcha-delivery" in bas:
        return "captcha"
    if "3ds" in bas or "3d secure" in bas or "authentification bancaire" in bas:
        return "3ds"
    if "cloudflare" in bas or "cf-chl-" in bas or "just a moment" in bas:
        return "cloudflare"
    if "too many requests" in bas or "http 429" in bas:
        return "http_429"
    return None


def cooldown_checkout_s(cfg=None) -> float:
    cfg = cfg or {}
    try:
        return max(0.0, float(cfg.get("cooldown_checkout_s", COOLDOWN_CHECKOUT_S)))
    except (TypeError, ValueError):
        return float(COOLDOWN_CHECKOUT_S)


def max_checkouts_heure(cfg=None, root=None, maintenant=None) -> int:
    cfg = cfg or {}
    try:
        horaire = max(0, int(cfg.get("max_checkouts_par_heure", MAX_CHECKOUTS_HEURE)))
    except (TypeError, ValueError):
        horaire = MAX_CHECKOUTS_HEURE
    if root is None:
        return horaire
    # Une limite quotidienne relevée en MP ne doit pas rester coincée
    # derrière le plafond horaire par défaut (2).
    return max(horaire, limite_autocop_jour(root, cfg, maintenant))


def max_checkouts_jour(cfg=None, root=None, maintenant=None) -> int:
    """Plafond checkout / jour aligné sur la limite autocop confirmée."""
    if root is not None:
        return limite_autocop_jour(root, cfg, maintenant)
    cfg = cfg or {}
    if cfg.get("max_autocops_par_jour") is not None:
        return borner_limite_autocop(cfg.get("max_autocops_par_jour"))
    try:
        return max(0, int(cfg.get("max_checkouts_par_jour", MAX_CHECKOUTS_JOUR)))
    except (TypeError, ValueError):
        return MAX_CHECKOUTS_JOUR


def autoriser_checkout_reel(root, annonce=None, cfg=None, maintenant=None) -> dict:
    """Cooldown, plafonds horaires/journaliers, pause, anti-doublon."""
    cfg = cfg or {}
    etat = charger_quota(root, cfg, maintenant)
    maintenant_ts = _ts(maintenant)
    if etat.get("corrompu"):
        return dict(
            ok=False,
            motif=etat.get("erreur_quota") or "Quota autocop illisible — checkout bloqué",
            corrompu=True,
        )
    pause = etat_pause(root, cfg, maintenant)
    if pause.get("active"):
        return dict(ok=False, motif=pause.get("motif") or "Pause anti-ban active.")
    checkouts = list(etat.get("checkouts") or [])
    dernier = float(etat.get("dernier_checkout_ts") or 0)
    cooldown = cooldown_checkout_s(cfg)
    if dernier and cooldown and (maintenant_ts - dernier) < cooldown:
        reste = int(cooldown - (maintenant_ts - dernier))
        return dict(
            ok=False,
            motif=f"Cooldown anti-ban : encore {reste} s avant un nouvel achat réel.",
        )
    recents_heure = [
        c for c in checkouts if maintenant_ts - float(c.get("ts") or 0) < 3600
    ]
    plafond_heure = max_checkouts_heure(cfg, root, maintenant)
    if len(recents_heure) >= plafond_heure:
        return dict(
            ok=False,
            motif=(
                f"Plafond horaire atteint ({len(recents_heure)}/"
                f"{plafond_heure}) — protection anti-ban active"
            ),
        )
    plafond_jour = max_checkouts_jour(cfg, root, maintenant)
    if len(checkouts) >= plafond_jour:
        return dict(
            ok=False,
            motif=(
                f"Plafond quotidien checkout atteint ({len(checkouts)}/"
                f"{plafond_jour}) — protection anti-ban active"
            ),
        )
    aid = _annonce_id(annonce)
    vendeur = _vendeur(annonce)
    fenetre = cooldown or COOLDOWN_CHECKOUT_S
    for ancien in checkouts:
        age = maintenant_ts - float(ancien.get("ts") or 0)
        if age > fenetre:
            continue
        if aid and str(ancien.get("annonce_id") or "") == aid:
            return dict(ok=False, motif="Doublon d'annonce dans la fenêtre de cooldown.")
        if vendeur and str(ancien.get("vendeur") or "") == vendeur:
            return dict(ok=False, motif="Doublon de vendeur dans la fenêtre de cooldown.")
    return dict(ok=True, motif="", annonce_id=aid, vendeur=vendeur)


def noter_checkout(root, annonce=None, cfg=None, maintenant=None, statut="tente") -> dict:
    etat = charger_quota(root, cfg, maintenant)
    if etat.get("corrompu"):
        return etat
    maintenant_ts = _ts(maintenant)
    etat.setdefault("checkouts", []).append(
        dict(
            ts=maintenant_ts,
            iso=_maintenant(maintenant).isoformat(),
            annonce_id=_annonce_id(annonce),
            vendeur=_vendeur(annonce),
            statut=str(statut or "tente"),
        )
    )
    etat["dernier_checkout_ts"] = maintenant_ts
    sauver_quota(root, etat)
    return etat


def etat_cooldown(root, cfg=None, maintenant=None) -> dict:
    """État lecture seule du cooldown checkout (même calcul que l'autorisation)."""
    etat = charger_quota(root, cfg, maintenant)
    duree = cooldown_checkout_s(cfg)
    dernier = float(etat.get("dernier_checkout_ts") or 0)
    ecoule = _ts(maintenant) - dernier if dernier else None
    reste = max(0.0, duree - ecoule) if ecoule is not None and duree else 0.0
    return dict(
        actif=reste > 0,
        duree_s=duree,
        reste_s=round(reste, 1),
        dernier_checkout_ts=dernier,
    )


SIGNAUX_ANTIBOT = ("captcha", "3ds", "http_429", "cloudflare", "http_403")


def _signal_texte(texte) -> str | None:
    """Les motifs de pause s'écrivent « http_429 » : on normalise avant détection."""
    return detecter_signal_antibot(str(texte or "").replace("_", " "))


def resume_signaux_antibot(alertes=None, historique=None, pause=None) -> dict:
    """Compteurs captcha / 3DS / 429 lus dans le watchdog et la pause anti-ban.

    Lecture seule : aucun signal n'est résolu ni contourné.
    """
    alertes = alertes if isinstance(alertes, dict) else {}
    compte = {nom: 0 for nom in SIGNAUX_ANTIBOT}
    for nom in ("captcha", "3ds"):
        try:
            compte[nom] = max(0, int(alertes.get(nom) or 0))
        except (TypeError, ValueError):
            compte[nom] = 0
    recents = []
    for item in historique or []:
        if not isinstance(item, dict):
            continue
        type_ = str(item.get("type") or "").lower()
        detail = str(item.get("detail") or "")
        signal = type_ if type_ in SIGNAUX_ANTIBOT else _signal_texte(detail or type_)
        if not signal:
            continue
        if signal not in ("captcha", "3ds"):
            compte[signal] = compte.get(signal, 0) + 1
        recents.append(dict(type=signal, detail=detail[:160], ts=item.get("ts")))
    pause = pause if isinstance(pause, dict) else {}
    signal_pause = _signal_texte(pause.get("motif") or "")
    if pause.get("active") and signal_pause and signal_pause not in ("captcha", "3ds"):
        compte[signal_pause] = max(1, compte.get(signal_pause, 0))
    total = sum(compte.values())
    return dict(
        compte=compte,
        total=total,
        recents=recents[-5:][::-1],
        signal_pause=signal_pause if pause.get("active") else None,
        contournement=False,
    )


def jitter_ms(minimum, maximum, rng=None) -> int:
    """Délai borné, gaussien centré, jamais constant."""
    lo, hi = int(minimum), int(maximum)
    if hi < lo:
        lo, hi = hi, lo
    if not jitter_actif():
        return 0
    generateur = rng or _RNG
    centre = (lo + hi) / 2
    sigma = max(1.0, (hi - lo) / 6)
    brut = int(round(generateur.gauss(centre, sigma)))
    # Évite un tirage collé aux bornes trop souvent : léger mélange uniforme.
    if generateur.random() < 0.25:
        brut = generateur.randint(lo, hi)
    return max(lo, min(hi, brut))


def delai_ui_ms(rng=None) -> int:
    return jitter_ms(*JITTER_UI_MS, rng=rng)


def delai_payer_ms(rng=None) -> int:
    return jitter_ms(*JITTER_PAYER_MS, rng=rng)


async def pause_humaine(genre="ui", rng=None) -> int:
    """Attend un micro-délai humain. No-op si le jitter est coupé."""
    delai = delai_payer_ms(rng) if genre == "payer" else delai_ui_ms(rng)
    if delai > 0:
        await asyncio.sleep(delai / 1000)
    return delai


def _resoudre(chemin) -> Path:
    try:
        return Path(os.path.expandvars(str(chemin))).expanduser().resolve()
    except OSError:
        return Path(os.path.expandvars(str(chemin)))


def profil_recherche_defaut() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "Resell-Autobuy" / "Edge-Recherche"
    return Path.home() / ".local" / "share" / "Resell-Autobuy" / "Edge-Recherche"


def profil_personnel_defaut() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "Resell-Autobuy" / "Edge"
    return Path.home() / ".local" / "share" / "Resell-Autobuy" / "Edge"


def verifier_profil_recherche_anonyme(profil_recherche=None, profil_personnel=None) -> bool:
    """Refuse si le chercheur pointe vers le profil Edge personnel."""
    recherche = _resoudre(profil_recherche or profil_recherche_defaut())
    personnel = _resoudre(profil_personnel or profil_personnel_defaut())
    if recherche == personnel:
        raise RuntimeError(
            "Isolation Edge rompue : le chercheur ne doit jamais utiliser "
            "le profil Edge personnel."
        )
    nom = recherche.name.lower()
    texte = str(recherche).lower()
    if nom == "edge" and "recherche" not in texte:
        raise RuntimeError(
            "Le profil de recherche ne doit pas être le profil Edge personnel."
        )
    if "edge-recherche" not in texte and "recherche" not in texte:
        raise RuntimeError(
            "Le chercheur doit utiliser uniquement le profil Edge-Recherche anonyme."
        )
    return True


def payload_securite(root, cfg=None, maintenant=None) -> dict:
    """État lecture seule du quota et de la protection anti-ban."""
    cfg = cfg or {}
    root = Path(root) if root is not None else Path(".")
    etat = charger_quota(root, cfg, maintenant)
    limite = borner_limite_autocop(etat.get("max_autocops_par_jour"))
    utilises = len(etat.get("autocops") or [])
    pause = etat_pause(root, cfg, maintenant)
    autorise = autoriser_autocop_journalier(root, cfg, maintenant=maintenant)
    return dict(
        ok=True,
        lecture_seule=True,
        dry_run=bool(cfg.get("dry_run", True)),
        source_annonces=str(cfg.get("source_annonces", "dossier")),
        autocop=bool(cfg.get("autocop", False)),
        jour=etat.get("jour"),
        fuseau="Europe/Paris",
        max_autocops_par_jour=limite,
        autocops_jour=utilises,
        quota_restant=max(0, limite - utilises),
        quota_atteint=utilises >= limite,
        autoriser_autocop=bool(autorise.get("ok")),
        alerte_quota=autorise.get("alerte") or "",
        quota_corrompu=bool(etat.get("corrompu")),
        tentatives_jour=len(etat.get("tentatives") or []),
        cooldown_checkout_s=cooldown_checkout_s(cfg),
        max_checkouts_par_heure=max_checkouts_heure(cfg, root, maintenant),
        max_checkouts_par_jour=max_checkouts_jour(cfg, root, maintenant),
        checkouts_jour=len(etat.get("checkouts") or []),
        pause_antiban=pause,
        profil_humain_anti_ban=dict(PROFIL_HUMAIN_ANTI_BAN),
        jitter_actif=jitter_actif(),
        fichier=str(chemin_quota(root)),
        fichier_present=chemin_quota(root).is_file(),
        historique_autocops=list(etat.get("autocops") or [])[-20:],
    )


def racine_securite(root) -> Path:
    """Accepte la racine moteur (simulation/local) ou la racine projet."""
    root = Path(root)
    if (root / FICHIER_QUOTA).is_file():
        return root
    for nom in ("simulation", "local"):
        candidat = root / nom
        if (candidat / FICHIER_QUOTA).is_file():
            return candidat
    if (root / "simulation").is_dir():
        return root / "simulation"
    return root
