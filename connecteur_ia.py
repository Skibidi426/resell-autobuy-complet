"""Connecteur IA optionnel. Désactivé par défaut, aucune dépendance obligatoire.

La clé n'est lue que depuis l'environnement ou le coffre Windows.
Elle n'est jamais écrite dans config.toml ni renvoyée par l'API.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

FOURNISSEURS = ("openai", "anthropic", "ollama")
TIMEOUT_S = 2.5
SERVICE_COFFRE = "Resell-Autobuy/IA"


def _cfg_active(cfg=None):
    if cfg is None:
        try:
            from searcher import config

            cfg = config()
        except Exception:
            cfg = {}
    return bool((cfg or {}).get("ia_active", False))


def _masquer(texte, secrets):
    out = str(texte or "")
    for secret in secrets:
        if secret and secret in out:
            out = out.replace(secret, "***")
    return out


def _lire_coffre(compte):
    try:
        import keyring

        valeur = keyring.get_password(SERVICE_COFFRE, compte)
        if valeur:
            return str(valeur).strip()
    except Exception:
        return None
    if os.name == "nt":
        try:
            from keyring.backends.Windows import WinVaultKeyring

            valeur = WinVaultKeyring().get_password(SERVICE_COFFRE, compte)
            if valeur:
                return str(valeur).strip()
        except Exception:
            return None
    return None


def _secrets():
    """Retourne les secrets en mémoire, jamais destinés à l'affichage."""
    openai = (os.environ.get("OPENAI_API_KEY") or "").strip() or _lire_coffre("openai")
    anthropic = (os.environ.get("ANTHROPIC_API_KEY") or "").strip() or _lire_coffre("anthropic")
    ollama = (os.environ.get("OLLAMA_URL") or "").strip()
    return dict(openai=openai or None, anthropic=anthropic or None, ollama=ollama or None)


def detecter_fournisseur():
    s = _secrets()
    if s["openai"]:
        return "openai"
    if s["anthropic"]:
        return "anthropic"
    if s["ollama"]:
        return "ollama"
    return None


def statut_ia(cfg=None):
    """État public : aucun secret, aucune clé, aucun fragment de clé."""
    fournisseur = detecter_fournisseur()
    actif = _cfg_active(cfg)
    pret = bool(actif and fournisseur)
    return dict(
        ia_active=actif,
        fournisseur=fournisseur if actif else None,
        detecte=bool(fournisseur),
        pret=pret,
        mode="ia" if pret else "deterministe",
        openai=bool(_secrets()["openai"]),
        anthropic=bool(_secrets()["anthropic"]),
        ollama=bool(_secrets()["ollama"]),
    )


def _poster(url, payload, headers, timeout=TIMEOUT_S):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    for cle, valeur in (headers or {}).items():
        req.add_header(cle, valeur)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        brut = resp.read()
    return json.loads(brut.decode("utf-8"))


def _appeler_modele(prompt, timeout=TIMEOUT_S):
    secrets = _secrets()
    fournisseur = detecter_fournisseur()
    if not fournisseur:
        return None
    try:
        if fournisseur == "openai":
            data = _poster(
                "https://api.openai.com/v1/chat/completions",
                dict(
                    model=os.environ.get("OPENAI_MODEL") or "gpt-4o-mini",
                    messages=[{"role": "user", "content": prompt}],
                    max_tokens=400,
                    temperature=0.3,
                ),
                {"Authorization": "Bearer " + secrets["openai"]},
                timeout=timeout,
            )
            return (
                ((data.get("choices") or [{}])[0].get("message") or {}).get("content")
                or ""
            ).strip()
        if fournisseur == "anthropic":
            data = _poster(
                "https://api.anthropic.com/v1/messages",
                dict(
                    model=os.environ.get("ANTHROPIC_MODEL") or "claude-3-haiku-20240307",
                    max_tokens=400,
                    messages=[{"role": "user", "content": prompt}],
                ),
                {
                    "x-api-key": secrets["anthropic"],
                    "anthropic-version": "2023-06-01",
                },
                timeout=timeout,
            )
            blocs = data.get("content") or []
            textes = [b.get("text") or "" for b in blocs if isinstance(b, dict)]
            return "\n".join(textes).strip()
        base = secrets["ollama"].rstrip("/")
        data = _poster(
            base + "/api/generate",
            dict(model=os.environ.get("OLLAMA_MODEL") or "llama3", prompt=prompt, stream=False),
            {},
            timeout=timeout,
        )
        return str(data.get("response") or "").strip()
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, OSError, json.JSONDecodeError):
        return None
    except Exception:
        return None


def _annonce_propre(annonce):
    src = dict(annonce or {})
    titre = " ".join(str(src.get("titre") or "").split())[:80]
    description = str(src.get("description") or "").strip()
    src["titre"] = titre
    src["description"] = description
    src.setdefault("categorie", src.get("categorie") or "")
    src.setdefault("prix_conseille", src.get("prix_conseille") or src.get("prix") or 0)
    src["source"] = src.get("source") or "deterministe"
    return src


def polir_annonce_ia(annonce_dict, cfg=None):
    """Polit un brouillon si l'IA est active et joignable, sinon version déterministe."""
    base = _annonce_propre(annonce_dict)
    if not _cfg_active(cfg) or not detecter_fournisseur():
        base["source"] = "deterministe"
        base["ia"] = False
        return base
    prompt = (
        "Tu rédiges une annonce Vinted en français, ton rassurant, sans emoji excessif. "
        "Réponds uniquement en JSON avec les clés titre, description. "
        "Titre 80 caractères maximum.\n"
        f"Titre actuel: {base['titre']}\n"
        f"Description actuelle:\n{base['description']}\n"
        f"Catégorie: {base.get('categorie')}\n"
        f"Prix conseillé: {base.get('prix_conseille')}"
    )
    brut = _appeler_modele(prompt)
    if not brut:
        base["source"] = "deterministe"
        base["ia"] = False
        return base
    try:
        debut, fin = brut.find("{"), brut.rfind("}")
        data = json.loads(brut[debut : fin + 1] if debut >= 0 and fin > debut else brut)
        if isinstance(data, dict):
            if data.get("titre"):
                base["titre"] = " ".join(str(data["titre"]).split())[:80]
            if data.get("description"):
                base["description"] = str(data["description"]).strip()[:4000]
            base["source"] = "ia"
            base["ia"] = True
            return base
    except (ValueError, TypeError, json.JSONDecodeError):
        pass
    # Texte libre : on n'écrase que la description si elle est utilisable.
    if len(brut) > 40:
        base["description"] = brut[:4000]
        base["source"] = "ia"
        base["ia"] = True
        return base
    base["source"] = "deterministe"
    base["ia"] = False
    return base


def second_avis_ia(annonce_vinted, decision_locale, cfg=None):
    """Second avis informatif. Ne change jamais une décision locale de rejet.

    Timeout court : n'entre pas dans le chemin critique Autocop.
    """
    locale = decision_locale
    if isinstance(decision_locale, dict):
        verdict = str(decision_locale.get("decision") or decision_locale.get("verdict") or "")
    else:
        verdict = str(decision_locale or "")
    resultat = dict(
        decision_locale=locale,
        verdict_local=verdict,
        avis="",
        ia=False,
        applique=False,
        contourne_filtre=False,
    )
    # Un rejet déterministe reste un rejet, même si l'IA est active.
    if verdict.lower() in {"rejet", "rejete", "refuse", "non"}:
        resultat["avis"] = "Filtre local : rejet conservé."
        return resultat
    if not _cfg_active(cfg) or not detecter_fournisseur():
        resultat["avis"] = "IA inactive : avis local conservé."
        return resultat
    x = dict(annonce_vinted or {})
    desc = str(x.get("description") or "")
    if len(desc) >= 80 and verdict:
        resultat["avis"] = "Description suffisante : filtre local suffisant."
        return resultat
    prompt = (
        "Donne un second avis très court (2 phrases) sur cette annonce Vinted. "
        "Ne demande jamais de contourner un captcha ou un paiement. "
        f"Titre: {x.get('titre')}\nDescription: {desc}\nDécision locale: {verdict}"
    )
    brut = _appeler_modele(prompt, timeout=1.8)
    if not brut:
        resultat["avis"] = "IA indisponible : avis local conservé."
        return resultat
    secrets = _secrets()
    resultat["avis"] = _masquer(brut, [secrets["openai"], secrets["anthropic"]])[:500]
    resultat["ia"] = True
    resultat["applique"] = False  # jamais un substitut du filtre
    return resultat
