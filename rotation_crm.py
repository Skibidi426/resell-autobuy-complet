"""Rotation et comparables calculés à la lecture de l'inventaire."""
from collections import defaultdict
import time

from crm import cout_total_cts


def mediane(valeurs):
    valeurs = sorted(valeurs)
    n = len(valeurs)
    return (valeurs[(n-1)//2] + valeurs[n//2]) // 2 if n else None


def rotation(lignes, maintenant=None, *, couts=None):
    maintenant = time.time() if maintenant is None else maintenant
    groupes = defaultdict(list)
    ventes = defaultdict(list)
    dormants = []
    bilan = []
    for x in lignes:
        if x["statut"] != "annule":
            groupes[x["niche"]].append(x)
    for niche, articles in sorted(groupes.items()):
        stock = 0
        delais, prix, marges = [], [], []
        rendements = []
        for x in articles:
            cout = cout_total_cts(x) if couts is None else couts[x["id"]]
            debut = x.get("created_at")
            if x["statut"] != "vendu":
                stock += cout
                if debut and maintenant - debut >= 30 * 86400:
                    dormants.append(dict(titre=x["titre"], jours=int((maintenant-debut)/86400)))
                continue
            reel = x.get("prix_revente_reel_cts")
            if reel in (None, ""):
                # Sans prix réel, les fonds restent immobilisés comme dans Trésorerie.
                stock += cout
                continue
            marge = reel - cout
            prix.append(reel)
            marges.append(marge)
            cle = " ".join(x["titre"].lower().split())
            if cle:
                ventes[niche, cle].append(reel)
            fin = x.get("vendu_at")
            if debut and fin and debut <= fin <= maintenant:
                jours = (fin - debut) / 86400
                delais.append(jours)
                if cout:
                    rendements.append(100 * marge / cout / max(1, jours))
        bilan.append(dict(niche=niche, stock=stock, ventes=len(prix), prix=mediane(prix),
                          marge=mediane(marges), resultat=sum(marges),
                          delai=round(sum(delais)/len(delais), 1) if delais else None,
                          roi=round(sum(rendements)/len(rendements), 2) if rendements else None))
    return dict(bilan=bilan, dormants=dormants,
                argus=[dict(niche=n, titre=t, prix=mediane(v), nombre=len(v))
                       for (n, t), v in ventes.items()])
