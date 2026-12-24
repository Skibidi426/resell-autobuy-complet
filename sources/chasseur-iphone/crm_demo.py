"""CRM de démonstration : données inventées, dans un dossier temporaire effacé à la fin.

Ta vraie base n'est jamais ouverte. Aucune connexion à Discord ni à Vinted. Fermer la fenêtre l'arrête."""

import asyncio
import random
import sys
import tempfile
import time
import webbrowser
from datetime import date, timedelta
from pathlib import Path

from aiohttp import web

import brouillons
import crm_depenses
import crm_local
import crm_stock
import moteur
import ventes

PORT = 47730  # le vrai CRM garde le sien : les deux peuvent être ouverts
MOI = 1
JOUR = 86400


def remplir(base):
    """Un atelier fictif : des pistes, du stock à chaque étape, des ventes et un lot."""
    hasard = random.Random(4)
    aujourdhui = date.today()
    modeles = ["iPhone 13", "iPhone 12", "iPhone 14 Pro", "iPhone 11 Pro", "iPhone 15", "iPhone 13 Pro"]
    etapes = ["Piste", "À réparer", "À vendre", "En ligne", "Vendu", "Vendu", "Commandé"]
    for i in range(26):
        achat, statut = 40 + (i * 13) % 120, etapes[i % len(etapes)]
        f = {
            "modele": modeles[i % len(modeles)],
            "stockage": "128",
            "statut": statut,
            "achat": achat,
            "port": 5,
            "protection": round(0.7 + achat * 0.05, 2),
            "pieces": 45,
            "cible": achat + 80 + (i * 17) % 90,
            "objectif": 40,
            "reserve": 15,
            "panne": "Écran cassé",
            "lieu": "Tiroir A",
            "plateforme": "Vinted",
            "vendeur": f"vendeur fictif {i + 1}",
        }
        if statut == "Vendu":
            f["vente"] = achat + 75 + hasard.randrange(70)
        if statut == "Piste":
            f |= {"negociation": "Offre envoyée", "offre_emise": achat - 10, "relance": (aujourdhui + timedelta(days=i % 3 - 1)).isoformat()}
        if statut == "En ligne":
            f |= {"publication": "En ligne", "prix_affiche": f["cible"] + 15}
        crm_stock.sauver(base, MOI, f)
    base.ajouter_achat(MOI, "Lot de 5 barrettes DDR4 8 Go", 60, quantite=5)
    with base.cnx() as db:
        # des dates étalées sur les derniers mois, la vente toujours après l'achat
        for (ident,) in db.execute("SELECT id FROM suivi").fetchall():
            vente = hasard.randrange(80) * JOUR
            db.execute(
                "UPDATE suivi SET achete_le=achete_le-?, vendu_le=vendu_le-? WHERE id=?",
                (vente + hasard.randrange(5, 40) * JOUR, vente, ident),
            )
        for i in range(60):
            db.execute(
                "INSERT INTO annonces(id,titre,prix,total,statut,vu_le,modele,stockage,details,abime,marge) VALUES(?,?,?,?,'alerte',?,?,128,?,1,?)",
                (1000 + i, f"{modeles[i % 6]} 128 Go écran cassé (exemple)", 50 + i, 55 + i, time.time() - i * 5000, modeles[i % 6], "Écran cassé", 20 + i % 30),
            )
    for i, (motif, montant) in enumerate([("Kit de tournevis", 24.99), ("Lot de 50 enveloppes à bulles", 13.90)]):
        jour = (aujourdhui - timedelta(days=6 * i)).isoformat()
        crm_depenses.ajouter(base, MOI, {"motif": motif, "montant": montant, "jour": jour})
    photo = Path(__file__).with_name("icone_serveur.png").read_bytes()
    brouillons.creer("100", [photo])
    brouillons.enregistrer(
        brouillons.chemin("100"),
        brouillons.lire("100") | {"statut": "à relire", "titre": "iPhone 13 128 Go noir (exemple)", "description": "Écran remplacé, tout fonctionne.", "prix": "190"},
    )


def preparer(dossier):
    """Base et brouillons fictifs dans ce dossier. À appeler avant d'ouvrir quoi que ce soit."""
    brouillons.DOSSIER = Path(dossier) / "Brouillons"
    base = moteur.Base(moteur.charger_config(), Path(dossier) / "demo.db")
    crm_stock.preparer(base)
    ventes.preparer(base)
    remplir(base)
    return base


async def servir(dossier, port=PORT, ouvrir=webbrowser.open):
    base = await asyncio.to_thread(preparer, dossier)
    serveur = web.AppRunner(crm_local.application(base, MOI, port, demo=True), access_log=None)
    await serveur.setup()
    try:
        await web.TCPSite(serveur, "127.0.0.1", port).start()
        adresse = f"http://127.0.0.1:{port}"
        print(f"Démonstration ouverte : {adresse}\nDonnées inventées. Ferme cette fenêtre pour l’arrêter.", flush=True)
        ouvrir(adresse)
        await asyncio.Event().wait()
    finally:
        await serveur.cleanup()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="demo-crm-", ignore_cleanup_errors=True) as d:
        try:
            asyncio.run(servir(d))
        except KeyboardInterrupt:
            pass
        except OSError:
            print("La démonstration est déjà ouverte.")
            webbrowser.open(f"http://127.0.0.1:{PORT}")
