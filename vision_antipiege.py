"""Analyse photo locale anti-piège iPhone (OLED/LCD HS, écran éteint).

Pillow uniquement. Aucune API obligatoire. Un hook optionnel vers
connecteur_ia.py n'est tenté que si ia_active = true, et ne peut jamais
assouplir un verdict local à risque élevé.
"""
from __future__ import annotations

import io
import ipaddress
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

RISQUES = ("faible", "moyen", "eleve")
_ORDRE_RISQUE = {"faible": 0, "moyen": 1, "eleve": 2}
_MAX_COTE = 240
_SEUIL_NOIR_MOYEN = 18.0
_SEUIL_NOIR_P95 = 32.0
_FRACTION_BANDE = 0.52
_LARGEUR_BANDE_MAX = 0.14
TIMEOUT_PHOTO_S = 1.8
MAX_PHOTO_OCTETS = 1_500_000
MAX_PHOTOS_DISTANTES = 4
# UA navigateur réaliste, aligné sur Edge (profil d'achat) pour l'anti-ban.
_USER_AGENT_PHOTO = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
)
_SUFFIXES_HOTES_VINTED = ("vinted.net", "vinted.fr", "vinted.com")
_MARQUEURS_HORS_PRODUIT = (
    ".svg",
    "logo",
    "avatar",
    "sprite",
    "icon",
    "favicon",
    "data:",
    "blob:",
)
_HOTES_ASSETS_UI = (
    "marketplace-web-assets.vinted.com",
    "static-assets.vinted.com",
)
_SIGNAUX_PHOTO_NON_ANALYSABLE = (
    "photo_illisible",
    "aucune_photo",
    "pillow_absent",
    "photo_distante_ignoree",
    "photo_hors_produit",
    "url_photo_refusee",
)


def _pillow():
    try:
        from PIL import Image

        return Image
    except Exception:
        return None


def _cfg_ia_active(cfg=None):
    if cfg is None:
        try:
            from searcher import config

            cfg = config()
        except Exception:
            cfg = {}
    return bool((cfg or {}).get("ia_active", False))


def _verdict(ok, risque, signaux, confiance):
    risque = risque if risque in RISQUES else "moyen"
    signaux = [str(s) for s in (signaux or []) if s]
    # Déduplique en conservant l'ordre.
    vus = []
    for s in signaux:
        if s not in vus:
            vus.append(s)
    conf = max(0.0, min(1.0, float(confiance)))
    return dict(ok=bool(ok), risque=risque, signaux=vus, confiance=round(conf, 3))


def _pire_risque(*risques):
    meilleur = "faible"
    for r in risques:
        if _ORDRE_RISQUE.get(r, 0) > _ORDRE_RISQUE.get(meilleur, 0):
            meilleur = r if r in RISQUES else meilleur
    return meilleur


def _normaliser_sources(chemins_ou_bytes):
    if chemins_ou_bytes in (None, "", b"", []):
        return []
    if isinstance(chemins_ou_bytes, (str, Path, bytes, bytearray, memoryview)):
        return [chemins_ou_bytes]
    if hasattr(chemins_ou_bytes, "save") and hasattr(chemins_ou_bytes, "size"):
        return [chemins_ou_bytes]
    try:
        return list(chemins_ou_bytes)
    except TypeError:
        return [chemins_ou_bytes]


def _url_photo_normalisee(source):
    texte = str(source or "").strip()
    if texte.startswith("//"):
        texte = "https:" + texte
    return texte


def _hote_est_ip(hote):
    texte = str(hote or "").strip().strip("[]")
    if not texte:
        return False
    try:
        ipaddress.ip_address(texte)
        return True
    except ValueError:
        return False


def _ip_interdite(hote):
    texte = str(hote or "").strip().strip("[]")
    try:
        ip = ipaddress.ip_address(texte)
    except ValueError:
        return False
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
        or (getattr(ip, "is_site_local", False))
    )


def _hote_vinted_autorise(hote):
    h = str(hote or "").strip().lower().rstrip(".")
    if not h or h in {"localhost", "localhost.localdomain"}:
        return False
    if _hote_est_ip(h) or _ip_interdite(h):
        return False
    for suffixe in _SUFFIXES_HOTES_VINTED:
        if h == suffixe or h.endswith("." + suffixe):
            return True
    return False


def url_photo_autorisee(source):
    """HTTPS uniquement, hôte CDN / domaine Vinted, jamais IP locale ou privée."""
    if not isinstance(source, str):
        return False
    texte = _url_photo_normalisee(source)
    if not texte or texte.lower().startswith(("data:", "blob:", "file:", "javascript:")):
        return False
    try:
        parts = urlsplit(texte)
    except Exception:
        return False
    if parts.scheme != "https" or not parts.hostname:
        return False
    if parts.username or parts.password:
        return False
    if parts.port not in (None, 443):
        return False
    return _hote_vinted_autorise(parts.hostname)


def _est_url_http(source):
    """Compat : une URL distante candidate (http ou https), avant allowlist."""
    if not isinstance(source, str):
        return False
    texte = _url_photo_normalisee(source)
    try:
        parts = urlsplit(texte)
    except Exception:
        return False
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def est_photo_produit_vinted(source):
    """True si l'URL ressemble à une photo d'annonce Vinted, pas un logo / avatar."""
    if not url_photo_autorisee(source):
        return False
    texte = _url_photo_normalisee(source)
    bas = texte.lower()
    if any(marqueur in bas for marqueur in _MARQUEURS_HORS_PRODUIT):
        return False
    try:
        parts = urlsplit(texte)
    except Exception:
        return False
    hote = (parts.hostname or "").lower()
    if hote in _HOTES_ASSETS_UI or hote.startswith("static-assets.") or "assets.vinted." in hote:
        return False
    if hote == "vinted.net" or hote.endswith(".vinted.net"):
        return True
    chemin = (parts.path or "").lower()
    if chemin.endswith((".jpg", ".jpeg", ".png", ".webp", ".gif")):
        return True
    if "/t/" in chemin or "/f/" in chemin:
        return True
    return False


def filtrer_sources_photos(chemins_ou_bytes):
    """Garde octets, fichiers locaux et URLs photo produit Vinted uniquement."""
    sources = _normaliser_sources(chemins_ou_bytes)
    propres = []
    vus = set()
    for src in sources:
        if hasattr(src, "save") and hasattr(src, "size"):
            propres.append(src)
            continue
        if isinstance(src, (bytes, bytearray, memoryview)):
            marque = bytes(src)
            if marque in vus:
                continue
            vus.add(marque)
            propres.append(bytes(src))
            continue
        if isinstance(src, dict):
            src = src.get("url") or src.get("src") or src.get("chemin") or src.get("full_size_url") or ""
        if isinstance(src, Path):
            src = str(src)
        if not isinstance(src, str):
            continue
        texte = src.strip()
        if not texte or texte in vus:
            continue
        if _est_url_http(texte) or texte.startswith("//") or texte.lower().startswith(("data:", "blob:")):
            if not est_photo_produit_vinted(texte):
                continue
            texte = _url_photo_normalisee(texte)
        vus.add(texte)
        propres.append(texte)
        if len(propres) >= 8:
            break
    return propres


class _RedirectAllowlistVinted(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        cible = _url_photo_normalisee(newurl)
        if not url_photo_autorisee(cible):
            raise urllib.error.URLError("redirection photo hors allowlist Vinted HTTPS")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def telecharger_photo_url(url, timeout=TIMEOUT_PHOTO_S, max_octets=MAX_PHOTO_OCTETS):
    """Télécharge une photo Vinted en octets, timeout court et taille bornée.

    HTTPS + allowlist CDN Vinted uniquement. Redirections hors allowlist refusées.
    Lève TimeoutError / OSError / ValueError en cas d'échec.
    """
    cible = _url_photo_normalisee(url)
    if not url_photo_autorisee(cible):
        raise ValueError("URL photo refusée (allowlist Vinted HTTPS)")
    delai = max(0.2, min(float(timeout or TIMEOUT_PHOTO_S), 2.0))
    plafond = max(1024, int(max_octets or MAX_PHOTO_OCTETS))
    requete = urllib.request.Request(
        cible,
        headers={
            "User-Agent": _USER_AGENT_PHOTO,
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
            "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
            "Referer": "https://www.vinted.fr/",
        },
        method="GET",
    )
    opener = urllib.request.build_opener(_RedirectAllowlistVinted)
    with opener.open(requete, timeout=delai) as reponse:
        final = getattr(reponse, "geturl", lambda: cible)()
        if final and not url_photo_autorisee(_url_photo_normalisee(final)):
            raise ValueError("URL photo finale hors allowlist Vinted HTTPS")
        data = reponse.read(plafond + 1)
    if not data:
        raise ValueError("Photo distante vide")
    if len(data) > plafond:
        raise ValueError("Photo distante trop volumineuse")
    return data


def _ouvrir_image(source, Image):
    if hasattr(source, "convert") and hasattr(source, "size"):
        return source.convert("RGB")
    if isinstance(source, (bytes, bytearray, memoryview)):
        return Image.open(io.BytesIO(bytes(source))).convert("RGB")
    if isinstance(source, dict):
        source = source.get("url") or source.get("src") or source.get("chemin") or ""
    if _est_url_http(source) or (isinstance(source, str) and source.strip().startswith("//")):
        if not url_photo_autorisee(source):
            raise ValueError("URL photo refusée (allowlist Vinted HTTPS)")
        octets = telecharger_photo_url(source)
        return Image.open(io.BytesIO(octets)).convert("RGB")
    chemin = Path(source)
    return Image.open(chemin).convert("RGB")


def _redimensionner(im):
    w, h = im.size
    cote = max(w, h, 1)
    if cote <= _MAX_COTE:
        return im
    scale = _MAX_COTE / float(cote)
    nw = max(1, int(round(w * scale)))
    nh = max(1, int(round(h * scale)))
    return im.resize((nw, nh))


def _luminance(r, g, b):
    return (r * 299 + g * 587 + b * 114) / 1000.0


def _classe_bande(r, g, b):
    mx = r if r >= g and r >= b else (g if g >= b else b)
    mn = r if r <= g and r <= b else (g if g <= b else b)
    if mx < 150:
        return None
    sat = 0.0 if mx == 0 else (mx - mn) / float(mx)
    if sat < 0.42:
        return None
    if g >= 165 and g >= r + 48 and g >= b + 48:
        return "vert"
    # Violet d'abord : bleu au moins aussi présent que le rouge, vert en retrait.
    if r >= 115 and b >= 140 and g <= min(r, b) - 35 and b >= r - 15:
        return "violet"
    # Rose / magenta saturé : rouge dominant, bleu présent, vert en retrait.
    if r >= 165 and b >= 80 and g <= r - 35 and r >= b and (r + b) >= (2 * g + 70):
        return "rose"
    return None


def _percentile(valeurs, p):
    if not valeurs:
        return 0.0
    ordonnees = sorted(valeurs)
    idx = int(round((len(ordonnees) - 1) * p))
    return float(ordonnees[max(0, min(len(ordonnees) - 1, idx))])


def _groupes_bandes(fractions, taille):
    """Colonnes/lignes saturées, en ignorant un aplat de couleur trop large."""
    if taille <= 0:
        return []
    marques = [f >= _FRACTION_BANDE for f in fractions]
    groupes = []
    i = 0
    while i < taille:
        if not marques[i]:
            i += 1
            continue
        j = i
        while j < taille and marques[j]:
            j += 1
        groupes.append((i, j))
        i = j
    largeur_max = max(3, int(round(taille * _LARGEUR_BANDE_MAX)))
    retenus = []
    for debut, fin in groupes:
        largeur = fin - debut
        if largeur <= 0 or largeur > largeur_max:
            continue
        # Contraste : au moins un voisin immédiat hors bande.
        voisin_ok = debut == 0 or fin == taille or (not marques[debut - 1]) or (not marques[fin] if fin < taille else True)
        if voisin_ok:
            retenus.append((debut, fin, largeur))
    # Un fond presque entièrement saturé n'est pas une ligne OLED.
    if sum(1 for m in marques if m) > taille * 0.28:
        return []
    return retenus


def _analyser_image(im):
    im = _redimensionner(im.convert("RGB"))
    w, h = im.size
    brut = im.tobytes()
    pix = [(brut[i], brut[i + 1], brut[i + 2]) for i in range(0, len(brut), 3)]
    n = max(1, len(pix))
    lums = [_luminance(r, g, b) for r, g, b in pix]
    moyenne = sum(lums) / n
    p95 = _percentile(lums, 0.95)
    signaux = []
    if moyenne <= _SEUIL_NOIR_MOYEN and p95 <= _SEUIL_NOIR_P95:
        signaux.append("ecran_noir_eteint")
        return _verdict(False, "eleve", signaux, 0.9)

    classes = [_classe_bande(r, g, b) for r, g, b in pix]
    couleurs_v = {c: [0] * w for c in ("vert", "rose", "violet")}
    couleurs_h = {c: [0] * h for c in ("vert", "rose", "violet")}
    for y in range(h):
        base = y * w
        for x in range(w):
            c = classes[base + x]
            if c:
                couleurs_v[c][x] += 1
                couleurs_h[c][y] += 1

    detections = []
    for couleur in ("vert", "rose", "violet"):
        frac_v = [couleurs_v[couleur][x] / float(h) for x in range(w)]
        frac_h = [couleurs_h[couleur][y] / float(w) for y in range(h)]
        for debut, fin, largeur in _groupes_bandes(frac_v, w):
            detections.append((couleur, "verticale", largeur, debut, fin))
        for debut, fin, largeur in _groupes_bandes(frac_h, h):
            detections.append((couleur, "horizontale", largeur, debut, fin))

    if detections:
        for couleur, sens, _largeur, _d, _f in detections:
            signaux.append(f"bande_{couleur}_{sens}")
        # Une ligne OLED saturée est un piège classique : risque élevé.
        confiance = 0.86 if len(detections) == 1 else 0.92
        return _verdict(False, "eleve", signaux, confiance)

    # Écran très sombre mais pas uniforme : prudence, pas un feu vert autocop.
    if moyenne < 28 and p95 < 55:
        return _verdict(True, "moyen", ["luminosite_tres_faible"], 0.58)

    return _verdict(True, "faible", [], 0.84)


def _agreger(verdicts):
    if not verdicts:
        return _verdict(False, "moyen", ["aucune_photo"], 0.2)
    risque = "faible"
    signaux = []
    confs = []
    ok = True
    for v in verdicts:
        risque = _pire_risque(risque, v.get("risque"))
        signaux.extend(v.get("signaux") or [])
        confs.append(float(v.get("confiance") or 0))
        if not v.get("ok", True) or v.get("risque") == "eleve":
            ok = False
    if risque == "eleve":
        ok = False
    confiance = min(confs) if risque == "eleve" else (sum(confs) / len(confs))
    if len(verdicts) > 1:
        signaux.append(f"photos_analysees:{len(verdicts)}")
    return _verdict(ok, risque, signaux, confiance)


def _hook_ia_optionnel(verdict, sources, cfg=None):
    """Second avis IA uniquement si ia_active. N'abaisse jamais un risque élevé."""
    if not _cfg_ia_active(cfg):
        return verdict
    extra = None
    try:
        import connecteur_ia

        for nom in ("analyser_photos_iphone", "avis_vision_iphone", "second_avis_vision"):
            fn = getattr(connecteur_ia, nom, None)
            if callable(fn):
                extra = fn(sources, verdict, cfg=cfg)
                break
    except Exception:
        extra = None
    out = dict(verdict)
    signaux = list(out.get("signaux") or [])
    if extra is None:
        if "ia_hook_inactif" not in signaux:
            signaux.append("ia_hook_inactif")
        out["signaux"] = signaux
        return _verdict(out.get("ok"), out.get("risque"), signaux, out.get("confiance") or 0)
    if isinstance(extra, dict):
        signaux.extend(extra.get("signaux") or [])
        # L'IA peut seulement durcir, jamais blanchir un écran HS.
        risque_ia = extra.get("risque")
        if risque_ia in RISQUES:
            out["risque"] = _pire_risque(out.get("risque"), risque_ia)
        if extra.get("ok") is False or out.get("risque") == "eleve":
            out["ok"] = False
        if out.get("risque") == "eleve":
            out["ok"] = False
    out["signaux"] = signaux
    return _verdict(out.get("ok"), out.get("risque"), out.get("signaux"), out.get("confiance") or 0)


def analyser_photos_iphone(chemins_ou_bytes, cfg=None):
    """Analyse une ou plusieurs photos d'annonce iPhone.

    Retourne toujours {"ok", "risque", "signaux", "confiance"}.
    """
    Image = _pillow()
    sources = _normaliser_sources(chemins_ou_bytes)
    if Image is None:
        return _verdict(False, "moyen", ["pillow_absent"], 0.15)
    if not sources:
        return _verdict(False, "moyen", ["aucune_photo"], 0.2)
    sources = filtrer_sources_photos(sources)
    if not sources:
        return _verdict(True, "faible", ["aucune_photo_produit"], 0.35)
    verdicts = []
    distantes = 0
    for src in sources:
        try:
            candidat = src if isinstance(src, str) else (src.get("url") if isinstance(src, dict) else "")
            if _est_url_http(candidat) or (isinstance(candidat, str) and candidat.startswith("//")):
                if not url_photo_autorisee(candidat):
                    verdicts.append(_verdict(True, "faible", ["url_photo_refusee"], 0.3))
                    continue
                distantes += 1
                if distantes > MAX_PHOTOS_DISTANTES:
                    verdicts.append(_verdict(True, "moyen", ["photo_distante_ignoree"], 0.4))
                    continue
            im = _ouvrir_image(src, Image)
            verdicts.append(_analyser_image(im))
        except Exception:
            verdicts.append(_verdict(False, "moyen", ["photo_illisible"], 0.25))
    if not verdicts:
        return _verdict(True, "faible", ["aucune_photo_produit"], 0.35)
    # Les photos illisibles / refusées ne doivent pas écraser une vraie photo saine
    # ni être agrégées comme un piège. On n'agrège que les analyses abouties
    # et les vrais verdicts à risque élevé.
    analyses = [
        v
        for v in verdicts
        if v.get("risque") == "eleve"
        or not any(s in _SIGNAUX_PHOTO_NON_ANALYSABLE for s in (v.get("signaux") or []))
    ]
    if not analyses:
        # Timeout / illisible : on conserve le diagnostic, sans le transformer en piège élevé.
        return _hook_ia_optionnel(_agreger(verdicts), sources, cfg=cfg)
    verdict = _agreger(analyses)
    for v in verdicts:
        for s in v.get("signaux") or []:
            if s in _SIGNAUX_PHOTO_NON_ANALYSABLE and s not in (verdict.get("signaux") or []):
                verdict.setdefault("signaux", []).append(s)
    return _hook_ia_optionnel(verdict, sources, cfg=cfg)


def _lire_verdict_texte(verdict_texte):
    if verdict_texte in (None, ""):
        return _verdict(True, "faible", [], 0.5)
    if isinstance(verdict_texte, str):
        t = verdict_texte.strip().lower()
        if t in {"rejet", "rejete", "refuse", "non", "eleve", "hs"}:
            return _verdict(False, "eleve", ["texte_rejet"], 0.8)
        if t in {"moyen", "prudence", "validation"}:
            return _verdict(True, "moyen", ["texte_prudence"], 0.6)
        return _verdict(True, "faible", [], 0.55)
    if not isinstance(verdict_texte, dict):
        return _verdict(True, "moyen", ["texte_inconnu"], 0.4)
    v = dict(verdict_texte)
    if v.get("risque") in RISQUES:
        return _verdict(
            bool(v.get("ok", v.get("risque") != "eleve")),
            v.get("risque"),
            v.get("signaux") or v.get("red_flags") or [],
            v.get("confiance", (v.get("score_confiance") or 50) / 100.0),
        )
    signaux = []
    risque = "faible"
    ok = True
    flags = list(v.get("red_flags") or [])
    if flags:
        risque = "eleve"
        ok = False
        signaux.extend(f"texte_{f}" for f in flags)
    decision = str(v.get("decision") or v.get("verdict") or "").strip().lower()
    if decision in {"rejet", "rejete", "refuse", "non"}:
        risque = "eleve"
        ok = False
        signaux.append("texte_rejet")
    defauts = list(v.get("defauts") or [])
    if "ecran_casse" in defauts or "pour_pieces" in defauts:
        risque = _pire_risque(risque, "moyen")
        signaux.append("texte_ecran_ou_pieces")
    if v.get("motif"):
        risque = "eleve"
        ok = False
        signaux.append("texte_motif")
    score = v.get("score_confiance")
    confiance = 0.7
    if isinstance(score, (int, float)):
        confiance = max(0.0, min(1.0, float(score) / 100.0))
        if score < 40:
            risque = _pire_risque(risque, "moyen")
    if v.get("ok") is False:
        ok = False
        risque = _pire_risque(risque, "moyen")
    return _verdict(ok, risque, signaux, confiance)


def _lire_verdict_photo(verdict_photo):
    if isinstance(verdict_photo, dict) and verdict_photo.get("risque") in RISQUES:
        return _verdict(
            bool(verdict_photo.get("ok", verdict_photo.get("risque") != "eleve")),
            verdict_photo.get("risque"),
            verdict_photo.get("signaux") or [],
            verdict_photo.get("confiance") or 0,
        )
    if verdict_photo in (None, "", [], {}):
        return _verdict(True, "faible", ["photo_absente"], 0.35)
    return analyser_photos_iphone(verdict_photo)


def fusionner_verdict_iphone(verdict_texte, verdict_photo):
    """Fusionne texte + photo. Un risque élevé ne passe jamais en autocop auto."""
    texte = _lire_verdict_texte(verdict_texte)
    photo = _lire_verdict_photo(verdict_photo)
    risque = _pire_risque(texte["risque"], photo["risque"])
    signaux = list(texte.get("signaux") or []) + list(photo.get("signaux") or [])
    confiance = min(float(texte.get("confiance") or 0), float(photo.get("confiance") or 0))
    ok = bool(texte.get("ok")) and bool(photo.get("ok")) and risque != "eleve"
    blocage = risque == "eleve"
    if blocage:
        ok = False
        signaux.append("blocage_autocop")
        action = "validation_manuelle"
        autocop = False
    elif risque == "moyen" or not ok:
        action = "validation_manuelle"
        autocop = False
        signaux.append("validation_manuelle")
    else:
        action = "ok"
        autocop = True
    fusion = _verdict(ok, risque, signaux, confiance)
    fusion.update(
        action=action,
        autocop=bool(autocop) and not blocage,
        blocage_autocop=bool(blocage),
        verdict_texte=texte,
        verdict_photo=photo,
    )
    # Filet : même si le texte est propre, une photo à risque élevé bloque.
    if photo.get("risque") == "eleve" or texte.get("risque") == "eleve":
        fusion["ok"] = False
        fusion["risque"] = "eleve"
        fusion["autocop"] = False
        fusion["blocage_autocop"] = True
        fusion["action"] = "validation_manuelle"
    return fusion
