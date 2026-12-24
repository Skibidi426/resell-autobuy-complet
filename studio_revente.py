"""Studio photo local et brouillons Vinted. Jamais de publication automatique.

Les visuels partent des vraies photos fournies. Pillow est optionnel :
sans lui, le fichier d'origine est recopié sans planter.
"""
from __future__ import annotations

import base64
import io
import json
import re
import shutil
import time
import uuid
from pathlib import Path

from fichiers import ecrire_json, lire_json

TITRE_MAX = 80
DOSSIER = "brouillons_vinted"
ID_OK = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

CATEGORIES = {
    "ddr5": "Informatique > Composants > Mémoire RAM",
    "iphone": "Téléphones > iPhone",
}

PRIX_DDR5 = {16: 55.0, 32: 95.0}


def _pillow():
    try:
        from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

        return Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont
    except Exception:
        return None


def _texte(valeur, maxi=250):
    return " ".join(str(valeur or "").split())[:maxi]


def _euros(valeur, defaut=0.0):
    if valeur in (None, ""):
        return defaut
    if isinstance(valeur, (int, float)) and not isinstance(valeur, bool):
        # CRM stocke des centimes : au-delà de 1000 on suppose des centimes.
        n = float(valeur)
        return n / 100.0 if n >= 1000 else n
    s = str(valeur).strip().replace(",", ".").replace("€", "")
    try:
        return float(s)
    except ValueError:
        return defaut


def _cts_vers_euros(valeur):
    if valeur in (None, ""):
        return 0.0
    try:
        n = int(valeur)
    except (TypeError, ValueError):
        return _euros(valeur)
    return n / 100.0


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
    m = re.search(r"\b(16|32)\s*(?:go|gb)\b", texte or "", re.I)
    if m:
        go = int(m.group(1))
    elif re.search(r"\b2\s*[x×]\s*8\b", texte or "", re.I):
        go = 16
    elif re.search(r"\b2\s*[x×]\s*16\b", texte or "", re.I):
        go = 32
    fmt = ""
    if re.search(r"so-?dimm", texte or "", re.I):
        fmt = "SO-DIMM"
    elif re.search(r"\bdimm\b", texte or "", re.I):
        fmt = "DIMM"
    return go, fmt


def _prix_conseille(article):
    estime = article.get("prix_revente_estime_cts")
    if estime not in (None, "", 0):
        return round(_cts_vers_euros(estime), 2)
    niche = str(article.get("niche") or "ddr5").lower()
    titre = f"{article.get('titre') or ''} {article.get('notes') or ''}"
    if niche == "iphone":
        modele, stockage = _detecter_iphone(titre)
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
    base = PRIX_DDR5.get(go or 16, 55.0)
    cout = _cts_vers_euros(article.get("prix_achat_cts")) + _cts_vers_euros(
        article.get("frais_vinted_cts")
    ) + _cts_vers_euros(article.get("cout_reparation_cts"))
    if cout > 0:
        return round(max(base, cout * 1.35), 2)
    return base


def _piece_changee(article):
    notes = f"{article.get('notes') or ''} {article.get('titre') or ''}".lower()
    pieces = []
    if article.get("cout_reparation_cts"):
        if "batterie" in notes or "battery" in notes:
            pieces.append("batterie neuve")
        if "ecran" in notes or "écran" in notes:
            pieces.append("écran neuf")
        if "dos" in notes or "vitre" in notes:
            pieces.append("vitre arrière neuve")
        if not pieces:
            pieces.append("pièce neuve posée")
    return pieces


def generer_annonce_revente(article=None, **kwargs):
    """Titre ≤ 80, description structurée, catégorie et prix conseillé."""
    data = dict(article or {})
    data.update({k: v for k, v in kwargs.items() if v is not None})
    niche = str(data.get("niche") or "ddr5").strip().lower()
    if niche not in ("ddr5", "iphone"):
        niche = "iphone" if "iphone" in str(data.get("titre") or "").lower() else "ddr5"
    titre_src = _texte(data.get("titre") or data.get("modele") or "Article", 250)
    notes = _texte(data.get("notes") or data.get("description") or "", 2000)
    etat = _texte(data.get("etat") or "", 80) or "très bon état, testé"
    pieces = _piece_changee(data)
    prix = data.get("prix_conseille")
    if prix in (None, ""):
        prix = _prix_conseille(data)
    else:
        prix = round(_euros(prix), 2)

    if niche == "iphone":
        modele, stockage = _detecter_iphone(titre_src + " " + notes)
        modele = data.get("modele") or modele or "iPhone"
        stockage = data.get("stockage") or stockage
        cap = f" {stockage} Go" if stockage else ""
        titre = f"{modele}{cap} · {etat} · envoi rapide"
        hashtags = "#iphone #apple #reconditionne #vinted"
        details = [
            f"Modèle : {modele}",
            f"Stockage : {stockage} Go" if stockage else "Stockage : voir photos",
            f"État : {etat}",
        ]
    else:
        go, fmt = _detecter_ddr5(titre_src + " " + notes)
        go = data.get("go") or go or 16
        fmt = data.get("format") or fmt or "DIMM"
        titre = f"DDR5 {go} Go {fmt} · testée · envoi rapide"
        hashtags = "#ddr5 #ram #pc #vinted"
        details = [
            f"Capacité : {go} Go DDR5",
            f"Format : {fmt}",
            f"État : {etat}",
        ]
    if pieces:
        details.append("Pièce changée : " + ", ".join(pieces))
    details.extend(
        [
            "Article testé avant l'envoi.",
            "Envoi rapide et soigné, emballage protégé.",
            "Photos réelles de l'article.",
        ]
    )
    if notes:
        details.append("Notes : " + notes[:400])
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
    )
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
    if hasattr(source, "save") and hasattr(source, "size"):
        return source.convert("RGB"), mods
    if isinstance(source, (bytes, bytearray)):
        return Image.open(io.BytesIO(source)).convert("RGB"), mods
    chemin = Path(source)
    return Image.open(chemin).convert("RGB"), mods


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
    marge = int(min(w, h) * 0.06)
    photo = im.resize((w - 2 * marge, h - 2 * marge))
    fond.paste(photo, (marge, marge))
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


def lister_brouillons(root):
    base = Path(root) / DOSSIER
    if not base.is_dir():
        return []
    out = []
    for dossier in sorted(base.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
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
        preparee = preparer_photo_studio(brut, ratio=ratio, badge=badge, destination=dest)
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
    apercu = (
        f"<article><h1>{payload['titre']}</h1>"
        f"<p>{payload['prix_conseille']} €</p>"
        f"<pre>{payload['description']}</pre>"
        f"<p>Brouillon local · publication manuelle uniquement.</p></article>"
    )
    (dossier / "apercu.html").write_text(apercu, encoding="utf-8")
    if mode_edge and action_explicite:
        payload["edge"] = preparer_brouillon_edge(payload, action_explicite=True)
        ecrire_json(dossier / "annonce.json", payload)
    return payload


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
        if owner is None or interaction.user.id != owner:
            await interaction.response.send_message("Accès refusé.", ephemeral=True)
            return
        root = root_getter() if callable(root_getter) else root_getter
        article = dict(titre=titre, niche=niche or "ddr5", notes=notes)
        if prix:
            try:
                article["prix_conseille"] = float(str(prix).replace(",", ".").replace("€", ""))
            except ValueError:
                await interaction.response.send_message("Prix invalide.", ephemeral=True)
                return
        brouillon_data = creer_brouillon_vinted(root, article)
        carte = embed_succes_revente(brouillon_data, niche=brouillon_data.get("niche"))
        await interaction.response.send_message(
            "Brouillon prêt. Copie le texte et publie toi-même sur Vinted. Aucune publication automatique.",
            embed=carte,
            ephemeral=True,
        )

    tree.add_command(groupe, **portee)
    return tree
