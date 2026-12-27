(function () {
  const form = document.getElementById('crm-reglages-form');
  if (!form || document.getElementById('rentabilite-panel')) return;
  const panel = document.createElement('section');
  panel.id = 'rentabilite-panel';
  panel.innerHTML = '<h3>Rentabilité iPhone</h3><div id="rent-champs"></div><div id="rent-revente"></div><button type="button" id="rent-save">Enregistrer la rentabilité</button><h4>Simulateur avant achat</h4><input id="rent-sim-titre" placeholder="Titre"><input id="rent-sim-desc" placeholder="Description"><input id="rent-sim-prix" type="number" step="0.01" placeholder="Prix €"><button type="button" id="rent-sim">Simuler</button><pre id="rent-sim-out"></pre><h4>Historique des prix</h4><pre id="rent-hist"></pre>';
  form.parentNode.insertBefore(panel, form.nextSibling);
  const champs = [
    ['profit_min', 'Profit minimum (€)'],
    ['fraction_prix_suspect', 'Fraction prix suspect (0.35)'],
    ['roi_min', 'ROI minimum (%)'],
    ['reserve', 'Réserve (€)'],
    ['frais_protection_pct', 'Protection acheteur (%)'],
    ['frais_protection_fixe', 'Protection fixe (€)'],
    ['frais_port', 'Port (€)'],
    ['charges_pct', 'Charges (%)'],
    ['charges_fixe', 'Charges fixes (€)'],
    ['taille_lot', 'Taille de lot pièces'],
    ['seuil_notification_score', 'Seuil notification (score)'],
    ['qualite_piece_min', 'Qualité minimale pièce']
  ];
  let etat = null;
  function rendre(d) {
    etat = d;
    const box = document.getElementById('rent-champs');
    box.innerHTML = champs.map(([k, label]) => '<label>' + label + ' <input data-k="' + k + '" value="' + (d[k] ?? '') + '"></label>').join('') +
      '<label><input type="checkbox" id="rent-frais" ' + (d.frais_actifs ? 'checked' : '') + '> Activer les frais Vinted</label>';
    const rev = document.getElementById('rent-revente');
    rev.innerHTML = '<table><tr><th>Modèle / capacité</th><th>Revente</th></tr>' + Object.keys(d.revente).sort().map(k =>
      '<tr><td>' + k + '</td><td><input data-rev="' + k + '" value="' + d.revente[k] + '"></td></tr>').join('') + '</table>' +
      '<table><tr><th>Modèle</th><th>Écran OLED</th><th>Batterie</th></tr>' + Object.keys(d.pieces).map(m =>
        '<tr><td>' + m + '</td><td><input data-piece="' + m + '|ecran" value="' + (d.pieces[m].ecran ?? '') + '"></td><td><input data-piece="' + m + '|batterie" value="' + (d.pieces[m].batterie ?? '') + '"></td></tr>').join('') + '</table>';
  }
  async function charger() {
    const d = await fetch('/api/autocop/rentabilite').then(r => r.json());
    rendre(d);
    const h = await fetch('/api/autocop/rentabilite/historique').then(r => r.json());
    document.getElementById('rent-hist').textContent = JSON.stringify(h.historique || [], null, 1);
  }
  document.getElementById('rent-save').onclick = async () => {
    const body = {revente: {}, pieces: {}};
    panel.querySelectorAll('[data-k]').forEach(i => {
      const v = i.value.trim();
      body[i.dataset.k] = v === '' ? null : (isNaN(Number(v)) ? v : Number(v));
    });
    body.frais_actifs = document.getElementById('rent-frais').checked;
    panel.querySelectorAll('[data-rev]').forEach(i => { body.revente[i.dataset.rev] = Number(i.value); });
    panel.querySelectorAll('[data-piece]').forEach(i => {
      const [m, p] = i.dataset.piece.split('|');
      body.pieces[m] = body.pieces[m] || {};
      body.pieces[m][p] = i.value.trim() === '' ? null : Number(i.value);
    });
    const d = await fetch('/api/autocop/rentabilite', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)}).then(r => r.json());
    rendre(d);
    charger();
  };
  document.getElementById('rent-sim').onclick = async () => {
    const body = {titre: document.getElementById('rent-sim-titre').value, description: document.getElementById('rent-sim-desc').value, prix: Number(document.getElementById('rent-sim-prix').value)};
    const d = await fetch('/api/autocop/rentabilite/simuler', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)}).then(r => r.json());
    document.getElementById('rent-sim-out').textContent = JSON.stringify(d, null, 1);
  };
  charger();
})();

(function () {
  const panel = document.getElementById('rentabilite-panel');
  if (!panel || document.getElementById('ia-panel')) return;
  const box = document.createElement('div');
  box.id = 'ia-panel';
  box.innerHTML = '<h4>Verdict IA</h4><label><input type="checkbox" id="ia-actif"> Activer IA</label> <label>Seuil IA (€) <input id="ia-seuil" type="number" step="1"></label> <label><input type="checkbox" id="ia-achat"> Achat auto sur pépite 100%</label> <label>Timeout (s) <input id="ia-timeout" type="number"></label> <button type="button" id="ia-save">Enregistrer IA</button><pre id="ia-journal"></pre>';
  panel.appendChild(box);
  fetch('/api/autocop/ia').then(r => r.json()).then(c => {
    document.getElementById('ia-actif').checked = !!c.ia_actif;
    document.getElementById('ia-seuil').value = c.seuil_ia;
    document.getElementById('ia-achat').checked = !!c.achat_auto_pepite_100;
    document.getElementById('ia-timeout').value = c.timeout_ia;
    const lignes = (c.journal || []).map(v => (v.grade || v.erreur || '?') + ' · ' + (v.justification || '') + ' · ' + v.cle);
    document.getElementById('ia-journal').textContent = (c.quota_bloque ? 'Quota Claude indisponible, verdicts reportés.\n' : '') + (lignes.join('\n') || 'Aucun verdict IA');
  }).catch(() => {});
  document.getElementById('ia-save').onclick = () => fetch('/api/autocop/ia', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({
    ia_actif: document.getElementById('ia-actif').checked,
    seuil_ia: Number(document.getElementById('ia-seuil').value),
    achat_auto_pepite_100: document.getElementById('ia-achat').checked,
    timeout_ia: Number(document.getElementById('ia-timeout').value)
  })});
})();
