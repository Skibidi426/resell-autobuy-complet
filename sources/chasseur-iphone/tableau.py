"""
Le site qui centralise tout, en UN fichier : ton argent, quoi revendre et à combien, ce qui se vend vraiment, les dernières alertes.

Pas de serveur, pas de mise en ligne, aucun secret dedans : le bot fabrique `tableau.html` et te l'envoie avec /site.

    python tableau.py        (fabrique tableau.html à côté du bot)
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path

import moteur_pc
import moteur_ram
import moteur_ssd
import pc
import ram
import ssd
import ventes
from moteur import Base, charger_config, memoriser, prix_max_achat

FICHIER = Path(__file__).with_name("tableau.html")
MODELE = Path(__file__).with_name("tableau_modele.html")


def _nettoyer(url: str) -> str:
    return url if (url or "").startswith("https://www.vinted.fr/") else ""


# ---------------------------------------------------------------------------
# Plan de revente d'un lot de RAM : à l'unité, ou en kits de deux ?
# ---------------------------------------------------------------------------

def plan_ram(base: Base, texte: str, cout: float, restantes: int | None = None) -> dict | None:
    """Compare « tout à l'unité » et « en kits de 2 » pour un lot, avec le cas normal et le pire cas (prix −25 %)."""
    r = ram.lire_ram(texte)
    if not r.type or not r.unite or r.nb < 2:
        return None
    if restantes:  # une partie du lot est déjà vendue
        r = ram.Ram(**{**r.__dict__, "nb": restantes, "total": r.unite * restantes})

    def prix(nb):
        est = moteur_ram.estimer(base, ram.Ram(**{**r.__dict__, "total": r.unite * nb, "nb": nb}))
        return est[0] if est else 0.0
    un, kit = prix(1), prix(2)
    if not un:
        return None
    if r.nb == 1:
        options = [{"nom": "La dernière barrette", "envois": 1, "total": un, "detail": f"1 × {un:.0f} €"}]
        kit = 0
    else:
        options = [{"nom": f"{r.nb} barrettes une par une", "envois": r.nb, "total": un * r.nb, "detail": f"{r.nb} × {un:.0f} €"}]
    if kit:
        k, reste = divmod(r.nb, 2)
        options.append({"nom": f"{k} kit{'s' if k > 1 else ''} de 2" + (" + 1 seule" if reste else ""), "envois": k + reste, "total": kit * k + un * reste,
                        "detail": f"{k} × {kit:.0f} €" + (f" + {un:.0f} €" if reste else "")})
    for o in options:
        # nets de cotisations, comme les alertes et le CRM (0 € tant que ton taux est à 0)
        o["gain"], o["pire"] = (round(t - base.cotisations(t) - cout, 1) for t in (o["total"], o["total"] * 0.75))
        o["total"] = round(o["total"], 1)
    return {"options": sorted(options, key=lambda o: (-round(o["total"]), o["envois"])), "seuil": round(cout / r.nb, 2)}


# ---------------------------------------------------------------------------
# Prix par référence, pour la recherche et le calculateur
# ---------------------------------------------------------------------------

def _refs(base: Base) -> list[dict]:
    """Une ligne par référence : prix demandés, prix de revente prudent, ventes vues."""
    vendues = {(b.type, b.classe): b for b in ventes.bilans(base)}
    lignes = []

    def ajouter(type_, classe, nom, demande, bas, n, revente):
        b = vendues.get((type_, classe))
        lignes.append({"type": type_, "nom": nom, "demande": round(demande), "bas": round(bas), "n": n, "revente": round(revente),
                       "vendues": b.vendues if b else 0, "suivies": b.suivies if b else 0, "vendu": b.conseil[1] if b and b.conseil else None})

    with base.cnx() as db:
        def classes(table):
            return [x[0] for x in db.execute(f"SELECT classe FROM {table} WHERE classe IS NOT NULL AND abime=0 AND norme IS NOT NULL GROUP BY classe HAVING COUNT(*)>=5")]
        cr, cp = classes("ram"), classes("pc")
        cs = classes("ssd") if db.execute("SELECT 1 FROM sqlite_master WHERE name='ssd'").fetchone() else []
        iph = db.execute("SELECT modele, stockage FROM annonces WHERE modele LIKE 'iPhone%' AND stockage IS NOT NULL AND abime=0 GROUP BY 1,2 HAVING COUNT(*)>=8").fetchall()
    for c in cr:
        t, f, cap = c.split()
        if f in ("portable", "fixe") and (m := moteur_ram.marche(base, c)):
            est = moteur_ram.estimer(base, ram.Ram(type=int(t[3:]), format=f, total=int(cap)))
            if est:
                ajouter("ram", c, moteur_ram.nom_classe(c), m["mediane"], m["bas"], m["n"], est[0])
    for c in cs:
        t, cap = c.split()
        if (m := moteur_ssd.marche(base, c)) and (est := moteur_ssd.estimer(base, ssd.Ssd(type=t, capacite=int(cap)))):
            ajouter("ssd", c, moteur_ssd.nom_classe(c), m["mediane"], m["bas"], m["n"], est[0])
    for c in cp:
        if (m := moteur_pc.marche(base, c)):  # prix d'un PC ordinaire de cette famille (8 Go, SSD 256)
            ajouter("pc", c, moteur_pc.nom_classe(c), m["mediane"], m["bas"], m["n"], min(m["mediane"] * base.get("pc_coef"), m["bas"] * 0.95))
    for modele, stockage in iph:
        mod = base.cfg.modele(modele)
        if mod and (m := base.prix_marche(modele, stockage)):
            ajouter("iphone", f"{modele} {stockage} Go", f"{modele} {stockage} Go", m["mediane"], m["q25"], m["n"], base.estimer_revente(mod, stockage)[0])
    return sorted(lignes, key=lambda x: (x["type"], x["nom"]))


GAIN_REPARATION = 30.0  # ce qu'il doit te rester, une fois tout payé, pour que ton temps vaille le coup
PANNES = {"ecran": ["ecran"], "ecran_dos": ["ecran", "dos"], "dos": ["dos"], "batterie": ["batterie"]}


def iphones_casses(base: Base) -> list[dict]:
    """Prix maximum affiché à payer pour un iPhone 128 Go en panne, en gardant GAIN_REPARATION."""
    lignes = []
    for m in base.cfg.modeles.values():
        prix = {k: prix_max_achat(base, m.nom, 128, p, GAIN_REPARATION) for k, p in PANNES.items()}
        lignes.append({"nom": m.nom, "revente": round(base.estimer_revente(m, 128)[0]), **{k: int(v) if v else 0 for k, v in prix.items()}})
    return sorted(lignes, key=lambda x: x["nom"])


def donnees(base: Base) -> dict:
    ventes.preparer(base)
    with base.cnx() as db:
        suivi = [dict(r) for r in db.execute("SELECT modele, prix_achat, pieces, achete_le, prix_vente, frais_vente, vendu_le, note, quantite FROM suivi ORDER BY achete_le DESC")]
        alertes = [dict(r) for r in db.execute(
            "SELECT a.id, a.titre, a.modele, a.url, a.prix, a.total, a.marge, a.vu_le, d.statut FROM annonces a LEFT JOIN devenir d ON d.type='alerte' AND d.id=a.id"
            " WHERE a.statut='alerte' ORDER BY a.vu_le DESC LIMIT 60")]
        presentes = {x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        vues = sum(db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("annonces", "pc", "ram", "ssd") if t in presentes)
    for s in suivi:
        s["plan"] = plan_ram(base, s["modele"] or "", s["prix_achat"] + (s["pieces"] or 0), s["quantite"]) if s["prix_vente"] is None else None
    for a in alertes:
        a["url"] = _nettoyer(a["url"])
    a = ventes.bilan(base, "alerte", "toutes")
    c = ventes.compte(base)
    return {"fait_le": time.time(), "annonces": vues, "suivi": suivi, "alertes": alertes, "refs": _refs(base), "suivies": sum(c.values()), "vendues": c.get("vendue", 0),
            "mes_alertes": {"vendues": a.vendues, "suivies": a.suivies, "vite": round(a.vite * 100)}, "casses": iphones_casses(base), "gain": GAIN_REPARATION, "calme": base.calme_jusqua(), "port": base.get("ram_port")}


def fabriquer(base: Base, fichier: Path = FICHIER) -> Path:
    page = MODELE.read_text(encoding="utf-8")
    # « < » échappé : un titre d'annonce ne peut pas sortir du bloc de données et devenir du code
    with memoriser():
        d = donnees(base)
    contenu = json.dumps(d, ensure_ascii=False).replace("<", "\\u003c").replace("\u2028", " ").replace("\u2029", " ")
    fichier.write_text(page.replace("/*DONNEES*/null", contenu), encoding="utf-8")
    return fichier


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    f = fabriquer(Base(charger_config()))
    print(f"{f.name} · {f.stat().st_size / 1000:.0f} Ko · {datetime.now():%H:%M}")
