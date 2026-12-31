/* Veille Leboncoin & Import ChatGPT Plus — CSP stricte offline, zero innerHTML */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  let promptCache = null;

  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v === null || v === undefined || v === false) continue;
        if (k === 'text') node.textContent = String(v);
        else if (k === 'class') node.className = String(v);
        else node.setAttribute(k, String(v));
      }
    }
    for (const c of children) {
      if (c === null || c === undefined || c === false) continue;
      node.append(typeof c === 'string' ? document.createTextNode(c) : c);
    }
    return node;
  }

  function urlSure(raw) {
    try {
      const u = new URL(String(raw || '').trim());
      return u.protocol === 'https:' ? u.href : '';
    } catch {
      return '';
    }
  }

  function formaterDate(ts) {
    if (!ts || !isFinite(Number(ts))) return 'Aucun passage';
    const d = new Date(Number(ts) * 1000);
    if (isNaN(d.getTime())) return 'Aucun passage';
    return d.toLocaleString('fr-FR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
  }

  function libelleCollecteur(data) {
    if (!data || typeof data !== 'object') return { texte: 'Indisponible', cls: 'neutral' };
    const direct = data.collecteur_direct;
    const inbox = data.inbox || {};
    if (inbox.captcha_ouvert) return { texte: 'Captcha', cls: 'warn' };
    if (direct && typeof direct === 'object') {
      const st = String(direct.statut || '').toLowerCase();
      if (st.includes('captcha') || st.includes('restreint')) return { texte: 'Captcha / Sonde 2 h', cls: 'warn' };
      if (st.includes('sonde')) return { texte: 'Sonde 2 h', cls: 'warn' };
      if (st.includes('pause') || st.includes('inactif') || st.includes('coupe')) return { texte: 'En pause', cls: 'neutral' };
      if (st.includes('actif') || st === 'ok') return { texte: 'Actif', cls: 'ok' };
      if (direct.statut) return { texte: String(direct.statut), cls: 'info' };
    }
    if (data.leboncoin_actif === true) return { texte: 'Actif', cls: 'ok' };
    return { texte: 'En pause', cls: 'neutral' };
  }

  function setFeedback(msg, cls) {
    const fb = $('lbc-feedback');
    if (!fb) return;
    fb.textContent = msg || '';
    fb.className = 'lbc-feedback' + (cls ? ' ' + cls : ' muted');
  }

  function rendreStatut(data) {
    const grid = $('lbc-statut-grid');
    const badge = $('lbc-panel-badge');
    if (!grid) return;

    const col = libelleCollecteur(data);
    if (badge) {
      badge.textContent = 'Leboncoin · ' + col.texte + ' · Manuel';
      badge.className = 'badge ' + col.cls;
    }

    const inbox = (data && data.inbox) || {};
    const suivies = Number(inbox.total_suivies ?? inbox.en_attente ?? 0);
    const dispos = inbox.disponibles !== undefined ? Number(inbox.disponibles) : null;
    const suiviesTxt = dispos !== null ? (suivies + ' (' + dispos + ' dispo)') : String(suivies);
    const passageTxt = formaterDate(inbox.dernier_passage_ts);

    grid.replaceChildren(
      el('div', { class: 'lbc-stat-box' },
        el('span', { class: 'muted', text: 'Collecteur direct' }),
        el('strong', { text: col.texte })
      ),
      el('div', { class: 'lbc-stat-box' },
        el('span', { class: 'muted', text: 'Annonces suivies (inbox)' }),
        el('strong', { text: suiviesTxt })
      ),
      el('div', { class: 'lbc-stat-box' },
        el('span', { class: 'muted', text: 'Dernier passage' }),
        el('strong', { text: passageTxt })
      )
    );
  }

  async function chargerStatut() {
    const btn = $('lbc-panel-refresh');
    if (btn) btn.disabled = true;
    try {
      const rep = await fetch('/api/leboncoin/statut', { headers: { Accept: 'application/json' } });
      if (!rep.ok) throw new Error('HTTP ' + rep.status);
      const data = await rep.json();
      rendreStatut(data);
    } catch {
      rendreStatut(null);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function chargerPrompt() {
    if (promptCache) return promptCache;
    const rep = await fetch('/api/leboncoin/prompt', { headers: { Accept: 'application/json' } });
    if (!rep.ok) throw new Error('HTTP ' + rep.status);
    promptCache = await rep.json();
    return promptCache;
  }

  function copierTexte(texte) {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      return navigator.clipboard.writeText(texte);
    }
    const ta = document.createElement('textarea');
    ta.value = texte;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.append(ta);
    ta.select();
    const ok = document.execCommand('copy');
    ta.remove();
    return ok ? Promise.resolve() : Promise.reject(new Error('copy_failed'));
  }

  function rendreResultatImport(bilan) {
    const box = $('lbc-import-resultat');
    if (!box) return;
    box.hidden = false;

    const kpis = el('div', { class: 'lbc-import-kpis' },
      el('span', { class: 'badge info', text: 'Nouvelles : ' + (bilan.nouvelles ?? 0) }),
      el('span', { class: 'badge info', text: 'Baisses : ' + (bilan.baisses ?? 0) }),
      el('span', { class: 'badge ok', text: 'Rentables : ' + (bilan.rentables ?? 0) }),
      el('span', { class: 'badge ' + ((bilan.rejets ?? 0) > 0 ? 'warn' : 'neutral'), text: 'Rejets : ' + (bilan.rejets ?? 0) })
    );

    const enfants = [kpis];
    const details = Array.isArray(bilan.details) ? bilan.details : [];
    if (details.length) {
      const liste = el('div', { class: 'lbc-result-list' });
      for (const item of details) {
        const href = urlSure(item.url);
        const titreNode = href
          ? el('a', { href, target: '_blank', rel: 'noopener noreferrer', class: 'lbc-result-link', text: item.titre || href })
          : el('span', { class: 'lbc-result-link', text: item.titre || 'Annonce Leboncoin' });
        const prixTxt = typeof item.prix_eur === 'number' ? (item.prix_eur.toFixed(0) + ' €') : '—';
        const margeTxt = typeof item.marge_nette === 'number' ? ('Marge ' + item.marge_nette.toFixed(0) + ' €') : 'Marge n/c';
        const statut = String(item.statut || 'inconnu');
        const cls = item.pepite || statut === 'confirmee' ? 'ok' : (statut === 'rejet' ? 'bad' : 'neutral');

        liste.append(
          el('div', { class: 'lbc-result-row' },
            el('div', { class: 'lbc-result-main' },
              titreNode,
              el('span', { class: 'muted', text: prixTxt + ' · ' + margeTxt })
            ),
            el('span', { class: 'badge ' + cls, text: item.pepite ? 'Pépite' : statut })
          )
        );
      }
      enfants.push(liste);
    }

    const erreurs = Array.isArray(bilan.erreurs) ? bilan.erreurs : [];
    if (erreurs.length) {
      const errBox = el('div', { class: 'lbc-result-errors muted' });
      errBox.textContent = 'Rejets : ' + erreurs.slice(0, 5).map((e) => e.raison || 'invalide').join(' · ');
      enfants.push(errBox);
    }

    box.replaceChildren(...enfants);
  }

  async function lancerImport() {
    const ta = $('lbc-import-texte');
    const btn = $('lbc-import-go');
    if (!ta || !btn) return;
    const texte = ta.value.trim();
    if (!texte) {
      setFeedback('Colle d’abord la réponse JSON ou Markdown de ChatGPT.', 'bad');
      return;
    }
    const resBox = $('lbc-import-resultat');
    if (resBox) {
      resBox.hidden = true;
      resBox.replaceChildren();
    }
    btn.disabled = true;
    setFeedback('Import et scoring en cours…', 'muted');
    try {
      const rep = await fetch('/api/leboncoin/import', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ texte }),
      });
      let data;
      try {
        data = await rep.json();
      } catch {
        setFeedback('Réponse invalide du CRM (HTTP ' + rep.status + ').', 'bad');
        return;
      }
      if (!rep.ok || !data || typeof data !== 'object') {
        setFeedback((data && data.error) || ('Erreur import (HTTP ' + rep.status + ')'), 'bad');
        return;
      }
      rendreResultatImport(data);
      setFeedback('Import terminé ✓ (achat manuel uniquement)', 'ok');
      chargerStatut();
    } catch {
      setFeedback('Impossible de contacter le CRM pour l’import.', 'bad');
    } finally {
      btn.disabled = false;
    }
  }

  function init() {
    if (!$('lbc-veille-panel')) return;
    chargerStatut();

    const refreshBtn = $('lbc-panel-refresh');
    if (refreshBtn) {
      refreshBtn.addEventListener('click', (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        chargerStatut();
      });
    }

    const importBtn = $('lbc-import-go');
    if (importBtn) importBtn.addEventListener('click', lancerImport);

    const copyTaskBtn = $('lbc-prompt-task-copy');
    if (copyTaskBtn) {
      copyTaskBtn.addEventListener('click', async () => {
        copyTaskBtn.disabled = true;
        try {
          const data = await chargerPrompt();
          const promptTxt = String((data && (data.prompt_tache_planifiee || data.prompt)) || '').trim();
          if (!promptTxt) throw new Error('prompt_vide');
          await copierTexte(promptTxt);
          setFeedback('Prompt Tâche planifiée copié ✓ (colle-le dans ChatGPT Plus → Tâches planifiées)', 'ok');
          const orig = copyTaskBtn.textContent;
          copyTaskBtn.textContent = 'Prompt tâche copié ✓';
          setTimeout(() => { copyTaskBtn.textContent = orig; }, 2200);
        } catch {
          setFeedback('Impossible de copier le prompt de tâche planifiée.', 'bad');
        } finally {
          copyTaskBtn.disabled = false;
        }
      });
    }

    const copyBtn = $('lbc-prompt-copy');
    if (copyBtn) {
      copyBtn.addEventListener('click', async () => {
        copyBtn.disabled = true;
        try {
          const data = await chargerPrompt();
          const promptTxt = String((data && data.prompt) || '').trim();
          if (!promptTxt) throw new Error('prompt_vide');
          await copierTexte(promptTxt);
          setFeedback('Prompt copié ✓', 'ok');
          const orig = copyBtn.textContent;
          copyBtn.textContent = 'Prompt copié ✓';
          setTimeout(() => { copyBtn.textContent = orig; }, 2200);
        } catch {
          setFeedback('Impossible de copier le prompt.', 'bad');
        } finally {
          copyBtn.disabled = false;
        }
      });
    }

    const toggleBtn = $('lbc-prompt-toggle');
    const preview = $('lbc-prompt-preview');
    if (toggleBtn && preview) {
      toggleBtn.addEventListener('click', async () => {
        const ouvrir = preview.hidden;
        if (ouvrir && !preview.textContent) {
          try {
            const data = await chargerPrompt();
            preview.textContent = String(data.prompt || '');
          } catch {
            setFeedback('Impossible de charger l’aperçu du prompt.', 'bad');
            return;
          }
        }
        preview.hidden = !ouvrir;
        toggleBtn.setAttribute('aria-expanded', String(ouvrir));
        toggleBtn.textContent = ouvrir ? 'Masquer l’aperçu' : 'Aperçu du prompt';
      });
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
