"""Studio photo local et brouillons Vinted. Jamais de publication automatique.

Les visuels partent des vraies photos fournies. Pillow est optionnel :
sans lui, le fichier d'origine est recopié sans planter.
"""
from __future__ import annotations

import asyncio
import base64
import html
import io
import json
import math
import re
import shutil
import time
import unicodedata
import uuid
from pathlib import Path

from fichiers import ecrire_json, lire_json

TITRE_MAX = 80
DOSSIER = "brouillons_vinted"
ID_OK = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_DEMI_EMOJI = re.compile(r"[\ud800-\udfff]")
_CAPACITE = re.compile(r"\s*(\d{1,4})(?:[.,]0+)?\s*(?:go|gb)?\s*", re.I)

CATEGORIES = {
    "ddr5": "Informatique > Composants > Mémoire RAM",
    "iphone": "Téléphones > iPhone",
}

PRIX_DDR5 = {16: 55.0, 32: 95.0}
PHOTOS_MAX = 20

# Une annonce ne doit promettre que ce que le propriétaire a écrit lui-même.
_TESTE = re.compile(r"\b(?:testee?s?|fonctionnel(?:le)?s?|fonctionne(?:nt)?)\b")
_PAS_TESTE = re.compile(
    r"\b(?:non|pas|jamais|sans)\s+(?:\w+\s+){0,2}(?:test|fonction)\w*"
    r"|\b(?:test|fonction)\w*\s+(?:pas|plus|mal)\b"
    r"|\b(?:a|reste a|faut)\s+(?:le |la |les )?tester\b"
)
_NOUVELLE = r"(?:\s+(?:a ete|est|etait|vient d etre))?\s+(?:neu(?:f|ve)s?|change[es]*|remplace[es]*)\b"
_PIECES = (
    ("batterie", "e", re.compile(r"\bbatterie" + _NOUVELLE)),
    ("écran", "", re.compile(r"\becran" + _NOUVELLE)),
    ("vitre arrière", "e", re.compile(r"\b(?:vitre arriere|face arriere|dos)" + _NOUVELLE)),
    ("connecteur de charge", "", re.compile(r"\b(?:connecteur(?: de charge)?|port de charge)" + _NOUVELLE)),
)
_SANS_PIECE = re.compile(r"\b(?:sans|pas|pas de|non|prevoir|faut|manque|besoin d)\s+(?:(?:une?|la|le)\s+)?$")


def _pillow():
    try:
        from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

        return Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont
    except Exception:
        return None


def _texte(valeur, maxi=250):
    # Un émoji coupé en deux par le navigateur empêchait d'écrire le brouillon.
    return " ".join(_DEMI_EMOJI.sub("", str(valeur or "")).split())[:maxi]


def _euros(valeur, defaut=0.0):
    """Montant en euros ; ``defaut`` s'il est absent, illisible, NaN ou infini."""
    if valeur in (None, "") or isinstance(valeur, bool):
        return defaut
    try:
        n = float("".join(str(valeur).split()).replace(",", ".").replace("€", ""))
    except ValueError:
        return defaut
    return n if math.isfinite(n) else defaut


def _cts_vers_euros(valeur):
    if valeur in (None, ""):
        return 0.0
    try:
        n = int(valeur)
    except (TypeError, ValueError, OverflowError):
        n = _euros(valeur)
        # « 4000.0 » reste un nombre de centimes, pas 4 000 €.
        return n / 100.0 if n == int(n) else n
    return n / 100.0


def _capacite(valeur):
    """Capacité entière en Go (« 32 Go » vaut 32), sinon None."""
    m = _CAPACITE.fullmatch(str(valeur or ""))
    return (int(m.group(1)) or None) if m else None


def _detecter_iphone(texte):
    try:
        from filtre_iphone import detecter_modele, detecter_stockage

        return detecter_modele(texte), detecter_stockage(texte)
    except Exception:
        m = re.search(r"\bi\s*phone\s*(11|12|13|14|15)\s*(mini|pro(?:\s*max)?|plus)?", texte or "", re.I)
        if not m:
            return None, None
        modele = "iPhone " + m.group(1) + ((" " + m.group(2).title()) if m.group(2) else "")
        s = re.search(r"\b(64|128|256|512)\s*(?:go|gb)\b", texte or "", re.I)
        return modele, int(s.group(1)) if s else None


def _detecter_ddr5(texte):
    go = None
    # Le kit d'abord : « 2 x 16 Go » fait 32 Go, pas 16.
    kit = re.search(r"\b([1-4])\s*[x×*]\s*(8|16|24|32|48|64)(?:\s*(?:go|gb))?\b", texte or "", re.I)
    m = re.search(r"\b(8|16|24|32|48|64|96|128)\s*(?:go|gb)\b", texte or "", re.I)
    if kit:
        go = int(kit.group(1)) * int(kit.group(2))
    elif m:
        go = int(m.group(1))
    fmt = ""
    if re.search(r"so-?dimm", texte or "", re.I):
        fmt = "SO-DIMM"
    elif re.search(r"\bdimm\b", texte or "", re.I):
        fmt = "DIMM"
    return go, fmt


def _simple(texte):
    """Minuscules, sans accents ni apostrophes, ponctuation remplacée par une barre."""
    texte = unicodedata.normalize("NFD", str(texte or "").lower())
    texte = "".join(c for c in texte if unicodedata.category(c) != "Mn")
    texte = re.sub(r"['’_-]", " ", texte)
    return " ".join(re.sub(r"[.,;:!?()\n/+]", " | ", texte).split())


def _cout_connu(article):
    return round(
        sum(
            max(0.0, _cts_vers_euros(article.get(cle)))
            for cle in ("prix_achat_cts", "frais_vinted_cts", "cout_reparation_cts")
        ),
        2,
    )


def _prix_ddr5(go):
    try:
        go = int(go or 0)
    except (TypeError, ValueError):
        go = 0
    if go <= 0:
        return PRIX_DDR5[16]
    reference = 16 if go < 32 else 32
    return PRIX_DDR5.get(go) or round(PRIX_DDR5[reference] * go / reference, 2)


def _prix_conseille(article):
    estime = round(_cts_vers_euros(article.get("prix_revente_estime_cts")), 2)
    if estime > 0:
        return estime
    niche = str(article.get("niche") or "ddr5").lower()
    titre = f"{article.get('titre') or article.get('modele') or ''} {_extraire_notes_publiques(article)}"
    if niche == "iphone":
        modele, stockage = _detecter_iphone(titre)
        stockage = _capacite(article.get("stockage")) or stockage
        try:
            from filtre_iphone import prix_revente

            if modele:
                return round(float(prix_revente(modele, stockage)), 2)
        except Exception:
            pass
        try:
            from niches import COUTS_IPHONE

            table = COUTS_IPHONE.get(modele or "")
            if table:
                return float(table["revente"])
        except Exception:
            pass
        return 150.0
    go, _fmt = _detecter_ddr5(titre)
    base = _prix_ddr5(_capacite(article.get("go")) or go)
    cout = _cout_connu(article)
    if cout > 0:
        return round(max(base, cout * 1.35), 2)
    return base


def est_teste(texte):
    """Vrai seulement si le propriétaire a écrit que l'article est testé."""
    simple = _simple(texte)
    return bool(_TESTE.search(simple)) and not _PAS_TESTE.search(simple)


def _piece_changee(texte):
    """Pièces écrites comme neuves ou changées. « Batterie à changer » n'en est pas une."""
    simple = _simple(texte)
    pieces = []
    for nom, accord, motif in _PIECES:
        if any(not _SANS_PIECE.search(simple[: m.start()]) for m in motif.finditer(simple)):
            pieces.append(f"{nom} changé{accord}")
    return pieces


def _defaut_ecrit(texte):
    simple = _simple(texte)
    try:
        from filtre_iphone import defauts_reparables, red_flags

        if defauts_reparables(texte) or red_flags(texte):
            return True
    except Exception:
        pass
    return any(
        not re.search(r"\b(?:aucun\w*|sans|pas de|pas|ni|zero|0)\s+(?:\w+\s+)?$", simple[: m.start()])
        for m in re.finditer(
            r"\b(?:hs|casse\w*|fissur\w*|raye\w*|rayures?|defectueu\w*|defauts?|panne|abime\w*|oxyd\w*|erreurs?)\b",
            simple,
        )
    )


_CLES_NOTES_INTERNES = frozenset(
    (
        "notes_internes",
        "notes_privees",
        "note_interne",
        "note_privee",
        "notes_deal",
        "notes_crm",
        "commentaire_interne",
        "commentaires_internes",
        "memo_interne",
    )
)

_CLES_DEAL_CRM = frozenset(
    (
        "id",
        "cree_le",
        "modifie_le",
        "date_achat",
        "frais_port_cts",
        "frais_vinted_cts",
        "etape",
        "etape_at",
        "vendeur",
        "url_annonce",
    )
)

_LIGNE_INTERNE_RE = re.compile(
    r"(?:^|\b)(?:"
    r"\[\s*(?:interne|prive|privee|crm|deal|perso)\s*\]|"
    r"(?:note(?:s)?\s+)?(?:interne|prive|privee)(?:s)?\s*:|"
    r"(?:prix\s+d['’]achat|achete(?:e)?|paye(?:e)?|negocie(?:e)?|marge\s+(?:visee|cible|nette|estimee)|objectif\s+marge)\s*[:=]?\s*\d+|"
    r"(?:tel|telephone|whatsapp|iban)\s*[:=]?\s*[+\d]"
    r")",
    re.IGNORECASE,
)

_CONTACT_PRIVE_RE = re.compile(
    r"(?:\b(?:\+33|0[67])(?:[\s.-]?\d{2}){4}\b|\b[\w.%+-]+@[\w.-]+\.[A-Za-z]{2,}\b)",
    re.IGNORECASE,
)


def _est_deal_crm(data):
    """Détecte un dictionnaire issu du CRM (où notes est une note interne privée)."""
    if not isinstance(data, dict):
        return False
    return bool(data.get("statut")) and any(k in data for k in _CLES_DEAL_CRM)


def nettoyer_notes_publiques(texte):
    """Retire toute ligne ou mention interne/privée avant insertion dans une annonce publique."""
    brut = str(texte or "")
    if not brut.strip():
        return ""
    propres = []
    for ligne in brut.splitlines():
        segment = ligne.strip()
        if not segment:
            continue
        if _LIGNE_INTERNE_RE.search(_simple(segment)):
            continue
        segment = _CONTACT_PRIVE_RE.sub("", segment).strip(" ·-|;,")
        if segment:
            propres.append(segment)
    return _texte(" ".join(propres), 2000)


def _extraire_notes_publiques(data):
    """Extrait uniquement des notes publiques sûres, jamais les notes internes du deal."""
    if not isinstance(data, dict):
        return ""
    explicite = data.get("notes_publiques") or data.get("description_publique")
    if explicite not in (None, ""):
        return nettoyer_notes_publiques(explicite)
    if _est_deal_crm(data):
        return ""
    return nettoyer_notes_publiques(data.get("notes") or data.get("description") or "")


def generer_annonce_revente(article=None, **kwargs):
    """Titre ≤ 80, description structurée, catégorie et prix conseillé.

    Rien n'est inventé : ce que le propriétaire n'a pas écrit part dans
    `a_confirmer`, jamais dans l'annonce. Les notes internes privées d'un deal
    ne fuient jamais dans l'annonce générée.
    """
    data = dict(article or {})
    data.update({k: v for k, v in kwargs.items() if v is not None})
    for cle_interne in _CLES_NOTES_INTERNES:
        data.pop(cle_interne, None)
    niche = str(data.get("niche") or "ddr5").strip().lower()
    if niche not in ("ddr5", "iphone"):
        niche = "iphone" if "iphone" in str(data.get("titre") or "").lower() else "ddr5"
    titre_src = _texte(data.get("titre") or data.get("modele") or "Article", 250)
    notes = _extraire_notes_publiques(data)
    etat = _texte(data.get("etat") or "", 80)
    dit = f"{titre_src} . {notes} . {etat}"
    teste = est_teste(dit)
    pieces = _piece_changee(dit)
    a_confirmer = []
    if not etat:
        a_confirmer.append("état de l'article")
    if not teste:
        a_confirmer.append("test de fonctionnement")
    prix = round(_euros(data.get("prix_conseille")), 2)
    if prix <= 0:
        prix = _prix_conseille(data)

    if niche == "iphone":
        modele, stockage = _detecter_iphone(titre_src + " " + notes)
        modele = _texte(data.get("modele"), 80) or modele
        if not modele:
            a_confirmer.append("modèle exact")
            modele = "iPhone"
        stockage = _capacite(data.get("stockage")) or stockage
        cap = f" {stockage} Go" if stockage else ""
        if not stockage:
            a_confirmer.append("stockage")
        if not re.search(r"\bbatterie\b[^|]*\d{2,3}\s*%", _simple(dit)) and not any(
            p.startswith("batterie") for p in pieces
        ):
            a_confirmer.append("santé de la batterie")
        titre = f"{modele}{cap}"
        # « Reconditionné » est une mention encadrée par la loi : jamais ajoutée seule.
        hashtags = "#iphone #apple #vinted"
        details = [f"Modèle : {modele}"]
        mots_cles = [str(modele), f"{stockage} Go" if stockage else ""]
        if stockage:
            details.append(f"Capacité : {stockage} Go")
    else:
        go, fmt = _detecter_ddr5(titre_src + " " + notes)
        go = _capacite(data.get("go")) or go
        fmt = _texte(data.get("format"), 40) or fmt
        titre = " ".join(str(p) for p in ("RAM DDR5", f"{go} Go" if go else "", fmt) if p)
        hashtags = "#ddr5 #ram #pc #vinted" + (" #sodimm" if fmt == "SO-DIMM" else "")
        details = [f"Capacité : {go} Go DDR5" if go else "Mémoire DDR5"]
        mots_cles = ["mémoire RAM", f"{go} Go" if go else "", str(fmt)]
        if not go:
            a_confirmer.append("capacité")
        if fmt:
            details.append(f"Format : {fmt}")
        else:
            a_confirmer.append("format (DIMM pour PC fixe, SO-DIMM pour portable)")
    details.append(f"État : {etat or 'à préciser'}")
    if etat:
        titre += f" · {etat}"
    if teste:
        titre += " · testé" if niche == "iphone" else " · testée"
    titre += " · envoi rapide"
    if pieces:
        details.append("Pièce changée : " + ", ".join(pieces))
        a_confirmer.append("pièce changée : d'origine ou compatible")
    elif data.get("cout_reparation_cts"):
        a_confirmer.append("réparation faite (un coût est noté dans l'inventaire)")
    if _defaut_ecrit(dit):
        a_confirmer.append("défaut signalé : photo du défaut et état annoncé")
    if teste:
        details.append("Article testé avant l'envoi.")
    details.extend(["Envoi rapide et soigné, emballage protégé.", "Photos réelles de l'article."])
    details.append("Mots-clés : " + ", ".join(m for m in mots_cles if m) + ".")
    if notes:
        # En entier : un défaut écrit en fin de note ne doit pas disparaître.
        details.append("Notes : " + notes)
    description = "\n".join(details) + "\n\n" + hashtags
    titre = titre[:TITRE_MAX]
    annonce = dict(
        titre=titre,
        description=description,
        categorie=CATEGORIES[niche],
        prix_conseille=prix,
        niche=niche,
        hashtags=hashtags,
        source="deterministe",
        publication_auto=False,
        a_confirmer=a_confirmer,
    )
    cout = _cout_connu(data)
    if cout > 0:
        annonce["marge"] = round(prix - cout, 2)
        if annonce["marge"] < 0:
            annonce["alerte"] = f"À {prix:.2f} €, tu perds {-annonce['marge']:.2f} € (coût total {cout:.2f} €)."
    try:
        from connecteur_ia import polir_annonce_ia

        poli = polir_annonce_ia(annonce)
        if isinstance(poli, dict) and poli.get("titre"):
            poli["titre"] = str(poli["titre"])[:TITRE_MAX]
            poli["publication_auto"] = False
            poli.setdefault("categorie", annonce["categorie"])
            poli.setdefault("prix_conseille", prix)
            poli.setdefault("niche", niche)
            return poli
    except Exception:
        pass
    return annonce


def _ouvrir_image(source):
    mods = _pillow()
    if not mods:
        return None, None
    Image = mods[0]
    from PIL import ImageOps

    if hasattr(source, "save") and hasattr(source, "size"):
        return ImageOps.exif_transpose(source).convert("RGB"), mods
    flux = io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else Path(source)
    try:
        with Image.open(flux) as brut:
            # Les téléphones notent l'orientation à part : sans ça, la photo sort couchée.
            return ImageOps.exif_transpose(brut).convert("RGB"), mods
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ValueError("Photo illisible. Utilise un JPG, PNG ou WebP (convertis les HEIC d'iPhone).") from exc


def _ratio(ratio):
    texte = str(ratio or "4:5").strip().lower().replace(" ", "")
    if texte in {"1:1", "1/1", "carre", "square"}:
        return 1, 1
    return 4, 5


def _recadrer(im, rw, rh):
    w, h = im.size
    cible = rw / rh
    actuel = w / h if h else 1
    if actuel > cible:
        nw = int(h * cible)
        left = max(0, (w - nw) // 2)
        im = im.crop((left, 0, left + nw, h))
    else:
        nh = int(w / cible) if cible else h
        top = max(0, (h - nh) // 2)
        im = im.crop((0, top, w, top + nh))
    # Taille studio raisonnable, multiple du ratio.
    if rw == 1:
        im = im.resize((1080, 1080))
    else:
        im = im.resize((1080, 1350))
    return im


def _fond_studio(im, mods):
    Image, ImageDraw, *_ = mods
    w, h = im.size
    fond = Image.new("RGB", (w, h), (236, 238, 241))
    draw = ImageDraw.Draw(fond)
    for y in range(h):
        t = y / max(h - 1, 1)
        r = int(244 - 18 * t)
        g = int(246 - 16 * t)
        b = int(248 - 12 * t)
        draw.line([(0, y), (w, y)], fill=(r, g, b))
    # Même réduction dans les deux sens : l'article n'est pas déformé.
    photo = im.resize((round(w * 0.88), round(h * 0.88)))
    fond.paste(photo, ((w - photo.size[0]) // 2, (h - photo.size[1]) // 2))
    return fond


def _badge(im, mods, texte="Testé & vérifié"):
    ImageDraw, ImageFont = mods[1], mods[4]
    draw = ImageDraw.Draw(im)
    try:
        font = ImageFont.load_default()
    except Exception:
        font = None
    pad = 10
    tw, th = (140, 16)
    try:
        box = draw.textbbox((0, 0), texte, font=font)
        tw, th = box[2] - box[0], box[3] - box[1]
    except Exception:
        pass
    x0, y0 = 16, im.size[1] - th - 28
    draw.rounded_rectangle(
        (x0, y0, x0 + tw + pad * 2, y0 + th + pad),
        radius=8,
        fill=(20, 28, 36),
    )
    draw.text((x0 + pad, y0 + pad // 2), texte, fill=(232, 238, 244), font=font)
    return im


def preparer_photo_studio(source, ratio="4:5", badge=False, destination=None):
    """Met au propre une vraie photo. Sans Pillow, recopie l'original."""
    brut = None
    if isinstance(source, (bytes, bytearray)):
        brut = bytes(source)
    elif isinstance(source, (str, Path)) and Path(source).is_file():
        brut = Path(source).read_bytes()
    mods = _pillow()
    if not mods:
        out = dict(
            ok=True,
            pillow=False,
            fallback=True,
            ratio=str(ratio),
            badge=False,
            largeur=None,
            hauteur=None,
            format="original",
        )
        if destination:
            dest = Path(destination)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if brut is not None:
                dest.write_bytes(brut)
            elif isinstance(source, (str, Path)):
                shutil.copyfile(source, dest)
            out["chemin"] = str(dest)
        if brut is not None:
            out["octets"] = brut
        return out
    Image, _Draw, ImageEnhance, ImageFilter, _Font = mods
    im, mods = _ouvrir_image(source)
    rw, rh = _ratio(ratio)
    im = _recadrer(im, rw, rh)
    im = ImageEnhance.Brightness(im).enhance(1.06)
    im = ImageEnhance.Contrast(im).enhance(1.08)
    im = ImageEnhance.Sharpness(im).enhance(1.12)
    im = im.filter(ImageFilter.UnsharpMask(radius=1.2, percent=80, threshold=2))
    im = _fond_studio(im, mods)
    if badge:
        im = _badge(im, mods)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=90, optimize=True)
    octets = buf.getvalue()
    out = dict(
        ok=True,
        pillow=True,
        fallback=False,
        ratio="1:1" if rw == 1 else "4:5",
        badge=bool(badge),
        largeur=im.size[0],
        hauteur=im.size[1],
        format="JPEG",
        octets=octets,
    )
    if destination:
        dest = Path(destination)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(octets)
        out["chemin"] = str(dest)
    return out


def _ratio_vinted_naturel(largeur, hauteur):
    """Choisit 4:5 ou 1:1 selon le ratio d'origine, pour limiter le recadrage."""
    actuel = (largeur / hauteur) if hauteur else 1.0
    if abs(actuel - 1.0) <= abs(actuel - 0.8):
        return 1, 1
    return 4, 5


def _boite_sujet(im):
    """Boîte approximative du sujet : pixels distincts de la couleur de bord."""
    gris = im.convert("L")
    w, h = gris.size
    if w < 8 or h < 8:
        return None
    pix = gris.load()
    bords = []
    for x in range(w):
        bords.append(pix[x, 0])
        bords.append(pix[x, h - 1])
    for y in range(h):
        bords.append(pix[0, y])
        bords.append(pix[w - 1, y])
    fond = sorted(bords)[len(bords) // 2]
    seuil = 28
    xs, ys = [], []
    pas = max(1, min(w, h) // 180)
    for y in range(0, h, pas):
        for x in range(0, w, pas):
            if abs(pix[x, y] - fond) >= seuil:
                xs.append(x)
                ys.append(y)
    if len(xs) < 12:
        return None
    marge = max(4, int(min(w, h) * 0.03))
    return (
        max(0, min(xs) - marge),
        max(0, min(ys) - marge),
        min(w, max(xs) + marge),
        min(h, max(ys) + marge),
    )


def _fenetre_recadre(w, h, rw, rh, sujet=None):
    """Fenêtre au ratio demandé, centrée, décalée si besoin pour garder le sujet."""
    cible = rw / rh if rh else 1.0
    actuel = w / h if h else 1.0
    if actuel > cible:
        nw, nh = max(1, int(round(h * cible))), h
    else:
        nw, nh = w, max(1, int(round(w / cible)) if cible else h)
    nw, nh = min(nw, w), min(nh, h)
    left = max(0, (w - nw) // 2)
    top = max(0, (h - nh) // 2)
    if sujet:
        sx0, sy0, sx1, sy1 = sujet
        cx = (sx0 + sx1) / 2
        cy = (sy0 + sy1) / 2
        left = int(round(cx - nw / 2))
        top = int(round(cy - nh / 2))
        if sx1 - sx0 <= nw:
            if sx0 < left:
                left = sx0
            if sx1 > left + nw:
                left = sx1 - nw
        if sy1 - sy0 <= nh:
            if sy0 < top:
                top = sy0
            if sy1 > top + nh:
                top = sy1 - nh
        left = max(0, min(left, w - nw))
        top = max(0, min(top, h - nh))
    return left, top, left + nw, top + nh


def _plafond_taille(im, maxi=1600):
    w, h = im.size
    cote = max(w, h)
    if cote <= maxi:
        return im
    facteur = maxi / cote
    mods = _pillow()
    Image = mods[0]
    return im.resize((max(1, int(w * facteur)), max(1, int(h * facteur))), Image.Resampling.LANCZOS)


def optimiser_photo_naturelle(chemin_entree, chemin_sortie):
    """Photo Vinted naturelle : recadrage propre, contraste léger, EXIF retiré.

    Pillow uniquement. Aucun fond studio, aucun badge, aucun rendu « retouché ».
    """
    mods = _pillow()
    if not mods:
        raise ValueError("Pillow est requis pour optimiser une photo.")
    ImageFilter = mods[3]
    from PIL import ImageOps

    source = Path(chemin_entree)
    if not source.is_file():
        raise ValueError("Photo d'entrée introuvable")
    im, _mods = _ouvrir_image(source)
    rw, rh = _ratio_vinted_naturel(*im.size)
    sujet = _boite_sujet(im)
    im = im.crop(_fenetre_recadre(im.size[0], im.size[1], rw, rh, sujet))
    im = ImageOps.autocontrast(im, cutoff=1)
    im = im.filter(ImageFilter.UnsharpMask(radius=0.7, percent=32, threshold=3))
    im = _plafond_taille(im)
    dest = Path(chemin_sortie)
    dest.parent.mkdir(parents=True, exist_ok=True)
    im.save(dest, format="JPEG", quality=90, optimize=True)
    return dict(
        ok=True,
        pillow=True,
        chemin=str(dest),
        largeur=im.size[0],
        hauteur=im.size[1],
        ratio="1:1" if rw == 1 else "4:5",
        exif_nettoye=True,
        naturelle=True,
        publication_auto=False,
    )


def _normaliser_etat(etat):
    texte = _texte(etat, 80).lower()
    texte = (
        texte.replace("é", "e")
        .replace("è", "e")
        .replace("ê", "e")
        .replace("à", "a")
    )
    if any(m in texte for m in ("pour piece", "hs", "casse", "hors service")):
        return "pour_pieces", 0.48
    if "comme neuf" in texte or "parfait" in texte:
        return "comme_neuf", 1.04
    if any(m in texte for m in ("neuf", "jamais servi")):
        return "neuf", 1.08
    if any(m in texte for m in ("correct", "satisfaisant", "usage", "use ")):
        return "correct", 0.84
    if "bon etat" in texte and "tres bon" not in texte:
        return "bon", 0.93
    return "tres_bon", 1.0


def _prix_marche_base(categorie, modele):
    niche = str(categorie or "").strip().lower()
    texte = f"{categorie or ''} {modele or ''}"
    if "iphone" in niche or "iphone" in texte.lower():
        nom, stockage = _detecter_iphone(texte)
        nom = nom or _texte(modele, 80) or "iPhone 13"
        try:
            from filtre_iphone import prix_revente_conseille

            prix = float(prix_revente_conseille(nom, stockage or 0))
            if prix > 0:
                return "iphone", nom, prix
        except Exception:
            pass
        try:
            from niches import COUTS_IPHONE

            table = COUTS_IPHONE.get(nom)
            if table:
                return "iphone", nom, float(table["revente"])
        except Exception:
            pass
        return "iphone", nom, 150.0
    go, fmt = _detecter_ddr5(texte)
    go = go or 16
    fmt = fmt or "DIMM"
    return "ddr5", f"DDR5 {go} Go {fmt}", float(_prix_ddr5(go))


def estimer_courbe_prix_revente(categorie, modele, etat, prix_achat, cout_pieces=0.0):
    """Courbe vente rapide / marché / marge max pour le curseur du Dashboard."""
    niche, modele_ok, base = _prix_marche_base(categorie, modele)
    etat_cle, facteur = _normaliser_etat(etat)
    prix_marche = round(max(1.0, base * facteur), 2)
    prix_vente_rapide = round(max(1.0, prix_marche * 0.88), 2)
    prix_marge_max = round(prix_marche * 1.12, 2)
    achat = round(max(0.0, _euros(prix_achat)), 2)
    pieces = round(max(0.0, _euros(cout_pieces)), 2)
    cout = round(achat + pieces, 2)

    def _marge(prix):
        return round(prix - cout, 2)

    marge_marche = _marge(prix_marche)
    roi = round((marge_marche / cout) * 100, 1) if cout > 0 else 0.0
    return dict(
        categorie=niche,
        modele=modele_ok,
        etat=etat_cle,
        prix_achat=achat,
        cout_pieces=pieces,
        cout_total=cout,
        prix_vente_rapide=prix_vente_rapide,
        prix_marche=prix_marche,
        prix_marge_max=prix_marge_max,
        marge_nette_rapide=_marge(prix_vente_rapide),
        marge_nette_marche=marge_marche,
        marge_nette_max=_marge(prix_marge_max),
        roi_pct_marche=roi,
        delai_vente_rapide="24-48h",
        publication_auto=False,
    )


def _racine(root):
    base = Path(root) / DOSSIER
    base.mkdir(parents=True, exist_ok=True)
    return base


def _id_ok(ident):
    ident = str(ident or "").strip()
    if not ID_OK.fullmatch(ident):
        raise ValueError("Identifiant de brouillon invalide")
    return ident


def dossier_brouillon(root, ident):
    return _racine(root) / _id_ok(ident)


def _date_dossier(dossier):
    try:
        return dossier.stat().st_mtime
    except OSError:  # brouillon supprimé pendant la lecture de la liste
        return 0.0


def lister_brouillons(root):
    base = Path(root) / DOSSIER
    if not base.is_dir():
        return []
    out = []
    for dossier in sorted(base.iterdir(), key=_date_dossier, reverse=True):
        fiche = dossier / "annonce.json"
        if not dossier.is_dir() or not fiche.is_file():
            continue
        try:
            data = lire_json(fiche)
        except (OSError, ValueError, TypeError):
            continue
        if isinstance(data, dict):
            data.setdefault("id", dossier.name)
            data["publication_auto"] = False
            out.append(data)
    return out


def lire_brouillon(root, ident):
    fiche = dossier_brouillon(root, ident) / "annonce.json"
    if not fiche.is_file():
        raise ValueError("Brouillon introuvable")
    data = lire_json(fiche)
    if not isinstance(data, dict):
        raise ValueError("Brouillon illisible")
    data["publication_auto"] = False
    return data


def supprimer_brouillon(root, ident):
    dossier = dossier_brouillon(root, ident)
    if not dossier.is_dir():
        raise ValueError("Brouillon introuvable")
    shutil.rmtree(dossier)
    return dict(deleted=True, id=ident, publication_auto=False)


def decoder_photo(photo):
    return _decoder_photo(photo)


def _decoder_photo(photo):
    if photo in (None, ""):
        return None
    if isinstance(photo, (bytes, bytearray)):
        return bytes(photo)
    texte = str(photo)
    if "," in texte and texte.strip().startswith("data:"):
        texte = texte.split(",", 1)[1]
    try:
        return base64.b64decode(texte, validate=False)
    except Exception as exc:
        raise ValueError("Photo illisible") from exc


def creer_brouillon_vinted(
    root,
    article=None,
    photos=None,
    *,
    ratio="4:5",
    badge=False,
    ident=None,
    mode_edge=False,
    action_explicite=False,
):
    """Prépare un dossier local. Ne publie jamais sur Vinted."""
    if mode_edge and not action_explicite:
        raise ValueError("Le mode Edge exige une action explicite. Aucune publication.")
    annonce = generer_annonce_revente(article or {})
    ident = ident or time.strftime("%Y%m%d") + "-" + uuid.uuid4().hex[:8]
    ident = _id_ok(ident)
    dossier = dossier_brouillon(root, ident)
    if dossier.exists():
        shutil.rmtree(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    photos_ok = []
    for i, photo in enumerate(photos or [], 1):
        brut = _decoder_photo(photo) if not isinstance(photo, (str, Path)) or not Path(str(photo)).is_file() else Path(photo)
        dest = dossier / f"studio_{i:02d}.jpg"
        try:
            preparee = preparer_photo_studio(brut, ratio=ratio, badge=badge, destination=dest)
        except ValueError:
            shutil.rmtree(dossier, ignore_errors=True)
            raise
        photos_ok.append(
            dict(
                fichier=dest.name,
                pillow=preparee.get("pillow"),
                ratio=preparee.get("ratio"),
                badge=preparee.get("badge"),
            )
        )
    payload = dict(
        annonce,
        id=ident,
        photos=photos_ok,
        created_at=time.time(),
        statut="brouillon",
        publication_auto=False,
        publie=False,
        mode_edge=bool(mode_edge and action_explicite),
    )
    ecrire_json(dossier / "annonce.json", payload)
    _ecrire_apercu(dossier, payload)
    if mode_edge and action_explicite:
        payload["edge"] = preparer_brouillon_edge(payload, action_explicite=True)
        ecrire_json(dossier / "annonce.json", payload)
    return payload


def _ecrire_apercu(dossier, brouillon):
    """Aperçu local. Titre et notes peuvent venir d'un vendeur : tout est échappé."""
    e = html.escape
    images = "".join(
        f'<img src="{e(str(p.get("fichier") or ""))}" alt="" width="270">' for p in brouillon.get("photos") or []
    )
    reste = "".join(f"<li>{e(str(x))}</li>" for x in brouillon.get("a_confirmer") or [])
    (dossier / "apercu.html").write_text(
        '<!doctype html><html lang="fr"><meta charset="utf-8"><title>Brouillon</title>'
        f"<article><h1>{e(str(brouillon.get('titre') or ''))}</h1>"
        f"<p>{e(str(brouillon.get('prix_conseille') or ''))} €</p>"
        f"<pre style=\"white-space:pre-wrap\">{e(str(brouillon.get('description') or ''))}</pre>{images}"
        + (f"<h2>À confirmer avant de publier</h2><ul>{reste}</ul>" if reste else "")
        + "<p>Brouillon local · publication manuelle uniquement.</p></article></html>",
        encoding="utf-8",
    )


def ajouter_photo(root, ident, photo, *, ratio="4:5", badge=False):
    """Ajoute une vraie photo mise au propre à un brouillon déjà enregistré."""
    brouillon = lire_brouillon(root, ident)
    dossier = dossier_brouillon(root, ident)
    photos = list(brouillon.get("photos") or [])
    if len(photos) >= PHOTOS_MAX:
        raise ValueError(f"{PHOTOS_MAX} photos maximum par annonce")
    dest = dossier / f"studio_{len(photos) + 1:02d}.jpg"
    preparee = preparer_photo_studio(photo, ratio=ratio, badge=badge, destination=dest)
    photos.append(dict(fichier=dest.name, pillow=preparee["pillow"], ratio=preparee["ratio"], badge=preparee["badge"]))
    brouillon["photos"] = photos
    ecrire_json(dossier / "annonce.json", brouillon)
    _ecrire_apercu(dossier, brouillon)
    return dict(preparee, id=brouillon.get("id") or ident, photos=len(photos))


def preparer_brouillon_edge(annonce, action_explicite=False):
    """Prépare les champs d'un brouillon Edge. N'ouvre rien et ne publie jamais tout seul."""
    if not action_explicite:
        raise ValueError("Action explicite requise pour le mode Edge.")
    data = dict(annonce or {})
    return dict(
        mode="brouillon",
        publication=False,
        publication_auto=False,
        action="ouvrir_formulaire_vente",
        titre=data.get("titre"),
        description=data.get("description"),
        prix=data.get("prix_conseille"),
        categorie=data.get("categorie"),
        consigne="Relis le brouillon dans Edge et publie toi-même. Aucun clic Publier automatique.",
    )


def enregistrer_commandes(client, owner_getter, root_getter, guild=None):
    """Commande `/revente brouillon`, propriétaire uniquement."""
    from discord import app_commands
    import discord
    from style_discord import embed_succes_revente

    portee = {} if guild is None else {"guild": guild}
    tree = getattr(client, "tree", None)
    if tree is None:
        tree = app_commands.CommandTree(client)
        client.tree = tree
    if tree.get_command("revente", guild=guild) is not None:
        return tree
    from securite_discord import (
        REFUS_PROPRIETAIRE,
        brancher_arbre,
        est_proprietaire_discord,
        journal_refus_securite,
    )

    def _cfg_garde():
        o = owner_getter() if callable(owner_getter) else owner_getter
        return {"proprietaire_id": int(o)} if o is not None else {}

    brancher_arbre(tree, _cfg_garde)

    groupe = app_commands.Group(
        name="revente",
        description="Studio photo et brouillons Vinted",
        default_permissions=discord.Permissions(administrator=True),
    )

    async def _owner():
        o = owner_getter() if callable(owner_getter) else owner_getter
        return int(o) if o is not None else None

    @groupe.command(name="brouillon", description="Générer un brouillon Vinted local, sans publication")
    @app_commands.describe(
        titre="Titre ou modèle (DDR5 / iPhone)",
        niche="ddr5 ou iphone",
        prix="Prix conseillé en euros, optionnel",
        notes="État, pièce changée, précisions",
    )
    async def brouillon(
        interaction: discord.Interaction,
        titre: str,
        niche: str = "ddr5",
        prix: str = "",
        notes: str = "",
    ):
        owner = await _owner()
        if not est_proprietaire_discord(interaction.user.id, _cfg_garde()):
            journal_refus_securite(interaction.user.id, "commande_revente")
            await interaction.response.send_message(REFUS_PROPRIETAIRE, ephemeral=True)
            return
        root = root_getter() if callable(root_getter) else root_getter
        article = dict(titre=titre, niche=niche or "ddr5", notes=notes)
        if prix:
            try:
                article["prix_conseille"] = float(str(prix).replace(",", ".").replace("€", ""))
            except ValueError:
                await interaction.response.send_message("Prix invalide.", ephemeral=True)
                return
        # L'IA et l'écriture du brouillon passent dans un fil à part : pendant ce
        # temps, les alertes et l'achat continuent.
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            brouillon_data = await asyncio.to_thread(creer_brouillon_vinted, root, article)
        except (OSError, ValueError) as exc:
            await interaction.followup.send(f"Brouillon impossible : {exc}"[:300], ephemeral=True)
            return
        carte = embed_succes_revente(brouillon_data, niche=brouillon_data.get("niche"))
        info = brouillon_data.get("ia_info")
        await interaction.followup.send(
            "Brouillon prêt. Copie le texte et publie toi-même sur Vinted. Aucune publication automatique."
            + (f"\n{info}" if info else ""),
            embed=carte,
            ephemeral=True,
        )

    tree.add_command(groupe, **portee)
    return tree
