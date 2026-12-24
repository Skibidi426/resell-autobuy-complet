"""
Alarme sur le téléphone, quand Claude a vérifié une annonce et qu'elle vaut le coup.

Passe par ntfy (appli gratuite, sans compte) : le téléphone s'abonne à un « sujet » secret, et chaque
message y sonne en priorité maximale, plusieurs fois de suite. Seuls le nom de l'objet, le prix, l'avis
et les liens Vinted sont envoyés. Un MP Discord part en même temps, au cas où.

    python alarme.py --id 11290832977 --avis "Fonce : marge ~60 €, vendeur 5/5"
    python alarme.py --test
"""
from __future__ import annotations

import argparse
import json
import logging
import secrets
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

from moteur import Base, charger_config, euros

log = logging.getLogger("chasseur")
SERVEUR = "https://ntfy.sh"
SONNERIES = 5   # nombre de fois où ça sonne
ECART = 6       # secondes entre deux sonneries


def sujet(base: Base) -> str:
    """Le nom secret du sujet ntfy (créé une seule fois). C'est comme un mot de passe : ne pas le partager."""
    s = base.interne("alarme_sujet")
    if not s:
        s = "chasseur-" + secrets.token_hex(8)
        base.interne("alarme_sujet", s)
    return s


def heure_silencieuse(base: Base, heure: int | None = None) -> bool:
    debut, fin = base.get("alarme_silence_debut"), base.get("alarme_silence_fin")
    h = datetime.now().hour if heure is None else heure
    if debut == fin:
        return False
    return debut <= h < fin if debut < fin else (h >= debut or h < fin)


def publier(topic: str, titre: str, texte: str, lien: str = "", achat: str = "", priorite: int = 5):
    corps = {"topic": topic, "title": titre[:200], "message": texte[:1500], "priority": priorite, "tags": ["rotating_light"]}
    if lien:
        corps["click"] = lien
        corps["actions"] = [{"action": "view", "label": "Voir", "url": lien}]
        if achat:
            corps["actions"].insert(0, {"action": "view", "label": "Acheter", "url": achat})
    req = urllib.request.Request(SERVEUR, data=json.dumps(corps).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "ChasseurAlarme/1.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        r.read()


def mp_discord(base: Base, titre: str, texte: str, lien: str) -> int:
    """Le même message en MP Discord, à tous les abonnés du bot. Renvoie combien l'ont reçu ; erreur si aucun."""
    def api(chemin: str, corps: dict):
        req = urllib.request.Request("https://discord.com/api/v10" + chemin, data=json.dumps(corps).encode("utf-8"), method="POST",
                                     headers={"Authorization": f"Bot {base.cfg.token}", "Content-Type": "application/json",
                                              "User-Agent": "DiscordBot (chasseur, 2.0)"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read())
    recus, erreur = 0, None
    for abonne in base.abonnes():
        try:  # un abonné aux messages privés fermés ne prive pas les autres
            canal = api("/users/@me/channels", {"recipient_id": str(abonne["user_id"])})
            api(f"/channels/{canal['id']}/messages", {"content": f"🚨 **{titre}**\n{texte}\n{lien}"[:1900]})
            recus += 1
        except OSError as e:  # URLError et HTTPError en font partie
            erreur = e
            log.warning("Alarme : un abonné n'a pas reçu le MP (%s)", e)
    if erreur and not recus:
        raise erreur
    return recus


def sonner(base: Base, titre: str, texte: str, lien: str = "", achat: str = "", fois: int = SONNERIES, discord: bool = True) -> str:
    """Fait sonner le téléphone. Renvoie ce qui s'est vraiment passé."""
    if not base.get("alarme_active"):
        return "alarme désactivée (/alarme active)"
    if discord and (fin := base.calme_jusqua()):  # le test (discord=False) sonne toujours
        return f"mode calme : pas d'alarme avant le {datetime.fromtimestamp(fin):%d/%m à %H h}"
    bilan = []
    if discord:
        try:
            recus = mp_discord(base, titre, texte, lien)
            bilan.append("MP Discord envoyé" if recus else "aucun abonné pour le MP Discord")
        except (urllib.error.URLError, OSError) as e:
            bilan.append(f"MP Discord impossible ({e})")
    if heure_silencieuse(base):
        bilan.append(f"pas de sonnerie : heures silencieuses ({base.get('alarme_silence_debut')} h à {base.get('alarme_silence_fin')} h)")
        return " · ".join(bilan)
    envoyes = 0
    for i in range(fois):
        try:
            publier(sujet(base), titre, texte, lien, achat)
            envoyes += 1
        except (urllib.error.URLError, OSError) as e:
            bilan.append(f"ntfy : {e}")
            break
        if i < fois - 1:
            time.sleep(ECART)
    bilan.append(f"{envoyes} sonnerie(s) envoyée(s)")
    return " · ".join(bilan)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser()
    p.add_argument("--id", type=int, help="numéro de l'annonce Vinted (déjà vue par le bot)")
    p.add_argument("--avis", default="")
    p.add_argument("--test", action="store_true")
    a = p.parse_args()
    base = Base(charger_config())
    if a.test:
        print(sonner(base, "Test de l'alarme", "Si ça sonne, c'est bon !", discord=False))
        return
    row = base.annonce(a.id) if a.id else None
    if row is None:
        sys.exit("Annonce inconnue du bot.")
    print(sonner(base, f"FONCE : {row['modele'] or row['titre']} à {euros(row['prix'])}", a.avis or row["titre"], row["url"]))


if __name__ == "__main__":
    main()
