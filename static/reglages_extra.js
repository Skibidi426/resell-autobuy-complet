(function () {
  const form = document.getElementById('crm-reglages-form');
  if (!form || document.getElementById('reg-extra')) return;
  const box = document.createElement('div');
  box.id = 'reg-extra';
  box.innerHTML = '<label class="check"><input type="checkbox" id="reg-pilote"> Pilote armé</label>' +
    '<label class="check"><input type="checkbox" id="reg-lbc"> Leboncoin actif (détection)</label>' +
    '<label class="field"><span>Budget du jour (€)</span><input id="reg-budget" type="number" min="1" step="0.01"></label>' +
    '<label class="field"><span>Cadence Leboncoin (s)</span><input id="reg-lbc-cadence" type="number" min="60" max="600"></label>' +
    '<label class="field"><span>Sonde Leboncoin si accès restreint (s)</span><input id="reg-lbc-sonde" type="number" min="1800" max="86400"></label>' +
    '<label class="field"><span>Mode lent Leboncoin min (s)</span><input id="reg-lbc-lent-min" type="number" min="180" max="3600"></label>' +
    '<label class="field"><span>Mode lent Leboncoin max (s)</span><input id="reg-lbc-lent-max" type="number" min="180" max="3600"></label>' +
    '<label class="field"><span>Recherches Leboncoin par cycle (0 = tous)</span><input id="reg-lbc-cycle" type="number" min="0" max="12"></label>' +
    '<label class="field"><span>Plateformes autobuy</span><select id="reg-plateformes"><option value="vinted">Vinted</option><option value="aucune">Aucune</option></select></label>' +
    '<label class="field"><span>Canal Discord</span><input id="reg-canal" maxlength="80"></label>' +
    '<label class="field"><span>Anti-spam (messages / minute)</span><input id="reg-antispam" type="number" min="0" max="60"></label>';
  form.insertBefore(box, form.querySelector('.reg-actions'));
  form.addEventListener('submit', () => {
    const body = {
      pilote_arme: document.getElementById('reg-pilote').checked,
      leboncoin_actif: document.getElementById('reg-lbc').checked,
      budget_jour: document.getElementById('reg-budget').value,
      leboncoin_intervalle_s: Number(document.getElementById('reg-lbc-cadence').value || 90),
      leboncoin_sonde_restreint_s: Number(document.getElementById('reg-lbc-sonde').value || 7200),
      leboncoin_lent_min_s: Number(document.getElementById('reg-lbc-lent-min').value || 180),
      leboncoin_lent_max_s: Number(document.getElementById('reg-lbc-lent-max').value || 300),
      leboncoin_recherches_par_cycle: Number(document.getElementById('reg-lbc-cycle').value || 0),
      plateformes_autobuy: document.getElementById('reg-plateformes').value,
      canal_discord: document.getElementById('reg-canal').value,
      antispam_max_par_minute: Number(document.getElementById('reg-antispam').value || 5)
    };
    setTimeout(() => {
      fetch('/api/crm/reglages', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)}).catch(() => {});
    }, 300);
  });
  const remplir = () => fetch('/api/crm/reglages').then(r => r.json()).then(r => {
    const pose = (id, v) => { const e = document.getElementById(id); if (e && v !== undefined && v !== null) e.value = String(v); };
    pose('reg-lbc-sonde', r.leboncoin_sonde_restreint_s);
    pose('reg-lbc-lent-min', r.leboncoin_lent_min_s);
    pose('reg-lbc-lent-max', r.leboncoin_lent_max_s);
    pose('reg-lbc-cycle', r.leboncoin_recherches_par_cycle);
  }).catch(() => {});
  remplir();
  form.addEventListener('submit', () => setTimeout(remplir, 1200));
})();
