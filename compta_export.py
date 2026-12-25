"""Exports comptables (CSV/HTML) et synthèse kanban du stock CRM.

Lit ``crm.sqlite`` via le module ``crm`` ; base absente ou vide => exports
valides mais vides, jamais d'exception. Aucun accès réseau, aucun secret.

Convention : tous les montants sont stockés en centimes d'euro
(``*_cts``) et restitués en euros. Le mois comptable d'une ligne est
déduit de ``created_at`` (heure locale, format ``YYYY-MM``).
"""
from __future__ import annotations

import csv
import html
import io
import re
import time
from pathlib import Path

import crm

BOM_UTF8 = b"\xef\xbb\xbf"

# Étapes du kanban, dans l'ordre du parcours studio.
_ETAPES = ("achete", "en_transit", "a_reparer", "pret_studio", "en_ligne", "vendu")

# Statut CRM -> étape kanban (les statuts annulés/inconnus sont ignorés).
_ETAPE_PAR_STATUT = {
    "achete": "achete",
    "en_transit": "en_transit",
    "recu": "a_reparer",
    "en_reparation": "a_reparer",
    "en_vente": "en_ligne",
    "vendu": "vendu",
}

_MOIS_RX = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

_STYLE_CSS = """
body{margin:0;padding:32px 16px;background:#F6F9FC;color:#425466;
  font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;
  font-size:14px;line-height:1.45}
.wrap{max-width:980px;margin:0 auto}
.bandeau{background:#0A2540;color:#fff;border-radius:10px;padding:22px 26px;
  margin-bottom:18px;box-shadow:0 1px 2px rgba(10,37,64,.12)}
.bandeau h1{margin:0;font-size:19px;color:#fff}
.bandeau p{margin:6px 0 0;font-size:12.5px;color:#B4C6DA;
  font-variant-numeric:tabular-nums}
.carte{background:#fff;border:1px solid #E3E8EE;border-radius:10px;
  padding:18px 20px;margin-bottom:18px;box-shadow:0 1px 2px rgba(10,37,64,.06)}
.kpi-grille{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));
  gap:12px}
.kpi span{display:block;font-size:11px;text-transform:uppercase;
  letter-spacing:.08em;color:#697386}
.kpi b{display:block;margin-top:4px;font-size:19px;color:#0A2540;
  font-variant-numeric:tabular-nums}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th{font-size:11px;text-transform:uppercase;letter-spacing:.07em;color:#697386;
  text-align:left;padding:8px 10px;border-bottom:1px solid #E3E8EE}
td{padding:9px 10px;border-bottom:1px solid #EDF0F4;color:#333B47}
td.n,th.n{text-align:right;white-space:nowrap}
.pastille{display:inline-block;background:#F0F4F8;border:1px solid #E3E8EE;
  border-radius:999px;padding:1px 9px;font-size:11.5px;color:#0A2540}
.vide{color:#697386;font-style:italic;padding:14px 10px}
.note{font-size:11.5px;color:#8792A2}
@media print{body{background:#fff;padding:0}.carte,.bandeau{box-shadow:none}
  .bandeau{print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""


def _lignes(root, mois=None):
    """Lignes d'inventaire enrichies ; [] si base absente, vide ou illisible."""
    if mois and not _MOIS_RX.match(str(mois)):
        raise ValueError("Mois invalide, format attendu YYYY-MM")
    racine = Path(root)
    if not (racine / "crm.sqlite").is_file():
        return []
    try:
        lignes = crm.lister_inventaire(racine)
    except Exception:  # base corrompue/absente : export vide plutôt qu'erreur
        return []
    if mois:
        lignes = [r for r in lignes if _mois_de(r) == mois]
    return lignes


def _mois_de(row):
    try:
        ts = float(row.get("created_at") or 0)
    except (TypeError, ValueError):
        ts = 0.0
    return time.strftime("%Y-%m", time.localtime(ts)) if ts > 0 else "—"


def _cle_recente(row):
    return (float(row.get("created_at") or 0), int(row.get("id") or 0))


def _totaux(rows):
    achats = frais = pieces = ventes = cout_vendus = 0
    # Les achats annulés ne comptent pas (comme crm.pnl et le kanban).
    actifs = [r for r in rows if r.get("statut") != "annule"]
    for r in actifs:
        achats += int(r.get("prix_achat_cts") or 0)
        frais += int(r.get("frais_vinted_cts") or 0)
        pieces += int(r.get("cout_reparation_cts") or 0)
        if (
            r.get("statut") == "vendu"
            and r.get("prix_revente_reel_cts") not in (None, "")
        ):
            ventes += int(r["prix_revente_reel_cts"])
            cout_vendus += int(crm.cout_total_cts(r))
    # Un article encore en stock n'est pas une perte : seuls les vendus comptent.
    profit = ventes - cout_vendus
    roi = round(profit * 100 / cout_vendus, 2) if cout_vendus else 0.0
    return {
        "nb": len(actifs),
        "achats": achats,
        "frais": frais,
        "pieces": pieces,
        "ventes": ventes,
        "profit": profit,
        "roi_pct": roi,
    }


def _par_mois(rows):
    groupes = {}
    for r in rows:
        groupes.setdefault(_mois_de(r), []).append(r)
    return groupes


def _eur(cts):
    signe = "-" if cts < 0 else ""
    brute = f"{abs(int(cts)) / 100:,.2f}"
    return f"{signe}{brute.replace(',', ' ').replace('.', ',')} €"


def export_csv(root, mois=None):
    """Export comptable mensuel : CSV « ; », UTF-8 avec BOM (Excel).

    Une ligne par mois présent dans les données, montants en euros.
    ``mois`` filtre sur un seul mois ``YYYY-MM`` ; ``None`` = tout.
    """
    lignes = _lignes(root, mois)
    groupes = _par_mois(lignes)
    buf = io.StringIO(newline="")
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(
        [
            "mois",
            "nb_deals",
            "achats_eur",
            "frais_vinted_eur",
            "couts_pieces_eur",
            "ventes_eur",
            "profit_net_eur",
            "roi_pct",
        ]
    )
    for m in sorted(groupes):
        t = _totaux(groupes[m])
        w.writerow(
            [
                m,
                t["nb"],
                f"{t['achats'] / 100:.2f}",
                f"{t['frais'] / 100:.2f}",
                f"{t['pieces'] / 100:.2f}",
                f"{t['ventes'] / 100:.2f}",
                f"{t['profit'] / 100:.2f}",
                f"{t['roi_pct']:.2f}",
            ]
        )
    return BOM_UTF8 + buf.getvalue().encode("utf-8")


def export_html(root, mois=None):
    """Synthèse comptable imprimable (style Stripe) en HTML autonome."""
    lignes = sorted(_lignes(root, mois), key=_cle_recente, reverse=True)
    t = _totaux(lignes)
    periode = html.escape(str(mois)) if mois else "tous les mois"
    sous_titre = (
        f"{t['nb']} opération(s) · généré le "
        f"{time.strftime('%d/%m/%Y %H:%M')}"
    )
    kpis = [
        ("Achats", _eur(t["achats"])),
        ("Coûts pièces", _eur(t["pieces"])),
        ("Ventes", _eur(t["ventes"])),
        ("Frais", _eur(t["frais"])),
        ("Profit net des ventes", _eur(t["profit"])),
        ("ROI des ventes", f"{t['roi_pct']:.2f}".replace(".", ",") + " %"),
    ]
    cartes_kpi = "".join(
        f'<div class="kpi"><span>{libelle}</span><b>{valeur}</b></div>'
        for libelle, valeur in kpis
    )
    if lignes:
        rangees = []
        for r in lignes:
            titre = html.escape(str(r.get("titre") or ""))
            statut = html.escape(str(r.get("statut") or ""))
            mois_ligne = _mois_de(r)
            cout = _eur(crm.cout_total_cts(r))
            if r.get("prix_revente_reel_cts") not in (None, ""):
                revente = _eur(int(r["prix_revente_reel_cts"]))
            else:
                revente = "—"
            marge = _eur(int(r.get("marge_realisee_cts") or 0))
            rangees.append(
                "<tr>"
                "<td>" + titre + "</td>"
                '<td><span class="pastille">' + statut + "</span></td>"
                '<td class="n">' + mois_ligne + "</td>"
                '<td class="n">' + cout + "</td>"
                '<td class="n">' + revente + "</td>"
                '<td class="n">' + marge + "</td>"
                "</tr>"
            )
        corps = "".join(rangees)
    else:
        corps = '<tr><td class="vide" colspan="6">Aucune opération sur la période.</td></tr>'
    sous_titre_html = html.escape(sous_titre)
    return "\n".join(
        [
            "<!DOCTYPE html>",
            '<html lang="fr">',
            "<head>",
            '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            "<title>Export comptable — " + periode + "</title>",
            "<style>" + _STYLE_CSS + "</style>",
            "</head>",
            "<body>",
            '<div class="wrap">',
            '  <div class="bandeau">',
            "    <h1>Export comptable — " + periode + "</h1>",
            "    <p>" + sous_titre_html + "</p>",
            "  </div>",
            '  <div class="carte">',
            '    <div class="kpi-grille">' + cartes_kpi + "</div>",
            "  </div>",
            '  <div class="carte">',
            "    <table>",
            "      <thead><tr>",
            '        <th>Titre</th><th>Statut</th><th class="n">Mois</th>',
            '        <th class="n">Coût total</th><th class="n">Revente réelle</th>',
            '        <th class="n">Marge</th>',
            "      </tr></thead>",
            "      <tbody>" + corps + "</tbody>",
            "    </table>",
            "  </div>",
            '  <p class="note">Document généré localement (crm.sqlite) — aucune donnée transmise.</p>',
            "</div>",
            "</body>",
            "</html>",
            "",
        ]
    )


def synthese_kanban(root):
    """Stock par étape : nombre de pièces et capital immobilisé (centimes)."""
    kanban = {etape: {"nombre": 0, "capital_immobilise_cts": 0} for etape in _ETAPES}
    for r in _lignes(root):
        etape = _ETAPE_PAR_STATUT.get(r.get("statut") or "")
        if etape is None:  # annulé ou statut inconnu
            continue
        kanban[etape]["nombre"] += 1
        kanban[etape]["capital_immobilise_cts"] += int(crm.cout_total_cts(r))
    return kanban
