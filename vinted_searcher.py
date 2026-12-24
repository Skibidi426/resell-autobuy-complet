"""Producteur Vinted.fr : pages catalogue normales, profil navigateur persistant.

Aucun contournement de CAPTCHA ni de protection anti-bot. En cas de refus
(403, 429, page de vérification, session bloquée), le producteur s'arrête
poliment et attend. Les fiches sont déposées dans <root>/entree/*.json,
contrat déjà lu par searcher.scan().
"""
from __future__ import annotations

import html
import json
import logging
import os
import re
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode

from fichiers import ecrire_json, lire_json
from searcher import canonical, cents, plafond_article_centimes

log = logging.getLogger("vinted_searcher")

VINTED = "https://www.vinted.fr"
PAUSE_BLOCAGE_S = 300
RE_ID_LIEN = re.compile(r"/items/([1-9][0-9]{0,17})")
RE_PRIX = re.compile(r"(\d+(?:[.,]\d{1,2})?)\s*€")
RE_IMG = re.compile(
    r'<img\b[^>]*data-testid="product-item-id-(\d+)--image--img"[^>]*>', re.I
)
RE_ATTR = re.compile(r'(?<![\w-])([\w-]+)="([^"]*)"')
RE_LIEN = re.compile(r'href="(/items/(\d+)[^"?#]*)')
RE_ALT = re.compile(
    r"^(?P<titre>.*?)(?:, marque: .*?)?(?:, état: (?P<etat>.*?))?, "
    r"(?P<prix>\d+(?:[.,]\d+)?)\s*€",
    re.S,
)
RE_LDJSON = re.compile(
    r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.S | re.I
)
RE_REFUS = re.compile(
    r"captcha-delivery\.com|cf-chl-|/cdn-cgi/challenge-platform|"
    r"Ta session a été bloquée|id=\"challenge-",
    re.I,
)

EXTRAIRE_CATALOGUE = r"""() => {
  const vus = new Set();
  const out = [];
  for (const a of document.querySelectorAll('a[href*="/items/"]')) {
    let id = null;
    try {
      const u = new URL(a.href, location.origin);
      if (u.origin !== location.origin) continue;
      const m = u.pathname.match(/^\/items\/([1-9][0-9]{0,17})/);
      if (!m) continue;
      id = m[1];
    } catch { continue; }
    if (vus.has(id)) continue;
    vus.add(id);
    const img = a.querySelector('img');
    const alt = (img && (img.getAttribute('alt') || img.getAttribute('title'))) || '';
    const texte = (a.innerText || alt || '').trim();
    const titre = (alt.split(',')[0] || texte.split('\n')[0] || '').trim();
    const prixMatch = (alt + ' ' + texte).match(/(\d+(?:[.,]\d{1,2})?)\s*€/);
    out.push({
      id,
      url: 'https://www.vinted.fr/items/' + id,
      titre: titre.slice(0, 250),
      prix: prixMatch ? prixMatch[1].replace(',', '.') : '',
      texte: texte.slice(0, 500),
    });
  }
  return out;
}"""

ETAT_PAGE = r"""() => {
  const visible = e => e && e.getClientRects().length && e.checkVisibility({visibilityProperty:true,opacityProperty:true});
  const texte = (document.body && document.body.innerText) || '';
  if (/Ta session a été bloquée/i.test(texte.slice(0, 400))) return 'bloque';
  if ([...document.querySelectorAll('iframe[src*="captcha-delivery"],iframe[src*="captcha/"],[data-testid="captcha"]')].some(visible))
    return 'verification';
  return 'ok';
}"""

LIRE_FICHE = r"""() => {
  const titre = document.querySelector('h1')?.innerText.trim() || '';
  const blocs = [...document.querySelectorAll('script[type="application/ld+json"]')]
    .map(e => { try { return JSON.parse(e.textContent); } catch { return null; } })
    .filter(x => x && x['@type'] === 'Product');
  const produit = blocs.find(x => String(x.name || '').trim() === titre) || (blocs.length === 1 ? blocs[0] : null);
  if (!produit) return null;
  const offre = Array.isArray(produit.offers) ? produit.offers[0] : produit.offers;
  const prix = offre && offre.price != null ? String(offre.price) : '';
  const dispo = !!(offre && /InStock$/.test(String(offre.availability || '')));
  return {
    titre: String(produit.name || titre).trim(),
    description: String(produit.description || titre).trim(),
    prix,
    disponible: dispo,
  };
}"""


class BlocageVinted(Exception):
    """Vinted refuse ou demande une vérification : on ne force pas."""


def profil_navigateur():
    """Profil réservé à la recherche.

    Edge refuse d'ouvrir deux fois le même profil : celui d'edge_projet est tenu
    par le moteur d'achat pendant toute la session."""
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "Resell-Autobuy" / "Edge-Recherche"
    return Path.home() / ".local" / "share" / "Resell-Autobuy" / "Edge-Recherche"


def canal_navigateur():
    if os.name == "nt":
        return "msedge"
    for nom, channel in (
        ("microsoft-edge", "msedge"),
        ("msedge", "msedge"),
        ("google-chrome", "chrome"),
        ("google-chrome-stable", "chrome"),
    ):
        from shutil import which

        if which(nom):
            return channel
    return None


def url_recherche(cfg):
    prix_max = plafond_article_centimes(cfg) / 100
    params = {
        "search_text": str(cfg.get("recherche_vinted") or "ddr5 ram").strip(),
        "order": "newest_first",
        "price_to": f"{prix_max:.2f}",
    }
    return f"{VINTED}/catalog?" + urlencode(params)


def page_bloquee(contenu, statut=None):
    if statut in (403, 429):
        return True
    texte = contenu or ""
    return bool(RE_REFUS.search(texte))


def _prix_texte(valeur):
    if valeur is None:
        return ""
    s = str(valeur).strip().replace(",", ".").replace("€", "").strip()
    m = re.search(r"(\d+(?:\.\d{1,2})?)", s)
    return m.group(1) if m else ""


def extraire_catalogue(page_html):
    """Lit une page catalogue HTML (fixture ou contenu Playwright)."""
    if page_bloquee(page_html):
        raise BlocageVinted("page de vérification anti-bot")
    liens = {int(i): chemin for chemin, i in RE_LIEN.findall(page_html or "")}
    annonces = []
    vus = set()
    for m in RE_IMG.finditer(page_html or ""):
        attrs = dict(RE_ATTR.findall(m.group(0)))
        alt = html.unescape(attrs.get("alt", ""))
        parsed = RE_ALT.match(alt)
        id_ = int(m.group(1))
        if id_ in vus:
            continue
        vus.add(id_)
        titre = (parsed["titre"] if parsed else alt.split(",")[0]).strip()
        prix = _prix_texte(parsed["prix"] if parsed else "")
        if not titre or not prix:
            continue
        chemin = liens.get(id_, f"/items/{id_}")
        annonces.append(
            dict(
                id=id_,
                url=canonical(VINTED + chemin.split("?")[0]),
                titre=titre[:250],
                prix=prix,
                description="",
            )
        )
    if not annonces:
        for chemin, id_s in RE_LIEN.findall(page_html or ""):
            id_ = int(id_s)
            if id_ in vus:
                continue
            vus.add(id_)
            annonces.append(
                dict(
                    id=id_,
                    url=canonical(VINTED + chemin.split("?")[0]),
                    titre="",
                    prix="",
                    description="",
                )
            )
    return annonces


def lire_fiche_html(page_html):
    if page_bloquee(page_html):
        raise BlocageVinted("page de vérification anti-bot")
    produit = None
    for bloc in RE_LDJSON.findall(page_html or ""):
        try:
            data = json.loads(bloc)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("@type") == "Product":
            produit = data
            break
    if not produit:
        return None
    offre = produit.get("offers") or {}
    if isinstance(offre, list):
        offre = offre[0] if offre else {}
    if not isinstance(offre, dict):
        offre = {}
    titre = str(produit.get("name") or "").strip()
    description = str(produit.get("description") or titre).strip()
    prix = _prix_texte(offre.get("price"))
    dispo = "InStock" in str(offre.get("availability") or "")
    if not titre or not description or not prix:
        return None
    return dict(titre=titre, description=description, prix=prix, disponible=dispo)


def fiche_vers_json(url, fiche):
    """Contrat JSON exact attendu par searcher.analyse / scan."""
    description = (fiche.get("description") or fiche.get("titre") or "Annonce Vinted").strip()
    titre = (fiche.get("titre") or "").strip()
    prix = _prix_texte(fiche.get("prix"))
    if not titre or not description or not prix:
        raise ValueError("Fiche incomplète")
    cents(prix)
    return {
        "url": canonical(url),
        "titre": titre[:250],
        "description": description[:5000],
        "disponible": bool(fiche.get("disponible", True)),
        "prix": f"{cents(prix) // 100}.{cents(prix) % 100:02d}",
    }


def ecrire_annonce(root, data):
    """Dépose un JSON UTF-8 via .tmp puis .json, comme assistant_ram.enqueue."""
    inbox = Path(root) / "entree"
    inbox.mkdir(exist_ok=True, parents=True)
    tmp = inbox / f"{time.time_ns()}-{uuid.uuid4().hex}.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    dest = tmp.with_suffix(".json")
    tmp.replace(dest)
    return dest


def _deja_vus(root):
    chemin = Path(root) / "vinted_vus.json"
    try:
        data = lire_json(chemin)
        if isinstance(data, list):
            return set(str(x) for x in data[-4000:])
    except (OSError, ValueError):
        pass
    return set()


def _sauver_vus(root, vus):
    chemin = Path(root) / "vinted_vus.json"
    # Tri numérique : en tri de texte « 9… » passe après « 11… » et la coupe
    # jetterait les annonces les plus récentes, relues ensuite sans fin.
    recents = sorted((x for x in vus if str(x).isdigit()), key=int)[-4000:]
    ecrire_json(chemin, recents)


def _pause(root, secondes, arret=None):
    """Attend. Renvoie False dès que STOP, PAUSE ou un changement de source arrive."""
    fin = time.time() + max(0.0, float(secondes))
    while time.time() < fin:
        if _doit_arreter(root, arret):
            return False
        time.sleep(max(0.0, min(0.5, fin - time.time())))
    return not _doit_arreter(root, arret)


def _ouvrir_contexte():
    from playwright.sync_api import sync_playwright

    profil = profil_navigateur()
    profil.mkdir(parents=True, exist_ok=True)
    pw = sync_playwright().start()
    kwargs = dict(
        user_data_dir=str(profil),
        headless=True,
        locale="fr-FR",
        timezone_id="Europe/Paris",
        viewport={"width": 1280, "height": 900},
        args=["--no-first-run", "--no-default-browser-check"],
    )
    canal = canal_navigateur()
    if canal:
        kwargs["channel"] = canal
    ctx = pw.chromium.launch_persistent_context(**kwargs)
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    return pw, ctx, page


def _verifier_page(page, response=None):
    statut = response.status if response is not None else None
    try:
        etat = page.evaluate(ETAT_PAGE)
    except Exception:
        etat = "ok"
    contenu = ""
    try:
        contenu = page.content()
    except Exception:
        pass
    if etat in ("bloque", "verification") or page_bloquee(contenu, statut):
        raise BlocageVinted(etat if etat != "ok" else f"HTTP {statut}")


def lire_catalogue_page(page, cfg):
    response = page.goto(url_recherche(cfg), wait_until="domcontentloaded", timeout=30000)
    _verifier_page(page, response)
    try:
        bruts = page.evaluate(EXTRAIRE_CATALOGUE)
    except Exception:
        bruts = extraire_catalogue(page.content())
    propres = []
    for item in bruts or []:
        try:
            url = canonical(item.get("url") or f"{VINTED}/items/{item.get('id')}")
        except (ValueError, TypeError):
            continue
        propres.append(
            dict(
                id=str(item.get("id") or url.rsplit("/", 1)[-1]),
                url=url,
                titre=(item.get("titre") or "").strip(),
                prix=_prix_texte(item.get("prix")),
                description=(item.get("description") or "").strip(),
            )
        )
    return propres


def lire_fiche_page(page, url):
    response = page.goto(url, wait_until="domcontentloaded", timeout=30000)
    _verifier_page(page, response)
    fiche = None
    try:
        fiche = page.evaluate(LIRE_FICHE)
    except Exception:
        fiche = None
    if not fiche:
        fiche = lire_fiche_html(page.content())
    return fiche


def produire_une_fois(root, cfg, page, vus=None, arret=None):
    """Une passe catalogue → fiches → JSON. Renvoie le nombre de dépôts."""
    vus = _deja_vus(root) if vus is None else vus
    try:
        return _passe(root, cfg, page, vus, arret)
    finally:
        # Même après un blocage : ne pas rouvrir les fiches déjà lues.
        _sauver_vus(root, vus)


def _passe(root, cfg, page, vus, arret):
    depos = 0
    catalogue = lire_catalogue_page(page, cfg)
    pause = float(cfg.get("intervalle_recherche_s", 25))
    for item in catalogue:
        if _doit_arreter(root, arret):
            break
        ident = str(item["id"])
        if ident in vus:
            continue
        fiche = None
        if item.get("titre") and item.get("prix") and item.get("description"):
            fiche = item
        else:
            if not _pause(root, min(pause, 8), arret):
                break
            fiche = lire_fiche_page(page, item["url"])
        if not fiche:
            vus.add(ident)
            continue
        try:
            payload = fiche_vers_json(item["url"], fiche)
        except (ValueError, TypeError):
            vus.add(ident)
            continue
        ecrire_annonce(root, payload)
        vus.add(ident)
        depos += 1
    return depos


def _doit_arreter(root, arret=None):
    if (Path(root) / "STOP").exists() or (Path(root) / "PAUSE").exists():
        return True
    return bool(arret is not None and arret.is_set())


_BLOCAGE = {"fin": 0.0}


def boucle_sync(root, cfg, arret=None):
    """Boucle producteur. S'arrête sur STOP, PAUSE ou changement de source."""
    root = Path(root)
    pw = ctx = page = None
    # Pause puis reprise n'abrège pas l'attente due après un refus de Vinted.
    if not _pause(root, _BLOCAGE["fin"] - time.time(), arret):
        return
    try:
        while not _doit_arreter(root, arret):
            try:
                from searcher import config, source_vinted_active

                try:
                    cfg = config()
                except (OSError, ValueError):
                    pass
                if not source_vinted_active(cfg):
                    break
                intervalle = float(cfg.get("intervalle_recherche_s", 25))
                if page is None:
                    pw, ctx, page = _ouvrir_contexte()
                produire_une_fois(root, cfg, page, arret=arret)
            except BlocageVinted as exc:
                log.warning("Vinted a demandé une pause (%s). Aucun contournement.", exc)
                _BLOCAGE["fin"] = time.time() + PAUSE_BLOCAGE_S
                if not _pause(root, PAUSE_BLOCAGE_S, arret):
                    break
                continue
            except Exception:
                log.exception("Lecture Vinted interrompue")
                if ctx is not None:
                    try:
                        ctx.close()
                    except Exception:
                        pass
                if pw is not None:
                    try:
                        pw.stop()
                    except Exception:
                        pass
                pw = ctx = page = None
            intervalle = float(cfg.get("intervalle_recherche_s", 25))
            if not _pause(root, intervalle, arret):
                break
    finally:
        if ctx is not None:
            try:
                ctx.close()
            except Exception:
                pass
        if pw is not None:
            try:
                pw.stop()
            except Exception:
                pass
