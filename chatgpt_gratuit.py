"""ChatGPT gratuit via l'interface web officielle, dans un Edge dédié.

Aucune clé API, aucun jeton Codex. La session se connecte une fois à la main
dans le profil Edge-ChatGPT, distinct des profils Vinted. Le programme lit
uniquement l'écran visible : jamais de cookies, jamais de jetons internes,
jamais d'API non documentée. Captcha, blocage ou limite : on s'arrête et le
repli local prend le relais. Rythme humain, pas de rafale.
"""
from __future__ import annotations

import json
import os
import random
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from fichiers import ecrire_json, lire_json

FOURNISSEUR = "chatgpt_gratuit"
MODELE = "chatgpt-gratuit"
URL_CHAT = "https://chatgpt.com/"
HOTES_OK = frozenset(
    {
        "chatgpt.com",
        "www.chatgpt.com",
        "chat.openai.com",
        "auth.openai.com",
        "auth0.openai.com",
        "accounts.google.com",
        "appleid.apple.com",
        "login.microsoftonline.com",
        "login.live.com",
    }
)
INTERVALLE_MIN_S = 25.0
MAX_PAR_HEURE = 8
MAX_PAR_JOUR = 30
DELAI_REPONSE_S = 90.0
ATTENTE_CONNEXION_S = 15 * 60
PAUSE_AVANT_ENVOI_S = (0.6, 1.4)
PAUSE_APRES_SAISIE_S = (0.5, 1.1)
POLL_REPONSE_S = 1.0

MSG_DESACTIVE = "ChatGPT gratuit désactivé. Les textes restent générés en local."
MSG_CONNEXION = (
    "Connexion ChatGPT gratuit requise. Ouvre Edge-ChatGPT, connecte-toi une fois "
    "à ChatGPT (compte gratuit), puis reviens ici."
)
MSG_PRET = "ChatGPT gratuit prêt. Négociation et annonces peuvent l'utiliser, sans clé API."
MSG_LIMITE = (
    "Limite du palier gratuit atteinte. Repli local actif. Réessaie plus tard, sans forcer."
)
MSG_CAPTCHA = (
    "ChatGPT demande une vérification. Fais-la toi-même dans Edge-ChatGPT. "
    "Aucun contournement. Repli local en attendant."
)
MSG_OCCUPE = "Edge-ChatGPT est déjà ouvert. Ferme cette fenêtre puis réessaie."
MSG_FENETRE = (
    "Fenêtre Edge-ChatGPT ouverte. Connecte-toi à ChatGPT (compte gratuit), "
    "puis reviens ici. Aucun message n'est envoyé pendant cette étape."
)
MSG_RYTHME = "Pause anti-rafale : prochain appel ChatGPT dans quelques secondes. Repli local."
MSG_INDISPONIBLE = "Edge ou Playwright indisponible. Repli local."
MSG_ERREUR = "ChatGPT gratuit n'a pas répondu. Repli local."
MSG_ISOLEMENT = "Le profil ChatGPT doit rester distinct des profils Vinted."

_verrou = threading.Lock()
_processus = None
_pilote_factory = None
_horloge = time.time
_dormir = time.sleep
_alea = random.uniform


class ChatGPTGratuitIndisponible(Exception):
    """Raison lisible, sans secret."""


def _racine():
    return Path(__file__).resolve().parent


def fichier_reglages():
    return Path(os.environ.get("AUTOBUY_IA_REGLAGES") or _racine() / "ia_reglages.json")


def fichier_etat():
    return Path(os.environ.get("AUTOBUY_CHATGPT_ETAT") or _racine() / "chatgpt_gratuit_etat.json")


def profil():
    """Profil Edge réservé à ChatGPT, jamais celui d'achat ni de recherche Vinted."""
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "Resell-Autobuy" / "Edge-ChatGPT"
    return Path.home() / ".local" / "share" / "Resell-Autobuy" / "Edge-ChatGPT"


def _resoudre(chemin):
    try:
        return Path(os.path.expandvars(str(chemin))).expanduser().resolve()
    except OSError:
        return Path(os.path.expandvars(str(chemin)))


def verifier_isolation_profil(chemin=None):
    """Refuse d'ouvrir ChatGPT dans un profil Vinted."""
    cible = _resoudre(chemin or profil())
    interdits = []
    try:
        import edge_projet

        interdits.append(_resoudre(edge_projet.PROFIL))
    except Exception:
        pass
    try:
        from vinted_searcher import profil_navigateur

        interdits.append(_resoudre(profil_navigateur()))
    except Exception:
        pass
    if cible in interdits:
        raise ChatGPTGratuitIndisponible(MSG_ISOLEMENT)
    nom = cible.name.lower()
    if nom in {"edge", "edge-recherche"} or "chatgpt" not in nom:
        raise ChatGPTGratuitIndisponible(MSG_ISOLEMENT)
    return True


def lire_reglages():
    chemin = fichier_reglages()
    try:
        data = lire_json(chemin)
    except FileNotFoundError:
        return {}
    except (OSError, TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    actif = data.get("chatgpt_gratuit")
    if type(actif) is not bool:
        return {}
    return dict(chatgpt_gratuit=actif)


def enregistrer_activation(actif):
    if type(actif) is not bool:
        raise ValueError("Activation ChatGPT gratuit : vrai ou faux uniquement.")
    chemin = fichier_reglages()
    chemin.parent.mkdir(parents=True, exist_ok=True)
    ecrire_json(chemin, dict(chatgpt_gratuit=actif), indent=2)
    _noter_etat(dernier_message=MSG_PRET if actif else MSG_DESACTIVE)
    return statut()


def fusionner_cfg(cfg=None):
    """Applique l'interrupteur CRM. N'ajoute aucun secret."""
    out = dict(cfg or {})
    extra = lire_reglages()
    if extra.get("chatgpt_gratuit") is True:
        out["ia_active"] = True
        out["ia_fournisseur"] = FOURNISSEUR
        return out
    if extra.get("chatgpt_gratuit") is False:
        if str(out.get("ia_fournisseur") or "").strip().lower() == FOURNISSEUR:
            out["ia_fournisseur"] = ""
            out["ia_active"] = False
    return out


def actif(cfg=None):
    cfg = fusionner_cfg(cfg)
    return bool(cfg.get("ia_active")) and str(cfg.get("ia_fournisseur") or "").strip().lower() == FOURNISSEUR


def _etat_vide():
    return dict(
        connexion="inconnu",
        dernier_appel=0.0,
        appels=[],
        dernier_statut="desactive",
        dernier_message=MSG_DESACTIVE,
        captcha=False,
        limite_distante=False,
    )


def lire_etat():
    try:
        data = lire_json(fichier_etat())
    except FileNotFoundError:
        return _etat_vide()
    except (OSError, TypeError, ValueError):
        return _etat_vide()
    if not isinstance(data, dict):
        return _etat_vide()
    base = _etat_vide()
    base.update({k: data[k] for k in base if k in data})
    appels = base.get("appels")
    if not isinstance(appels, list):
        base["appels"] = []
    else:
        propres = []
        for x in appels:
            try:
                propres.append(float(x))
            except (TypeError, ValueError):
                continue
        base["appels"] = propres[-200:]
    try:
        base["dernier_appel"] = float(base.get("dernier_appel") or 0)
    except (TypeError, ValueError):
        base["dernier_appel"] = 0.0
    return base


def _noter_etat(**maj):
    etat = lire_etat()
    etat.update(maj)
    chemin = fichier_etat()
    try:
        chemin.parent.mkdir(parents=True, exist_ok=True)
        ecrire_json(chemin, etat, indent=2)
    except OSError:
        pass
    return etat


def _appels_recents(etat, maintenant, fenetre):
    return [t for t in etat.get("appels") or [] if maintenant - t < fenetre]


def quota(etat=None, maintenant=None):
    etat = etat or lire_etat()
    maintenant = _horloge() if maintenant is None else maintenant
    heure = _appels_recents(etat, maintenant, 3600)
    jour = _appels_recents(etat, maintenant, 86400)
    reste_pause = max(0.0, INTERVALLE_MIN_S - (maintenant - float(etat.get("dernier_appel") or 0)))
    return dict(
        heure=len(heure),
        jour=len(jour),
        max_heure=MAX_PAR_HEURE,
        max_jour=MAX_PAR_JOUR,
        pause_restante_s=round(reste_pause, 1),
        limite_locale=len(heure) >= MAX_PAR_HEURE or len(jour) >= MAX_PAR_JOUR,
    )


def profil_occupe(chemin=None):
    """Edge garde `lockfile` tant que ce profil est ouvert."""
    try:
        with open(Path(chemin or profil()) / "lockfile", "r+b"):
            return False
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _actif_processus():
    return _processus is not None and _processus.poll() is None


def statut(cfg=None):
    """État public en français. Aucun secret, aucun cookie, aucun jeton."""
    cfg = fusionner_cfg(cfg)
    etat = lire_etat()
    q = quota(etat)
    allume = actif(cfg)
    connexion = str(etat.get("connexion") or "inconnu")
    if not allume:
        code, message = "desactive", MSG_DESACTIVE
    elif etat.get("captcha"):
        code, message = "captcha", MSG_CAPTCHA
    elif etat.get("limite_distante") or q["limite_locale"]:
        code, message = "limite", MSG_LIMITE
    elif _actif_processus() or profil_occupe():
        code, message = "occupe", MSG_FENETRE
    elif connexion == "connecte":
        code, message = "pret", MSG_PRET
    elif connexion == "connexion_requise":
        code, message = "connexion_requise", MSG_CONNEXION
    elif connexion == "indisponible":
        code, message = "indisponible", MSG_INDISPONIBLE
    else:
        code, message = "connexion_requise", MSG_CONNEXION
    return dict(
        chatgpt_gratuit=allume,
        connexion=code,
        message=message,
        pret=bool(allume and code == "pret"),
        connexion_manuelle=True,
        profil="Edge-ChatGPT",
        quota=q,
        modele=MODELE,
    )


def extraire_json(texte):
    """Premier objet JSON d'une réponse ChatGPT, éventuellement dans un bloc markdown."""
    brut = str(texte or "").strip()
    if not brut:
        raise ChatGPTGratuitIndisponible("réponse vide")
    bloc = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", brut, re.S)
    candidat = bloc.group(1) if bloc else brut
    try:
        data = json.loads(candidat)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    debut, fin = candidat.find("{"), candidat.rfind("}")
    if debut >= 0 and fin > debut:
        try:
            data = json.loads(candidat[debut : fin + 1])
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
    raise ChatGPTGratuitIndisponible("réponse illisible")


def _hote_ok(url):
    from urllib.parse import urlsplit

    u = urlsplit(str(url or ""))
    return u.scheme == "https" and (u.hostname or "").lower() in HOTES_OK


def _pause(bornes):
    bas, haut = bornes
    _dormir(float(_alea(bas, haut)))


def _controler_rythme(etat, maintenant):
    q = quota(etat, maintenant)
    if etat.get("captcha"):
        raise ChatGPTGratuitIndisponible(MSG_CAPTCHA)
    if etat.get("limite_distante") or q["limite_locale"]:
        raise ChatGPTGratuitIndisponible(MSG_LIMITE)
    if q["pause_restante_s"] > 0:
        raise ChatGPTGratuitIndisponible(MSG_RYTHME)
    if _actif_processus() or (profil_occupe() and _pilote_factory is None):
        raise ChatGPTGratuitIndisponible(MSG_OCCUPE)


def _fabriquer_pilote():
    if os.environ.get("AUTOBUY_CHATGPT_SANS_NAVIGATEUR") == "1" and _pilote_factory is None:
        raise ChatGPTGratuitIndisponible(MSG_INDISPONIBLE)
    if _pilote_factory is not None:
        return _pilote_factory()
    return PiloteEdge()


def demander(consigne, donnees="", delai=DELAI_REPONSE_S):
    """Un message, rythme humain. Lève ChatGPTGratuitIndisponible si repli."""
    texte = (str(consigne or "").strip() + "\n\n" + str(donnees or "").strip()).strip()
    if not texte:
        raise ChatGPTGratuitIndisponible("demande vide")
    if len(texte) > 12000:
        texte = texte[:12000]
    with _verrou:
        maintenant = _horloge()
        etat = lire_etat()
        _controler_rythme(etat, maintenant)
        verifier_isolation_profil()
        pilote = _fabriquer_pilote()
        try:
            pilote.ouvrir()
            if not _hote_ok(pilote.url()):
                raise ChatGPTGratuitIndisponible(MSG_ERREUR)
            if pilote.captcha_visible():
                _noter_etat(captcha=True, connexion="captcha", dernier_statut="captcha", dernier_message=MSG_CAPTCHA)
                raise ChatGPTGratuitIndisponible(MSG_CAPTCHA)
            if pilote.limite_atteinte():
                _noter_etat(
                    limite_distante=True,
                    dernier_statut="limite",
                    dernier_message=MSG_LIMITE,
                )
                raise ChatGPTGratuitIndisponible(MSG_LIMITE)
            if not pilote.session_prete():
                _noter_etat(
                    connexion="connexion_requise",
                    dernier_statut="connexion_requise",
                    dernier_message=MSG_CONNEXION,
                    captcha=False,
                )
                raise ChatGPTGratuitIndisponible(MSG_CONNEXION)
            _pause(PAUSE_AVANT_ENVOI_S)
            reponse = pilote.envoyer(texte, delai=delai)
            if pilote.captcha_visible():
                _noter_etat(captcha=True, dernier_statut="captcha", dernier_message=MSG_CAPTCHA)
                raise ChatGPTGratuitIndisponible(MSG_CAPTCHA)
            if pilote.limite_atteinte():
                _noter_etat(limite_distante=True, dernier_statut="limite", dernier_message=MSG_LIMITE)
                raise ChatGPTGratuitIndisponible(MSG_LIMITE)
            propre = " ".join(str(reponse or "").split())
            if len(propre) < 2:
                raise ChatGPTGratuitIndisponible(MSG_ERREUR)
            appels = list(etat.get("appels") or [])
            appels.append(_horloge())
            _noter_etat(
                connexion="connecte",
                dernier_appel=_horloge(),
                appels=appels[-200:],
                dernier_statut="pret",
                dernier_message=MSG_PRET,
                captcha=False,
                limite_distante=False,
            )
            return str(reponse).strip()
        except ChatGPTGratuitIndisponible:
            raise
        except Exception as exc:
            _noter_etat(dernier_statut="erreur", dernier_message=MSG_ERREUR)
            raise ChatGPTGratuitIndisponible(MSG_ERREUR) from exc
        finally:
            try:
                pilote.fermer()
            except Exception:
                pass


def demander_json(consigne, donnees, schema, delai=DELAI_REPONSE_S):
    consigne_json = (
        str(consigne or "").strip()
        + " Réponds uniquement avec un objet JSON valide, sans markdown, "
        "avec exactement les clés : "
        + ", ".join(schema.get("required") or [])
        + "."
    )
    brut = demander(consigne_json, json.dumps(donnees, ensure_ascii=False), delai=delai)
    data = extraire_json(brut)
    if any(cle not in data for cle in schema.get("required") or []):
        raise ChatGPTGratuitIndisponible("réponse illisible")
    return data


def lancer_connexion(*, action_explicite=False):
    """Ouvre Edge-ChatGPT pour une connexion manuelle. N'envoie aucun message."""
    global _processus
    if action_explicite is not True:
        raise ValueError("Action explicite requise pour ouvrir ChatGPT dans Edge.")
    verifier_isolation_profil()
    if _actif_processus() or profil_occupe():
        raise ValueError(MSG_OCCUPE)
    if os.environ.get("AUTOBUY_CHATGPT_SANS_NAVIGATEUR") == "1" and _pilote_factory is None:
        raise ValueError(MSG_INDISPONIBLE)
    _noter_etat(dernier_statut="occupe", dernier_message=MSG_FENETRE)
    if _pilote_factory is not None:
        # Tests : pas de vrai processus, on simule une fenêtre déjà gérée.
        _noter_etat(connexion="connexion_requise", dernier_message=MSG_CONNEXION)
        return statut()
    _processus = subprocess.Popen(
        [sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "--connexion"],
        cwd=str(_racine()),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    out = statut()
    out["message"] = MSG_FENETRE
    out["connexion"] = "occupe"
    return out


# --- Détection d'écran : texte visible uniquement. ---

_JS_VISIBLE = r"""() => {
  const visible = e => e && e.getClientRects().length > 0;
  const texte = (document.body && document.body.innerText || '').slice(0, 8000);
  const boutons = [...document.querySelectorAll('button, a')]
    .filter(visible)
    .map(e => (e.innerText || e.getAttribute('aria-label') || '').trim())
    .filter(Boolean)
    .slice(0, 40);
  const motDePasse = [...document.querySelectorAll('input[type="password"]')].some(visible);
  const composer = [...document.querySelectorAll('#prompt-textarea, textarea, div[contenteditable="true"]')]
    .some(visible);
  return { texte, boutons, motDePasse, composer, url: location.href };
}"""


def interpreter_ecran(info):
    """Classe l'écran ChatGPT à partir du texte visible. Aucun cookie."""
    info = dict(info or {})
    texte = str(info.get("texte") or "")
    bas = texte.lower()
    boutons = " ".join(str(b) for b in (info.get("boutons") or [])).lower()
    if re.search(
        r"captcha|verify you are human|vérifiez que vous êtes humain|just a moment|attention required|cf-challenge",
        bas,
    ):
        return "captcha"
    if re.search(
        r"you've reached|you have reached|usage limit|limite d'utilisation|trop de messages|"
        r"try again later|réessayez plus tard|plus de messages gratuits|hit your limit",
        bas,
    ):
        return "limite"
    if info.get("motDePasse") or re.search(
        r"\b(log in|sign up|se connecter|s'inscrire|connexion)\b", boutons
    ):
        if not info.get("composer"):
            return "connexion_requise"
    if info.get("composer"):
        return "connecte"
    if re.search(r"\b(log in|sign up|se connecter|s'inscrire)\b", bas):
        return "connexion_requise"
    return "inconnu"


class PiloteEdge:
    """Pilote Playwright de l'interface chatgpt.com. Fenêtre visible, rythme humain."""

    def __init__(self, chemin_profil=None):
        self.chemin = Path(chemin_profil or profil())
        self._pw = None
        self._ctx = None
        self._page = None

    def ouvrir(self):
        from playwright.sync_api import sync_playwright

        verifier_isolation_profil(self.chemin)
        self.chemin.mkdir(parents=True, exist_ok=True)
        try:
            self._pw = sync_playwright().start()
            self._ctx = self._pw.chromium.launch_persistent_context(
                str(self.chemin),
                channel="msedge",
                headless=False,
                locale="fr-FR",
                timezone_id="Europe/Paris",
                viewport=None,
                args=["--no-first-run", "--no-default-browser-check", "--start-maximized"],
            )
            self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
            self._page.goto(URL_CHAT, wait_until="domcontentloaded", timeout=45000)
            _dormir(1.2)
        except ChatGPTGratuitIndisponible:
            self.fermer()
            raise
        except Exception as exc:
            self.fermer()
            raise ChatGPTGratuitIndisponible(MSG_INDISPONIBLE) from exc

    def fermer(self):
        try:
            if self._ctx is not None:
                self._ctx.close()
        finally:
            if self._pw is not None:
                self._pw.stop()
            self._pw = self._ctx = self._page = None

    def url(self):
        return self._page.url if self._page is not None else ""

    def _ecran(self):
        try:
            return self._page.evaluate(_JS_VISIBLE)
        except Exception:
            return {}

    def session_prete(self):
        return interpreter_ecran(self._ecran()) == "connecte"

    def captcha_visible(self):
        return interpreter_ecran(self._ecran()) == "captcha"

    def limite_atteinte(self):
        return interpreter_ecran(self._ecran()) == "limite"

    def envoyer(self, texte, delai=DELAI_REPONSE_S):
        page = self._page
        if page is None:
            raise ChatGPTGratuitIndisponible(MSG_ERREUR)
        hote = ""
        try:
            from urllib.parse import urlsplit

            hote = (urlsplit(page.url).hostname or "").lower()
        except Exception:
            hote = ""
        if hote not in {"chatgpt.com", "www.chatgpt.com", "chat.openai.com"}:
            raise ChatGPTGratuitIndisponible(MSG_ERREUR)
        champ = None
        for selecteur in ("#prompt-textarea", "div[contenteditable='true']", "textarea"):
            loc = page.locator(selecteur).first
            try:
                if loc.count() and loc.is_visible():
                    champ = loc
                    break
            except Exception:
                continue
        if champ is None:
            raise ChatGPTGratuitIndisponible(MSG_CONNEXION)
        champ.click(timeout=8000)
        _pause((0.2, 0.5))
        page.keyboard.insert_text(str(texte))
        _pause(PAUSE_APRES_SAISIE_S)
        envoye = False
        for selecteur in (
            'button[data-testid="send-button"]',
            'button[aria-label*="Send"]',
            'button[aria-label*="Envoyer"]',
            'button[aria-label*="envoyer"]',
        ):
            bouton = page.locator(selecteur).first
            try:
                if bouton.count() and bouton.is_visible() and bouton.is_enabled():
                    bouton.click(timeout=5000)
                    envoye = True
                    break
            except Exception:
                continue
        if not envoye:
            raise ChatGPTGratuitIndisponible(MSG_ERREUR)
        return self._attendre_reponse(delai)

    def _attendre_reponse(self, delai):
        page = self._page
        fin = time.monotonic() + float(delai or DELAI_REPONSE_S)
        dernier = ""
        stable = 0
        while time.monotonic() < fin:
            if self.captcha_visible() or self.limite_atteinte():
                return dernier
            texte = self._lire_dernier_assistant()
            if texte and texte == dernier:
                stable += 1
                if stable >= 2 and not self._generation_en_cours():
                    return texte
            else:
                stable = 0
                dernier = texte
            _dormir(POLL_REPONSE_S)
        if dernier:
            return dernier
        raise ChatGPTGratuitIndisponible("réponse trop lente")

    def _generation_en_cours(self):
        page = self._page
        for selecteur in (
            'button[aria-label*="Stop"]',
            'button[aria-label*="Arrêter"]',
            'button[data-testid="stop-button"]',
        ):
            try:
                loc = page.locator(selecteur).first
                if loc.count() and loc.is_visible():
                    return True
            except Exception:
                continue
        return False

    def _lire_dernier_assistant(self):
        page = self._page
        try:
            messages = page.locator('[data-message-author-role="assistant"]')
            n = messages.count()
            if n:
                return (messages.nth(n - 1).inner_text(timeout=3000) or "").strip()
        except Exception:
            return ""
        return ""


def attendre_connexion(delai=ATTENTE_CONNEXION_S):
    """Ouvre chatgpt.com et attend que l'utilisateur se connecte. Aucun message envoyé."""
    verifier_isolation_profil()
    pilote = None
    try:
        pilote = _fabriquer_pilote()
        pilote.ouvrir()
        fin = time.monotonic() + float(delai)
        while time.monotonic() < fin:
            if not _hote_ok(pilote.url()) and pilote.url():
                _dormir(1.5)
                continue
            if pilote.captcha_visible():
                _noter_etat(captcha=True, connexion="captcha", dernier_message=MSG_CAPTCHA)
            elif pilote.session_prete():
                _noter_etat(
                    captcha=False,
                    connexion="connecte",
                    dernier_statut="pret",
                    dernier_message=MSG_PRET,
                    limite_distante=False,
                )
                return True
            else:
                _noter_etat(
                    connexion="connexion_requise",
                    dernier_statut="connexion_requise",
                    dernier_message=MSG_CONNEXION,
                )
            _dormir(2.0)
        return False
    except ChatGPTGratuitIndisponible as exc:
        _noter_etat(connexion="indisponible", dernier_statut="indisponible", dernier_message=str(exc) or MSG_INDISPONIBLE)
        return False
    except Exception:
        _noter_etat(connexion="indisponible", dernier_statut="indisponible", dernier_message=MSG_INDISPONIBLE)
        return False
    finally:
        try:
            if pilote is not None:
                pilote.fermer()
        except Exception:
            pass


if __name__ == "__main__":
    if "--connexion" in sys.argv:
        ok = attendre_connexion()
        raise SystemExit(0 if ok else 1)
    print(json.dumps(statut(), ensure_ascii=False, indent=2))
