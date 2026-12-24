"""
Graphique quotidien des prix : une petite courbe par modèle (prix médian demandé
sur Vinted pour un téléphone en bon état, sur 7 jours glissants).
Image PNG sur fond sombre, faite pour Discord.
"""
from __future__ import annotations

import datetime as dt
import io
import math

# Couleurs (thème sombre) : une seule série par case, donc une seule couleur
FOND = "#191919"
ENCRE = "#efefef"
ENCRE_2 = "#9c9c9c"
GRILLE = "#303030"
AXE = "#474747"
SERIE = "#338ced"
POLICE = ["Segoe UI", "DejaVu Sans", "sans-serif"]


def _euros(x: float) -> str:
    return f"{x:.0f} €"


def dessiner(historique: dict[str, list[tuple[str, float, int]]], ordre: list[str]) -> bytes | None:
    """historique : modèle -> [(jour ISO, médiane, nombre d'annonces)]. Renvoie un PNG, ou None si rien à montrer."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter, MaxNLocator

    modeles = [m for m in ordre if historique.get(m)]
    if not modeles:
        return None
    plt.rcParams.update({"font.family": "sans-serif", "font.sans-serif": POLICE, "font.size": 10})

    colonnes = 4
    lignes = math.ceil(len(modeles) / colonnes)
    fig, axes = plt.subplots(lignes, colonnes, figsize=(12, 2.35 * lignes + 1.0), dpi=150, squeeze=False)
    fig.patch.set_facecolor(FOND)

    tous_les_jours = sorted({j for m in modeles for j, _, _ in historique[m]})
    x_min = dt.date.fromisoformat(tous_les_jours[0])
    x_max = dt.date.fromisoformat(tous_les_jours[-1])
    etendue = max((x_max - x_min).days, 2)
    # à droite : de la place pour la valeur du dernier point
    gauche = dt.datetime.combine(x_min, dt.time()) - dt.timedelta(days=etendue * 0.04 + 0.5)
    droite = dt.datetime.combine(x_max, dt.time()) + dt.timedelta(days=etendue * 0.28 + 0.6)
    peu_de_jours = len(tous_les_jours) <= 5

    for i, ax in enumerate(axes.flat):
        ax.set_facecolor(FOND)
        if i >= len(modeles):
            ax.axis("off")
            continue
        m = modeles[i]
        points = historique[m]
        jours = [dt.date.fromisoformat(j) for j, _, _ in points]
        prix = [p for _, p, _ in points]

        ax.plot(jours, prix, color=SERIE, linewidth=2, solid_capstyle="round", zorder=3)
        # le dernier point : marqueur entouré du fond + sa valeur (étiquette directe, en encre de texte)
        ax.plot(jours[-1:], prix[-1:], marker="o", markersize=6, color=SERIE,
                markeredgecolor=FOND, markeredgewidth=1.5, zorder=4)
        ax.annotate(_euros(prix[-1]), (jours[-1], prix[-1]), xytext=(7, 0), textcoords="offset points",
                    ha="left", va="center", color=ENCRE, fontsize=10, fontweight="semibold", zorder=5)

        # titre de la case : modèle + variation sur 7 jours
        variation = ""
        avant = [p for j, p, _ in points if dt.date.fromisoformat(j) <= jours[-1] - dt.timedelta(days=7)]
        if avant:
            delta = (prix[-1] - avant[-1]) / avant[-1] * 100
            variation = f"{'+' if delta >= 0 else '−'}{abs(delta):.0f} % sur 7 j"
        ax.set_title(m, loc="left", color=ENCRE, fontsize=11, fontweight="semibold", pad=15)
        ax.text(0, 1.02, f"{points[-1][2]} annonces" + (f" · {variation}" if variation else ""),
                transform=ax.transAxes, color=ENCRE_2, fontsize=8.5, va="bottom")

        bas, haut = min(prix), max(prix)
        marge = max(10, (haut - bas) * 0.35)
        ax.set_ylim(bas - marge, haut + marge * 1.6)
        ax.set_xlim(gauche, droite)
        ax.yaxis.set_major_locator(MaxNLocator(nbins=3, integer=True))
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: _euros(v)))
        if peu_de_jours:  # seulement les jours qui ont des données (pas de dates dans le futur)
            ax.set_xticks([dt.date.fromisoformat(j) for j in tous_les_jours])
        else:
            ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=2, maxticks=4))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%d/%m"))
        ax.tick_params(colors=ENCRE_2, labelsize=8, length=0, pad=4)
        ax.grid(axis="y", color=GRILLE, linewidth=0.7)
        ax.set_axisbelow(True)
        for cote in ("top", "right", "left"):
            ax.spines[cote].set_visible(False)
        ax.spines["bottom"].set_color(AXE)

    maj = dt.date.fromisoformat(tous_les_jours[-1]).strftime("%d/%m/%Y")
    fig.text(0.012, 0.985, "Prix des iPhone sur Vinted", color=ENCRE, fontsize=15, fontweight="semibold", va="top")
    sous_titre = f"Prix médian demandé, téléphones en bon état, 7 derniers jours · mis à jour le {maj}"
    if len(tous_les_jours) < 3:
        sous_titre += " · l'historique se remplit d'un point par jour"
    fig.text(0.012, 0.985 - 0.32 / (2.35 * lignes + 1.0), sous_titre, color=ENCRE_2, fontsize=9.5, va="top")
    fig.tight_layout(rect=(0, 0, 1, 1 - 0.95 / (2.35 * lignes + 1.0)), h_pad=2.2, w_pad=2.0)

    tampon = io.BytesIO()
    fig.savefig(tampon, format="png", facecolor=FOND)
    plt.close(fig)
    return tampon.getvalue()
