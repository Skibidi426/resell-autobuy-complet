"""Cockpit Stripe : publication multi-comptes Vinted et négociation automatique.

Page autonome ``GET /multicompte-nego``. Aucun secret, aucun cookie, aucun
jeton. ``dry_run`` reste le mode par défaut : rien n'est posté ni envoyé.
Le compte personnel d'achat n'est jamais proposé pour publier.
"""
from __future__ import annotations

import html
import json
from typing import Any

from publication_multicompte import (
    charger_comptes,
    definir_etat_compte,
    enregistrer_compte,
    resume_multicompte,
)
from negociation_auto import repondre_negociation, resume_negociation

PAGE = "/multicompte-nego"

_STYLE = """
:root{--fond:#F6F9FC;--carte:#FFFFFF;--bord:#E3E8EE;--titre:#0A2540;--texte:#425466;
  --muted:#697386;--accent:#635BFF;--ok:#0D9488;--warn:#B45309;--danger:#BE123C}
*{box-sizing:border-box}
html,body{margin:0;background:var(--fond);color:var(--texte);
  font-family:Inter,ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif;
  font-size:14px;line-height:1.5;font-variant-numeric:tabular-nums}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
.wrap{max-width:1080px;margin:0 auto;padding:28px 20px 48px}
.top{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;
  margin-bottom:22px}
.top h1{margin:0;font-size:22px;font-weight:600;color:var(--titre);letter-spacing:-.02em}
.top p{margin:6px 0 0;color:var(--muted);font-size:13px}
.nav{display:flex;gap:14px;font-size:13px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;
  margin-bottom:18px}
.kpi,.carte{background:var(--carte);border:1px solid var(--bord);border-radius:8px}
.kpi{padding:14px 16px}
.kpi span{display:block;font-size:11px;text-transform:uppercase;letter-spacing:.07em;
  color:var(--muted)}
.kpi b{display:block;margin-top:4px;font-size:20px;font-weight:600;color:var(--titre);
  line-height:1.25;word-break:break-word}
.carte{padding:18px 20px;margin-bottom:16px}
.carte h2{margin:0 0 4px;font-size:16px;font-weight:600;color:var(--titre)}
.carte .aide{margin:0 0 14px;color:var(--muted);font-size:13px}
.grille{display:grid;grid-template-columns:1fr 1fr;gap:16px}
@media(max-width:860px){.grille{grid-template-columns:1fr}}
label{display:block;font-size:12px;color:var(--muted);margin:0 0 4px}
input,select,textarea{width:100%;border:1px solid var(--bord);border-radius:6px;
  padding:8px 10px;font:inherit;color:var(--titre);background:#fff}
textarea{min-height:84px;resize:vertical}
.champs{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.champs .plein{grid-column:1/-1}
button{appearance:none;border:0;border-radius:6px;background:var(--accent);color:#fff;
  font:inherit;font-weight:500;padding:8px 14px;cursor:pointer}
button.sec{background:#fff;color:var(--titre);border:1px solid var(--bord)}
button:disabled{opacity:.55;cursor:default}
.table-wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse}
td.alias,td.nowrap,th.nowrap{white-space:nowrap}
button.sec{white-space:nowrap;padding:6px 10px;font-size:12px}
th{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);
  text-align:left;padding:8px 8px;border-bottom:1px solid var(--bord);font-weight:500}
td{padding:9px 8px;border-bottom:1px solid #EDF0F4;color:var(--titre);vertical-align:top}
.vide{color:var(--muted);padding:12px 0}
.badge{display:inline-block;border:1px solid var(--bord);border-radius:999px;
  padding:1px 8px;font-size:12px;color:var(--titre);background:#F6F9FC}
.badge.ok{border-color:#99F6E4;background:#F0FDFA;color:#0F766E}
.badge.pause{border-color:#FDE68A;background:#FFFBEB;color:#92400E}
.badge.alerte{border-color:#FECDD3;background:#FFF1F2;color:#9F1239}
.resultat{margin-top:12px;padding:12px 14px;border:1px solid var(--bord);border-radius:6px;
  background:#F6F9FC;color:var(--titre);white-space:pre-wrap}
.note{font-size:12px;color:var(--muted);margin-top:10px}
.erreur{color:var(--danger);font-size:13px;margin-top:8px}
.okmsg{color:var(--ok);font-size:13px;margin-top:8px}
"""


def _esc(valeur: Any) -> str:
    return html.escape(str(valeur if valeur is not None else ""), quote=True)


def _euros(valeur: Any) -> str:
    try:
        n = float(valeur)
    except (TypeError, ValueError):
        return "—"
    return f"{n:.2f} €".replace(".", ",")


def _creneau(valeur: Any) -> str:
    texte = str(valeur or "").strip()
    if not texte:
        return "—"
    try:
        from datetime import datetime

        dt = datetime.fromisoformat(texte.replace("Z", ""))
        return dt.strftime("%d/%m %H:%M")
    except ValueError:
        return texte


def payload_cockpit(root, cfg=None) -> dict[str, Any]:
    cfg = cfg or {}
    multi = resume_multicompte(root)
    nego = resume_negociation(root)
    return dict(
        ok=True,
        dry_run=bool(cfg.get("dry_run", True)),
        source_annonces=str(cfg.get("source_annonces", "dossier")),
        autocop=bool(cfg.get("autocop", False)),
        ia_active=bool(cfg.get("ia_active", False)),
        publication_auto=False,
        envoye=False,
        multicompte=multi,
        negociation=nego,
    )


def enregistrer_compte_cockpit(root, data) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("Corps JSON attendu.")
    compte = enregistrer_compte(root, data)
    compte["ok"] = True
    compte["publication_auto"] = False
    return compte


def etat_compte_cockpit(root, data) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("Corps JSON attendu.")
    compte = definir_etat_compte(
        root,
        data.get("alias"),
        data.get("etat") or data.get("action") or "",
        motif=data.get("motif") or data.get("motif_pause") or "",
    )
    compte["ok"] = True
    compte["publication_auto"] = False
    return compte


def repondre_cockpit(root, data) -> dict[str, Any]:
    resultat = repondre_negociation(root, data or {})
    resultat["ok"] = True
    resultat["envoye"] = False
    return resultat


def traiter_get_cockpit(chemin, root, cfg=None, query=None):
    """GET cockpit : HTML ou JSON. None si la route n'appartient pas au module."""
    chemin = str(chemin or "").split("?", 1)[0]
    if chemin == PAGE:
        return page_html(root, cfg).encode("utf-8"), 200
    if chemin == "/api/multicompte/cockpit":
        return payload_cockpit(root, cfg), 200
    if chemin == "/api/multicompte/comptes":
        return dict(ok=True, comptes=charger_comptes(root), publication_auto=False), 200
    if chemin == "/api/negociation/historique":
        nego = resume_negociation(root)
        return dict(
            ok=True,
            historique=nego.get("historique") or [],
            injections_bloquees=nego.get("injections_bloquees") or [],
            envoye=False,
        ), 200
    return None


def traiter_post_cockpit(chemin, data, root, cfg=None):
    chemin = str(chemin or "").split("?", 1)[0]
    if chemin == "/api/multicompte/compte":
        return enregistrer_compte_cockpit(root, data), 201
    if chemin == "/api/multicompte/etat":
        return etat_compte_cockpit(root, data), 200
    if chemin == "/api/negociation/repondre":
        return repondre_cockpit(root, data), 200
    return None


def _lignes_comptes(comptes) -> str:
    if not comptes:
        return '<tr><td class="vide" colspan="6">Aucun compte de publication. Ajoute un alias et un profil Edge isolé.</td></tr>'
    rows = []
    for c in comptes:
        etat = c.get("etat") or ""
        badge = "ok" if etat == "actif" else "pause"
        action = "pause" if etat == "actif" else "actif"
        libelle = "Mettre en pause" if etat == "actif" else "Activer"
        rows.append(
            "<tr>"
            f"<td class=\"alias\">{_esc(c.get('alias'))}</td>"
            f"<td>{_esc(c.get('niche'))}</td>"
            f"<td>{_esc(c.get('quota_utilise', 0))} / {_esc(c.get('quota_journalier_max'))}</td>"
            f"<td>{_esc(c.get('pause_min_minutes'))}–{_esc(c.get('pause_max_minutes'))} min</td>"
            f"<td><span class=\"badge {badge}\">{_esc(etat)}</span></td>"
            f"<td><button class=\"sec\" data-alias=\"{_esc(c.get('alias'))}\" "
            f"data-etat=\"{action}\" type=\"button\">{libelle}</button></td>"
            "</tr>"
        )
    return "".join(rows)


def _lignes_file(planning) -> str:
    if not planning:
        return '<tr><td class="vide" colspan="5">File vide. Planifie une annonce pour voir le prochain créneau.</td></tr>'
    rows = []
    for p in planning:
        rows.append(
            "<tr>"
            f"<td class=\"nowrap\">{_esc(_creneau(p.get('planifie_iso')))}</td>"
            f"<td>{_esc(p.get('alias'))}</td>"
            f"<td>{_esc(p.get('titre'))}</td>"
            f"<td class=\"nowrap\">{_esc(_euros(p.get('prix')))}</td>"
            f"<td><span class=\"badge\">{_esc(p.get('statut'))}</span></td>"
            "</tr>"
        )
    return "".join(rows)


def _lignes_histo(rows, injection=False) -> str:
    if not rows:
        msg = (
            "Aucune tentative d'injection bloquée."
            if injection
            else "Aucune négociation journalisée."
        )
        return f'<tr><td class="vide" colspan="4">{msg}</td></tr>'
    out = []
    for item in rows[:20]:
        decision = item.get("decision") or "—"
        badge = "alerte" if decision == "hors_sujet" or item.get("injection_bloquee") else ""
        out.append(
            "<tr>"
            f"<td><span class=\"badge {badge}\">{_esc(decision)}</span></td>"
            f"<td>{_esc(item.get('titre') or item.get('cote') or '—')}</td>"
            f"<td>{_esc(item.get('prix_propose') if item.get('prix_propose') is not None else '—')}</td>"
            f"<td>{_esc(item.get('message_acheteur') or item.get('message') or '')}</td>"
            "</tr>"
        )
    return "".join(out)


def page_html(root, cfg=None) -> str:
    """HTML autonome, données échappées, zéro secret."""
    cfg = cfg or {}
    data = payload_cockpit(root, cfg)
    multi = data["multicompte"]
    nego = data["negociation"]
    prochain = multi.get("prochain_creneau") or {}
    prochain_txt = _creneau(prochain.get("planifie_iso"))
    comptes = multi.get("comptes") or []
    planning = [
        p for p in (multi.get("planning") or multi.get("file") or [])
        if p.get("statut") == "en_attente"
    ]
    histo = nego.get("historique") or []
    injections = nego.get("injections_bloquees") or []
    boot = json.dumps(
        dict(
            dry_run=data["dry_run"],
            modele=nego.get("modele") or "gpt-6.2-instant",
        ),
        ensure_ascii=False,
    ).replace("<", "\\u003c")
    return f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Multi-compte et négociation</title>
<style>{_STYLE}</style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <div>
      <h1>Multi-compte et négociation</h1>
      <p>Publication isolée, cadence humaine, réponses acheteur sans envoi automatique.</p>
    </div>
    <nav class="nav"><a href="/">Tableau CRM</a></nav>
  </div>
  <div class="kpis">
    <div class="kpi"><span>Comptes actifs</span><b id="kpi-actifs">{_esc(multi.get("comptes_actifs") or 0)}</b></div>
    <div class="kpi"><span>Publications du jour</span><b id="kpi-pubs">{_esc(multi.get("publications_du_jour") or 0)} / {_esc(multi.get("plafond_du_jour") or 0)}</b></div>
    <div class="kpi"><span>Prochain créneau</span><b id="kpi-creneau">{_esc(prochain_txt)}</b></div>
    <div class="kpi"><span>Mode</span><b>{"Simulation" if data["dry_run"] else "Réel manuel"}</b></div>
  </div>

  <section class="carte">
    <h2>Publication multi-comptes Vinted</h2>
    <p class="aide">Chaque compte a un profil Edge isolé, un quota quotidien et une pause aléatoire. Le compte personnel d'achat n'est jamais utilisé pour publier. Aucun postage automatique.</p>
    <div class="grille">
      <div>
        <h2>Comptes</h2>
        <div class="table-wrap"><table>
          <thead><tr><th>Alias</th><th>Niche</th><th>Quota</th><th>Pause</th><th>État</th><th></th></tr></thead>
          <tbody id="tbl-comptes">{_lignes_comptes(comptes)}</tbody>
        </table></div>
        <form id="form-compte" class="champs" style="margin-top:14px">
          <div><label for="alias">Alias</label><input id="alias" name="alias" maxlength="48" required></div>
          <div><label for="niche">Niche</label><select id="niche" name="niche"><option value="ddr5">ddr5</option><option value="iphone">iphone</option></select></div>
          <div><label for="quota">Quota quotidien</label><input id="quota" name="quota_journalier_max" type="number" min="1" max="30" value="4"></div>
          <div><label for="profil">Profil Edge isolé</label><input id="profil" name="profil_edge" placeholder="profils_edge/alias"></div>
          <div><label for="pmin">Pause min (min)</label><input id="pmin" name="pause_min_minutes" type="number" min="5" max="240" value="20"></div>
          <div><label for="pmax">Pause max (min)</label><input id="pmax" name="pause_max_minutes" type="number" min="5" max="240" value="50"></div>
          <div class="plein"><button type="submit">Enregistrer le compte</button><div id="msg-compte"></div></div>
        </form>
      </div>
      <div>
        <h2>File d'attente</h2>
        <div class="table-wrap"><table>
          <thead><tr><th>Créneau</th><th>Compte</th><th>Annonce</th><th>Prix</th><th>Statut</th></tr></thead>
          <tbody id="tbl-file">{_lignes_file(planning)}</tbody>
        </table></div>
        <form id="form-file" class="champs" style="margin-top:14px">
          <div><label for="article_id">Identifiant article</label><input id="article_id" name="article_id" required></div>
          <div><label for="prix">Prix</label><input id="prix" name="prix" required></div>
          <div class="plein"><label for="titre">Titre</label><input id="titre" name="titre" maxlength="100" required></div>
          <div class="plein"><label for="description">Description</label><textarea id="description" name="description"></textarea></div>
          <div><label for="niche-file">Niche</label><select id="niche-file" name="niche"><option value="ddr5">ddr5</option><option value="iphone">iphone</option></select></div>
          <div><label for="mode">Assignation</label><select id="mode" name="mode_assignation"><option value="round_robin">round_robin</option><option value="niche">niche</option></select></div>
          <div class="plein"><button type="submit">Planifier</button><div id="msg-file"></div></div>
        </form>
        <p class="note">Prévisualisation du planning : créneaux espacés d'une pause humaine aléatoire, quota anti-ban respecté.</p>
      </div>
    </div>
  </section>

  <section class="carte">
    <h2>Négociation automatique</h2>
    <p class="aide">Simulateur local. Modèle {_esc(nego.get("modele") or "gpt-6.2-instant")}, repli déterministe sans clé API. ChatGPT gratuit s'active dans le Studio revente du CRM, après une connexion manuelle dans Edge-ChatGPT. Expédition promise le lendemain de la commande. La réponse ne révèle jamais qu'il s'agit d'un programme.</p>
    <p class="aide" id="chatgpt-gratuit-nego">ChatGPT gratuit : état visible dans le Studio revente. Sans session connectée ou en cas de limite, la réponse locale est utilisée.</p>
    <form id="form-nego" class="champs">
      <div class="plein"><label for="n-titre">Titre de l'annonce</label><input id="n-titre" value="RAM DDR5 16 Go"></div>
      <div><label for="n-prix">Prix affiché</label><input id="n-prix" value="60"></div>
      <div><label for="n-cout">Coût d'achat</label><input id="n-cout" value="40"></div>
      <div><label for="n-marge">Marge minimale</label><input id="n-marge" value="10"></div>
      <div><label for="n-offre">Offre acheteur (optionnel)</label><input id="n-offre" placeholder="lue dans le message si vide"></div>
      <div class="plein"><label for="n-msg">Message de l'acheteur</label><textarea id="n-msg">Tu peux faire 52 € ?</textarea></div>
      <div class="plein"><button type="submit">Simuler la réponse</button></div>
    </form>
    <div id="nego-resultat" class="resultat" hidden></div>
    <div class="grille" style="margin-top:18px">
      <div>
        <h2>Historique</h2>
        <table>
          <thead><tr><th>Décision</th><th>Annonce</th><th>Prix</th><th>Message</th></tr></thead>
          <tbody id="tbl-histo">{_lignes_histo(histo)}</tbody>
        </table>
      </div>
      <div>
        <h2>Injections bloquées</h2>
        <table>
          <thead><tr><th>Décision</th><th>Annonce</th><th>Prix</th><th>Message</th></tr></thead>
          <tbody id="tbl-inject">{_lignes_histo(injections, injection=True)}</tbody>
        </table>
      </div>
    </div>
  </section>
</div>
<script>
const BOOT = {boot};
const $ = (id) => document.getElementById(id);
function texte(el, valeur) {{ el.textContent = valeur == null ? "" : String(valeur); }}
function euros(n) {{
  const x = Number(n);
  if (!isFinite(x)) return "—";
  return x.toFixed(2).replace(".", ",") + " €";
}}
function creneau(iso) {{
  if (!iso) return "—";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return String(iso);
  const jj = String(d.getDate()).padStart(2, "0");
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const hh = String(d.getHours()).padStart(2, "0");
  const mi = String(d.getMinutes()).padStart(2, "0");
  return jj + "/" + mm + " " + hh + ":" + mi;
}}
async function api(path, body) {{
  const opt = body ? {{
    method: "POST",
    headers: {{"Content-Type": "application/json"}},
    body: JSON.stringify(body)
  }} : {{}};
  const r = await fetch(path, opt);
  const data = await r.json().catch(() => ({{}}));
  if (!r.ok) throw new Error(data.error || ("Erreur " + r.status));
  return data;
}}
function badgeEtat(etat) {{
  const span = document.createElement("span");
  span.className = "badge " + (etat === "actif" ? "ok" : "pause");
  span.textContent = etat || "";
  return span;
}}
function remplirComptes(comptes) {{
  const tb = $("tbl-comptes");
  tb.replaceChildren();
  if (!comptes.length) {{
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 6; td.className = "vide";
    td.textContent = "Aucun compte de publication. Ajoute un alias et un profil Edge isolé.";
    tr.append(td); tb.append(tr); return;
  }}
  for (const c of comptes) {{
    const tr = document.createElement("tr");
    const cells = [c.alias, c.niche, (c.quota_utilise || 0) + " / " + c.quota_journalier_max,
      (c.pause_min_minutes || "") + "–" + (c.pause_max_minutes || "") + " min"];
    cells.forEach((v, idx) => {{
      const td = document.createElement("td");
      if (idx === 0) td.className = "alias";
      td.textContent = v == null ? "" : String(v); tr.append(td);
    }});
    const tdEtat = document.createElement("td"); tdEtat.append(badgeEtat(c.etat)); tr.append(tdEtat);
    const tdAct = document.createElement("td");
    const btn = document.createElement("button");
    btn.type = "button"; btn.className = "sec";
    btn.textContent = c.etat === "actif" ? "Mettre en pause" : "Activer";
    btn.onclick = async () => {{
      try {{
        await api("/api/multicompte/etat", {{alias: c.alias, etat: c.etat === "actif" ? "en_pause" : "actif"}});
        await charger();
      }} catch (e) {{ $("msg-compte").className = "erreur"; texte($("msg-compte"), e.message); }}
    }};
    tdAct.append(btn); tr.append(tdAct); tb.append(tr);
  }}
}}
function remplirFile(rows) {{
  const tb = $("tbl-file");
  tb.replaceChildren();
  const attente = (rows || []).filter(p => p.statut === "en_attente");
  if (!attente.length) {{
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 5; td.className = "vide";
    td.textContent = "File vide. Planifie une annonce pour voir le prochain créneau.";
    tr.append(td); tb.append(tr); return;
  }}
  for (const p of attente) {{
    const tr = document.createElement("tr");
    [creneau(p.planifie_iso), p.alias, p.titre, euros(p.prix), p.statut].forEach((v, idx) => {{
      const td = document.createElement("td");
      if (idx === 0 || idx === 1 || idx === 3) td.className = "nowrap";
      td.textContent = v == null ? "" : String(v); tr.append(td);
    }});
    tb.append(tr);
  }}
}}
function remplirHisto(id, rows, vide) {{
  const tb = $(id);
  tb.replaceChildren();
  if (!rows || !rows.length) {{
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 4; td.className = "vide"; td.textContent = vide;
    tr.append(td); tb.append(tr); return;
  }}
  for (const item of rows.slice(0, 20)) {{
    const tr = document.createElement("tr");
    const td0 = document.createElement("td");
    const b = document.createElement("span");
    b.className = "badge" + ((item.decision === "hors_sujet" || item.injection_bloquee) ? " alerte" : "");
    b.textContent = item.decision || "—";
    td0.append(b); tr.append(td0);
    for (const v of [item.titre || item.cote || "—", item.prix_propose == null ? "—" : item.prix_propose,
      item.message_acheteur || item.message || ""]) {{
      const td = document.createElement("td"); td.textContent = v == null ? "" : String(v); tr.append(td);
    }}
    tb.append(tr);
  }}
}}
async function charger() {{
  const data = await api("/api/multicompte/cockpit");
  const m = data.multicompte || {{}};
  const n = data.negociation || {{}};
  texte($("kpi-actifs"), m.comptes_actifs || 0);
  texte($("kpi-pubs"), (m.publications_du_jour || 0) + " / " + (m.plafond_du_jour || 0));
  texte($("kpi-creneau"), creneau(m.prochain_creneau && m.prochain_creneau.planifie_iso));
  remplirComptes(m.comptes || []);
  remplirFile(m.planning || m.file || []);
  remplirHisto("tbl-histo", n.historique || [], "Aucune négociation journalisée.");
  remplirHisto("tbl-inject", n.injections_bloquees || [], "Aucune tentative d'injection bloquée.");
}}
$("form-compte").onsubmit = async (ev) => {{
  ev.preventDefault();
  $("msg-compte").className = "";
  try {{
    await api("/api/multicompte/compte", {{
      alias: $("alias").value,
      niche: $("niche").value,
      quota_journalier_max: Number($("quota").value),
      profil_edge: $("profil").value,
      pause_min_minutes: Number($("pmin").value),
      pause_max_minutes: Number($("pmax").value),
      etat: "actif"
    }});
    $("msg-compte").className = "okmsg";
    texte($("msg-compte"), "Compte enregistré.");
    await charger();
  }} catch (e) {{
    $("msg-compte").className = "erreur";
    texte($("msg-compte"), e.message);
  }}
}};
$("form-file").onsubmit = async (ev) => {{
  ev.preventDefault();
  $("msg-file").className = "";
  try {{
    const pub = await api("/api/multicompte/planifier", {{
      article_id: $("article_id").value,
      titre: $("titre").value,
      description: $("description").value,
      prix: $("prix").value,
      niche: $("niche-file").value,
      mode_assignation: $("mode").value
    }});
    $("msg-file").className = "okmsg";
    texte($("msg-file"), "Planifié sur " + (pub.alias || "") + " · " + creneau(pub.planifie_iso));
    await charger();
  }} catch (e) {{
    $("msg-file").className = "erreur";
    texte($("msg-file"), e.message);
  }}
}};
$("form-nego").onsubmit = async (ev) => {{
  ev.preventDefault();
  const box = $("nego-resultat");
  box.hidden = false;
  texte(box, "Calcul en cours…");
  try {{
    const payload = {{
      titre: $("n-titre").value,
      prix_affiche: $("n-prix").value,
      cout_achat: $("n-cout").value,
      marge_min_eur: $("n-marge").value,
      message_acheteur: $("n-msg").value
    }};
    if ($("n-offre").value) payload.offre_acheteur = $("n-offre").value;
    const r = await api("/api/negociation/repondre", payload);
    const lignes = [
      "Décision : " + (r.decision || "—"),
      "Prix proposé : " + (r.prix_propose == null ? "—" : euros(r.prix_propose)),
      "Réponse : " + (r.message || ""),
      "Expédition : lendemain de la commande",
      r.injection_bloquee ? "Alerte : tentative hors sujet ou injection bloquée." : "Bouclier : aucune injection détectée.",
      "Source : " + (r.source_message || "deterministe") + " · modèle " + (r.modele || BOOT.modele)
    ];
    texte(box, lignes.join("\\n"));
    await charger();
  }} catch (e) {{
    texte(box, e.message);
  }}
}};
charger().catch((e) => {{
  const box = $("nego-resultat");
  box.hidden = false;
  texte(box, e.message);
}});
</script>
</body>
</html>
"""
