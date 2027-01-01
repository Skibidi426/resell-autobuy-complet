/* Réglages avancés (pilote, budget, Leboncoin, Discord), ajoutés au formulaire du cockpit.
   app.js appelle remplir() à la lecture et changements() à l'enregistrement : une seule
   requête, et seuls les champs modifiés partent. */
(function () {
  'use strict';
  const form = document.getElementById('crm-reglages-form');
  if (!form || document.getElementById('reg-extra')) return;

  const CHAMPS = [
    { titre: 'Achat', champs: [
      ['reg-pilote', 'pilote_arme', 'case', 'Pilote armé'],
      ['reg-budget', 'budget_jour', 'nombre', 'Budget du jour (€)', { min: 1, max: 10000, step: 0.01 }],
      ['reg-plateformes', 'plateformes_autobuy', 'choix', 'Plateformes autobuy', [['vinted', 'Vinted'], ['aucune', 'Aucune']]],
    ] },
    { titre: 'Leboncoin (détection, achat manuel)', champs: [
      ['reg-lbc', 'leboncoin_actif', 'case', 'Détection active'],
      ['reg-lbc-cadence', 'leboncoin_intervalle_s', 'nombre', 'Cadence (s)', { min: 60, max: 600 }],
      ['reg-lbc-cycle', 'leboncoin_recherches_par_cycle', 'nombre', 'Recherches par cycle (0 = toutes)', { min: 0, max: 12 }],
      ['reg-lbc-sonde', 'leboncoin_sonde_restreint_s', 'nombre', 'Sonde si accès restreint (s)', { min: 1800, max: 86400 }],
      ['reg-lbc-lent-min', 'leboncoin_lent_min_s', 'nombre', 'Mode lent, minimum (s)', { min: 180, max: 3600 }],
      ['reg-lbc-lent-max', 'leboncoin_lent_max_s', 'nombre', 'Mode lent, maximum (s)', { min: 180, max: 3600 }],
    ] },
    { titre: 'Discord', champs: [
      ['reg-canal', 'canal_discord', 'texte', 'Salon privé des annonces Vinted (nom, vide = MP seul)', { maxLength: 80 }],
      ['reg-antispam', 'antispam_max_par_minute', 'nombre', 'Messages par minute', { min: 0, max: 60 }],
    ] },
  ];
  const TOUS = CHAMPS.flatMap(g => g.champs);
  const el = (tag, props, ...enfants) => { const e = Object.assign(document.createElement(tag), props); e.append(...enfants); return e; };

  function champ([id, , genre, nom, option]) {
    if (genre === 'case') return el('label', { className: 'check' }, el('input', { type: 'checkbox', id }), ' ' + nom);
    const saisie = genre === 'choix'
      ? el('select', { id }, ...option.map(([value, textContent]) => el('option', { value, textContent })))
      : el('input', { id, type: genre === 'nombre' ? 'number' : 'text' });
    if (genre !== 'choix') for (const k in option) saisie[k] = String(option[k]);
    return el('label', { className: 'field' }, el('span', { textContent: nom }), saisie);
  }

  const box = el('details', { id: 'reg-extra', className: 'reg-extra' },
    el('summary', { textContent: 'Réglages avancés' }),
    ...CHAMPS.map(g => el('fieldset', { className: 'reg-groupe' }, el('legend', { textContent: g.titre }), ...g.champs.map(champ))));
  form.insertBefore(box, form.querySelector('.reg-actions'));
  // Un champ refusé dans un bloc replié serait invisible : on l'ouvre.
  box.addEventListener('invalid', () => { box.open = true; }, true);

  const lire = ([id, , genre]) => {
    const e = document.getElementById(id);
    if (genre === 'case') return e.checked;
    return genre === 'nombre' ? (e.value === '' ? null : Number(e.value)) : e.value.trim();
  };
  let connus = null;
  window.ReglagesExtra = {
    arme: () => document.getElementById('reg-pilote').checked,
    remplir(r) {
      for (const [id, cle, genre] of TOUS) {
        const e = document.getElementById(id), v = r[cle];
        if (v === undefined || v === null) continue;
        if (genre === 'case') e.checked = !!v; else e.value = String(v);
        if (genre === 'nombre') e.required = true; // vidé : signalé, pas ignoré en silence
      }
      connus = new Map(TOUS.map(c => [c[1], lire(c)]));
    },
    changements() {
      const body = {};
      if (!connus) return body; // jamais chargés : ne rien écraser
      for (const c of TOUS) {
        const v = lire(c);
        if (v !== null && v !== connus.get(c[1])) body[c[1]] = v;
      }
      return body;
    },
  };
})();
