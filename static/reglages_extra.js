(function () {
  const form = document.getElementById('crm-reglages-form');
  if (!form || document.getElementById('reg-extra')) return;
  const box = document.createElement('div');
  box.id = 'reg-extra';
  box.innerHTML = '<label class="check"><input type="checkbox" id="reg-pilote"> Pilote armé</label>' +
    '<label class="check"><input type="checkbox" id="reg-lbc"> Leboncoin actif (détection)</label>' +
    '<label class="field"><span>Budget du jour (€)</span><input id="reg-budget" type="number" min="1" step="0.01"></label>' +
    '<label class="field"><span>Cadence Leboncoin (s)</span><input id="reg-lbc-cadence" type="number" min="60" max="600"></label>' +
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
      plateformes_autobuy: document.getElementById('reg-plateformes').value,
      canal_discord: document.getElementById('reg-canal').value,
      antispam_max_par_minute: Number(document.getElementById('reg-antispam').value || 5)
    };
    setTimeout(() => {
      fetch('/api/crm/reglages', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)}).catch(() => {});
    }, 300);
  });
})();
