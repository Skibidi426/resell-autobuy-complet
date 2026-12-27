
"""Mise en page des alertes Discord iPhone, reprise de l'ancien bot Claude (ram_discord.embed_ram / discord_bot).

Aucune valeur inventée : une ligne ou un champ dont la valeur est inconnue est omis.
"""
from __future__ import annotations

from datetime import datetime

VERT = 0x2ECC71
PIED = "Vérifie avant d'acheter : Localiser désactivé · Face ID · IMEI. Marge = estimation."

PANNES = {
    "ecran": "écran à changer", "ecran_casse": "écran à changer", "tactile_hs": "tactile HS",
    "batterie": "batterie à changer", "batterie_faible": "batterie à changer",
    "dos": "dos cassé", "dos_casse": "dos cassé", "vitre_arriere": "vitre arrière cassée",
    "face_id": "Face ID HS", "face_id_hs": "Face ID HS",
    "camera": "caméra HS", "camera_hs": "caméra HS",
    "connecteur_charge": "connecteur de charge", "port_charge": "port de charge",
    "chassis": "châssis plié", "chassis_plie": "châssis plié",
    "ne_demarre_plus": "ne s'allume pas", "autre_panne": "autre panne",
}


def euros(v, signe=False):
    n = float(v)
    if abs(n - round(n)) < 0.005:
        txt = f"{int(round(n))}"
    else:
        txt = f"{n:.2f}".replace(".", ",")
    return ("~" if signe else "") + txt + " €"


def _nombre(v):
    if v is None or isinstance(v, bool) or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _prix_euros(x):
    p = x.get("prix")
    if isinstance(p, int) and not isinstance(p, bool):
        return p / 100.0
    return _nombre(str(p).replace(",", ".").replace("€", "").strip()) if p is not None else None


def _photo(x):
    for cle in ("photo", "photos", "photo_urls"):
        v = x.get(cle)
        if isinstance(v, str) and v.startswith("https://"):
            return v
        if isinstance(v, (list, tuple)):
            for u in v:
                if isinstance(u, str) and u.startswith("https://"):
                    return u
    return None


def _rent(x, root=None):
    rent = x.get("rentabilite")
    if isinstance(rent, dict) and rent.get("statut"):
        return rent
    try:
        from moteur_rentabilite import statut_annonce
        return statut_annonce(x, root)
    except Exception:
        return {}


def construire(x, root=None, verdict=None, quand=None):
    """Renvoie un dict prêt pour discord.Embed (title, url, description, color, fields, image, footer)."""
    x = dict(x or {})
    rent = _rent(x, root)
    cls = rent.get("classification") if isinstance(rent.get("classification"), dict) else {}
    modele = rent.get("modele") or x.get("modele") or "iPhone"
    stockage = rent.get("stockage_go") or cls.get("stockage_go") or x.get("go") or None
    prix = _nombre(rent.get("prix"))
    if prix is None:
        prix = _prix_euros(x)
    profit = _nombre(rent.get("profit"))
    revente = _nombre(rent.get("revente"))
    frais = _nombre(rent.get("frais"))
    pepite = bool(rent.get("pepite"))
    if not pepite and profit is not None and rent.get("statut") == "confirmee":
        try:
            from moteur_rentabilite import charger, defauts
            seuil = float((charger(root) if root else defauts()).get("seuil_pepite", 70.0))
        except Exception:
            seuil = 70.0
        pepite = profit >= seuil
    grade = (verdict or {}).get("grade") if isinstance(verdict, dict) and not (verdict or {}).get("erreur") else None
    if grade in ("pépite", "pépite 100%"):
        pepite = True

    nom = f"{modele}{f' {int(stockage)} Go' if stockage else ''}"
    tete = "🔥 PÉPITE" if pepite else "💸 BONNE AFFAIRE"
    titre = f"{tete} {nom}" + (f" · {euros(prix)}" if prix is not None else "")

    lignes = []
    if profit is not None:
        lignes.append(f"💰 **Marge potentielle : ~{euros(profit)}**")
        calcul = []
        if revente is not None:
            calcul.append(f"revente ~{euros(revente)}")
        if prix is not None:
            calcul.append(f"achat {euros(prix)}")
        if frais is not None:
            calcul.append(f"port {euros(frais)}")
        pieces = [p for p in (rent.get("detail_pieces") or []) if isinstance(p, dict)]
        if pieces:
            detail = " + ".join(
                f"{p.get('piece')} {euros(p['cout']) if _nombre(p.get('cout')) is not None else 'coût inconnu'}"
                for p in pieces
            )
            calcul.append(f"pièces {detail}")
        if calcul:
            lignes.append("*" + " − ".join(calcul) + "*")
    mediane = _nombre(x.get("prix_demande_habitude") or x.get("mediane"))
    if mediane:
        lignes.append(f"📊 Prix demandé d'habitude : {euros(round(mediane))}")
    desc = " ".join(str(x.get("description") or "").split())
    if desc and desc != " ".join(str(x.get("titre") or "").split()):
        lignes.append("\n> " + (desc[:277].rsplit(" ", 1)[0] + "…" if len(desc) > 280 else desc))

    champs = []
    appareil = [f"Modèle : **{modele}**"]
    if stockage:
        appareil.append(f"Capacité : **{int(stockage)} Go**")
    pannes = list(cls.get("pannes") or [])
    if pannes:
        appareil.append("État : " + " · ".join(PANNES.get(p, str(p).replace("_", " ")) for p in pannes))
    elif cls.get("etat_cosmetique"):
        appareil.append(f"État : {cls['etat_cosmetique']}")
    elif not pannes and rent.get("statut") == "confirmee" and cls:
        appareil.append("État : rien à réparer d'annoncé")
    batt = cls.get("batterie_pct")
    if batt is None:
        batt = x.get("batterie_pct")
    if _nombre(batt) is not None:
        appareil.append(f"🔋 Batterie : {int(float(batt))} %")
    champs.append({"name": "⚙️ Appareil", "value": "\n".join(appareil)[:1024], "inline": True})
    if revente is not None:
        champs.append({"name": "📈 Revente", "value": f"~{euros(revente)}\n*tableau de référence*", "inline": True})
    vendeur = str(x.get("vendeur") or "").strip()
    if vendeur and "s'inscrire" not in vendeur.lower():
        v = [vendeur]
        note, avis = _nombre(x.get("note_vendeur")), x.get("avis_vendeur")
        if note is not None and avis not in (None, "", 0):
            v.append(f"⭐ {str(note).replace('.', ',')} · {int(avis)} avis")
        elif avis not in (None, ""):
            v.append(f"{int(avis)} avis")
        champs.append({"name": "👤 Vendeur", "value": "\n".join(v)[:1024], "inline": True})
    if grade:
        just = str((verdict or {}).get("justification") or "").strip()
        champs.append({"name": "🤖 Verdict IA (Grok)", "value": (f"**{grade}**" + (f"\n{just}" if just else ""))[:1024], "inline": False})

    savoir = []
    if rent.get("suspect"):
        savoir.append("Prix suspect : demande une photo et une vidéo du téléphone allumé avant d'acheter")
    for r in rent.get("risques") or []:
        r = str(r)
        if r.startswith("non precise"):
            continue
        savoir.append(r)
    if rent.get("statut") == "revue":
        for m in rent.get("motifs") or []:
            if str(m) not in savoir and "suspecte" not in str(m):
                savoir.append(str(m))
    if x.get("raison_downgrade"):
        savoir.append(str(x["raison_downgrade"]))
    if "leboncoin" in str(x.get("url") or "").lower():
        savoir.append("Leboncoin : achat manuel, le bot n'achète rien sur ce site")
    if savoir:
        champs.append({"name": "⚠️ À savoir", "value": "\n".join(f"• {s}" for s in dict.fromkeys(savoir))[:1024], "inline": False})

    quand = quand or datetime.now()
    url = str(x.get("url") or "")
    return {
        "title": titre[:256],
        "url": url if url.startswith("http") else None,
        "description": "\n".join(lignes)[:4000],
        "color": VERT,
        "fields": champs,
        "image": _photo(x),
        "footer": f"{PIED} • {quand.strftime('%d/%m/%Y %H:%M')}",
        "pepite": pepite,
    }


def embed(x, root=None, verdict=None, quand=None):
    import discord
    d = construire(x, root=root, verdict=verdict, quand=quand)
    e = discord.Embed(title=d["title"], url=d["url"], description=d["description"] or None, color=d["color"])
    for f in d["fields"]:
        e.add_field(name=f["name"], value=f["value"], inline=f["inline"])
    if d["image"]:
        e.set_image(url=d["image"])
    e.set_footer(text=d["footer"])
    return e

