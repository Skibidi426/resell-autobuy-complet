/* Rentabilité iPhone et verdict IA, dans la vue Règles.
   Aucune donnée en innerHTML : tout passe par textContent / createElement. */
(function () {
  'use strict';
  const vue = document.getElementById('view-regles');
  if (!vue || document.getElementById('rentabilite-panel')) return;

  const $ = id => document.getElementById(id);
  const el = (tag, props, ...enfants) => {
    const { attrs, dataset, ...reste } = props || {};
    const e = Object.assign(document.createElement(tag), reste);
    for (const k in attrs) e.setAttribute(k, attrs[k]);
    Object.assign(e.dataset, dataset);
    e.append(...enfants.filter(x => x !== null && x !== undefined));
    return e;
  };
  const euros = new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'EUR' });
  const eur = v => (v === null || v === undefined ? '—' : euros.format(v));
  const dateFr = ts => new Date(ts * 1000).toLocaleString('fr-FR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
  const vide = texte => el('p', { className: 'empty', textContent: texte });

  async function appel(chemin, body) {
    const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
    const r = await fetch('/api/autocop/' + chemin, opt);
    const x = await r.json().catch(() => ({}));
    if (!r.ok) throw Error(x.error || 'Service indisponible');
    return x;
  }
  function dire(sortie, texte, ton) { sortie.textContent = texte; sortie.className = ton || ''; }
  async function avecBouton(bouton, sortie, attente, action) {
    bouton.disabled = true; dire(sortie, attente);
    try { dire(sortie, await action() || '', 'ok'); }
    catch (err) { dire(sortie, err.message || 'Service indisponible', 'bad'); }
    finally { bouton.disabled = false; }
  }
  const carte = (titre, sousTitre, ...corps) => el('div', { className: 'card' },
    el('div', { className: 'card-head' }, el('div', { className: 'card-title' }, el('h2', { textContent: titre }), sousTitre ? el('span', { className: 'muted', textContent: sousTitre }) : null)), ...corps);
  const champ = (nom, saisie, large) => el('label', { className: 'field' + (large ? ' span-3' : '') }, el('span', { textContent: nom }), saisie);
  const nombre = (dataset, valeur, nom) => el('input', { type: 'number', min: '0', step: 'any', value: valeur ?? '', dataset, attrs: nom ? { 'aria-label': nom } : {} });
  const nombreOuFixe = (fixe, dataset, v, nom) => Object.assign(nombre(dataset, v, nom), fixe ? { disabled: true, title: 'Prix de la calibration, le même partout' } : {});
  const tableau = (titres, lignes) => el('div', { className: 'table-wrap' }, el('table', { className: 'table' },
    el('thead', {}, el('tr', {}, ...titres.map(t => el('th', { textContent: t, attrs: { scope: 'col' } })))), el('tbody', {}, ...lignes)));

  /* ---------- Seuils, prix de revente et coût des pièces ---------- */
  const SEUILS = [
    ['profit_min', 'Profit minimum (€)'], ['roi_min', 'ROI minimum (%)', true], ['reserve', 'Réserve (€)'],
    ['frais_protection_pct', 'Protection acheteur (%)'], ['frais_protection_fixe', 'Protection fixe (€)'], ['frais_port', 'Port (€)'],
    ['charges_pct', 'Charges (%)'], ['charges_fixe', 'Charges fixes (€)'], ['taille_lot', 'Pièces par lot'],
    ['fraction_prix_suspect', 'Prix suspect sous (part de la revente)'], ['seuil_notification_score', 'Score minimum pour notifier'],
  ];
  const FACULTATIFS = new Set(['roi_min']);
  const tri = (a, b) => {
    const [ma, ga = ''] = a.split('|'), [mb, gb = ''] = b.split('|');
    return ma.localeCompare(mb, 'fr', { numeric: true }) || ga.localeCompare(gb, 'fr', { numeric: true });
  };

  const seuils = el('div', { className: 'form-grid three', id: 'rent-champs' });
  const prix = el('div', { id: 'rent-revente', className: 'grid-2' });
  const msg = el('output', { id: 'rent-msg', attrs: { 'aria-live': 'polite' } });
  const save = el('button', { type: 'submit', className: 'btn primary', id: 'rent-save', textContent: 'Enregistrer la rentabilité', disabled: true });
  const form = el('form', { id: 'rent-form', className: 'col' },
    carte('Seuils et frais', 'appliqués à chaque annonce iPhone', seuils), prix, el('div', { className: 'actions rent-actions' }, save, msg));

  function rendre(d) {
    seuils.replaceChildren(
      ...SEUILS.map(([k, nom]) => { const i = nombre({ k }, d[k]); i.required = !FACULTATIFS.has(k); return champ(nom, i); }),
      champ('Qualité minimale des pièces', el('input', { type: 'text', maxLength: 40, value: d.qualite_piece_min ?? '', dataset: { texte: 'qualite_piece_min' } })),
      el('label', { className: 'check span-3' }, el('input', { type: 'checkbox', id: 'rent-frais', checked: !!d.frais_actifs }), ' Compter les frais Vinted (protection et port)'));
    const calibre = new Set(d.modeles_calibres || []);
    const modele = nom => el('th', { textContent: nom, attrs: { scope: 'row' } });
    prix.replaceChildren(
      el('div', { className: 'card flush' }, el('div', { className: 'card-head pad' }, el('div', { className: 'card-title' }, el('h2', { textContent: 'Prix de revente' }), el('span', { className: 'muted', textContent: 'grisé = fixé par la calibration' }))),
        tableau(['Modèle', 'Capacité', 'Revente (€)'], Object.keys(d.revente).sort(tri).map(cle => {
          const [nom, go] = cle.split('|');
          return el('tr', {}, modele(nom), el('td', { className: 'dim', textContent: go ? go + ' Go' : '—' }), el('td', {}, nombreOuFixe(calibre.has(nom), { rev: cle }, d.revente[cle], `Revente ${nom} ${go || ''} Go`)));
        }))),
      el('div', { className: 'card flush' }, el('div', { className: 'card-head pad' }, el('div', { className: 'card-title' }, el('h2', { textContent: 'Coût des pièces' }), el('span', { className: 'muted', textContent: 'grisé = fixé par la calibration' }))),
        tableau(['Modèle', 'Écran (€)', 'Batterie (€)'], Object.keys(d.pieces).sort(tri).map(m => el('tr', {}, modele(m),
          ...[['ecran', 'Écran'], ['batterie', 'Batterie']].map(([p, nom]) => el('td', {}, nombreOuFixe(calibre.has(m), { piece: m + '|' + p }, d.pieces[m][p], `${nom} ${m}`))))))));
    save.disabled = false;
  }
  const valeur = i => (i.value.trim() === '' ? null : Number(i.value));
  form.addEventListener('submit', ev => {
    ev.preventDefault();
    const body = { revente: {}, pieces: {}, frais_actifs: $('rent-frais').checked };
    form.querySelectorAll('[data-k]').forEach(i => { body[i.dataset.k] = valeur(i); });
    form.querySelectorAll('[data-texte]').forEach(i => { body[i.dataset.texte] = i.value.trim(); });
    form.querySelectorAll('[data-rev]:enabled').forEach(i => { body.revente[i.dataset.rev] = valeur(i); });
    form.querySelectorAll('[data-piece]:enabled').forEach(i => { const [m, p] = i.dataset.piece.split('|'); (body.pieces[m] ??= {})[p] = valeur(i); });
    avecBouton(save, msg, 'Enregistrement…', async () => { rendre(await appel('rentabilite', body)); chargerHistorique(); return 'Rentabilité enregistrée'; });
  });

  /* ---------- Simulateur ---------- */
  const STATUTS = { confirmee: ['Bonne affaire', 'ok'], revue: ['À vérifier', 'warn'], rejet: ['Écartée', 'bad'] };
  const simOut = el('div', { id: 'rent-sim-out', className: 'sim-out', attrs: { 'aria-live': 'polite' } });
  const simMsg = el('output', {});
  const simBtn = el('button', { type: 'submit', className: 'btn primary', id: 'rent-sim', textContent: 'Calculer la marge' });
  const simPrix = Object.assign(nombre({}, ''), { id: 'rent-sim-prix', required: true, placeholder: '90' });
  const sim = el('form', {}, el('div', { className: 'form-grid three' },
    champ('Titre', el('input', { id: 'rent-sim-titre', maxLength: 250, required: true, placeholder: 'iPhone 13 128 Go' }), true),
    champ('Description', el('textarea', { id: 'rent-sim-desc', maxLength: 5000, rows: 3, placeholder: 'Écran cassé, batterie 91 %, Face ID OK' }), true),
    champ('Prix (€)', simPrix)), el('div', { className: 'actions' }, simBtn, simMsg), simOut);
  sim.addEventListener('submit', ev => {
    ev.preventDefault();
    avecBouton(simBtn, simMsg, 'Calcul…', async () => {
      simOut.replaceChildren();
      const d = await appel('rentabilite/simuler', { titre: $('rent-sim-titre').value, description: $('rent-sim-desc').value, prix: Number(simPrix.value) });
      const [nom, ton] = STATUTS[d.statut] || [d.statut || 'Inconnu', 'neutral'];
      const lignes = [['Modèle', [d.modele, d.stockage_go ? d.stockage_go + ' Go' : ''].filter(Boolean).join(' · ') || '—'], ['Revente estimée', eur(d.revente)]];
      if (d.profit !== null && d.profit !== undefined) lignes.push(['Réparations', eur(d.reparations)], ['Frais et charges', eur((d.frais || 0) + (d.charges || 0))],
        ['Profit net', eur(d.profit)], ['ROI', d.roi === null ? '—' : String(d.roi).replace('.', ',') + ' %'], ['Prix d’achat maximum', eur(d.prix_max)]);
      simOut.replaceChildren(
        el('p', { className: 'rent-verdict' }, el('span', { className: 'badge ' + ton, textContent: nom }), ' ', [...(d.motifs || []), ...(d.risques || [])].join(' · ')),
        el('dl', { className: 'rent-chiffres' }, ...lignes.map(([k, v]) => el('div', {}, el('dt', { textContent: k }), el('dd', { textContent: v })))));
    });
  });

  /* ---------- Historique ---------- */
  const NOMS = Object.fromEntries(SEUILS.map(([k, nom]) => [k, nom]));
  Object.assign(NOMS, { frais_actifs: 'Frais Vinted comptés', seuil_pepite: 'Seuil pépite (€)', seuil_batterie_pct: 'Seuil batterie (%)', modeles_suivis: 'Modèles suivis', recherches_iphone: 'Recherches iPhone' });
  const PIECES = { ecran: 'écran', batterie: 'batterie', face_id: 'Face ID', camera: 'caméra', vitre_arriere: 'vitre arrière', chassis: 'châssis', port_charge: 'port de charge' };
  function libelle(c) {
    if (c.startsWith('revente.')) { const [m, go] = c.slice(8).split('|'); return `Revente ${m}${go ? ' ' + go + ' Go' : ''}`; }
    if (c.startsWith('pieces.')) { const i = c.lastIndexOf('.'), p = c.slice(i + 1); return `${c.slice(7, i)}, ${PIECES[p] || p}`; }
    return NOMS[c] || c;
  }
  const texte = v => (v === null || v === undefined ? '—' : typeof v === 'boolean' ? (v ? 'oui' : 'non') : typeof v === 'object' ? 'liste modifiée' : String(v).replace('.', ','));
  const hist = el('div', { id: 'rent-hist' }, vide('Lecture de l’historique…'));
  async function chargerHistorique() {
    try {
      const lignes = ((await appel('rentabilite/historique')).historique || []).slice().reverse()
        .flatMap(h => (h.changements || []).map(c => [dateFr(h.ts), libelle(String(c.champ)), texte(c.avant), texte(c.apres)])).slice(0, 30);
      hist.replaceChildren(lignes.length
        ? tableau(['Date', 'Réglage', 'Avant', 'Après'], lignes.map(l => el('tr', {}, ...l.map((t, i) => el('td', { className: i ? '' : 'dim', textContent: t })))))
        : vide('Aucune modification pour l’instant.'));
    } catch { hist.replaceChildren(vide('Historique indisponible. Recharge la page pour réessayer.')); }
  }

  /* ---------- Verdict IA ---------- */
  const iaMsg = el('output', { attrs: { 'aria-live': 'polite' } });
  const iaSave = el('button', { type: 'submit', className: 'btn primary', id: 'ia-save', textContent: 'Enregistrer', disabled: true });
  const iaJournal = el('div', { id: 'ia-journal' }, vide('Lecture des verdicts…'));
  const iaForm = el('form', {}, el('div', { className: 'form-grid' },
    el('label', { className: 'check' }, el('input', { type: 'checkbox', id: 'ia-actif' }), ' Activer le verdict IA'),
    el('label', { className: 'check' }, el('input', { type: 'checkbox', id: 'ia-achat' }), ' Achat auto sur pépite 100 %'),
    champ('Profit minimum pour demander l’avis (€)', el('input', { id: 'ia-seuil', type: 'number', min: '0', step: 'any', required: true })),
    champ('Délai maximum (s)', el('input', { id: 'ia-timeout', type: 'number', min: '5', step: '1', required: true }))),
  el('div', { className: 'actions' }, iaSave, iaMsg));
  const TONS = { 'pépite 100%': 'ok', 'pépite': 'ok', moyen: 'warn', 'achète pas': 'bad' };
  function remplirIa(c) {
    $('ia-actif').checked = !!c.ia_actif; $('ia-achat').checked = !!c.achat_auto_pepite_100;
    $('ia-seuil').value = c.seuil_ia; $('ia-timeout').value = c.timeout_ia; iaSave.disabled = false;
  }
  async function chargerIa() {
    try {
      const c = await appel('ia');
      remplirIa(c);
      const verdicts = (c.journal || []).slice(0, 20).map(v => el('li', {}, el('span', { className: 'badge ' + (TONS[v.grade] || 'neutral'), textContent: v.grade || 'erreur' }), ' ', v.justification || v.erreur || 'sans explication'));
      iaJournal.replaceChildren(...[c.quota_bloque ? el('p', { className: 'muted', textContent: 'Quota de l’IA atteint : les verdicts sont reportés.' }) : null,
        verdicts.length ? el('ul', { className: 'rent-verdicts' }, ...verdicts) : vide('Aucun verdict pour l’instant.')].filter(Boolean));
    } catch { iaJournal.replaceChildren(vide('Verdicts indisponibles. Recharge la page pour réessayer.')); }
  }
  iaForm.addEventListener('submit', ev => {
    ev.preventDefault();
    avecBouton(iaSave, iaMsg, 'Enregistrement…', async () => {
      remplirIa(await appel('ia', { ia_actif: $('ia-actif').checked, seuil_ia: Number($('ia-seuil').value), achat_auto_pepite_100: $('ia-achat').checked, timeout_ia: Number($('ia-timeout').value) }));
      return 'Réglages IA enregistrés';
    });
  });

  vue.append(el('section', { id: 'rentabilite-panel', className: 'col' },
    el('h3', { className: 'section-title', textContent: 'Rentabilité iPhone' }),
    form,
    el('div', { className: 'grid-2' }, carte('Marge avant achat', 'avec les seuils enregistrés', sim),
      Object.assign(carte('Verdict IA', 'pour les annonces iPhone à vérifier', iaForm, iaJournal), { id: 'ia-panel' })),
    carte('Historique des prix', 'derniers changements', hist)));

  // Chargé à la première ouverture de la vue : le cockpit n'attend plus ces données.
  let charge = false;
  async function charger() {
    if (charge || vue.hidden) return;
    charge = true;
    chargerHistorique(); chargerIa();
    try { rendre(await appel('rentabilite')); dire(msg, ''); }
    catch (err) { charge = false; dire(msg, 'Rentabilité indisponible : ' + err.message, 'bad'); }
  }
  new MutationObserver(charger).observe(vue, { attributes: true, attributeFilter: ['hidden'] });
  charger();
})();
