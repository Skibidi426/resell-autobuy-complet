"""Fiches atelier et étiquettes Code 128-B en SVG pur, 100 % hors-ligne.

Génère un code-barres SVG autonome (aucune dépendance), filtre les
caractères ASCII et échappe le HTML/SVG contre le XSS. Lit un lot CRM
(``crm.sqlite``) pour la fiche imprimable. Aucun secret, aucun appel réseau.
"""
from __future__ import annotations

import html
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from securite_vinted import FUSEAU

# Motifs Code 128 (ISO/IEC 15417), valeurs 0–106. Stop = 13 modules.
_MOTIFS = (
    "11011001100",
    "11001101100",
    "11001100110",
    "10010011000",
    "10010001100",
    "10001001100",
    "10011001000",
    "10011000100",
    "10001100100",
    "11001001000",
    "11001000100",
    "11000100100",
    "10110011100",
    "10011011100",
    "10011001110",
    "10111001100",
    "10011101100",
    "10011100110",
    "11001110010",
    "11001011100",
    "11001001110",
    "11011100100",
    "11001110100",
    "11101101110",
    "11101001100",
    "11100101100",
    "11100100110",
    "11101100100",
    "11100110100",
    "11100110010",
    "11011011000",
    "11011000110",
    "11000110110",
    "10100011000",
    "10001011000",
    "10001000110",
    "10110001000",
    "10001101000",
    "10001100010",
    "11010001000",
    "11000101000",
    "11000100010",
    "10110111000",
    "10110001110",
    "10001101110",
    "10111011000",
    "10111000110",
    "10001110110",
    "11101110110",
    "11010001110",
    "11000101110",
    "11011101000",
    "11011100010",
    "11011101110",
    "11101011000",
    "11101000110",
    "11100010110",
    "11101101000",
    "11101100010",
    "11100011010",
    "11101111010",
    "11001000010",
    "11110001010",
    "10100110000",
    "10100001100",
    "10010110000",
    "10010000110",
    "10000101100",
    "10000100110",
    "10110010000",
    "10110000100",
    "10011010000",
    "10011000010",
    "10000110100",
    "10000110010",
    "11000010010",
    "11001010000",
    "11110111010",
    "11000010100",
    "10001111010",
    "10100111100",
    "10010111100",
    "10010011110",
    "10111100100",
    "10011110100",
    "10011110010",
    "11110100100",
    "11110010100",
    "11110010010",
    "11011011110",
    "11011110110",
    "11110110110",
    "10101111000",
    "10100011110",
    "10001011110",
    "10111101000",
    "10111100010",
    "11110101000",
    "11110100010",
    "10111011110",
    "10111101110",
    "11101011110",
    "11110101110",
    "11010000100",
    "11010010000",
    "11010011100",
    "1100011101011",
)

START_B = 104
STOP = 106
QUIET = 10
_CODE_MAX = 48
_ID_MAX = 2**63 - 1  # plus grand identifiant que SQLite accepte
_BASE_INDISPONIBLE = "Inventaire illisible pour le moment (base occupée ou abîmée). Réessaie dans un instant."
_IMEI_RX = re.compile(r"\b(\d{15})\b")
# Un mot entier suivi d'un code avec au moins un chiffre : « IMEI bloqué » et
# « snapchat » ne sont pas des numéros de série.
_SERIE_RX = re.compile(
    r"(?:\bimei|\bs/?n|\bn[°o]?\s*s[ée]rie|\bserie|\bserial)\s*[:#]?\s*"
    r"(?=[A-Za-z._/-]*\d)([A-Za-z0-9][A-Za-z0-9._/-]{3,31})",
    re.IGNORECASE,
)


class LotIntrouvable(ValueError):
    """Lot CRM absent."""


def maintenant_paris(maintenant=None):
    if maintenant is None:
        return datetime.now(FUSEAU)
    if isinstance(maintenant, datetime):
        if maintenant.tzinfo is None:
            return maintenant.replace(tzinfo=FUSEAU)
        return maintenant.astimezone(FUSEAU)
    try:
        ts = float(maintenant)
    except (TypeError, ValueError):
        return datetime.now(FUSEAU)
    if ts > 1e12:
        ts = ts / 1000.0
    return datetime.fromtimestamp(ts, FUSEAU)


def _esc(valeur):
    return html.escape(str(valeur if valeur is not None else ""), quote=True)


def filtrer_ascii_code128(code):
    """Conserve uniquement l'ASCII imprimable Code 128-B (32–126)."""
    texte = str(code or "")
    propres = []
    for ch in texte:
        o = ord(ch)
        if 32 <= o <= 126:
            propres.append(ch)
    return "".join(propres)[:_CODE_MAX]


def normaliser_code_lot(code):
    filtre = filtrer_ascii_code128(code).strip()
    if not filtre:
        raise ValueError("Code lot ASCII requis")
    return filtre


def code_lot_depuis_id(ident):
    try:
        n = int(ident)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Identifiant de lot invalide") from exc
    if n <= 0:
        raise ValueError("Identifiant de lot invalide")
    return f"RSL-{n:04d}"


def valeurs_code128b(code):
    """Séquence Start B + données + checksum + Stop."""
    texte = normaliser_code_lot(code)
    valeurs = [START_B]
    for ch in texte:
        valeurs.append(ord(ch) - 32)
    checksum = START_B
    for i, val in enumerate(valeurs[1:], start=1):
        checksum += i * val
    valeurs.append(checksum % 103)
    valeurs.append(STOP)
    return texte, valeurs


def modules_code128b(code):
    texte, valeurs = valeurs_code128b(code)
    bits = "0" * QUIET
    for val in valeurs:
        bits += _MOTIFS[val]
    bits += "0" * QUIET
    return texte, valeurs, bits


def generer_svg_code128(code, module=2, hauteur=64, marge=8):
    """SVG autonome Code 128-B. Texte ASCII filtré et échappé."""
    texte, valeurs, bits = modules_code128b(code)
    try:
        module = max(1, min(int(module), 8))
    except (TypeError, ValueError):
        module = 2
    try:
        hauteur = max(24, min(int(hauteur), 240))
    except (TypeError, ValueError):
        hauteur = 64
    try:
        marge = max(0, min(int(marge), 32))
    except (TypeError, ValueError):
        marge = 8
    largeur = len(bits) * module + 2 * marge
    hauteur_barres = hauteur
    hauteur_totale = hauteur_barres + 22 + marge
    rects = []
    x = marge
    i = 0
    n = len(bits)
    while i < n:
        if bits[i] != "1":
            i += 1
            x += module
            continue
        j = i
        while j < n and bits[j] == "1":
            j += 1
        w = (j - i) * module
        rects.append(f'<rect x="{x}" y="{marge}" width="{w}" height="{hauteur_barres}" fill="#000"/>')
        x += w
        i = j
    label = _esc(texte)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" role="img" '
        f'aria-label="Code-barres {label}" width="{largeur}" height="{hauteur_totale}" '
        f'viewBox="0 0 {largeur} {hauteur_totale}">\n'
        f'<rect width="100%" height="100%" fill="#fff"/>\n'
        + "\n".join(rects)
        + f'\n<text x="{largeur / 2:.1f}" y="{hauteur_barres + marge + 16}" '
        f'text-anchor="middle" font-family="monospace" font-size="12" fill="#000">{label}</text>\n'
        f"</svg>\n"
    )
    return svg


def _cts(valeur, en_euros=False):
    """Montant en centimes entiers ; 0 s'il est absent, négatif ou illisible."""
    try:
        n = float("".join(str(valeur).split()).replace("€", "").replace(",", "."))
        return max(0, int(round(n * 100 if en_euros else n)))
    except (ValueError, OverflowError):
        return 0


def _eur_cts(cts):
    try:
        return round(int(cts or 0) / 100.0, 2)
    except (TypeError, ValueError):
        return 0.0


def _fmt_eur(valeur):
    if valeur is None:
        return "—"
    try:
        n = float(valeur or 0.0)
    except (TypeError, ValueError):
        n = 0.0
    return f"{n:.2f} €".replace(".", ",")


def _fmt_date(ts):
    if ts in (None, ""):
        return "—"
    if not isinstance(ts, (int, float, datetime)):
        # Une date écrite en texte ne doit pas devenir la date du jour.
        try:
            ts = float(ts)
        except (TypeError, ValueError):
            try:
                ts = datetime.fromisoformat(str(ts).strip().replace("Z", "+00:00"))
            except ValueError:
                return "—"
    try:
        dt = maintenant_paris(ts)
    except Exception:
        return "—"
    return dt.strftime("%d/%m/%Y %H:%M")


def extraire_identifiant(item):
    item = item or {}
    for cle in ("imei", "numero_serie", "serial", "sn", "identifiant_materiel"):
        brut = str(item.get(cle) or "").strip()
        if brut:
            return filtrer_ascii_code128(brut) or brut[:32]
    notes = str(item.get("notes") or "")
    m = _SERIE_RX.search(notes)
    if m:
        return m.group(1)[:32]
    m = _IMEI_RX.search(notes)
    if m:
        return m.group(1)
    return ""


def extraire_defaut_specs(item):
    item = item or {}
    for cle in ("defaut", "defauts", "specs", "specs_ram", "notes"):
        brut = str(item.get(cle) or "").strip()
        if brut:
            return brut[:240]
    return ""


def _code_du_lot(item):
    ident = item.get("id")
    code = str(item.get("code_lot") or "").strip() or (
        code_lot_depuis_id(ident) if ident not in (None, "") else ""
    )
    if code:
        try:
            code = normaliser_code_lot(code)
        except ValueError:
            code = code_lot_depuis_id(ident) if ident not in (None, "") else "RSL-0000"
    return code


def _montant_cts(item, cle_cts, cle_eur):
    """Champ en centimes, ou à défaut le même montant écrit en euros."""
    if item.get(cle_cts) in (None, ""):
        return _cts(item.get(cle_eur), en_euros=True)
    return _cts(item.get(cle_cts))


def fiche_depuis_lot(item):
    """Normalise un deal CRM vers les champs de la fiche atelier."""
    item = dict(item or {})
    achat_cts = _montant_cts(item, "prix_achat_cts", "prix_achat")
    pieces_cts = _montant_cts(item, "cout_reparation_cts", "cout_pieces")
    frais_cts = _cts(item.get("frais_vinted_cts"))
    cible_cts = _montant_cts(item, "prix_revente_estime_cts", "prix_cible")
    marge_cts = cible_cts - achat_cts - pieces_cts - frais_cts
    return dict(
        id=item.get("id"),
        code_lot=_code_du_lot(item),
        titre=str(item.get("titre") or item.get("modele") or "Lot"),
        niche=str(item.get("niche") or ""),
        defaut_specs=extraire_defaut_specs(item),
        cout_achat_eur=_eur_cts(achat_cts),
        cout_pieces_eur=_eur_cts(pieces_cts),
        # Sans prix cible, une « marge » serait seulement le coût en négatif.
        prix_cible_eur=_eur_cts(cible_cts) if cible_cts else None,
        marge_nette_eur=_eur_cts(marge_cts) if cible_cts else None,
        date_entree=_fmt_date(item.get("created_at") or item.get("date_entree")),
        identifiant=extraire_identifiant(item),
        statut=str(item.get("statut") or ""),
    )


def charger_lot(root, lot_id):
    try:
        ident = int(lot_id)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Identifiant de lot invalide") from exc
    if ident <= 0:
        raise ValueError("Identifiant de lot invalide")
    racine = Path(root) if root is not None else None
    if racine is None or ident > _ID_MAX or not (racine / "crm.sqlite").is_file():
        raise LotIntrouvable("Lot introuvable")
    import crm

    try:
        with crm.database(racine) as db:
            row = db.execute("SELECT * FROM inventaire WHERE id=?", (ident,)).fetchone()
    except sqlite3.Error as exc:
        raise ValueError(_BASE_INDISPONIBLE) from exc
    if not row:
        raise LotIntrouvable("Lot introuvable")
    return crm.enrichir_deal(dict(row))


def trouver_lot_par_code(root, code):
    texte = normaliser_code_lot(code)
    racine = Path(root) if root is not None else None
    if racine is None or not (racine / "crm.sqlite").is_file():
        return None
    import crm

    m = re.fullmatch(r"RSL-0*(\d+)", texte, re.IGNORECASE)
    if m:
        if int(m.group(1)) <= 0:  # « RSL-0000 » : code d'une fiche sans numéro
            return None
        try:
            return charger_lot(racine, int(m.group(1)))
        except LotIntrouvable:
            return None
    try:
        articles = crm.lister_inventaire(racine) or []
    except sqlite3.Error as exc:
        raise ValueError(_BASE_INDISPONIBLE) from exc
    for item in articles:
        if _code_du_lot(item) == texte:
            return item
    return None


def generer_html_etiquette(fiche, svg=None, maintenant=None):
    """Fiche atelier HTML imprimable, échappement strict anti-XSS."""
    fiche = dict(fiche or {})
    code = fiche.get("code_lot") or ""
    if svg is None:
        svg = generer_svg_code128(code or "RSL-0000")
    # Le SVG est produit localement ; on n'injecte jamais de HTML utilisateur brut.
    if "<script" in svg.lower() or "javascript:" in svg.lower():
        svg = generer_svg_code128("RSL-0000")
    horo = maintenant_paris(maintenant).strftime("%d/%m/%Y %H:%M")
    identifiant = fiche.get("identifiant") or ""
    ligne_id = (
        f"<tr><th>IMEI / S/N</th><td>{_esc(identifiant)}</td></tr>\n" if identifiant else ""
    )
    return (
        "<!DOCTYPE html>\n"
        '<html lang="fr">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>Fiche atelier {_esc(code)}</title>\n"
        "<style>\n"
        "body{font-family:Georgia,serif;margin:16px;color:#111;background:#fff;}\n"
        ".etiquette{border:1px solid #222;padding:10px 12px;max-width:360px;"
        "page-break-inside:avoid;}\n"
        ".etiquette h1{font-size:1.05rem;margin:0 0 6px;}\n"
        ".code{font-family:monospace;font-size:1.1rem;letter-spacing:0.04em;}\n"
        "table{border-collapse:collapse;width:100%;margin-top:8px;font-size:0.92rem;}\n"
        "th,td{border:1px solid #ccc;padding:4px 6px;text-align:left;vertical-align:top;}\n"
        "h1,th,td,.code{overflow-wrap:anywhere;}\n"
        "th{width:42%;background:#f4f4f4;}\n"
        ".barcode{margin:6px 0;}\n"
        ".meta{color:#444;font-size:0.85rem;}\n"
        ".planche{display:flex;flex-wrap:wrap;gap:12px;}\n"
        "@media print{\n"
        "  body{margin:8mm;}\n"
        "  .etiquette{max-width:62mm;border:1px solid #000;}\n"
        "  .planche{display:block;}\n"
        "  @page{size:A4;margin:10mm;}\n"
        "}\n"
        "</style>\n"
        "</head>\n"
        "<body>\n"
        '<div class="planche">\n'
        '<article class="etiquette">\n'
        f"<h1>Fiche atelier · {_esc(fiche.get('titre') or 'Lot')}</h1>\n"
        f'<p class="code">{_esc(code)}</p>\n'
        f'<div class="barcode">{svg}</div>\n'
        "<table>\n"
        "<tbody>\n"
        f"<tr><th>Code lot</th><td>{_esc(code)}</td></tr>\n"
        f"<tr><th>Titre / modèle</th><td>{_esc(fiche.get('titre') or '')}</td></tr>\n"
        f"<tr><th>Défaut / specs RAM</th><td>{_esc(fiche.get('defaut_specs') or '—')}</td></tr>\n"
        f"<tr><th>Coût d'achat</th><td>{_esc(_fmt_eur(fiche.get('cout_achat_eur')))}</td></tr>\n"
        f"<tr><th>Coût pièces</th><td>{_esc(_fmt_eur(fiche.get('cout_pieces_eur')))}</td></tr>\n"
        f"<tr><th>Prix cible</th><td>{_esc(_fmt_eur(fiche.get('prix_cible_eur')))}</td></tr>\n"
        f"<tr><th>Marge nette estimée</th><td>{_esc(_fmt_eur(fiche.get('marge_nette_eur')))}</td></tr>\n"
        f"<tr><th>Date d'entrée</th><td>{_esc(fiche.get('date_entree') or '—')}</td></tr>\n"
        + ligne_id
        + f"<tr><th>Statut</th><td>{_esc(fiche.get('statut') or '—')}</td></tr>\n"
        "</tbody>\n"
        "</table>\n"
        f'<p class="meta">Édité le {_esc(horo)} (Europe/Paris) · hors-ligne</p>\n'
        "</article>\n"
        "</div>\n"
        "</body>\n"
        "</html>\n"
    )


def payload_svg(code):
    return generer_svg_code128(code)


def payload_html_lot(root, lot_id, maintenant=None):
    item = charger_lot(root, lot_id)
    fiche = fiche_depuis_lot(item)
    svg = generer_svg_code128(fiche["code_lot"])
    return generer_html_etiquette(fiche, svg=svg, maintenant=maintenant), fiche


def payload_fiche_lot(root, lot_id):
    item = charger_lot(root, lot_id)
    return fiche_depuis_lot(item)
