"""Préparation locale des notifications, sans appel Discord ni achat."""
import re
import sqlite3
import unicodedata
from contextlib import closing
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from antispam_discord import AntiSpam

BAISSE_LEGERE = Decimal("0.95")


def _montant(valeur):
    try:
        n = Decimal(str(valeur).replace(",", "."))
        return n.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if n.is_finite() else None
    except InvalidOperation:
        return None


def _euros(valeur):
    montant = _montant(valeur)
    return f"{montant:.2f} €" if montant is not None else "inconnu"


def _texte(valeur, limite=250):
    texte = " ".join(str(valeur or "").split()).replace("@", "@\u200b")
    return texte if len(texte) <= limite else texte[:limite - 1] + "…"


def _liste(valeurs, vide):
    if isinstance(valeurs, str):
        return _texte(valeurs) or vide
    return _texte(", ".join(map(str, valeurs or []))) or vide


def _modele(r):
    return f"{_texte(r.get('modele'), 75) or 'Modèle inconnu'} · {r.get('stockage_go') or '?'} Go"


def _lien(annonce):
    lien = str(annonce.get("url") or "").strip()
    if not re.fullmatch(r"https?://[^\s<>@]{1,440}", lien, re.I):
        return ""
    try:
        return lien if urlsplit(lien).hostname else ""
    except ValueError:
        return ""


def formater(resultat, annonce):
    """Les montants du moteur sont en euros, le ROI est déjà en pourcentage."""
    r = resultat
    pieces = ", ".join(
        f"{p['piece']} {_euros(p.get('cout'))}" for p in r.get("detail_pieces") or []
    )
    roi = f"{r['roi']} %" if r.get("roi") is not None else "inconnu"
    pannes = (r.get("classification") or {}).get("pannes")
    frais = _euros(r.get("frais"))
    for cle, libelle in (("charges", "charges"), ("reserve", "réserve")):
        if cle in r:
            frais += f"  |  {libelle} {_euros(r[cle])}"
    return "\n".join([
        f"**{_modele(r)}**",
        f"Prix demandé · {_euros(r.get('prix'))}",
        f"Revente estimée · {_euros(r.get('revente'))}",
        f"Pannes · {_liste(pannes, 'aucune détectée')}",
        f"Pièces · {_texte(pieces, 390) or 'aucune'}",
        f"Frais · {frais}",
        f"Investissement total · {_euros(r.get('investissement'))}",
        f"Profit prévu · {_euros(r.get('profit'))}  |  ROI · {roi}",
        f"Prix max acceptable · {_euros(r.get('prix_max'))}",
        f"Score · {r.get('score', '?')}/100  |  Confiance · {r.get('confiance', '?')}/100",
        f"Risques · {_liste(r.get('risques'), 'aucun signalé')}",
        _lien(annonce),
    ]).rstrip()


def _cles(resultat, annonce):
    """Identité de l'annonce, puis « vendeur + titre + prix », ou « titre + prix » sans vendeur connu."""
    lien = _lien(annonce)
    if lien:
        url = urlsplit(lien)
        ident = re.match(r"^/items/(\d+)(?:[-/]|$)", url.path)
        if ident and re.fullmatch(r"(?:www\.)?vinted\.[a-z.]+", url.hostname or ""):
            yield "vinted:" + ident[1]
        else:
            yield "url:" + url.netloc.lower() + url.path.rstrip("/")
    titre = unicodedata.normalize("NFKD", str(annonce.get("titre") or "").casefold())
    titre = "".join(c for c in titre if c.isalnum())
    prix = _montant(resultat.get("prix"))
    if titre and prix is not None:
        vendeur = str(annonce.get("vendeur") or "").strip().casefold().replace(":", "")
        yield f"vendeur:{vendeur}:{titre}:{prix:.2f}" if vendeur else f"titre:{titre}:{prix:.2f}"


def _republication(db, cles):
    """« sure » : déjà signalée. « incertaine » : même titre et même prix, mais un vendeur inconnu. Sinon None."""
    if any(db.execute("SELECT 1 FROM notifications WHERE cle=?", (c,)).fetchone()
           for c in cles if not c.startswith("titre:")):
        return "sure"
    nature, _, reste = cles[-1].partition(":")
    if nature == "vendeur":
        debut, _, prix = cles[-1].rpartition(":")
        anciens = db.execute("SELECT cle FROM notifications WHERE substr(cle,1,?)=?", (len(debut) + 1, debut + ":"))
        # Même vendeur, même titre : republication si le prix est identique ou à peine baissé.
        if any(Decimal(prix) <= Decimal(c.rpartition(":")[2]) <= Decimal(prix) / BAISSE_LEGERE for (c,) in anciens):
            return "sure"
        reste = reste.partition(":")[2]
        connu = db.execute("SELECT 1 FROM notifications WHERE cle=?", ("titre:" + reste,)).fetchone()
    elif nature == "titre":
        fin = ":" + reste
        connu = db.execute("SELECT 1 FROM notifications WHERE cle=? OR (substr(cle,1,8)='vendeur:' "
                           "AND substr(cle,-?)=?)", ("titre" + fin, len(fin), fin)).fetchone()
    else:
        connu = None
    return "incertaine" if connu else None


@lru_cache(maxsize=64)
def _limiteur(root):
    return AntiSpam()


def notifier_si_confirmee(root, resultat, annonce, *, antispam=None):
    """Réserver une notification à la production du texte, avant l'envoi.

    Le bot peut fournir son AntiSpam partagé. Appeler une seule fois proposer
    sur ce chemin et utiliser vider_resume sur la même instance côté bot.
    ``resultat["republication"]`` dit pourquoi une annonce déjà connue n'est pas rappelée.
    """
    if resultat.get("statut") != "confirmee":
        return None
    cles = tuple(_cles(resultat, annonce))
    if not cles:
        return None
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    limiteur = antispam if antispam is not None else _limiteur(root)
    with closing(sqlite3.connect(root / "notifications_rentabilite.sqlite")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS notifications (cle TEXT PRIMARY KEY)")
        doublon = _republication(db, cles)
        resultat.pop("republication", None)
        texte = None
        if doublon:
            resultat["republication"] = doublon
        else:
            texte = formater(resultat, annonce)
            # Une annonce vendeur ne peut pas se déclarer elle-même urgente.
            ok, _ = limiteur.proposer("Bonne affaire confirmée", cle="annonces")
            if not ok:
                return None
        # Mémoriser également le nouvel ID d'une republication déjà connue.
        db.executemany("INSERT OR IGNORE INTO notifications VALUES (?)", [(c,) for c in cles])
        return texte


def memoriser(root, resultat, annonce):
    """Retenir le prix déjà signalé, sans renvoyer d'alerte.

    Une baisse de prix est annoncée à part. Sans cette trace, la même annonce
    republiée au nouveau prix repasserait pour une bonne affaire jamais vue.
    """
    if not isinstance(resultat, dict) or resultat.get("statut") != "confirmee":
        return
    cles = tuple(_cles(resultat, annonce))
    if not cles:
        return
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(root / "notifications_rentabilite.sqlite")) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS notifications (cle TEXT PRIMARY KEY)")
        db.executemany("INSERT OR IGNORE INTO notifications VALUES (?)", [(c,) for c in cles])


def resume_revues(liste):
    """Accepte des résultats seuls ou des couples (résultat, annonce)."""
    lignes = []
    for entree in liste:
        r, annonce = entree if isinstance(entree, (tuple, list)) else (entree, {})
        if r.get("statut") != "revue":
            continue
        motifs = _liste(r.get("motifs") or r.get("risques"), "à vérifier")
        lignes.append(f"• {_modele(r)} · {_euros(r.get('prix'))} · {motifs} {_lien(annonce)}".rstrip())
    if not lignes:
        return None
    texte = f"**Revue manuelle · {len(lignes)}**"
    for i, ligne in enumerate(lignes):
        if len(texte) + len(ligne) > 1960:
            return texte + f"\n+ {len(lignes) - i} à vérifier"
        texte += "\n" + ligne
    return texte
