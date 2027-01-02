"""Scraper Vinted : RAM DDR5 16 Go à 50 € au plus et iPhone 11 à 15 cassés, mini compris.

Une passe = une recherche : pages du catalogue, puis fiches nouvelles ou en baisse,
déposées dans <root>/entree/*.json que ``searcher.scan`` analyse.

- Pagination : la page suivante n'est lue que si rien n'est déjà connu sur la première,
  c'est-à-dire s'il manque peut-être des annonces depuis le dernier passage.
- Reprise : la rotation, le volume du jour et une pause en cours sont sur disque.
  Une fiche n'est marquée vue qu'après son dépôt.
- Rythme : délais aléatoires, pages limitées par heure et par jour.
- Blocage : pause de 30 min à 4 h et alerte au propriétaire, puis deux fois moins vite
  pendant 6 h. Aucun contournement de captcha ni de protection.

Profil anonyme ``Edge-Recherche`` uniquement. La lecture des pages est dans vinted_searcher.
"""
from __future__ import annotations

import logging
import math
import random
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

import acces_vinted
import calibrage_autobuy
import vinted_searcher as vs
from alerte_fonctionne import PLAFOND_LIVRE
from couts_reparation import FRAIS_PORT
from fichiers import ecrire_json, lire_json
from fiscalite_resell import FUSEAU
from niches import AUTRE_TELEPHONE, MODELES_IGNORES, MODELES_IPHONE, RE_MODELE, modele_iphone, niches_actives, requetes_niche
from searcher import cents, config, plafond_recherche_centimes, source_vinted_active

LOG = logging.getLogger("scraper_vinted")
FICHIER_ETAT = "scraper_vinted_etat.json"
PRIX_MAX_DDR5 = 50.0
PAGES_MAX = 3                # pages de catalogue par recherche
FICHES_MAX = 8               # fiches ouvertes par passe ; le reste attend le passage suivant
# Recherches d'iPhone qui marchent (« iphone 14 » tout court) : peu de pages, pour laisser la place aux écrans cassés.
PAGES_MAX_MARCHE = 1
FICHES_MAX_MARCHE = 4
POIDS_MARCHE = (0.5, 0.25)   # revues deux fois moins souvent, quatre fois moins pour les modèles les moins rentables
PRIX_MIN_MARCHE = 40.0       # en dessous, surtout des coques et des arnaques
# Rythme baissé après le blocage Vinted du 01/01/2027 : ne pas remonter sans accord de Grok Bot.
PAGES_HEURE_MAX = 60
PAGES_JOUR_MAX = 600
HISTORIQUE_H = 48            # heures gardées pour le suivi
ESSAIS_FICHE_MAX = 3
ILLISIBLES_MAX = 8           # fiches vides d'affilée : on n'en abandonne plus aucune
NUIT = (23, 0, 1, 2, 3, 4, 5, 6)  # aucune page de 23 h à 7 h, heure de Paris
# Pages permises à chaque heure de Paris, de 0 h à 23 h (599 hors nuit) : le soir d'abord.
QUOTA_HEURE = (25,) * 12 + (35,) * 2 + (26,) * 4 + (60,) * 5 + (25,)
DELAI_PAGE_S = (3.0, 8.0)    # entre deux pages d'une même passe
REVISITE_FREQUENTE_S = 180   # Vinted garde une recherche en mémoire environ 2 minutes
BLOCAGE_BASE_S = 24 * 3600   # au premier refus, plus aucune page pendant une journée
BLOCAGE_MAX_S = 72 * 3600
RALENTI_S = 24 * 3600
VIDES_MAX = 10               # recherches sans aucune annonce : la page Vinted a sans doute changé
RE_AUTRE_IPHONE = re.compile(r"\bi\s*phone\s*(?:[4-9]|10|1[6-9]|x[rs]?|se)\b", re.I)


class SessionConnectee(vs.BlocageVinted):
    """Un compte est connecté dans le profil de recherche, qui doit rester anonyme."""


# ---------------------------------------------------------------- Recherches


def qui_marche(texte):
    """« iphone 14 » sans panne : cherche les téléphones qui fonctionnent, vendus sous le prix."""
    return texte.lower() in {m.lower() for m in MODELES_IPHONE}


def _table(cfg):
    try:
        return calibrage_autobuy.charger(cfg.get("_root"))
    except calibrage_autobuy.CalibrageInvalide:
        return None


def _prix_max_marche(modele, table):
    """Revente − frais d'achat − marge du calibrage, et jamais plus que le plafond port compris."""
    return min(calibrage_autobuy.prix_max_iphone(modele, cfg=table) or 0.0, math.floor(PLAFOND_LIVRE - FRAIS_PORT))


def _recherches_marche(cfg):
    """Un modèle par recherche, le plus rentable d'abord. En dernier, ceux dont le plafond
    ne laisse passer que des prix suspects (moins de 60 % de la revente)."""
    table, rangs = _table(cfg), []
    for m in MODELES_IPHONE:
        maxi, revente = _prix_max_marche(m, table), calibrage_autobuy.revente_iphone(m, cfg=table) or 0.0
        if m not in MODELES_IGNORES and maxi > PRIX_MIN_MARCHE:
            rangs.append((maxi < 0.6 * revente, maxi - revente, m.lower()))
    return [texte for *_, texte in sorted(rangs)]


def recherches(cfg):
    """Requêtes des réglages, complétées pour couvrir chaque iPhone de 11 à 15 : écran cassé, puis qui marche."""
    textes = list(vs.requetes_catalogue(cfg))
    if "iphone" in niches_actives(cfg):
        connues = {t.lower() for t in textes}
        textes += [q for q in (f"{m} écran cassé".lower() for m in MODELES_IPHONE) if q not in connues]
        textes += [q for q in _recherches_marche(cfg) if q not in connues]
    return [t for t in textes if modele_iphone(t) not in MODELES_IGNORES]


def recherches_par_niche(cfg):
    """Les mêmes requêtes, rangées par niche active pour la page Niches du CRM.

    Une requête qui ne relève d'aucune niche active n'apparaît dans aucun groupe."""
    actives, groupes = niches_actives(cfg), {}
    ddr5 = {q.lower() for q in requetes_niche("ddr5")}
    for texte in recherches(cfg):
        bas = texte.lower()
        if "iphone" in bas:
            niche = "iphone"
        elif "ddr4" in bas:
            niche = "ddr4"
        elif bas in ddr5 or re.search(r"ddr ?5", bas):
            niche = "ddr5"
        else:
            continue
        if niche in actives:
            groupes.setdefault(niche, []).append(texte)
    return groupes


def frequentes(textes):
    """Les recherches larges, revues plus souvent : elles montrent les nouveautés de tous les modèles."""
    iphone = [t for t in textes if "iphone" in t.lower() and not RE_MODELE.search(t)]
    ram = [t for t in textes if "iphone" not in t.lower()]
    return iphone[:1] + ram[:1]


def bornes(cfg, texte):
    """(prix minimum, prix maximum) en euros. Le moteur de rentabilité décide ensuite."""
    plafond = plafond_recherche_centimes(cfg) / 100
    if "iphone" not in texte.lower():
        return 0.0, plafond if "ddr4" in texte.lower() else min(PRIX_MAX_DDR5, plafond)
    mini, maxi = vs._bornes_recherche_iphone(cfg, texte)
    if maxi <= 0 and qui_marche(texte):
        return PRIX_MIN_MARCHE, _prix_max_marche(modele_iphone(texte), _table(cfg)) or plafond
    if maxi <= 0:
        table = _table(cfg)
        modele = modele_iphone(texte)
        maxi = calibrage_autobuy.prix_max_iphone(modele, cfg=table) or plafond
        if str(modele).startswith("iPhone 11"):  # rentable seulement à très bas prix
            mini = float((table or calibrage_autobuy.DEFAUTS_JSON)["prix_plancher_iphone_euros"])
    return (mini if mini <= maxi else 0.0), maxi


def url_recherche(cfg, texte, page=1):
    mini, maxi = bornes(cfg, texte)
    params = {"search_text": texte, "order": "newest_first", "price_to": f"{maxi:.2f}"}
    if mini > 0:
        params["price_from"] = f"{mini:.2f}"
    if page > 1:
        params["page"] = page
    return f"{vs.VINTED}/catalog?" + urlencode(params)


_AUTRE_APPAREIL = re.compile(
    r"ddr|\b(?:ram|go ?pro|hero|mac|macbook|ipad|watch|pc|ssd)\b", re.I
)


def hors_cible(titre, cfg=None):
    """Accessoire, iPhone hors 11 à 15 ou modèle ignoré, reconnu au titre : inutile d'ouvrir la fiche."""
    # « Apple 13 » se lit comme « iPhone 13 », pour les modèles écartés ci-dessous.
    titre = re.sub(r"\bapple\s*(?=1[1-6]\b)", "iPhone ", str(titre or ""), flags=re.I)
    if modele_iphone(titre) in MODELES_IGNORES:
        return True
    if RE_AUTRE_IPHONE.search(titre) and not RE_MODELE.search(titre):
        return True
    # La liste des rebuts RAM (« hs », « ddr4 »…) ne juge pas un téléphone.
    # « 13 Pro Max écran HS » : la fiche dira si c'est un iPhone.
    pro_nu = re.search(r"\b1[1-5]\s*pro\b", titre, re.I) and not _AUTRE_APPAREIL.search(titre)
    if pro_nu and AUTRE_TELEPHONE.search(titre) and not re.search(r"\bi\s*phone\b", titre, re.I):
        return True  # « OnePlus 13 Pro », « Xiaomi 13 Pro »
    if pro_nu or re.search(r"\bi\s*phone\b|\bt[ée]l[ée]phone\b|\bsmartphone\b", titre, re.I):
        from analyse_claude import pas_un_telephone

        return pas_un_telephone(titre)
    if re.search(r"\b(?:lr|r)dimm\b", titre, re.I):  # mémoire de serveur
        return True
    titre = re.sub(r"\bnon[ -]?ecc\b", " ", titre, flags=re.I)
    if re.search(r"ddr[ -]?5", titre, re.I):
        titre = re.sub(r"ddr[ -]?[34]", " ", titre, flags=re.I)  # « upgrade de DDR4 »
    elif cfg is not None and "ddr4" in niches_actives(cfg):
        titre = re.sub(r"ddr[ -]?4", " ", titre, flags=re.I)
    return vs.catalogue_junk(titre)


# ---------------------------------------------------------------- État sur disque


def _nombre(valeur):
    bon = isinstance(valeur, (int, float)) and not isinstance(valeur, bool) and math.isfinite(valeur)
    return max(0, valeur) if bon else 0


def lire_etat(root):
    """État enregistré. Un fichier absent ou abîmé repart de zéro, sans planter."""
    try:
        brut = lire_json(Path(root) / FICHIER_ETAT)
    except (OSError, ValueError):
        brut = {}
    brut = brut if isinstance(brut, dict) else {}
    etat = {k: _nombre(brut.get(k)) for k in ("blocages", "reprise_ts", "ralenti_ts", "erreurs", "essai_ts", "vides", "illisibles",
                                              "pages_heure", "pages_jour")}
    etat.update({k: str(brut.get(k) or "") for k in ("heure", "jour", "motif")})
    for cle in ("vues", "fiches_ratees", "reportees", "pages_par_heure"):
        valeurs = brut.get(cle)
        etat[cle] = {str(k): _nombre(v) for k, v in valeurs.items()} if isinstance(valeurs, dict) else {}
    return etat


def ecrire_etat(root, etat):
    ecrire_json(Path(root) / FICHIER_ETAT, etat, indent=1)


def _tourner_compteurs(etat, ts):
    heure = datetime.fromtimestamp(ts, FUSEAU).strftime("%Y-%m-%d %H")
    if etat["heure"] != heure:
        etat.update(heure=heure, pages_heure=0)
    if etat["jour"] != heure[:10]:
        etat.update(jour=heure[:10], pages_jour=0)


def volume_atteint(etat, ts=None):
    _tourner_compteurs(etat, time.time() if ts is None else ts)
    return etat["pages_heure"] >= _quota(etat) or etat["pages_jour"] >= PAGES_JOUR_MAX


def _quota(etat):
    heure = int(etat["heure"][-2:])
    return 0 if heure in NUIT else min(PAGES_HEURE_MAX, QUOTA_HEURE[heure])


def delai_passe(etat, pages, intervalle, ts=None):
    """Attente après une passe : étale les pages restantes sur la fin de l'heure."""
    ts = time.time() if ts is None else ts
    _tourner_compteurs(etat, ts)
    secondes, restantes = 3600 - ts % 3600, _quota(etat) - etat["pages_heure"]
    if restantes <= 0:
        return intervalle
    return max(intervalle, min(secondes, secondes * pages / restantes * random.uniform(0.8, 1.2)))


def compter_page(root, etat):
    """Avant chaque lecture : une page qui échoue compte aussi."""
    _tourner_compteurs(etat, time.time())
    etat["pages_heure"] += 1
    etat["pages_jour"] += 1
    par_heure = dict(etat.get("pages_par_heure") or {}, **{etat["heure"]: etat["pages_heure"]})
    etat["pages_par_heure"] = dict(sorted(par_heure.items())[-HISTORIQUE_H:])  # lu par suivi_relance.py
    ecrire_etat(root, etat)


def attente_due(etat, ts=None):
    """(secondes à attendre, raison) avant la prochaine lecture."""
    ts = time.time() if ts is None else ts
    for cle, raison in (("reprise_ts", "bloque"), ("essai_ts", "erreur")):
        if etat[cle] > ts:
            return etat[cle] - ts, raison
    return (60.0, "volume") if volume_atteint(etat, ts) else (0.0, "")


def choisir(textes, etat, ts=None):
    """Une passe sur deux, une recherche large si elle date de plus de 3 minutes. Sinon celle qui attend
    depuis le plus longtemps, les iPhone qui marchent comptant moins que les écrans cassés et la RAM."""
    ts = time.time() if ts is None else ts
    vue = lambda t: etat["vues"].get(t, 0)
    larges = frequentes(textes)
    dues = [t for t in larges if ts - vue(t) >= REVISITE_FREQUENTE_S]
    derniere = max(textes, key=vue)
    # Sans cette alternance, les deux larges prennent toutes les passes : à 25 pages par heure, elles sont toujours dues.
    if dues and not (derniere in larges and vue(derniere)):
        return min(dues, key=vue)
    marche = [t for t in textes if qui_marche(t)]
    poids = {t: POIDS_MARCHE[i >= len(marche) / 2] for i, t in enumerate(marche)}
    reste = [t for t in textes if t not in larges] or textes
    return max(reste, key=lambda t: (ts - vue(t)) * poids.get(t, 1.0))


# ---------------------------------------------------------------- Une passe


def _souffler(root, arret):
    return vs._pause(root, random.uniform(*DELAI_PAGE_S), arret)


def lire_recherche(root, cfg, page, texte, etat, arret=None, deja_visitee=True):
    """(annonces sans doublon, de la plus récente à la plus ancienne ; pagination coupée ?)."""
    annonces, coupee = {}, False
    suite = texte in etat["reportees"]  # des annonces attendent peut-être en page 2 ou 3
    for numero in range(1, (PAGES_MAX_MARCHE if qui_marche(texte) else PAGES_MAX) + 1):
        if numero > 1 and (volume_atteint(etat) or not _souffler(root, arret)):
            coupee = True
            break
        compter_page(root, etat)
        try:
            lot = vs.lire_catalogue_page(page, cfg, texte, url=url_recherche(cfg, texte, numero))
        except vs.BlocageVinted:
            raise
        except Exception:
            if not annonces:
                raise
            LOG.warning("Page %d illisible, on garde les précédentes", numero)
            coupee = True
            break
        if vs.session_recherche_connectee(page):
            raise SessionConnectee("compte Vinted connecté dans Edge-Recherche, déconnecte-le")
        nouvelles = {x["id"]: x for x in lot if x["id"] not in annonces}
        annonces.update(nouvelles)
        if not nouvelles or not deja_visitee or (not suite and any(vs.prix_vu(root, x["id"])[0] for x in lot)):
            break
    return list(annonces.values()), coupee


def _centimes(prix):
    try:
        return cents(prix) if prix else None
    except (TypeError, ValueError):
        return None


def _ouvrir_fiche(root, page, annonce, etat):
    """Fiche lue, None si elle est vide, ou False s'il faudra réessayer."""
    compter_page(root, etat)
    try:
        fiche = vs.lire_fiche_page(page, annonce["url"])
    except vs.BlocageVinted:
        raise
    except Exception as exc:
        essais = etat["fiches_ratees"].get(annonce["id"], 0) + 1
        LOG.warning("Fiche %s illisible (%s, essai %d)", annonce["id"], type(exc).__name__, essais)
        if essais < ESSAIS_FICHE_MAX:
            etat["fiches_ratees"][annonce["id"]] = essais
            if vs._est_timeout_playwright(exc):
                return False
            raise
        etat["fiches_ratees"].pop(annonce["id"], None)
        return None
    if not (fiche or {}).get("disparue") and not (fiche and vs._prix_texte(fiche.get("prix"))):
        # Page vide, erreur du site ou sans prix : on la relira.
        etat["illisibles"] += 1
        essais = etat["fiches_ratees"].get(annonce["id"], 0) + 1
        LOG.warning("Fiche %s vide ou sans prix (essai %d)", annonce["id"], essais)
        if etat["illisibles"] >= ILLISIBLES_MAX:
            return False
        if essais < ESSAIS_FICHE_MAX:
            etat["fiches_ratees"][annonce["id"]] = essais
            return False
    else:
        etat["illisibles"] = 0
    etat["fiches_ratees"].pop(annonce["id"], None)
    return None if (fiche or {}).get("disparue") else fiche


def _deposer(root, annonce, fiche, prix):
    """Dépose la fiche pour l'analyse. False si elle est inutilisable."""
    if not (fiche.get("photos") or fiche.get("photo_urls")):
        fiche = dict(fiche, photos=annonce.get("photos") or [])
    try:
        payload = vs.fiche_vers_json(annonce["url"], fiche)
    except (TypeError, ValueError):
        return False
    _, ancien = vs.prix_vu(root, annonce["id"])
    if ancien and prix and prix < ancien:
        payload["baisse_pct"] = vs.baisse_pct(ancien, prix)
    vs.ecrire_annonce(root, payload)
    return True


def traiter(root, page, annonces, etat, arret=None, cfg=None, fiches_max=FICHES_MAX):
    """Ouvre les fiches nouvelles ou en baisse. Renvoie None si la passe est interrompue."""
    bilan = dict(catalogue=len(annonces), connus=0, depots=0, ecartees=0, reportees=0)
    ouvertes = 0
    for x in annonces:
        if vs._doit_arreter(root, arret):
            return None
        if not vs.doit_revoir(root, x["id"], x.get("prix")):
            bilan["connus"] += 1
            continue
        prix = _centimes(x.get("prix"))
        if hors_cible(x.get("titre"), cfg):
            vs.marquer_vu(root, x["id"], prix)
            bilan["ecartees"] += 1
            continue
        if ouvertes >= fiches_max or volume_atteint(etat):
            bilan["reportees"] += 1  # pas marquée vue : reprise au passage suivant
            continue
        if not _souffler(root, arret):
            return None
        ouvertes += 1
        fiche = _ouvrir_fiche(root, page, x, etat)
        if fiche is False:
            bilan["reportees"] += 1
            continue
        if fiche and _deposer(root, x, fiche, prix):
            bilan["depots"] += 1
        else:
            bilan["ecartees"] += 1
        # Le prix du catalogue d'abord : c'est lui que doit_revoir compare.
        vs.marquer_vu(root, x["id"], prix or _centimes(vs._prix_texte((fiche or {}).get("prix"))))
    return bilan


def une_passe(root, cfg, page, etat, arret=None, texte=None):
    """Lit une recherche (``texte``, ou la prochaine à voir) et dépose ses nouveautés."""
    cfg = dict(cfg, _root=str(root))
    textes = recherches(cfg)
    etat["vues"] = {t: ts for t, ts in etat["vues"].items() if t in textes}
    texte = texte if texte in textes else choisir(textes, etat)
    deja_visitee = texte in etat["vues"]
    etat["vues"][texte] = time.time()  # même en échec : une recherche en panne ne bloque pas les autres
    etat["reportees"] = {t: v for t, v in etat["reportees"].items() if t in textes}
    annonces, coupee = lire_recherche(root, cfg, page, texte, etat, arret, deja_visitee)
    etat["reportees"][texte] = 1  # reste posé si la passe est interrompue
    bilan = traiter(root, page, annonces, etat, arret, cfg, FICHES_MAX_MARCHE if qui_marche(texte) else FICHES_MAX)
    if bilan is not None and not bilan["reportees"] and not coupee:
        del etat["reportees"][texte]
    etat["erreurs"] = 0
    etat["vides"] = 0 if annonces else etat["vides"] + 1
    if etat["ralenti_ts"] < time.time():
        etat["blocages"] = 0
    ecrire_etat(root, etat)
    return bilan


# ---------------------------------------------------------------- Blocages et boucle


def _signaler(root, cfg, *santes, scan=False, alerte=None):
    """Santé du CRM et surveillance : accessoires, jamais bloquantes."""
    try:
        import crm
        import watchdog_resell

        for composant, valeurs in santes:
            crm.noter_sante(root, composant, **valeurs)
        if scan:
            watchdog_resell.noter_scan(root, cfg, source="edge_recherche")
        if alerte:
            watchdog_resell.noter_alerte(root, cfg, type_=alerte[0], detail=alerte[1])
    except Exception as exc:
        LOG.warning("Santé non enregistrée (%s)", type(exc).__name__)


def enregistrer_blocage(root, cfg, etat, exc, ts=None):
    """Pause longue, enregistrée sur disque, et une seule alerte au propriétaire."""
    ts = time.time() if ts is None else ts
    etat["blocages"] += 1
    attente = min(BLOCAGE_MAX_S, BLOCAGE_BASE_S * 2 ** min(etat["blocages"] - 1, 5) * random.uniform(1, 1.25))
    etat.update(reprise_ts=ts + attente, ralenti_ts=ts + attente + RALENTI_S, motif=str(exc)[:200])
    ecrire_etat(root, etat)
    reprise = datetime.fromtimestamp(etat["reprise_ts"], FUSEAU).strftime("%d/%m à %H:%M")
    LOG.warning("Vinted demande une pause (%s). Reprise le %s. Aucun contournement.", exc, reprise)
    vs.alerter_blocage(f"Recherche Vinted en pause ({exc}). Reprise le {reprise}. Aucun contournement.", root=root)
    session = isinstance(exc, SessionConnectee)
    _signaler(root, cfg, ("searcher", dict(statut="bloque", detail=str(exc), erreurs=int(etat["blocages"]))),
              ("edge_recherche", dict(statut="bloque", detail=f"Reprise le {reprise}")),
              alerte=("expiration_session" if session else "captcha", str(exc)))


def blocage_externe(root, etat):
    """Vrai si un autre programme a mis Vinted en pause, par exemple une photo refusée. La recherche s'arrête aussi."""
    disque = lire_etat(root)
    if disque["reprise_ts"] <= max(etat["reprise_ts"], time.time()):
        return False
    etat.update({k: disque[k] for k in ("blocages", "reprise_ts", "ralenti_ts", "motif")})
    return True


class Navigateur:
    """Edge ouvert à la demande, toujours refermé."""

    def __init__(self):
        self.pw = self.ctx = self.page = None

    def ouvrir(self):
        if self.page is None:
            self.pw, self.ctx, self.page = vs._ouvrir_contexte()
        return self.page

    def perdu(self):
        return self.page is None or self.page.is_closed()

    def fermer(self):
        for objet, geste in ((self.ctx, "close"), (self.pw, "stop")):
            try:
                if objet is not None:
                    getattr(objet, geste)()
            except Exception as exc:
                LOG.warning("Fermeture d'Edge incomplète (%s)", type(exc).__name__)
        self.pw = self.ctx = self.page = None


def boucle_sync(root, cfg, arret=None):
    """Tourne jusqu'à STOP, PAUSE ou un changement de source."""
    root = Path(root)
    vs._ALERTE["root"] = root
    vs.verifier_isolation_profils()
    nav = Navigateur()
    etat = lire_etat(root)
    pause_signalee = None
    try:
        while not vs._doit_arreter(root, arret):
            try:
                cfg = config()
            except (OSError, ValueError):
                pass  # réglages en cours d'écriture : on garde les derniers
            if not source_vinted_active(cfg):
                return
            attente, raison = attente_due(etat)
            if attente:
                if raison != "erreur":
                    nav.fermer()
                    nuit = raison == "volume" and etat["heure"][-2:] in {f"{h:02}" for h in NUIT}
                    detail = (etat["motif"] if raison == "bloque" else "Pause de nuit, reprise à 7 h" if nuit
                              else "Volume de pages atteint, reprise automatique")
                    if pause_signalee != (raison, detail):  # une écriture par pause, pas une par minute
                        pause_signalee = (raison, detail)
                        _signaler(root, cfg, ("edge_recherche", dict(
                            statut="bloque" if raison == "bloque" else "pause", detail=detail)))
                vs._pause(root, min(attente, 60), arret)
                continue
            pause_signalee = None
            try:
                _tourner_compteurs(etat, time.time())
                avant = etat["pages_jour"]
                with acces_vinted.essayer(root) as libre:  # jamais en même temps qu'une offre ou la messagerie
                    bilan = une_passe(root, cfg, nav.ouvrir(), etat, arret) if libre and not blocage_externe(root, etat) else None
                if not libre:
                    vs._pause(root, 15, arret)
                    continue
                if bilan is None:
                    continue
                if etat["vides"] >= VIDES_MAX:
                    LOG.warning("%d recherches vides d'affilée", etat["vides"])
                    santes = [("searcher", dict(
                        statut="erreur", detail="Aucune annonce lue : la page Vinted a peut-être changé"))]
                elif etat["illisibles"] >= ILLISIBLES_MAX:
                    LOG.warning("%d fiches illisibles d'affilée", etat["illisibles"])
                    santes = [("searcher", dict(
                        statut="erreur", detail="Fiches illisibles : la page Vinted a peut-être changé"))]
                else:
                    santes = [("searcher", dict(detail=f"passe {bilan['depots']} dépôt(s)")),
                              ("edge_recherche", dict(detail="Recherche en cours", extra=bilan))]
                _signaler(root, cfg, *santes, scan=len(santes) > 1)
            except vs.BlocageVinted as exc:
                enregistrer_blocage(root, cfg, etat, exc)
                continue
            except Exception as exc:
                etat["erreurs"] += 1
                delai = vs.delai_backoff(min(etat["erreurs"], 10), base=vs.backoff_base(cfg))
                etat["essai_ts"] = time.time() + delai
                ecrire_etat(root, etat)
                cause = (str(exc).splitlines() or [""])[0][:160]
                LOG.warning("Lecture Vinted interrompue (%s : %s), nouvel essai dans %.0f s",
                            type(exc).__name__, cause, delai)
                _signaler(root, cfg, ("searcher", dict(statut="erreur", detail=type(exc).__name__,
                                                       erreurs=int(etat["erreurs"]))))
                if etat["erreurs"] >= 2 or nav.perdu():
                    nav.fermer()
                continue
            lenteur = 2 if etat["ralenti_ts"] > time.time() else 1
            pages = max(1, etat["pages_jour"] - avant)
            reste = delai_passe(etat, pages, vs.intervalle_effectif(cfg)) * lenteur
            # Par tranches : le CRM juge un signal périmé après 3 minutes.
            while vs._pause(root, min(reste, 120), arret) and reste > 120:
                reste -= 120
                _signaler(root, cfg, *santes)
    finally:
        nav.fermer()
