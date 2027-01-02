/* Resell CRM · application du tableau local.
   Tout est branché sur les routes du serveur (assistant_ram.py / serveur_crm.py).
   Aucun innerHTML sur des données : tout passe par textContent / createElement. */
(function () {
'use strict';

/* =====================================================================
   Outils
   ===================================================================== */
const $ = id => document.getElementById(id);
const NS = 'http://www.w3.org/2000/svg';
const C = window.Charts;
const STATUTS = ['achete', 'en_transit', 'recu', 'en_reparation', 'en_vente', 'vendu', 'annule'];
const STATUT_LABEL = { achete: 'Acheté', en_transit: 'En transit', recu: 'Reçu', en_reparation: 'En réparation', en_vente: 'En vente', vendu: 'Vendu', annule: 'Annulé' };
const STATUT_TONE = { achete: 'info', en_transit: 'neutral', recu: 'neutral', en_reparation: 'warn', en_vente: 'accent', vendu: 'ok', annule: 'bad' };
const ETAPES = [['achete', 'Acheté'], ['en_transit', 'En transit'], ['a_reparer', 'Reçu · à réparer'], ['pret_studio', 'Prêt studio'], ['en_ligne', 'En ligne'], ['vendu', 'Vendu']];
const DEFAUTS = [['ecran_casse', 'Écran cassé'], ['batterie_faible', 'Batterie faible'], ['dos_casse', 'Dos cassé'], ['connecteur_charge', 'Connecteur charge'], ['camera_hs', 'Caméra HS'], ['face_id_hs', 'Face ID HS'], ['micro_hp_hs', 'Micro / HP HS'], ['ecran_non_officiel', 'Écran non officiel'], ['cosmetique', 'Cosmétique'], ['pour_pieces', 'Pour pièces']];
const PIECES = [['ecran', 'Écran'], ['batterie', 'Batterie'], ['vitre_arriere', 'Vitre arr.'], ['connecteur_charge', 'Connecteur'], ['camera', 'Caméra']];

const nf = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 });
const eurFmt = new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'EUR' });
const euro = n => eurFmt.format((Number(n) || 0) / 100);
const eur = n => (n === null || n === undefined || n === '' || isNaN(Number(n))) ? '—' : eurFmt.format(Number(n));
const signe = cts => (cts > 0 ? '+' : '') + euro(cts);
const signeE = e => (e > 0 ? '+' : '') + eur(e);
const pct = n => (n === null || n === undefined || isNaN(Number(n))) ? '—' : nf.format(Number(n)) + ' %';
const ms = n => (n === null || n === undefined || isNaN(Number(n))) ? '—' : (Number(n) >= 1000 ? nf.format(Number(n) / 1000) + ' s' : Math.round(Number(n)) + ' ms');
const num = n => (n === null || n === undefined) ? '—' : nf.format(Number(n) || 0);
const tone = v => v > 0 ? 'pos' : v < 0 ? 'neg' : '';
const heureDecimale = v => { const m = Math.round(Number(v) * 60) % 1440; return Math.floor(m / 60) + ' h ' + String(m % 60).padStart(2, '0'); };
const sansAccent = s => String(s || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();

function duree(s) {
  s = Math.max(0, Math.round(Number(s) || 0));
  if (s < 60) return s + ' s';
  if (s < 3600) return Math.floor(s / 60) + ' min ' + String(s % 60).padStart(2, '0');
  if (s < 86400) return Math.floor(s / 3600) + ' h ' + String(Math.floor(s % 3600 / 60)).padStart(2, '0');
  return Math.floor(s / 86400) + ' j ' + Math.floor(s % 86400 / 3600) + ' h';
}
function ilya(ts) {
  if (!ts) return '—';
  const d = Date.now() / 1000 - Number(ts);
  if (d < 5) return "à l'instant";
  if (d < 60) return 'il y a ' + Math.round(d) + ' s';
  if (d < 3600) return 'il y a ' + Math.round(d / 60) + ' min';
  if (d < 86400) return 'il y a ' + Math.round(d / 3600) + ' h';
  return new Date(ts * 1000).toLocaleDateString('fr-FR', { day: '2-digit', month: 'short' });
}
const heure = ts => new Date(Number(ts) * 1000).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
const dateHeure = ts => isNaN(Number(ts)) ? '—' : new Date(Number(ts) * 1000).toLocaleString('fr-FR', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });

/** Construit un élément : h('div', {class, text, on:{click}}, enfants…). */
function h(tag, props, ...kids) {
  const e = document.createElement(tag);
  if (props) for (const k in props) {
    const v = props[k];
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') e.className = v;
    else if (k === 'text') e.textContent = v;
    else if (k === 'on') for (const ev in v) e.addEventListener(ev, v[ev]);
    else if (k === 'dataset') Object.assign(e.dataset, v);
    else if (k === 'style') Object.assign(e.style, v);
    else if (typeof v !== 'string' && k in e) e[k] = v;
    else e.setAttribute(k, v === true ? '' : v);
  }
  for (const c of kids.flat()) if (c !== null && c !== undefined && c !== false) e.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return e;
}
const el = (tag, txt) => h(tag, { text: txt });
function icon(name) {
  const s = document.createElementNS(NS, 'svg'); s.setAttribute('class', 'ico');
  const u = document.createElementNS(NS, 'use'); u.setAttribute('href', '#i-' + name); s.append(u);
  return s;
}
const badge = (txt, t) => h('span', { class: 'badge ' + (t || 'neutral'), text: txt });
function tile(label, value, sub, opts) {
  opts = opts || {};
  const b = h('b', { class: opts.cls || '', text: value });
  const d = h('div', { class: 'kpi' }, h('span', { text: label }), b);
  if (opts.meter !== undefined) {
    const m = h('div', { class: 'meter' + (opts.meter > 0.9 ? ' bad' : opts.meter > 0.7 ? ' warn' : '') }, h('i', { style: { width: Math.min(100, opts.meter * 100).toFixed(1) + '%' } }));
    d.append(m);
  }
  if (sub) d.append(h('small', { text: sub }));
  if (opts.spark) d.append(opts.spark);
  return d;
}
function dl(rows) {
  return h('div', { class: 'dl' }, rows.filter(Boolean).map(([k, v]) => h('div', {}, h('span', {}, k), v instanceof Node ? v : h('b', { text: v }))));
}
function empty(txt) { return h('p', { class: 'empty', text: txt }); }
function emptyRow(tbody, cols, txt) { tbody.replaceChildren(h('tr', {}, h('td', { class: 'empty-row', colspan: String(cols), text: txt }))); }
function urlVinted(u) { return typeof u === 'string' && /^https:\/\/(www\.)?vinted\.fr\//.test(u) ? u : ''; }
function urlLeboncoin(u) { return typeof u === 'string' && /^https:\/\/www\.leboncoin\.fr\/ad\/[a-z0-9_-]+\/[1-9]\d*$/.test(u) ? u : ''; }
function boutonOuvrir(url) {
  const u = urlVinted(url) || urlLeboncoin(url);
  if (!u || S.dry) return null;
  return h('button', { type: 'button', class: 'btn ghost sm icon-only', title: "Ouvrir l'annonce", 'aria-label': "Ouvrir l'annonce", on: { click: () => window.open(u, '_blank', 'noopener,noreferrer') } }, icon('external'));
}
/** Bouton destructif en deux temps (pas de confirm() bloquant). */
function boutonConfirm(label, action) {
  const b = h('button', { type: 'button', class: 'btn ghost sm', title: label }, icon('trash'));
  let arme = 0;
  b.onclick = async () => {
    if (!arme) {
      b.replaceChildren(icon('trash'), 'Confirmer');
      b.classList.add('danger-soft');
      arme = setTimeout(() => { arme = 0; b.replaceChildren(icon('trash')); b.classList.remove('danger-soft'); }, 3000);
      return;
    }
    clearTimeout(arme); arme = 0; b.disabled = true;
    try { await action(); } catch (err) { toast(err.message); b.disabled = false; }
  };
  return b;
}
function euros(v) {
  const t = String(v === undefined || v === null ? '' : v).trim().replace(/\s/g, '').replace(',', '.');
  if (t === '') return null;
  const n = Number(t);
  return isFinite(n) ? n : NaN;
}

/* =====================================================================
   État
   ===================================================================== */
const S = {
  last: null, archive: false, before: 0, selected: null, stopped: false, busy: false,
  state: null, signature: '', view: 'cockpit', dry: true, head: null, live: [],
  lastOk: 0, lastToken: '', online: false, freshIds: new Set(),
  regles: null, inventaire: [], bilanAt: 0, couts: null, defauts: new Set(['ecran_casse']),
  loading: {}, encore: {}, prete: {}, erreur: {}, echec: {}, redraw: {}
};
let state = null; // alias historique

/* =====================================================================
   API
   ===================================================================== */
/* Edge n'ouvre que 6 connexions à la fois. Les lectures des écrans n'en prennent que 4 : l'état du bot,
   les clics et l'arrêt d'urgence ne font pas la queue derrière elles. On leur laisse 20 s : coupées
   à 4,5 s sur un PC chargé, elles laissaient l'écran vide. */
const LECTURES = { enCours: 0, attente: [] };
async function api(path, data, method, delai) {
  if (data !== undefined || method || !path.startsWith('api/')) return envoyer(path, data, method, delai);
  if (LECTURES.enCours < 4) LECTURES.enCours++;
  else await new Promise(ok => LECTURES.attente.push(ok));
  try { return await envoyer(path, data, method, delai || 20000); }
  finally { const suivante = LECTURES.attente.pop(); if (suivante) suivante(); else LECTURES.enCours--; }
}
async function envoyer(path, data, method, delai) {
  const opt = { signal: AbortSignal.timeout(delai || (path.startsWith('api/revente/photo') ? 30000 : 4500)) };
  if (data !== undefined) { opt.method = method || 'POST'; opt.headers = { 'Content-Type': 'application/json' }; opt.body = JSON.stringify(data); }
  else if (method) { opt.method = method; }
  else if (path === 'etat/0' && S.signature && !S.archive && S.state) { opt.headers = { 'X-Version': S.state.token }; }
  const r = await fetch('/' + path, opt);
  const ct = r.headers.get('Content-Type') || '';
  const x = ct.includes('json') ? await r.json() : await r.text();
  if (!r.ok) throw Object.assign(Error((x && x.error) || 'Service indisponible'), { status: r.status });
  return x;
}
function values(f) { return { ...Object.fromEntries(new FormData(f)), disponible: f.elements.disponible.checked }; }

let toastTimer = 0;
function toast(msg, duree) {
  const t = $('toast');
  t.textContent = msg;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { if (t.textContent === msg) t.textContent = ''; }, duree || 6000);
}

/* =====================================================================
   Recherche transversale
   ===================================================================== */
let rcPage = 1, rcPages = 1, rcSeq = 0, rcTimer = null;

function rcPrix(cts, precision, signePrix) {
  if (cts === null || cts === undefined) return h('span', { class: 'muted', text: '—' });
  return h('div', {},
    h('span', { class: signePrix ? tone(cts) : '', text: signePrix ? signe(cts) : euro(cts) }),
    precision ? h('div', { class: 'muted small', text: precision }) : null);
}

function rcLigne(f) {
  const article = h('div', { class: 'rc-article' },
    f.url
      ? h('a', { href: f.url, target: '_blank', rel: 'noopener noreferrer', text: f.titre })
      : h('b', { text: f.titre }),
    h('div', { class: 'muted small', text: [f.modele && !f.titre.includes(f.modele) ? f.modele : '', f.plateforme].filter(Boolean).join(' · ') }),
    h('div', { class: 'rc-mobile-prix small', text: [
      ['Achat', f.prix_achat_cts], ['Vente', f.prix_vente_cts], ['Marge', f.marge_cts]
    ].map(([nom, v]) => nom + ' : ' + (v === null || v === undefined ? '—' : euro(v))).join(' · ') }),
    h('div', { class: 'rc-mobile-detail' },
      rcEtiquettes(f),
      f.etat ? h('div', { class: 'muted small', text: 'État : ' + f.etat }) : null,
      f.statut ? badge(f.statut, 'neutral') : null));
  const details = f.details || '';
  const etat = h('div', { class: 'rc-details' },
    rcEtiquettes(f),
    f.etat ? h('div', { text: 'État : ' + f.etat }) : null,
    details.length > 180
      ? h('details', {}, h('summary', { text: details.slice(0, 180) + '…' }), h('p', { text: details }))
      : (details ? h('div', { class: 'muted', text: details }) : null));
  if (!f.etat && !details) etat.append(h('span', { class: 'muted', text: '—' }));
  return h('tr', {},
    h('td', {}, article),
    h('td', {}, h('button', { type: 'button', class: 'btn ghost sm', text: f.pepite ? 'Annonce · pépite' : f.source_libelle, on: { click: () => go(f.vue) } })),
    h('td', {}, etat),
    h('td', {}, f.statut ? badge(f.statut, 'neutral') : '—'),
    h('td', { class: 'num' }, rcPrix(f.prix_achat_cts)),
    h('td', { class: 'num' }, rcPrix(f.prix_vente_cts, f.type_vente)),
    h('td', { class: 'num' }, rcPrix(f.marge_cts, f.type_marge, true)));
}

const RC_TONS = { casse: 'bad', abime: 'bad', hs: 'bad', verrouille: 'bad', a_changer: 'warn', raye: 'warn', bloque: 'warn', non_origine: 'warn', parfait: 'ok', ok: 'ok' };

function rcEtiquettes(f) {
  const liste = (f.etiquettes || []).filter(e => e.etiquette !== 'modele');
  if (!liste.length) return null;
  return h('div', { class: 'rc-etiquettes' }, liste.map(e => h('span', {
    class: 'badge ' + (e.etiquette === 'pour_pieces' ? 'bad' : RC_TONS[e.valeur] || 'neutral'),
    title: e.extrait ? '« ' + e.extrait + ' »' : '', text: e.libelle })));
}

/** Construit les puces une fois, puis met à jour les nombres et garde les choix faits. */
function rcChoix(choix) {
  for (const sel of document.querySelectorAll('[data-rc-etiquette]')) {
    const garde = sel.value;
    const options = choix.filter(c => c.etiquette === sel.dataset.rcEtiquette)
      .map(c => h('option', { value: c.valeur, text: c.libelle + ' (' + c.nombre + ')' }));
    if (garde && !options.some(o => o.value === garde)) options.push(h('option', { value: garde, text: garde }));
    sel.replaceChildren(h('option', { value: '', text: 'Tous' }), ...options);
    sel.value = garde;
  }
  for (const c of choix) {
    if (c.etiquette === 'modele' || c.etiquette === 'stockage') continue;
    const cle = c.etiquette + ':' + c.valeur;
    let puce = $('rc-puces').querySelector('[data-cle="' + cle + '"]');
    if (!puce) {
      puce = h('label', { class: 'rc-puce', dataset: { cle } }, h('input', { type: 'checkbox', value: cle }), h('span', { text: c.libelle }), h('span', { class: 'muted small' }));
      $('rc-puces').append(puce);
    }
    puce.lastElementChild.textContent = String(c.nombre);
  }
}

function rcEtiquettesChoisies() {
  const puces = [...$('rc-puces').querySelectorAll('input:checked')].map(i => i.value);
  const listes = [...document.querySelectorAll('[data-rc-etiquette]')].filter(s => s.value).map(s => s.dataset.rcEtiquette + ':' + s.value);
  return [...puces, ...listes].join(',');
}

function rcEntetes() {
  const tri = $('rc-tri').value;
  for (const c of ['achat', 'vente', 'marge']) {
    const asc = tri === c + '_asc', desc = tri === c + '_desc';
    $('rc-h-' + c).setAttribute('aria-sort', asc ? 'ascending' : desc ? 'descending' : 'none');
    const b = document.querySelector('[data-rc-tri="' + c + '"]');
    const nom = { achat: 'Achat / annonce', vente: 'Vente', marge: 'Marge' }[c];
    b.textContent = nom + (asc ? ' ↑' : desc ? ' ↓' : '');
  }
}

async function loadRecherche() {
  clearTimeout(rcTimer);
  const seq = ++rcSeq;
  const params = new URLSearchParams();
  for (const [k, v] of new FormData($('rc-form'))) if (String(v).trim() !== '') params.set(k, String(v).trim());
  const etiquettes = rcEtiquettesChoisies();
  if (etiquettes) params.set('etiquettes', etiquettes);
  params.set('page', String(rcPage));
  const tbody = $('rc-table').querySelector('tbody');
  const status = $('rc-status');
  rcEntetes();
  status.textContent = 'Recherche…';
  const patience = setTimeout(() => { if (seq === rcSeq) status.textContent = 'Première lecture du CRM, quelques secondes…'; }, 3000);
  $('rc-prev').disabled = true;
  $('rc-next').disabled = true;
  $('rc-table').setAttribute('aria-busy', 'true');
  try {
    // La première lecture de toutes les bases est longue sur un PC chargé ; les suivantes sont immédiates.
    const r = await api('api/recherche?' + params.toString(), undefined, undefined, 90000);
    if (seq !== rcSeq) return;
    rcPage = r.page; rcPages = r.pages;
    rcChoix(r.choix_etiquettes || []);
    if (r.resultats.length) tbody.replaceChildren(...r.resultats.map(rcLigne));
    else emptyRow(tbody, 7, 'Aucun article ne correspond à cette recherche. Retire un mot-clé ou une étiquette, ou élargis les filtres de prix.');
    status.textContent = r.total + (r.total > 1 ? ' résultats' : ' résultat') + (r.etiquettes_en_cours ? ' · lecture des étiquettes en cours' : '');
    if (r.etiquettes_en_cours) rcTimer = setTimeout(() => { if (!$('view-recherche').hidden) loadRecherche(); }, 15000);
    $('rc-warning').hidden = !r.avertissements.length;
    $('rc-warning').textContent = r.avertissements.join(' ');
    $('rc-page').textContent = 'Page ' + rcPage + ' / ' + rcPages;
    $('rc-prev').disabled = rcPage <= 1;
    $('rc-next').disabled = rcPage >= rcPages;
  } catch (e) {
    if (seq !== rcSeq) return;
    emptyRow(tbody, 7, 'Recherche impossible : ' + raisonEchec(e));
    status.textContent = 'Erreur';
    $('rc-page').textContent = '';
    $('rc-warning').hidden = true;
  } finally {
    clearTimeout(patience);
    if (seq === rcSeq) $('rc-table').removeAttribute('aria-busy');
  }
}

function rcChanger(delai) {
  rcPage = 1;
  clearTimeout(rcTimer);
  // Invalide toute réponse correspondant aux filtres précédents.
  rcSeq++;
  $('rc-table').removeAttribute('aria-busy');
  $('rc-prev').disabled = true;
  $('rc-next').disabled = true;
  if (delai) rcTimer = setTimeout(loadRecherche, delai);
  else loadRecherche();
}

$('rc-form').addEventListener('submit', e => { e.preventDefault(); rcChanger(0); });
$('rc-form').addEventListener('input', e => {
  if (e.target.matches('input')) rcChanger(300);
});
$('rc-form').addEventListener('change', e => {
  if (!e.target.matches('select')) return;
  if (e.target.id === 'rc-sur') {
    for (const id of ['rc-min', 'rc-max']) {
      if (e.target.value === 'marge') $(id).removeAttribute('min');
      else $(id).setAttribute('min', '0');
    }
  }
  rcChanger(0);
});
$('rc-form').addEventListener('reset', () => {
  setTimeout(() => {
    $('rc-min').setAttribute('min', '0');
    $('rc-max').setAttribute('min', '0');
    rcChanger(0);
  }, 0);
});
$('rc-prev').addEventListener('click', () => { if (rcPage > 1) { rcPage--; loadRecherche(); } });
$('rc-next').addEventListener('click', () => { if (rcPage < rcPages) { rcPage++; loadRecherche(); } });
document.querySelectorAll('[data-rc-tri]').forEach(b => b.addEventListener('click', () => {
  const c = b.dataset.rcTri;
  $('rc-tri').value = $('rc-tri').value === c + '_asc' ? c + '_desc' : c + '_asc';
  rcChanger(0);
}));

/* =====================================================================
   Navigation
   ===================================================================== */
const navs = () => document.querySelectorAll('button.nav[data-view]');
function go(view, opts) {
  const sec = $('view-' + view);
  if (!sec) return;
  S.view = view;
  navs().forEach(b => b.classList.toggle('actif', b.dataset.view === view));
  // Téléphone : le menu défile de côté, l'icône active doit rester visible.
  const actif = document.querySelector('button.nav.actif'), barre = actif && actif.closest('.sidebar');
  if (barre) barre.scrollLeft += actif.getBoundingClientRect().left - barre.clientWidth / 2;
  document.querySelectorAll('section.view').forEach(s => { s.hidden = s !== sec; });
  $('titre').textContent = sec.dataset.title;
  document.title = sec.dataset.title + ' · Resell CRM';
  if (!(opts && opts.silent)) { try { history.replaceState(null, '', view === 'cockpit' ? location.pathname : '#' + view); } catch (e) { /* ignore */ } }
  redrawAll(); // un graphique dessiné caché n'a pas la bonne largeur
  loadView(true);
}
navs().forEach(b => b.addEventListener('click', () => go(b.dataset.view)));
document.addEventListener('click', e => {
  const b = e.target.closest && e.target.closest('[data-go]');
  if (b) go(b.dataset.go);
});

const LOADERS = {
  cockpit: loadCockpit, journal: loadJournal, bilan: loadBilan, stock: loadStock, marges: loadMarges, revente: loadRevente,
  argus: loadArgus, reparation: loadReparation, croissance: loadCroissance, export: loadExport, regles: loadRegles, checkouts: loadCheckouts, niches: loadNiches,
  alertes: loadSysteme, vendeurs: loadVendeurs, negos: loadNegosEtReponses, mesannonces: loadMesAnnonces, recherche: loadRecherche
};
const LIVE_VIEWS = new Set(['cockpit', 'journal', 'checkouts', 'alertes', 'vendeurs', 'bilan']);
/** Dit en haut d'une vue ce qui lui manque, au lieu de la laisser vide. */
function etatVue(v, classe, txt) {
  const sec = $('view-' + v), vu = sec && sec.querySelector('.etat-vue');
  if (!sec || (vu && vu.textContent === txt)) return;
  if (vu) vu.remove();
  if (txt) sec.prepend(h('div', { class: classe + ' etat-vue', role: 'status', text: txt }));
}
function raisonEchec(e) {
  if (e.name === 'TimeoutError') return 'le serveur met trop de temps à répondre (PC chargé)';
  if (e.message === 'Failed to fetch') return 'le tableau ne répond plus, vérifie que Lancer-Autobuy.bat est ouvert';
  if (e instanceof TypeError) return 'une donnée reçue est illisible';
  return e.message;
}
// Après un échec, une vue non rafraîchie en continu réessaie seule, de moins en moins souvent, jamais pendant une saisie.
function aReessayer(v) {
  const x = S.echec[v], a = document.activeElement;
  return x && Date.now() - x.at >= Math.min(60000, 5000 * (x.n - 1)) && !(a && a.matches('input, select, textarea') && $('view-' + v).contains(a));
}
async function loadView(force) {
  const v = S.view, fn = LOADERS[v], avant = S.echec[v];
  if (!fn || S.stopped) return;
  // Filtre changé pendant un chargement : on relit dès que la réponse en cours est arrivée.
  if (S.loading[v]) { if (force) S.encore[v] = true; return; }
  if (!force && !LIVE_VIEWS.has(v) && !aReessayer(v)) return;
  if (document.querySelector('dialog[open]') && !force) return;
  S.loading[v] = true; S.erreur[v] = null;
  const attente = S.prete[v] || avant || $('view-' + v).querySelector('.skeleton') ? 0 : setTimeout(() => etatVue(v, 'empty', 'Chargement…'), 300);
  try { await fn(force); } catch (e) { S.erreur[v] = S.erreur[v] || e; }
  finally { S.loading[v] = false; clearTimeout(attente); }
  if (S.stopped) return;
  const e = S.erreur[v];
  if (!e) { S.prete[v] = true; S.echec[v] = null; etatVue(v); }
  else {
    S.echec[v] = { n: (avant ? avant.n : 0) + 1, at: Date.now() };
    // Écran déjà rempli : un seul retard en arrière-plan ne mérite pas d'alerte.
    if (force || !S.prete[v] || avant) etatVue(v, 'banner', 'Données incomplètes ou pas à jour : ' + raisonEchec(e) + '. Nouvel essai automatique.');
  }
  if (S.encore[v]) { S.encore[v] = false; if (S.view === v) loadView(true); }
}

/* =====================================================================
   Veille live (#list) — logique historique conservée
   ===================================================================== */
function show() {
  const st = S.state;
  const rows = (st.rows || []).filter(x => S.archive || x.latest && !x.motif);
  $('stat').textContent = S.archive ? 'Historique • ' + rows.length + ' versions' : rows.length + ' admissible(s) parmi les 100 derniers événements';
  $('hist').replaceChildren(icon('history'), S.archive ? 'Retour à la veille' : 'Historique');
  $('hist').classList.toggle('on', S.archive);
  $('next').hidden = !S.archive || !st.rows || st.rows.length < 100;
  if (!S.archive) $('nav-live').textContent = rows.length ? String(rows.length) : '';
  const list = $('list');
  list.replaceChildren();
  if (!rows.length) list.append(h('div', { class: 'empty' }, S.archive ? 'Aucun événement.' : 'En attente de fiches locales. Les exclusions sont visibles dans l’historique.'));
  for (const x of rows) list.append(ligneFlux(x, st.dry));
}

// iPhone : la cote prudente décide, la cote marché est affichée à côté pour comparer.
const COTES_AIDE = 'Revente prudente (utilisée pour décider) · revente au prix du marché';
const deuxCotes = x => x.cote_prudente_cts ? euro(x.cote_prudente_cts) + ' · ' + (x.cote_marche_cts ? euro(x.cote_marche_cts) : '—') : '—';
// Rapport de relecture : un conseil affiché sous l'annonce, sans aucun effet sur l'achat.
function avisClaude(a) {
  const ligne = (nom, v) => v || v === 0 ? [h('dt', { text: nom }), h('dd', { text: v })] : [];
  const e = v => v === undefined || v === null ? '' : eur(v);
  return h('details', { class: 'avis-claude' },
    h('summary', {}, badge(a.avis, a.avis === 'ACHETER' ? 'ok' : a.avis === 'PASSER' ? 'bad' : 'warn'),
      h('span', { text: 'Avis de Claude · ' + nf.format(a.note) + '/10' + (a.prix_cible ? ' · proposer ' + eur(a.prix_cible) : '') })),
    h('p', { text: a.justification }),
    h('dl', {}, ...ligne('Modèle', a.modele), ...ligne('État', a.etat), ...ligne('Drapeaux rouges', a.drapeaux),
      ...ligne('Réparations', [a.reparations, e(a.cout_reparations)].filter(Boolean).join(' · ')),
      ...ligne('Revente réaliste', e(a.revente)), ...ligne('Marge nette', e(a.marge_nette))));
}
function ligneFlux(x, dry) {
  const admissible = !x.motif && x.latest;
  const row = h('article', { class: 'feed-row ' + (admissible ? 'is-ok' : 'is-muted') + (S.freshIds.has(x.id) ? ' fresh' : '') });
  const iphone = x.niche === 'iphone';
  const lead = h('span', { class: 'feed-lead' + (iphone ? ' iphone' : ''), 'aria-hidden': 'true', text: iphone ? 'iP' : x.niche === 'ddr4' ? 'D4' : 'D5' });
  const titre = h('div', { class: 'feed-title' }, h('strong', { text: x.titre, title: x.titre }), ...badgesPlateforme(x));
  if (admissible) {
    if (x.score_affaire) titre.append(badge(x.score_affaire, /BONNE|EXCELLENTE|PEPITE|PÉPITE/i.test(x.score_affaire) ? 'ok' : 'neutral'));
    if (x.decision_regle === 'autobuy') titre.append(badge('Autobuy', 'accent'));
    else if (x.decision_regle === 'alerte') titre.append(badge('Alerte', 'warn'));
    if ((x.blocage_autocop && x.plateforme !== 'leboncoin') || x.paiement_hors_vinted) titre.append(badge('Vendeur à risque', 'bad'));
  }
  const specs = !x.latest ? 'Version précédente' : x.motif || (iphone ? [x.modele, x.cote_prudente_cts ? 'cotes ' + deuxCotes(x) : ''].filter(Boolean).join(' · ') : [x.go ? x.go + ' Go' : '', x.format, /x/i.test(x.kit || '') ? x.kit : ''].filter(Boolean).join(' / '));
  const info = h('div', { class: 'feed-info' }, titre,
    h('small', { text: new Date(x.ts * 1000).toLocaleString('fr-FR') + ' · ' + ms(x.ms) + ' · ' + specs }));
  if (x.latest && x.avis_claude) info.append(avisClaude(x.avis_claude));
  const metrics = h('div', { class: 'feed-metrics' });
  if (admissible) {
    if (x.marge_nette) metrics.append(h('div', { class: 'metric' }, h('span', { text: 'Marge' }), h('b', { class: tone(x.marge_nette), text: signeE(x.marge_nette) })));
    if (x.roi_pct) metrics.append(h('div', { class: 'metric opt' }, h('span', { text: 'ROI' }), h('b', { text: pct(x.roi_pct) })));
    if (x.prix_par_go) metrics.append(h('div', { class: 'metric opt' }, h('span', { text: '€/Go' }), h('b', { text: nf.format(x.prix_par_go) })));
    if (x.score_vendeur !== undefined && x.score_vendeur !== null) metrics.append(h('div', { class: 'metric opt', title: 'Vendeur ' + (x.niveau_vendeur || '') }, h('span', { text: 'Vendeur' }), h('b', { text: x.score_vendeur + ' / 100' })));
  }
  const price = h('b', { class: 'price', text: euro(x.prix) });
  const actions = h('div', { class: 'feed-actions' });
  if (admissible) {
    // Le premier bouton de la ligne ouvre le contrôle avant achat.
    actions.append(h('button', { type: 'button', class: 'btn sm', on: { click: () => ouvrirControle(x) } }, 'Contrôler'));
    const u = dry ? '' : urlVinted(x.url) || urlLeboncoin(x.url);
    if (u) {
      const site = urlLeboncoin(u) ? 'Leboncoin' : 'Vinted';
      const a = h('a', { class: 'ext', text: site, title: 'Voir sur ' + site, 'aria-label': 'Voir sur ' + site });
      a.href = u; a.target = '_blank'; a.rel = 'noopener noreferrer';
      a.append(icon('external'));
      actions.append(a);
    }
  }
  row.append(lead, info, metrics, price, actions);
  return row;
}

function ouvrirControle(x) {
  S.selected = x.id;
  $('verify').reset();
  const out = $('verify').querySelector('output'); out.textContent = ''; out.className = '';
  $('dialog-sub').textContent = x.titre + ' · ' + euro(x.prix) + ' · plafond livré ' + euro(S.head ? S.head.budget : 0);
  $('verify-calc').textContent = '';
  $('dialog').showModal();
}

async function refresh() {
  if (S.busy || S.stopped) return;
  S.busy = true;
  try {
    // Première ouverture : on attend. Couper à 4,5 s et recommencer empilait les calculs sur un PC lent.
    const head = await api('etat/0', undefined, undefined, S.last === null ? 20000 : undefined);
    if (S.stopped) return;
    if (!head.alive) throw Error('Searcher arrêté');
    S.head = head; S.dry = !!head.dry; S.lastOk = Date.now(); S.lent = false;
    if (!S.online) { S.online = true; document.body.classList.remove('offline'); }
    const mode = $('mode');
    mode.textContent = head.dry ? 'DRY_RUN · Simulation' : 'Assistance manuelle';
    mode.className = 'mode ' + (head.dry ? 'dry' : 'live');
    $('demo').hidden = !head.dry;
    $('status').textContent = 'Searcher local actif · Plafond livré ' + euro(head.budget) + ' · ' + head.errors + ' fichier(s) en erreur';
    $('statusbar').className = 'statusbar ok';
    $('env-dot').className = 'dot ok';
    $('env-txt').textContent = head.dry ? 'En ligne · simulation' : 'En ligne · assistance';
    if (!FLUX.alertesReglees) {
      $('flux-notif').checked = !!head.notify && window.Notification?.permission === 'granted';
    }
    if (!head.rows) head.rows = S.state.rows;
    const fresh = head.rows.filter(x => x.id > S.last && x.latest && !x.motif);
    if (S.last !== null && fresh.length) {
      const msg = fresh.length + ' nouvelle(s) fiche(s) ou modification(s) · ' + fresh[0].titre;
      fresh.forEach(x => S.freshIds.add(x.id));
      toast(msg, 9000);
      if (S.view !== 'cockpit' && $('flux-notif').checked && head.notify && window.Notification && Notification.permission === 'granted') { try { new Notification('Veille DDR5', { body: msg }); } catch (e) { /* ignore */ } }
    }
    S.last = head.rows[0] ? head.rows[0].id : 0;
    const key = [head.token, S.before, S.archive, head.dry].join('/');
    if (S.signature !== key) {
      S.state = state = S.before ? await api('etat/' + S.before) : head;
      show();
      S.signature = key;
      S.freshIds.clear();
    }
    if (head.token !== S.lastToken) {
      S.lastToken = head.token;
      S.live = head.rows || [];
      renderActivite();
      scheduleLiveReload();
    }
  } catch (e) {
    // PC chargé ou base occupée : une réponse en retard isolée n'est pas une panne.
    if (e && e.name === 'TimeoutError' && S.online && !S.lent) { S.lent = true; return; }
    S.online = false;
    document.body.classList.add('offline');
    $('status').textContent = 'Service indisponible · reconnexion automatique';
    $('statusbar').className = 'statusbar bad';
    $('env-dot').className = 'dot bad';
    $('env-txt').textContent = 'Hors ligne';
    const mode = $('mode'); mode.textContent = 'Hors ligne'; mode.className = 'mode off';
    $('list').replaceChildren(empty('Hors ligne : la liste revient dès que le tableau répond.'));
    S.signature = '';
    // La fenêtre de contrôle reste ouverte : la saisie est gardée, et le serveur revérifie tout à l'envoi.
  } finally { S.busy = false; }
}
let liveTimer = 0;
function scheduleLiveReload() { clearTimeout(liveTimer); liveTimer = setTimeout(() => loadView(false), 350); }

/* Graphique d'activité calculé depuis les 100 derniers événements de /etat/0. */
function renderActivite() {
  const box = $('activity-chart');
  const rows = (S.live || []).filter(r => r.ts);
  const series = [{ name: 'Admissibles', cls: 's1', var: 'series-1' }, { name: 'Exclues / versions', cls: 'sm', var: 'series-muted' }];
  $('activity-legend').replaceChildren(h('span', {}, h('i', { class: 'l1' }), 'Admissibles'), h('span', {}, h('i', { class: 'lm' }), 'Exclues / versions'));
  const dessiner = opts => { S.redraw.activity = () => C.bars(box, opts); if (S.view === 'cockpit') S.redraw.activity(); };
  if (!rows.length) { dessiner({ buckets: [], series, empty: 'Aucune détection pour l’instant. Les événements apparaissent ici en direct.' }); $('activity-sub').textContent = '100 derniers événements'; return; }
  const now = Date.now() / 1000, minTs = Math.min(...rows.map(r => r.ts));
  const span = Math.max(60, now - minTs);
  const pas = [60, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400].find(p => span / p <= 30) || 86400;
  const n = Math.min(30, Math.max(12, Math.ceil(span / pas) + 1));
  const debut = Math.floor(now / pas) * pas - (n - 1) * pas;
  const buckets = [];
  for (let i = 0; i < n; i++) {
    const t0 = debut + i * pas, d = new Date(t0 * 1000);
    const lab = pas >= 86400 ? d.toLocaleDateString('fr-FR', { day: '2-digit', month: '2-digit' }) : d.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' });
    const fin = new Date((t0 + pas) * 1000).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' });
    buckets.push({ label: lab, title: pas >= 86400 ? lab : lab + ' – ' + fin, values: [0, 0] });
  }
  for (const r of rows) {
    const i = Math.floor((r.ts - debut) / pas);
    if (i < 0 || i >= n) continue;
    buckets[i].values[r.latest && !r.motif ? 0 : 1]++;
  }
  dessiner({ buckets, series, height: 170, label: 'Détections par tranche horaire' });
  const lat = rows.map(r => r.ms).filter(v => isFinite(v)).sort((a, b) => a - b);
  const med = lat.length ? lat[Math.floor(lat.length / 2)] : 0;
  $('activity-sub').textContent = rows.length + ' événements · médiane ' + ms(med) + ' · pas de ' + (pas >= 3600 ? pas / 3600 + ' h' : pas / 60 + ' min');
}

/* =====================================================================
   Cockpit
   ===================================================================== */
async function settle(promises, vue) {
  const r = await Promise.allSettled(promises), rate = r.find(x => x.status === 'rejected');
  if (rate && vue) S.erreur[vue] = S.erreur[vue] || rate.reason;
  return r.map(x => x.status === 'fulfilled' ? x.value : null);
}
let numeroAudit = 0;
async function auditReparations() {
  const num = ++numeroAudit;
  let zone = $('audit-reparations');
  if (!zone) {
    zone = h('div', { id: 'audit-reparations', 'aria-live': 'polite' });
    $('health').after(zone);
  }
  try {
    const audit = await api('api/stock/audit-reparations');
    if (num !== numeroAudit) return;
    const signature = JSON.stringify(audit.ecarts);
    if (zone.dataset.audit === signature) return;
    zone.dataset.audit = signature;
    zone.replaceChildren();
    if (!audit.nombre) return;
    zone.append(badge('Écarts de réparation · ' + audit.nombre, 'warn'));
    for (const e of audit.ecarts) {
      const bouton = h('button', { type: 'button', class: 'btn ghost sm', text: 'Recalculer' });
      const ligne = h('div', { class: 'small' },
        h('p', { text: '#' + e.id + ' · ' + e.titre }),
        h('p', { text: 'Stock ' + euro(e.cout_cts) + ' · Pièces nettes ' + euro(e.pieces_cts) +
          ' · Écart ' + euro(e.ecart_cts) }), bouton);
      let attente;
      bouton.onclick = async () => {
        if (!attente) {
          bouton.textContent = 'Confirmer le coût de ' + euro(e.pieces_cts);
          attente = setTimeout(() => { attente = null; bouton.textContent = 'Recalculer'; }, 8000);
          return;
        }
        clearTimeout(attente);
        bouton.disabled = true;
        try {
          const resultat = await api('api/stock/corriger-reparation',
            { id: e.id, confirmer: true, empreinte: e.empreinte, pieces_cts: e.pieces_cts });
          toast(resultat.corrige ? 'Coût corrigé et journalisé' : 'Coût déjà à jour');
          S.bilanAt = 0;
          await loadCockpit();
        } catch (err) {
          toast(err.message);
          delete zone.dataset.audit;
          await auditReparations();
        }
      };
      zone.append(ligne);
    }
  } catch (err) {
    if (num !== numeroAudit) return;
    delete zone.dataset.audit;
    zone.replaceChildren(badge('Contrôle des réparations indisponible', 'warn'));
  }
}

function cockpitBlocVide(id) {
  const box = $(id);
  return !box || !box.childElementCount || !!box.querySelector('.skeleton');
}

async function loadCockpit() {
  const statut = $('cockpit-status');
  const premier = !S.prete.cockpit;
  if (statut && premier && cockpitBlocVide('kpis')) {
    statut.hidden = false;
    statut.textContent = 'Chargement du cockpit…';
  }
  const [o, sante, kan, alertes, regles, sec] = await settle([
    api('api/crm/overview'), api('api/systeme/sante'), api('api/stock/kanban'), api('api/crm/alertes'), api('api/autocop/regles'), api('api/securite/vinted')
  ], 'cockpit');
  renderSecuriteCockpit(sec);
  if (regles) { S.regles = regles; majPause(regles); }
  if (alertes) {
    const recentes = alertes.filter(a => Date.now() / 1000 - (a.ts || 0) < 86400).length;
    $('nav-alertes').textContent = recentes ? String(recentes) : '';
  }
  if (o) {
    renderKpis(o, sante);
    renderBudget(o);
    if (statut) { statut.hidden = true; statut.textContent = ''; }
  } else if (premier && cockpitBlocVide('kpis')) {
    $('kpis').replaceChildren();
    $('budget').replaceChildren(empty('Budget indisponible. Réessaie dans un instant.'));
    if (statut) {
      statut.hidden = false;
      statut.textContent = 'Cockpit indisponible. Réessaie dans un instant.';
    }
  }
  void auditReparations();
  if (o || sante) renderSante(o, sante, regles);
  else if (premier && cockpitBlocVide('health')) {
    $('health').replaceChildren(empty('Santé indisponible. Réessaie dans un instant.'));
    $('sante').replaceChildren();
  }
  if (kan) renderPipeline(kan, $('pipeline'));
  else if (premier && cockpitBlocVide('pipeline')) $('pipeline').replaceChildren(empty('Pipeline indisponible. Réessaie dans un instant.'));
  if (Date.now() - S.bilanAt > 30000) {
    S.bilanAt = Date.now();
    const [bilan] = await settle([api('api/rapport/bilan?heures=12')], 'cockpit');
    if (bilan) renderTopDeals(bilan);
    else {
      S.bilanAt = 0;
      if (cockpitBlocVide('top-deals')) $('top-deals').replaceChildren(empty('Meilleures affaires indisponibles. Réessaie dans un instant.'));
    }
  }
}

function renderKpis(o, sante) {
  const live = (S.live || []).slice().sort((a, b) => a.ts - b.ts);
  const lat = live.map(r => r.ms);
  const latMoy = sante && sante.latence_moyenne_detection_ms ? sante.latence_moyenne_detection_ms : o.latence_moy_ms;
  const tri = lat.slice().sort((a, b) => a - b);
  const p95 = tri.length ? tri[Math.min(tri.length - 1, Math.round((tri.length - 1) * 0.95))] : null;
  const jour = o.budget_jour_cts || 0, used = o.budget_utilise_cts || 0;
  const taux = o.scanned ? o.deals / o.scanned * 100 : 0;
  $('kpis').replaceChildren(
    tile('Annonces scannées', num(o.scanned), num(o.deals) + ' bonne(s) affaire(s) · ' + pct(taux)),
    tile('Achetés', num(o.bought), 'pièces au CRM · niches ' + ((o.niches_actives || []).join(', ') || 'ddr5')),
    tile('Budget restant', euro(o.budget_reste_cts), euro(used) + ' / ' + euro(jour) + ' engagés', { meter: jour ? used / jour : 0 }),
    tile('Vitesse de détection', ms(latMoy || null), p95 !== null ? 'p95 ' + ms(p95) + ' · ' + lat.length + ' mesures' : 'moyenne glissante', { spark: C.spark(lat.slice(-40)) }),
    tile('Capital investi', euro(o.investi_cts), 'articles vendus compris'),
    tile('P&L réalisé', signe(o.pnl_realise_cts), 'pipeline ' + signe(o.pnl_latent_cts), { cls: tone(o.pnl_realise_cts) }),
    tile('ROI', pct(o.roi_pct), 'réalisé / investi', { cls: tone(o.roi_pct) })
  );
}

function renderBudget(o) {
  const jour = o.budget_jour_cts || 0, used = o.budget_utilise_cts || 0, ratio = jour ? used / jour : 0;
  $('budget-plafond').textContent = S.head ? 'Plafond livré ' + euro(S.head.budget) : '';
  $('budget').replaceChildren(
    h('div', { class: 'budget-big' }, h('b', { text: euro(o.budget_reste_cts) }), h('span', { text: 'restant sur ' + euro(jour) })),
    h('div', { class: 'meter' + (ratio > 0.9 ? ' bad' : ratio > 0.7 ? ' warn' : '') }, h('i', { style: { width: Math.min(100, ratio * 100).toFixed(1) + '%' } })),
    dl([['Engagé aujourd’hui', euro(used)], ['Deals détectés', num(o.deals)], ['Mode', o.dry_run ? 'Simulation (aucun achat)' : 'Réel · confirmation manuelle']])
  );
}

// Un même état s'écrit et se colore pareil sur tous les écrans.
const ETATS = { stale: 'sans signal', pause: 'en pause', bloque: 'bloqué', profil_present: 'profil présent' };
const motEtat = s => ETATS[s] || String(s || '—').replace(/_/g, ' ');
const COMPOSANTS = { searcher: 'Recherche', edge_recherche: 'Edge · recherche', edge_achat: 'Edge · achat', discord: 'Discord', leboncoin: 'Leboncoin' };
const nomComposant = n => COMPOSANTS[n] || String(n).replace(/_/g, ' ');
const PILL_TONE = { ok: 'ok', warn: 'pause', bad: 'ko' };
// Santé système : ok = vert, pause = orange, tout le reste (ko, erreur, sans signal, valeur absente) = ko rouge. Jamais « inconnu ».
function statutTone(s) { return s === 'ok' ? 'ok' : s === 'pause' ? 'warn' : 'bad'; }
function etatConnu(s) { const v = String(s || '').trim().toLowerCase(); return !v || v === 'inconnu' || v === 'stale' ? 'ko' : v; }
function renderSante(o, sante, regles) {
  const al = (sante && sante.alertes) || {};
  const nbAl = (al.captcha || 0) + (al['3ds'] || 0) + (al.expiration_session || 0);
  const hor = (sante && sante.horaire_adaptatif) || {};
  const autocop = regles && regles.pause_urgence ? badge('Pause d’urgence', 'warn') : !sante ? '—' : badge(sante.autocop ? 'Autocop actif' : 'Assistance', sante.autocop ? 'accent' : 'neutral');
  $('health').replaceChildren(dl([
    ['Searcher', S.online ? badge('En ligne', 'ok') : S.head ? badge('Hors ligne', 'bad') : badge('Connexion…')],
    ['Automatisation', autocop],
    sante && ['Source des annonces', sante.source_annonces],
    sante && ['Uptime', duree(sante.uptime_s)],
    hor.plage && ['Cadence', hor.plage + ' · ' + nf.format(hor.intervalle_s || hor.intervalle_recherche_s || 0) + ' s'],
    sante && ['Erreurs consécutives', badge(String(sante.erreurs_consecutives || 0), sante.erreurs_consecutives ? 'bad' : 'ok')],
    sante && ['Captcha · 3DS · session', badge((al.captcha || 0) + ' · ' + (al['3ds'] || 0) + ' · ' + (al.expiration_session || 0), nbAl ? 'warn' : 'ok')],
    sante && sante.session_checkout_perso && ['Session checkout', motEtat(sante.session_checkout_perso.etat)]
  ]));
  const box = $('sante');
  box.replaceChildren();
  if (o) {
    const s = o.sante || {};
    // Leboncoin est optionnel : pastille seulement s'il est activé ou a déjà donné un signal.
    for (const nom of ['searcher', 'edge_recherche', 'edge_achat', 'discord', ...(s.leboncoin ? ['leboncoin'] : [])]) {
      const it = s[nom] || { statut: 'ko' };
      const etat = etatConnu(it.statut);
      const p = h('span', { class: 'pill ' + (PILL_TONE[statutTone(etat)] || ''), text: nomComposant(nom) + ' : ' + motEtat(etat) });
      if (it.age_s !== undefined) p.title = 'Dernier signal ' + duree(it.age_s);
      box.append(p);
    }
    box.append(h('span', { class: 'pill ok', text: 'niches · ' + ((o.niches_actives || []).join(', ') || 'ddr5') }));
  }
}

const ETAPE_COULEUR = i => i === ETAPES.length - 1 ? 'var(--series-2)' : 'color-mix(in srgb, var(--series-1) ' + (35 + i * 13) + '%, var(--surface-3))';
function renderPipeline(kan, box) {
  const segs = ETAPES.map(([k, lab], i) => ({ value: (kan[k] || {}).capital_immobilise_cts || 0, color: ETAPE_COULEUR(i), label: lab, tip: [{ label: 'Pièces', value: num((kan[k] || {}).nombre) }, { label: 'Capital', value: euro((kan[k] || {}).capital_immobilise_cts) }] }));
  const total = segs.reduce((a, s) => a + s.value, 0);
  const pieces = ETAPES.reduce((a, [k]) => a + ((kan[k] || {}).nombre || 0), 0);
  box.replaceChildren(
    h('div', { class: 'budget-big' }, h('b', { text: euro(total) }), h('span', { text: pieces + ' pièce(s) suivie(s)' })),
    C.stack(segs),
    h('div', { class: 'dl' }, ETAPES.map(([k, lab], i) => h('div', {},
      h('span', {}, h('i', { class: 'dot', style: { background: ETAPE_COULEUR(i), boxShadow: 'none' } }), lab),
      h('b', { text: num((kan[k] || {}).nombre) + ' · ' + euro((kan[k] || {}).capital_immobilise_cts) }))))
  );
}

function renderTopDeals(b) {
  const box = $('top-deals');
  const top = (b && b.meilleures_affaires) || [];
  if (!top.length) { box.replaceChildren(empty('Aucune affaire repérée sur la fenêtre.')); return; }
  box.replaceChildren(h('div', { class: 'mini' }, top.slice(0, 5).map(a => h('div', {},
    h('strong', { text: a.titre, title: a.titre }),
    h('small', { text: (a.niche || '').toUpperCase() + ' · ' + eur(a.prix_euros) + ' · argus ' + eur(a.argus_euros) + ' · ' + ms(a.detection_ms) }),
    h('span', { class: 'num ' + tone(a.marge_estimee), text: signeE(a.marge_estimee) })
  ))));
}

/* =====================================================================
   Sécurité anti-ban Vinted (/api/securite/vinted) — lecture seule
   ===================================================================== */
function quotaCells(utilises, limite) {
  const n = Math.max(0, Math.min(10, Number(limite) || 0)), u = Math.max(0, Number(utilises) || 0);
  const q = h('div', { class: 'quota' + (n === 0 ? ' zero' : u >= n ? ' full' : ''), role: 'meter', 'aria-label': 'Autocops aujourd’hui', 'aria-valuemin': '0', 'aria-valuemax': String(n), 'aria-valuenow': String(Math.min(u, n)) });
  for (let i = 0; i < Math.max(n, 1); i++) q.append(h('i', { class: n && i < u ? 'on' : '' }));
  return q;
}
function etatSecurite(sec) {
  const pause = sec.pause_antiban || {}, cd = sec.cooldown_checkout || {};
  if (pause.active) return ['Pause anti-ban', 'bad'];
  if (sec.quota_atteint) return ['Quota atteint', 'warn'];
  if (cd.actif) return ['Cooldown', 'warn'];
  return ['Protégé', 'ok'];
}
const signalNom = s => ({ captcha: 'Captcha', '3ds': '3D Secure', http_429: 'Trop de requêtes (429)', cloudflare: 'Cloudflare' })[s] || String(s || '').replace(/_/g, ' ');
const badgeCooldown = cd => cd && cd.actif ? badge(duree(cd.reste_s) + ' restant', 'warn') : badge('prêt', 'ok');
const badgePause = p => p && p.active ? badge('active · ' + duree(p.reste_s), 'bad') : badge('inactive', 'ok');
function blocDiscord(d) {
  d = d || {};
  const b = h('b', { title: d.message_refus || '' }, badge(d.verrouille ? 'Propriétaire seul' : 'Ouvert', d.verrouille ? 'ok' : 'bad'),
    h('small', { class: 'muted', text: d.proprietaire_configure ? 'propriétaire configuré' : 'repris de l’application Discord' }));
  return b;
}
function compteSignaux(sig) {
  const c = (sig && sig.compte) || {};
  return [num(c.captcha), num(c['3ds']), num(c.http_429)].join(' · ');
}
function renderSecuriteCockpit(sec) {
  const box = $('securite'), etat = $('sec-etat');
  if (!sec) { etat.textContent = ''; box.replaceChildren(empty('Quota anti-ban illisible pour l’instant.')); return; }
  const [lab, ton] = etatSecurite(sec), sig = sec.signaux_antibot || {};
  etat.className = 'badge ' + ton; etat.textContent = lab;
  box.replaceChildren(...[
    h('div', { class: 'budget-big' }, h('b', { text: num(sec.autocops_jour) + ' / ' + num(sec.max_autocops_par_jour) }), h('span', { text: 'autocops aujourd’hui · ' + num(sec.quota_restant) + ' restant(s)' })),
    quotaCells(sec.autocops_jour, sec.max_autocops_par_jour),
    dl([
      ['Cooldown checkout', badgeCooldown(sec.cooldown_checkout)],
      ['Pause anti-ban', badgePause(sec.pause_antiban)],
      ['Discord', blocDiscord(sec.discord)],
      ['Captcha · 3DS · 429', badge(compteSignaux(sig), sig.total ? 'warn' : 'ok')]
    ]),
    sec.alerte_quota ? h('p', { class: 'muted small', text: sec.alerte_quota }) : null
  ].filter(Boolean));
}
function renderSecuriteSysteme(sec) {
  const banner = $('sec-banner');
  if (!sec) { banner.hidden = true; $('sys-securite').replaceChildren(empty('Quota anti-ban illisible.')); $('sys-signaux').replaceChildren(); return; }
  const pause = sec.pause_antiban || {}, cd = sec.cooldown_checkout || {}, sig = sec.signaux_antibot || {}, c = sig.compte || {};
  const prof = sec.profil_humain_anti_ban || {}, ui = prof.jitter_ui_ms || [], pay = prof.jitter_payer_ms || [];
  banner.hidden = !(pause.active || sec.quota_atteint);
  $('sec-banner-txt').textContent = pause.active
    ? 'Pause anti-ban active · ' + (pause.motif || 'signal anti-bot') + ' · reprise dans ' + duree(pause.reste_s)
    : (sec.alerte_quota || 'Quota quotidien atteint');
  $('sys-sec-jour').textContent = (sec.jour ? new Date(sec.jour + 'T12:00:00').toLocaleDateString('fr-FR', { day: 'numeric', month: 'long', year: 'numeric' }) : '') + ' · ' + (sec.fuseau || 'Europe/Paris');
  const hist = (sec.historique_autocops || []).slice(-3).reverse();
  $('sys-securite').replaceChildren(...[
    h('div', { class: 'budget-big' }, h('b', { text: num(sec.autocops_jour) + ' / ' + num(sec.max_autocops_par_jour) }), h('span', { text: 'autocops aujourd’hui' })),
    quotaCells(sec.autocops_jour, sec.max_autocops_par_jour),
    dl([
      ['Paiements réels', num(sec.checkouts_jour) + ' / ' + num(sec.max_checkouts_par_jour) + ' · ' + num(sec.max_checkouts_par_heure) + ' par heure au plus'],
      ['Pause entre achats', h('b', {}, badgeCooldown(cd), h('small', { class: 'muted', text: duree(cd.duree_s || sec.cooldown_checkout_s) + ' au moins' }))],
      ['Pause anti-ban', badgePause(pause)],
      ['Cadence humaine', ui.length ? 'clic ' + ui.join('–') + ' ms · paiement ' + pay.join('–') + ' ms' + (sec.jitter_actif ? '' : ' · désactivée') : '—'],
      ['Autocop', badge(sec.autocop ? 'activé' : 'désactivé', sec.autocop ? 'accent' : 'neutral')],
      hist.length && ['Derniers autocops', hist.map(a => (a.iso ? new Date(a.iso).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' }) : '—') + ' ' + (a.statut || '')).join(' · ')]
    ])
  ].filter(Boolean));
  const cell = (lab, v) => h('div', {}, h('span', { text: lab }), h('b', { class: v ? 'warn' : '', text: num(v) }));
  const recents = sig.recents || [];
  $('sys-signaux').replaceChildren(
    h('div', { class: 'sig-grid' }, cell('Captcha', c.captcha), cell('3D Secure', c['3ds']), cell('Erreur 429', c.http_429), cell('Cloudflare', c.cloudflare)),
    dl([
      ['Verrou Discord', blocDiscord(sec.discord)],
      ['Commandes refusées', num((sec.discord || {}).refus_session)],
      ['Signal en cours', sig.signal_pause ? badge(signalNom(sig.signal_pause), 'bad') : badge('aucun', 'ok')]
    ]),
    recents.length
      ? h('div', { class: 'timeline' }, recents.map(r => h('div', {}, h('i', { class: 'dot warn' }), h('div', {}, h('strong', { text: signalNom(r.type) }), h('p', { class: 'muted small', text: r.detail || '' })), h('small', { text: ilya(r.ts) }))))
      : h('p', { class: 'muted small', style: { marginTop: '10px' }, text: 'Aucun signal anti-bot récent.' })
  );
}

/* =====================================================================
   Journal des décisions (/api/crm/flux)
   ===================================================================== */
const DECISION_TONE = { deal: 'ok', autobuy: 'accent', achete: 'ok', alerte: 'warn', rejete: 'neutral', rejet: 'neutral' };
const DECISION_LABEL = { deal: 'Bonne affaire', autobuy: 'Achat assisté', achete: 'Achetée', alerte: 'Alerte', rejete: 'Écartée', rejet: 'Écartée' };
const decisionJournal = code => DECISION_LABEL[code] || code || 'Non renseignée';
function filtresJournal() {
  const q = new URLSearchParams();
  if ($('f-niche').value) q.set('niche', $('f-niche').value);
  if ($('f-decision').value) q.set('decision', $('f-decision').value);
  if ($('f-q').value.trim()) q.set('q', $('f-q').value.trim());
  return { query: q.toString(), reparer: $('f-reparer').checked, decision: $('f-decision').value };
}
async function loadJournal() {
  const { query, reparer, decision } = filtresJournal();
  $('f-reset').hidden = !(query || reparer);
  let rows = await api('api/crm/flux' + (query ? '?' + query : ''));
  if (reparer) rows = rows.filter(estTelephoneAReparer);
  const counts = new Map(), select = $('f-decision');
  for (const row of rows) {
    const code = row.decision || '';
    counts.set(code, (counts.get(code) || 0) + 1);
  }
  const resultats = $('flux-resultats');
  resultats.hidden = false;
  resultats.textContent = num(rows.length) + ' événement' + (rows.length === 1 ? '' : 's');
  $('flux-chips').replaceChildren(...[...counts].sort((a, b) => b[1] - a[1]).map(([code, count]) => {
    const label = decisionJournal(code);
    if (!code || ![...select.options].some(o => o.value === code)) {
      return h('span', { class: 'chip' }, h('b', { text: num(count) }), label);
    }
    return h('button', { type: 'button', class: 'chip' + (decision === code ? ' on' : ''),
      title: 'Filtrer sur « ' + label + ' »', 'aria-pressed': String(decision === code),
      on: { click: () => { select.value = select.value === code ? '' : code; loadView(true); } }
    }, h('b', { text: num(count) }), label);
  }));
  const tb = $('flux').querySelector('tbody');
  if (!rows.length) return emptyRow(tb, 10, query || reparer ? 'Aucun événement ne correspond aux filtres.' : 'Les décisions apparaîtront ici au fil de la veille.');
  tb.replaceChildren(...rows.map(x => h('tr', {},
    h('td', { class: 'dim', text: x.ts ? heure(x.ts) : '—', title: x.ts ? new Date(x.ts * 1000).toLocaleString('fr-FR') : '' }),
    h('td', { class: 'title', title: x.titre || '' }, x.titre || '', ' ', boutonOuvrir(x.url)),
    h('td', {}, badge((x.niche || '').toUpperCase(), x.niche === 'iphone' ? 'info' : 'accent')),
    h('td', {}, badge(decisionJournal(x.decision), DECISION_TONE[x.decision] || 'neutral')),
    h('td', { class: 'wrap', text: x.raison || '' }),
    h('td', { class: 'num', text: euro(x.prix_cts) }),
    h('td', { class: 'num', text: x.euro_par_go ? nf.format(x.euro_par_go) : '—' }),
    h('td', {}, x.score ? badge(x.score, /BONNE|EXCELLENTE/i.test(x.score) ? 'ok' : 'neutral') : '—'),
    h('td', { class: 'dim', text: x.vendeur || '—' }),
    h('td', { class: 'num', text: ms(x.detection_ms) })
  )));
}
$('f-go').onclick = () => loadView(true);
$('f-reset').onclick = () => {
  $('f-niche').value = $('f-decision').value = $('f-q').value = '';
  $('f-reparer').checked = false;
  loadView(true);
};
$('f-q').addEventListener('keydown', e => { if (e.key === 'Enter') loadView(true); });
$('f-niche').onchange = $('f-decision').onchange = () => loadView(true);
if ($('f-reparer')) $('f-reparer').onchange = () => loadView(true);

/* =====================================================================
   Bilan nocturne (/api/rapport/bilan)
   ===================================================================== */
let bilanHeures = 12;
document.querySelectorAll('#bilan-heures button').forEach(b => b.onclick = () => {
  bilanHeures = Number(b.dataset.h);
  document.querySelectorAll('#bilan-heures button').forEach(x => x.classList.toggle('on', x === b));
  loadView(true);
});
async function loadBilan() {
  const b = await api('api/rapport/bilan?heures=' + bilanHeures);
  const an = b.annonces || {}, bl = b.bloquees || {}, ac = b.achats || {}, wd = b.watchdog || {}, rg = b.regles_autocop || {};
  $('bilan-fenetre').textContent = 'Du ' + dateHeure(b.depuis_ts) + ' au ' + dateHeure(b.jusqua_ts) + ((b.sources_lues || []).length ? '' : ' · aucune donnée enregistrée');
  $('bilan-kpis').replaceChildren(
    tile('Annonces analysées', num(an.total), 'DDR5 ' + num(an.ddr5) + ' · iPhone ' + num(an.iphone)),
    tile('Vitesse de détection', ms(b.vitesse_moyenne_detection_ms || null), 'en moyenne'),
    tile('Bloquées', num(bl.total), 'anti-piège ' + num(bl.anti_piege) + ' · vendeur ' + num(bl.score_vendeur)),
    tile('Achats', num(ac.total), 'réels ' + num(ac.reels) + ' · simulés ' + num(ac.simules)),
    tile('Règles d’achat auto', num(rg.actives) + ' / ' + num(rg.total), rg.pause_urgence ? 'pause d’urgence active' : rg.autocop === false ? 'prêtes · autocop coupé' : 'actives')
  );
  const tb = $('bilan-top').querySelector('tbody');
  const top = b.meilleures_affaires || [];
  if (!top.length) emptyRow(tb, 8, 'Aucune bonne affaire sur cette période. Essaie une durée plus longue.');
  else tb.replaceChildren(...top.map(a => h('tr', {},
    h('td', { class: 'title', text: a.titre, title: a.titre }),
    h('td', {}, badge((a.niche || '').toUpperCase(), a.niche === 'iphone' ? 'info' : 'accent')),
    h('td', { class: 'num', text: eur(a.prix_euros) }),
    h('td', { class: 'num', text: eur(a.argus_euros) }),
    h('td', { class: 'num ' + tone(a.marge_estimee), text: signeE(a.marge_estimee) }),
    h('td', {}, a.score_affaire ? badge(a.score_affaire, 'ok') : '—'),
    h('td', { class: 'num', text: ms(a.detection_ms) }),
    h('td', { class: 'row-actions' }, boutonOuvrir(a.url))
  )));
  const al = wd.alertes || {}, ss = b.sante_session || {};
  $('bilan-sys').replaceChildren(dl([
    ['État', badge(motEtat(wd.statut), statutTone(wd.statut))],
    ['Mode', b.dry_run ? 'Simulation' : 'Réel'],
    ['En marche depuis', duree(wd.uptime_s)],
    ['Recherches', num(wd.scans)],
    ['Dernière recherche', wd.dernier_scan_iso ? dateHeure(Date.parse(wd.dernier_scan_iso) / 1000) : 'aucune'],
    ['Erreurs', num(wd.erreurs) + (wd.erreurs_consecutives ? ', dont ' + num(wd.erreurs_consecutives) + ' à la suite' : '')],
    ['Redémarrages', num(wd.redemarrages)],
    ['Captchas', num(al.captcha)],
    ['Demandes 3D Secure', num(al['3ds'])],
    ['Sessions expirées', num(al.expiration_session)],
    ['Session d’achat', motEtat(ss.etat)]
  ]));
}

/* =====================================================================
   Stock & P&L
   ===================================================================== */
for (const s of STATUTS) {
  $('s-statut').append(h('option', { value: s, text: STATUT_LABEL[s] }));
  document.querySelector('#deal-form [name=statut]').append(h('option', { value: s, text: STATUT_LABEL[s] }));
}
$('s-statut').onchange = () => loadView(true);
if ($('s-reparer')) $('s-reparer').onchange = () => loadView(true);
let dragId = null;
function afficherRotation(r) {
  S.argus = r?.argus || [];
  const lignes = r?.bilan || [];
  const afficher = (v, unite) => v == null ? '—' : num(v) + unite;
  const montant = v => v == null ? '—' : euro(v);
  $('rotation').replaceChildren(...lignes.map(x => h('tr', {},
    [x.niche.toUpperCase(), euro(x.stock), x.ventes, afficher(x.delai, ' j'),
     afficher(x.roi, ' %'), montant(x.prix), montant(x.marge)].map((v, i) => h('td', i ? { class: 'num', text: v } : {}, i ? null : badge(v, x.niche === 'iphone' ? 'info' : 'accent'))))));
  if (!lignes.length) emptyRow($('rotation'), 7, r ? 'Ajoute un deal pour suivre la rotation du stock.' : 'Rotation indisponible pour le moment.');
  $('dormants').textContent = r?.dormants.length ? 'En stock depuis 30 jours ou plus · ' +
    r.dormants.map(x => x.titre + ' (' + x.jours + ' j)').join(' · ') : '';
  const fonds = $('fonds');
  const t = r?.tresorerie;
  fonds.placeholder = t ? euro(t.capital_initial_cts) : 'Indisponible';
  fonds.oninput = () => {
    const zone = $('liquidites'), kpis = $('fonds-kpis');
    if (!t) { zone.textContent = 'trésorerie indisponible'; kpis.replaceChildren(); return; }
    const simulation = fonds.value.trim() !== '';
    const capital = simulation ? eurosEnCts(fonds.value) : t.capital_initial_cts;
    if (!Number.isSafeInteger(capital)) { zone.textContent = 'capital invalide'; kpis.replaceChildren(); return; }
    const disponible = t.cash_disponible_cts + capital - t.capital_initial_cts;
    const budget = simulation ? Math.max(0, disponible - t.reserve_securite_cts) : t.budget_prochain_achat_cts;
    zone.textContent = (simulation ? 'simulation' : t.source_reglages === 'defaut' ? 'capital par défaut' : 'capital enregistré') +
      (t.nb_vendus_sans_prix ? ' · ' + num(t.nb_vendus_sans_prix) + ' vente(s) sans prix à compléter' : '');
    kpis.replaceChildren(
      tile('Disponible', euro(disponible), 'capital ' + euro(capital) + ' compris', { cls: disponible < 0 ? 'neg' : '' }),
      tile('Prochain achat', euro(budget), 'après réserve de ' + euro(t.reserve_securite_cts)),
      tile('Immobilisé', euro(t.immobilise_total_cts), t.nb_vendus_sans_prix ? 'stock et ventes sans prix' : 'stock non vendu'),
      tile('En attente', euro(t.cash_en_transit_cts), 'ventes pas encore encaissées'));
  };
  fonds.oninput();
}

function outilsAnnonce(titre, niche, prix, marge, source, defauts = []) {
  const sortie = h('div');
  const generer = plateforme => {
    const nom = titre.trim().replace(/\s+/g, ' ');
    const objet = nom.toLowerCase().includes(niche) ? nom : niche.toUpperCase() + ' ' + nom;
    const etat = niche === 'iphone' ? 'Batterie, écran et Face ID : [tests à indiquer].' :
      'Format, capacité et fréquence : [à préciser].';
    const texte = [objet.slice(0, 80), '', 'Je vends ' + objet + '.', etat,
      defauts.length ? 'Points à vérifier avant vente : ' + defauts.join(', ') + '.' : 'État et défauts : [à compléter].',
      plateforme === 'Vinted' ? 'Écrivez-moi sur Vinted pour toute question.' :
        'Contact via la messagerie Leboncoin. Remise ou livraison à convenir.'].join('\n');
    const champ = h('textarea', { rows: 7, 'aria-label': 'Brouillon ' + plateforme });
    champ.value = texte;
    sortie.replaceChildren(h('label', { class: 'field' }, plateforme + ' · À relire avant publication', champ),
      h('button', { type: 'button', class: 'btn sm', text: 'Copier le texte', on: { click: async () => {
        try { await navigator.clipboard.writeText(champ.value); toast('Texte copié'); }
        catch { champ.select(); toast('Utilise Ctrl+C'); }
      } } }));
  };
  return h('div', {}, h('p', { class: 'muted', text: prix > 0 ?
    source + ' · ' + euro(prix) + ' · Marge estimée ' + (Number.isFinite(marge) ? signe(marge) : '—') : 'Prix à vérifier' }),
    ['Vinted', 'Leboncoin'].map(p => h('button', { type: 'button', class: 'btn ghost sm',
      text: 'Brouillon ' + p, on: { click: () => generer(p) } })), sortie);
}

async function loadStock() {
  let [rows, o, kan, rp, sc, rh, rotation] = await settle([
    api('api/crm/inventaire' + ($('s-statut').value ? '?statut=' + $('s-statut').value : '')),
    api('api/crm/overview'), api('api/stock/kanban'), api('api/stock/repricing'),
    api('api/colis/suivi' + (SC.filtre === 'actifs' ? '?actifs=1' : '')), api('api/rentabilite/horaire'), api('api/crm/rotation')
  ], 'stock');
  afficherRotation(rotation);
  renderRentabilite(rh);
  const veille = renderVeilleStock(rp);
  renderSuiviColis(sc, rows || S.inventaire);
  if (!rows) throw Error('Inventaire indisponible');
  S.inventaire = rows;
  const filtreReparer = $('s-reparer') && $('s-reparer').checked;
  if (filtreReparer) rows = rows.filter(estTelephoneAReparer);
  const recherche = $('s-q') ? $('s-q').value.trim().toLowerCase() : '';
  if (recherche) {
    const compact = recherche.replace(/[\s-]/g, '');
    rows = rows.filter(r => [r.titre, r.vendeur, r.notes].some(v => String(v || '').toLowerCase().includes(recherche))
      || (compact && /^\d+$/.test(compact) && String(r.imei || '').includes(compact)));
  }
  if (!$('s-statut').value) $('nav-stock').textContent = S.inventaire.filter(r => r.statut !== 'vendu' && r.statut !== 'annule').length || '';
  const actifs = rows.filter(r => r.statut !== 'vendu' && r.statut !== 'annule').length;
  const investi = filtreReparer ? rows.reduce((a, r) => a + (r.cout_total_cts || 0), 0) : (o && o.investi_cts);
  const realise = filtreReparer ? rows.reduce((a, r) => a + (r.marge_realisee_cts || 0), 0) : (o && o.pnl_realise_cts);
  const latent = filtreReparer ? rows.reduce((a, r) => a + (r.marge_latente_cts || 0), 0) : (o && o.pnl_latent_cts);
  const roi = filtreReparer ? (investi ? Math.round(realise / investi * 1000) / 10 : 0) : (o && o.roi_pct);
  if (o || filtreReparer) $('pnl').replaceChildren(...[
    tile('Investi', euro(investi), rows.length + ' deal(s)'),
    tile('Réalisé', signe(realise), 'marge sur ventes', { cls: tone(realise) }),
    tile('Latent', signe(latent), 'si tout part au prix estimé', { cls: tone(latent) }),
    tile('ROI', pct(roi), 'réalisé / investi', { cls: tone(roi) }),
    tile('En cours', num(actifs), 'pièces non vendues'),
    rp && tile('À repricer', num(veille.props.length), 'en ligne depuis > ' + num(rp.jours_stagnation) + ' j', { cls: veille.props.length ? 'neg' : '' }),
    rp && tile('Colis en retard', num(veille.colis.length), 'en transit > ' + num(rp.jours_retard_colis) + ' j', { cls: veille.colis.length ? 'neg' : '' })
  ].filter(Boolean));
  // Kanban glisser-déposer
  const kb = $('kanban');
  kb.replaceChildren();
  for (const st of STATUTS) {
    const items = rows.filter(r => r.statut === st);
    const somme = items.reduce((a, r) => a + (r.cout_total_cts || 0), 0);
    const col = h('div', { class: 'kcol' + (items.length ? '' : ' vide'), dataset: { statut: st } },
      h('div', { class: 'kcol-head' }, h('h3', {}, badge(STATUT_LABEL[st], STATUT_TONE[st]), h('small', { text: String(items.length) })), h('small', { text: euro(somme) })));
    col.addEventListener('dragover', e => { e.preventDefault(); col.classList.add('drop'); });
    col.addEventListener('dragleave', () => col.classList.remove('drop'));
    col.addEventListener('drop', async e => {
      e.preventDefault(); col.classList.remove('drop');
      const id = dragId; dragId = null;
      const deal = S.inventaire.find(d => String(d.id) === String(id));
      if (!deal || deal.statut === st) return;
      try { await api('api/crm/inventaire/' + id, { statut: st }, 'PATCH'); toast('« ' + deal.titre + ' » → ' + STATUT_LABEL[st]); }
      catch (err) { toast(err.message); }
      loadView(true);
    });
    for (const x of items) {
      const m = x.statut === 'vendu' ? x.marge_realisee_cts : x.marge_latente_cts;
      const card = h('button', { type: 'button', class: 'kcard', draggable: 'true', on: { click: () => ouvrirDeal(x) } },
        h('strong', { text: x.titre }),
        h('span', { class: 'kmeta' }, h('span', { text: (x.niche || '').toUpperCase() + ' · ' + euro(x.cout_total_cts) }), sansPrixVente(x) ? h('b', { class: 'warn', text: 'prix à saisir' }) : h('b', { class: tone(m), text: x.statut === 'annule' ? '—' : signe(m) })),
        veille.badges(x));
      card.addEventListener('dragstart', e => { dragId = x.id; card.classList.add('dragging'); e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', String(x.id)); });
      card.addEventListener('dragend', () => card.classList.remove('dragging'));
      col.append(card);
    }
    kb.append(col);
  }
  // Marge par deal (divergent)
  const marges = rows.filter(r => r.statut !== 'annule' && !sansPrixVente(r)).map(r => {
    const v = r.statut === 'vendu' ? r.marge_realisee_cts : r.marge_latente_cts;
    return { label: r.titre, value: v, display: signe(v), tip: [{ label: 'Statut', value: STATUT_LABEL[r.statut] || r.statut }, { label: 'Coût total', value: euro(r.cout_total_cts) }, { label: r.statut === 'vendu' ? 'Revente réelle' : 'Revente estimée', value: euro(r.statut === 'vendu' ? r.prix_revente_reel_cts : r.prix_revente_estime_cts) }, { label: 'Marge', value: signe(v) }] };
  }).sort((a, b) => b.value - a.value).slice(0, 14);
  $('marge-legend').replaceChildren(h('span', {}, h('i', { class: 'l2' }), 'Gain'), h('span', {}, h('i', { class: 'lb' }), 'Perte'));
  S.redraw.marges = () => C.diverging($('marge-chart'), marges, { empty: 'Ajoute un deal pour suivre sa marge.', label: 'Marge par deal' });
  if (S.view === 'stock') S.redraw.marges();
  if (kan) {
    const cap = ETAPES.filter(([k]) => k !== 'vendu').map(([k, lab], i) => ({ label: lab, value: (kan[k] || {}).capital_immobilise_cts || 0, display: euro((kan[k] || {}).capital_immobilise_cts) + ' · ' + num((kan[k] || {}).nombre), color: ETAPE_COULEUR(i) }));
    $('capital').replaceChildren(C.hbars(cap));
  }
  // Tableau
  const tb = $('stock').querySelector('tbody');
  if (!rows.length) return emptyRow(tb, 7, 'Aucun deal. Ajoute ton premier achat pour suivre le P&L.');
  tb.replaceChildren(...rows.map(x => {
    const vendu = x.statut === 'vendu';
    const m = vendu ? x.marge_realisee_cts : x.marge_latente_cts;
    return h('tr', {},
      h('td', { class: 'title', text: x.titre, title: x.titre }),
      h('td', {}, badge((x.niche || '').toUpperCase(), x.niche === 'iphone' ? 'info' : 'accent')),
      h('td', { class: 'num', text: euro(x.prix_achat_cts) }),
      h('td', { class: 'num', text: euro(x.cout_total_cts) }),
      h('td', {}, badge(STATUT_LABEL[x.statut] || x.statut, STATUT_TONE[x.statut]), veille.badges(x)),
      h('td', { class: 'num' }, x.statut === 'annule' ? '—' : sansPrixVente(x) ? h('span', { class: 'warn', text: 'prix à saisir' }) : h('span', { class: tone(m), text: signe(m) }), vendu || x.statut === 'annule' ? '' : h('small', { class: 'muted', text: ' latente' })),
      h('td', { class: 'row-actions' },
        h('button', { type: 'button', class: 'btn ghost sm', title: 'Étiquette avec code-barres', on: { click: () => ouvrirEtiquette(x) } }, icon('receipt'), 'Étiquette'),
        h('button', { type: 'button', class: 'btn ghost sm', title: 'Éditer', on: { click: () => ouvrirDeal(x) } }, icon('edit'), 'Éditer'),
        boutonConfirm('Supprimer', async () => { await api('api/crm/inventaire/' + x.id, undefined, 'DELETE'); toast('Deal supprimé'); loadView(true); }))
    );
  }));
}

const sansPrixVente = x => x.statut === 'vendu' && (x.prix_revente_reel_cts === null || x.prix_revente_reel_cts === undefined);

/* Repricing & colis (/api/stock/repricing) : propositions seulement, rien n'est appliqué. */
function renderVeilleStock(rp) {
  const props = (rp && rp.propositions_repricing) || [], colis = (rp && rp.colis_en_retard) || [];
  // Les identifiants ne sont comparables que si l'analyse lit l'inventaire CRM.
  const parId = rp && rp.source === 'crm';
  const index = list => { const m = new Map(); for (const it of list) { if (parId) m.set('#' + it.id, it); m.set('t:' + it.titre, it); } return m; };
  const iProps = index(props), iColis = index(colis);
  const chercher = (m, x) => (parId && m.get('#' + x.id)) || m.get('t:' + x.titre);
  const badges = x => {
    const out = [];
    const p = chercher(iProps, x), c = chercher(iColis, x);
    if (p) out.push(h('span', { class: 'badge warn reprice', title: (p.motif || '') + ' · actuel ' + eur(p.prix_actuel_eur) + ' · plancher ' + eur(p.plancher_eur) + ' (marge min ' + eur(p.marge_min_eur) + ')', text: '−' + nf.format(p.baisse_pct) + ' % · ' + eur(p.prix_propose_eur) }));
    if (c) out.push(h('span', { class: 'badge bad late', title: c.alerte || '', text: Math.floor(c.jours_en_transit) + ' j en transit' }));
    return out.length ? h('span', { class: 'chips' }, out) : null;
  };
  $('stock-veille').hidden = !props.length && !colis.length;
  $('colis-card').hidden = !colis.length;
  $('reprice-card').hidden = !props.length;
  if (colis.length) {
    $('colis-count').textContent = colis.length + ' > ' + rp.jours_retard_colis + ' j';
    $('colis-sub').textContent = 'vérifier au point relais';
    $('colis').replaceChildren(h('div', { class: 'mini' }, colis.slice(0, 6).map(c => h('div', { title: c.alerte || '' },
      h('strong', { text: c.titre, title: c.titre }),
      h('small', { text: [c.point_relais && c.transporteur && c.point_relais.includes(c.transporteur) ? '' : c.transporteur, c.point_relais, eur(c.capital_immobilise_eur) + ' immobilisés'].filter(Boolean).join(' · ') }),
      h('span', { class: 'num warn', text: Math.floor(c.jours_en_transit) + ' j' })))));
  }
  if (props.length) {
    $('reprice-sub').textContent = 'en ligne > ' + rp.jours_stagnation + ' j · baisse ' + nf.format(rp.baisse_min_pct) + '–' + nf.format(rp.baisse_max_pct) + ' %';
    $('reprice').replaceChildren(h('div', { class: 'mini' }, props.slice(0, 6).map(p => h('div', { title: p.motif || '' },
      h('strong', { text: p.titre, title: p.titre }),
      h('small', { text: Math.floor(p.jours_en_ligne) + ' j en ligne · marge ' + eur(p.marge_actuelle_eur) + ' → ' + eur(p.marge_proposee_eur) + ' · plancher ' + eur(p.plancher_eur) }),
      h('span', { class: 'num reprice-line' }, h('s', { text: eur(p.prix_actuel_eur) }), h('b', { text: eur(p.prix_propose_eur) }))))));
  }
  return { props, colis, badges };
}

/* Suivi colis multi-transporteurs (/api/colis/suivi, POST /api/colis/enregistrer).
   Clés alignées sur suivi_colis.TRANSPORTEURS / STATUTS ; le serveur revalide tout. */
const COLIS_TRANSPORTEURS = {
  mondial_relay: ['Mondial Relay', 'MR', '8 à 12 chiffres'],
  vinted_go: ['Vinted Go', 'VG', '8 à 32 lettres ou chiffres'],
  chronopost_shop2shop: ['Chronopost Shop2Shop', 'CP', 'ex. XY123456789FR'],
  colissimo: ['Colissimo', 'CO', '11 à 15 lettres ou chiffres'],
  relais_colis: ['Relais Colis', 'RC', '10 à 16 lettres ou chiffres'],
  autre: ['Autre', '··', '6 à 32 lettres ou chiffres']
};
const COLIS_STATUTS = {
  etiquette_creee: ['Étiquette créée', 'neutral'],
  depose: ['Déposé', 'info'],
  en_transit: ['En transit', 'info'],
  disponible_relais: ['En point relais', 'accent'],
  livre: ['Livré', 'ok'],
  litige: ['Litige', 'bad'],
  retour: ['Retour', 'warn']
};
const COLIS_ALERTES = { non_depose: 'Non déposé > 48 h', transit_long: 'Transit > 7 j', relais_trop_long: 'Relais > 5 j' };
// Pages de suivi officielles uniquement (ouvertes sur clic, jamais chargées par le tableau).
const COLIS_SUIVI_OK = /^https:\/\/(www\.)?(mondialrelay\.fr|vintedgo\.com|chronoshop2shop\.fr|laposte\.fr|relaiscolis\.com)\//;
const SC = { filtre: 'actifs' };
function dureeStatut(heures) {
  const hh = Number(heures) || 0;
  if (hh < 1) return '< 1 h';
  if (hh < 24) return Math.round(hh) + ' h';
  return nf.format(hh / 24) + ' j';
}
function renderSuiviColis(sc, deals) {
  const tb = $('sc-table').querySelector('tbody');
  if (!sc) {
    $('sc-sub').textContent = 'service de suivi hors ligne';
    $('sc-transporteurs').replaceChildren();
    return emptyRow(tb, 8, 'Lecture du suivi impossible pour le moment, nouvel essai au prochain rafraîchissement.');
  }
  const colis = sc.colis || [], parId = new Map((deals || []).map(d => [String(d.id), d]));
  $('sc-sub').textContent = SC.filtre === 'actifs' ? num(sc.nb) + ' en cours' : num(sc.nb) + ' colis · ' + num(sc.nb_actifs) + ' en cours';
  const critiques = (sc.alertes || []).filter(a => a.gravite === 'critique').length;
  const chips = [];
  if (sc.nb_alertes) chips.push(badge(num(sc.nb_alertes) + ' alerte(s) de délai', critiques ? 'bad' : 'warn'));
  for (const [k, n] of Object.entries(sc.par_transporteur || {})) {
    if (n) chips.push(h('span', { class: 'chip' }, (COLIS_TRANSPORTEURS[k] || [k])[0], h('b', { text: num(n) })));
  }
  $('sc-transporteurs').replaceChildren(...chips);
  if (!colis.length) return emptyRow(tb, 8, SC.filtre === 'actifs' ? 'Aucun colis en cours. Enregistre un numéro de suivi pour surveiller les délais.' : 'Aucun colis enregistré.');
  tb.replaceChildren(...colis.map(c => {
    const [tl, abbr] = COLIS_TRANSPORTEURS[c.transporteur] || [c.transporteur || '—', '··'];
    const [sl, st] = COLIS_STATUTS[c.statut] || [c.statut || '—', 'neutral'];
    const deal = c.deal_id !== undefined && c.deal_id !== null ? parId.get(String(c.deal_id)) : null;
    const titre = c.titre || (deal && deal.titre) || '';
    const alertes = c.alertes || [];
    const url = COLIS_SUIVI_OK.test(c.url_suivi || '') ? c.url_suivi : '';
    const sel = h('select', { class: 'sel-sm', 'aria-label': 'Mettre à jour le statut du colis ' + (c.numero || '') },
      h('option', { value: '', text: 'Statut…' }),
      Object.entries(COLIS_STATUTS).filter(([k]) => k !== c.statut).map(([k, [lab]]) => h('option', { value: k, text: lab })));
    sel.onchange = async () => {
      if (!sel.value) return;
      sel.disabled = true;
      try { await api('api/colis/enregistrer', { id: c.id, statut: sel.value }); toast('Colis ' + c.numero + ' → ' + COLIS_STATUTS[sel.value][0]); }
      catch (err) { toast(err.message); sel.disabled = false; sel.value = ''; return; }
      loadView(true);
    };
    return h('tr', { class: alertes.length ? 'has-alert' : null },
      h('td', {}, h('span', { class: 'carrier' }, h('i', { class: 'carrier-mark', 'aria-hidden': 'true', text: abbr }), h('span', { text: tl }))),
      h('td', { class: 'mono', text: c.numero || '—' }),
      h('td', { class: 'title', title: titre + (c.point_relais ? ' · ' + c.point_relais : '') }, titre || '—', deal ? h('small', { class: 'muted', text: ' #' + deal.id }) : null),
      h('td', { class: 'dim', title: c.sens === 'sortant' ? 'Vente expédiée à un acheteur' : 'Achat en route vers toi', text: c.sens === 'sortant' ? 'Sortant' : 'Entrant' }),
      h('td', {}, badge(sl, st)),
      h('td', { class: 'num' + (alertes.length ? ' late-tx' : ''), title: 'Depuis le dernier changement de statut', text: dureeStatut(c.heures_statut) }),
      h('td', {}, alertes.length
        ? h('span', { class: 'chips tight' }, alertes.map(a => h('span', { class: 'badge ' + (a.gravite === 'critique' ? 'bad' : 'warn'), title: a.message || '', text: COLIS_ALERTES[a.type] || a.type })))
        : h('span', { class: 'dim', text: '—' })),
      h('td', { class: 'row-actions' }, sel,
        h('button', { type: 'button', class: 'btn ghost sm icon-only', title: 'Copier le numéro', 'aria-label': 'Copier le numéro ' + (c.numero || ''), on: { click: () => copier(c.numero || '', 'Numéro de suivi copié') } }, icon('copy')),
        url ? h('button', { type: 'button', class: 'btn ghost sm icon-only', title: 'Suivi ' + tl, 'aria-label': 'Ouvrir le suivi ' + tl, on: { click: () => window.open(url, '_blank', 'noopener,noreferrer') } }, icon('external')) : null));
  }));
}
document.querySelectorAll('#sc-filtre button').forEach(b => b.onclick = () => {
  SC.filtre = b.dataset.f;
  document.querySelectorAll('#sc-filtre button').forEach(x => x.classList.toggle('on', x === b));
  loadView(true);
});
$('colis-transporteur').replaceChildren(...Object.entries(COLIS_TRANSPORTEURS).map(([k, [lab]]) => h('option', { value: k, text: lab })));
$('colis-statut').replaceChildren(...Object.entries(COLIS_STATUTS).map(([k, [lab]]) => h('option', { value: k, text: lab })));
const majHintColis = () => { $('colis-numero').placeholder = (COLIS_TRANSPORTEURS[$('colis-transporteur').value] || ['', '', ''])[2]; };
$('colis-transporteur').onchange = majHintColis;
$('colis-deal').onchange = () => {
  const d = (S.inventaire || []).find(x => String(x.id) === $('colis-deal').value);
  if (d) $('colis-form').elements.sens.value = d.statut === 'vendu' || d.statut === 'en_vente' ? 'sortant' : 'entrant';
};
function ouvrirColis() {
  const f = $('colis-form'); f.reset();
  const out = f.querySelector('output'); out.textContent = ''; out.className = '';
  $('colis-deal').replaceChildren(h('option', { value: '', text: 'Aucun' }),
    ...(S.inventaire || []).filter(d => d.statut !== 'annule').map(d => h('option', { value: String(d.id), text: '#' + d.id + ' · ' + (d.titre || '') + ' · ' + (STATUT_LABEL[d.statut] || d.statut || '') })));
  majHintColis();
  $('colis-modal').showModal();
  f.elements.numero.focus();
}
$('sc-add').onclick = ouvrirColis;
$('colis-close').onclick = $('colis-x').onclick = () => $('colis-modal').close();
$('colis-form').onsubmit = async e => {
  e.preventDefault();
  const f = e.target, out = f.querySelector('output');
  const d = Object.fromEntries(new FormData(f));
  const deal = d.deal_id ? (S.inventaire || []).find(x => String(x.id) === d.deal_id) : null;
  const corps = { transporteur: d.transporteur, numero: d.numero, sens: d.sens, statut: d.statut, titre: String(d.titre || '').trim() || (deal ? deal.titre || '' : ''), point_relais: d.point_relais || '' };
  if (deal) { corps.deal_id = deal.id; if (deal.niche) corps.niche = deal.niche; }
  out.textContent = ''; out.className = '';
  try {
    const r = await api('api/colis/enregistrer', corps);
    $('colis-modal').close();
    toast('Colis ' + r.numero + ' enregistré · ' + (COLIS_TRANSPORTEURS[r.transporteur] || [r.transporteur])[0]);
    if (S.view === 'stock') loadView(true);
  } catch (err) { out.textContent = err.message; out.className = 'bad'; }
};

/* =====================================================================
   Rentabilité (/api/rentabilite/tableau) : ce que chaque vente a vraiment rapporté
   ===================================================================== */
const MG = { periode: 'mois' };
const joursTxt = v => v === null || v === undefined ? '—' : nf.format(v) + ' j';
const MG_PERIODES = { mois: 'ce mois-ci', trimestre: 'ce trimestre', annee: 'cette année', tout: 'au total' };
const mgQuery = () => 'periode=' + MG.periode + '&niche=' + $('mg-niche').value;
async function loadMarges() {
  const statut = $('mg-status');
  if (statut && !S.prete.marges) {
    statut.hidden = false;
    statut.textContent = 'Chargement de la rentabilité…';
  }
  const q = mgQuery();
  try {
    const r = await api('api/rentabilite/tableau?' + q);
    if (q === mgQuery()) {
      renderMarges(r);  // filtre changé pendant l'attente : loadView relit
      MG.affiche = q;
    }
  } catch (err) {
    if (q !== mgQuery()) return;
    if (MG.affiche === q) throw err;
    S.erreur.marges = S.erreur.marges || err;
    MG.affiche = null;
    $('mg-kpis').replaceChildren();
    $('mg-partage').replaceChildren();
    $('mg-rep').replaceChildren();
    $('mg-rep-sub').textContent = '';
    delete S.redraw.marges_mois;
    $('mg-mois').replaceChildren();
    $('mg-stock').replaceChildren();
    $('mg-stock-sub').textContent = '';
    $('mg-niches-carte').hidden = true;
    $('mg-niches').querySelector('tbody').replaceChildren();
    $('mg-ventes-sub').textContent = '';
    $('mg-ventes').querySelector('tbody').replaceChildren();
    $('mg-mention').textContent = '';
    if (statut) {
      statut.hidden = false;
      statut.textContent = 'La rentabilité n\'a pas pu être lue. Réessaie dans un instant.';
    }
  }
}
async function ouvrirDealParId(id) {
  try {
    const deal = (await api('api/crm/inventaire')).find(d => d.id === id);
    if (deal) ouvrirDeal(deal); else toast('Article introuvable, recharge la page');
  } catch (err) { toast(err.message); }
}
const lienDeal = x => h('button', { type: 'button', class: 'lien-deal', title: x.titre, text: x.titre, on: { click: () => ouvrirDealParId(x.id) } });
function renderMarges(r) {
  const t = r.total, rep = r.reparations, st = r.stock, quand = MG_PERIODES[MG.periode];
  const vide = 'Aucune vente ' + quand + '. Passe un article en « Vendu » avec son prix réel pour le voir ici.';
  const statut = $('mg-status');
  if (statut) { statut.hidden = true; statut.textContent = ''; }
  $('mg-mention').textContent = r.mention;
  $('mg-kpis').replaceChildren(
    tile('Bénéfice net', t.nb ? signe(t.net_cts) : '—', t.nb ? 'en moyenne ' + signe(t.net_moyen_cts) + ' par vente' : 'aucune vente ' + quand, { cls: tone(t.net_cts) }),
    tile('Encaissé', euro(t.vente_cts), num(t.nb) + (t.nb > 1 ? ' ventes' : ' vente') + (t.nb_pertes ? ' · ' + num(t.nb_pertes) + ' à perte' : '')),
    tile('Marge nette', pct(t.marge_pct), 'part du prix de vente gardée', { cls: tone(t.net_cts) }),
    tile('Retour sur mise', pct(t.roi_pct), 'bénéfice / argent dépensé', { cls: tone(t.net_cts) }),
    tile('Réparations', euro(rep.total_cts), rep.nb ? num(rep.nb) + (rep.nb > 1 ? ' articles' : ' article') + ' · ' + euro(rep.moyenne_cts) + ' en moyenne' : 'aucune réparation vendue'),
    tile('Délai de vente', joursTxt(t.jours_moyens), 'de l\'entrée en stock à la vente'));

  // Répartition : le net n'a pas de segment quand il est négatif, la perte est écrite en toutes lettres.
  const parts = [['Achat', t.achat_cts, 'var(--series-1)'], ['Frais Vinted', t.frais_cts, 'color-mix(in srgb, var(--series-1) 55%, var(--surface-3))'],
    ['Réparation', t.reparation_cts, 'var(--warn)'], ['URSSAF', t.cotisations_cts, 'color-mix(in srgb, var(--muted) 60%, var(--surface-3))'],
    [t.net_cts < 0 ? 'Perte' : 'Bénéfice net', t.net_cts, 'var(--series-2)']];
  $('mg-partage').replaceChildren(...(t.nb ? [
    C.stack(parts.map(([label, value, color]) => ({ label, value, color, tip: [{ label: 'Montant', value: euro(value) }] }))),
    h('div', { class: 'dl' }, parts.map(([label, value, color]) => h('div', {},
      h('span', {}, h('i', { class: 'dot', style: { background: value > 0 ? color : 'transparent', boxShadow: 'none' } }), label),
      h('b', { class: value < 0 ? 'neg' : '', text: euro(value) + (t.vente_cts ? ' · ' + pct(Math.round(1000 * value / t.vente_cts) / 10) : '') }))))
  ] : [empty(vide)]));

  $('mg-rep-sub').textContent = rep.part_pct === null ? '' : pct(rep.part_pct) + ' du prix de vente des articles réparés';
  $('mg-rep').replaceChildren(rep.par_type.length
    ? dl(rep.par_type.map(x => [x.libelle + (x.nb ? ' × ' + num(x.nb) : ''), euro(x.cout_cts)]))
    : empty('Aucune réparation sur les articles vendus ' + quand + '.'));

  const mois = r.par_mois.filter((m, i, l) => l.slice(0, i + 1).some(x => x.nb));
  S.redraw.marges_mois = () => C.diverging($('mg-mois'), mois.map(m => ({
    label: new Date(m.mois + '-15T12:00:00').toLocaleDateString('fr-FR', { month: 'long', year: 'numeric' }), value: m.net_cts, display: m.nb ? signe(m.net_cts) : '—',
    tip: [{ label: 'Bénéfice net', value: signe(m.net_cts) }, { label: 'Encaissé', value: euro(m.vente_cts) }, { label: 'Ventes', value: num(m.nb) }]
  })), { empty: 'Aucune vente sur les 12 derniers mois.', label: 'Bénéfice net par mois' });
  if (S.view === 'marges') S.redraw.marges_mois();

  $('mg-stock-sub').textContent = st.nb ? num(st.nb) + (st.nb > 1 ? ' articles' : ' article') : '';
  $('mg-stock').replaceChildren(st.nb || st.nb_a_suivre ? dl([['Argent immobilisé', euro(st.cout_cts)],
    ['Bénéfice attendu au prix estimé', h('b', { class: tone(st.marge_attendue_cts), text: signe(st.marge_attendue_cts) })],
    st.sans_estimation && ['Sans prix de revente estimé', num(st.sans_estimation)]]) : empty('Le stock est vide.'));
  if (st.nb_a_suivre) $('mg-stock').append(h('h3', { class: 'section-title', text: 'À corriger · ' + num(st.nb_a_suivre) }),
    h('ul', { class: 'mg-suivre' }, st.a_suivre.map(x => h('li', {}, lienDeal(x),
      h('span', { class: x.marge_cts === null ? 'muted' : 'neg', text: x.motif + (x.marge_cts === null ? '' : ' · ' + signe(x.marge_cts)) })))));

  $('mg-niches-carte').hidden = r.par_niche.length < 2;
  $('mg-niches').querySelector('tbody').replaceChildren(...r.par_niche.map(n => h('tr', {},
    h('td', {}, badge((n.niche || '?').toUpperCase(), n.niche === 'iphone' ? 'info' : 'accent')),
    h('td', { class: 'num' }, h('b', { class: tone(n.net_cts), text: signe(n.net_cts) })),
    h('td', { class: 'num dim', text: pct(n.marge_pct) }),
    ...[num(n.nb), euro(n.vente_cts), euro(n.reparation_cts)].map(v => h('td', { class: 'num', text: v })),
    ...[pct(n.roi_pct), joursTxt(n.jours_moyens)].map(v => h('td', { class: 'num dim', text: v })))));

  const tb = $('mg-ventes').querySelector('tbody');
  $('mg-ventes-sub').textContent = r.ventes.length ? 'clique un article pour le corriger' : '';
  if (!r.ventes.length) return emptyRow(tb, 11, vide);
  tb.replaceChildren(...r.ventes.map(v => h('tr', {},
    h('td', { class: 'title' }, lienDeal(v)),
    h('td', { class: 'num' }, h('b', { class: tone(v.net_cts), text: signe(v.net_cts) })),
    h('td', { class: 'num dim', text: pct(v.marge_pct) }),
    ...[v.vente_cts, v.achat_cts + v.frais_cts, v.reparation_cts, v.cotisations_cts].map(x => h('td', { class: 'num', text: euro(x) })),
    ...[pct(v.roi_pct), joursTxt(v.jours), v.ecart_prevu_cts === null ? '—' : signe(v.ecart_prevu_cts)].map(x => h('td', { class: 'num dim', text: x })),
    h('td', {}, v.vendu_at ? new Date(v.vendu_at * 1000).toLocaleDateString('fr-FR', { timeZone: 'Europe/Paris' }) : '—', v.plateforme ? h('small', { class: 'muted', text: ' · ' + v.plateforme }) : ''))));
}
document.querySelectorAll('#mg-periode button').forEach(b => b.onclick = () => {
  MG.periode = b.dataset.periode;
  document.querySelectorAll('#mg-periode button').forEach(x => { x.classList.toggle('on', x === b); x.setAttribute('aria-pressed', String(x === b)); });
  loadView(true);
});
$('mg-niche').onchange = () => loadView(true);

let DEAL_EDITE = null;
const CTS_FIELDS = ['prix_achat_cts', 'frais_vinted_cts', 'cout_reparation_cts', 'prix_revente_estime_cts', 'prix_revente_reel_cts'];
function ouvrirDeal(x) {
  const f = $('deal-form'); f.reset();
  f.querySelector('output').textContent = '';
  $('deal-title').textContent = x ? 'Modifier le deal' : 'Nouveau deal';
  if (x) for (const k of ['id', 'titre', 'niche', 'statut', 'url', 'vendeur', 'notes', 'imei', 'plateforme_vente']) if (f.elements[k]) f.elements[k].value = x[k] ?? '';
  DEAL_EDITE = x || null;
  for (const k of CTS_FIELDS) {
    const v = x ? x[k] : (k === 'prix_revente_reel_cts' ? null : 0);
    f.elements[k].value = v === null || v === undefined ? '' : String((v / 100).toFixed(2)).replace('.', ',');
  }
  apercuDeal();
  $('deal-modal').showModal();
  f.elements.titre.focus();
}
function apercuDeal() {
  const f = $('deal-form'), v = k => euros(f.elements[k].value) || 0;
  const cout = v('prix_achat_cts') + v('frais_vinted_cts') + v('cout_reparation_cts');
  const reel = euros(f.elements.prix_revente_reel_cts.value);
  const rev = reel !== null && !isNaN(reel) ? reel : v('prix_revente_estime_cts');
  const marge = rev - cout;
  const titre = f.elements.titre.value.trim(), niche = f.elements.niche.value;
  const ref = S.argus?.find(x => x.niche === niche && x.titre === titre.toLowerCase().replace(/\s+/g, ' '));
  const prix = ref?.prix ?? Math.round(v('prix_revente_estime_cts') * 100);
  $('annonce-stock').replaceChildren();
  if (titre) $('annonce-stock').append(outilsAnnonce(titre, niche, prix, prix - Math.round(cout * 100),
    ref ? 'Argus · ' + ref.nombre + ' vente(s) de même titre' : 'Estimation saisie'));
  $('deal-preview').replaceChildren('Coût total ', h('b', { text: eur(cout) }), h('br'), 'Marge ', h('b', { class: tone(marge), text: signeE(marge) }), cout ? ' · ROI ' + pct(marge / cout * 100) : '');
}
$('deal-form').addEventListener('input', apercuDeal);
if ($('s-q')) $('s-q').addEventListener('input', () => { if (S.view === 'stock') loadView(true); });
if ($('at-identite')) $('at-identite').onsubmit = async e => {
  e.preventDefault();
  const f = e.target, out = f.querySelector('output'), t = AT.tel;
  if (!t) return;
  out.textContent = '';
  try {
    const r = await api('api/crm/inventaire/' + t.id, {
      imei: f.elements.imei.value, plateforme_vente: f.elements.plateforme_vente.value,
      version: Number(t.version) || 0,
    }, 'PATCH');
    f.elements.imei.value = r.imei || '';
    out.className = 'ok';
    out.textContent = 'Enregistré';
    toast('IMEI et plateforme de vente enregistrés');
    loadView(true);
  } catch (err) { out.className = 'bad'; out.textContent = err.message; }
};
$('add-deal').onclick = () => ouvrirDeal(null);
$('deal-close').onclick = $('deal-x').onclick = () => $('deal-modal').close();
$('deal-form').onsubmit = async e => {
  e.preventDefault();
  const f = e.target, out = f.querySelector('output');
  const d = Object.fromEntries(new FormData(f));
  for (const k of CTS_FIELDS) {
    const n = euros(d[k]);
    if (n === null) { d[k] = null; continue; }
    if (isNaN(n) || n < 0) { out.textContent = 'Montant invalide'; out.className = 'bad'; return; }
    d[k] = Math.round(n * 100);
  }
  try {
    if (d.id) {
      // Écriture contrôlée : version lue à l'ouverture, refus 409 si la fiche a changé entre-temps.
      if (DEAL_EDITE && String(DEAL_EDITE.id) === String(d.id) && DEAL_EDITE.version !== null && DEAL_EDITE.version !== undefined) d.version = Number(DEAL_EDITE.version) || 0;
      await api('api/crm/inventaire/' + d.id, d, 'PATCH');
    } else await api('api/crm/inventaire', d);
    $('deal-modal').close();
    toast(d.id ? 'Deal mis à jour' : 'Deal ajouté');
    loadView(true);
  } catch (err) { out.textContent = err.message; out.className = 'bad'; }
};

/* =====================================================================
   Studio revente
   ===================================================================== */
function centimesOffre(v) {
  if (!/^\d{1,6}([.,]\d{1,2})?$/.test(v.trim())) throw Error('Montant invalide');
  const [unites, decimales = ''] = v.trim().split(/[.,]/);
  return Number(unites) * 100 + Number(decimales.padEnd(2, '0'));
}
async function suivreOffres(demande) {
  try {
    const r = await api('api/crm/offres', demande);
    const liste = $('offre-liste'), choix = liste.value;
    liste.replaceChildren(...r.annonces.map(a => h('option', { value: String(a.id), text: a.titre + ' · ' + euro(a.prix) })));
    if (r.annonces.some(a => String(a.id) === choix)) liste.value = choix;
    $('offre-form').hidden = !r.annonces.length;
    $('offre-suivi').replaceChildren(r.annonces.length ? '' : el('p', 'Aucune nouvelle annonce admissible avec vendeur identifié.'),
      ...r.offres.map(x => h('article', { class: 'card' },
        h('a', { href: x.url, target: '_blank', rel: 'noopener noreferrer', text: x.titre }),
        el('p', x.etat + ' · Plafond ' + euro(x.plafond) + (x.contre ? ' · Contre-offre ' + euro(x.contre) : '')),
        el('p', x.message),
        x.suites.map(etat => h('button', { type: 'button', class: 'btn ghost sm', text: 'Marquer · ' + etat,
          on: { click: () => {
            const d = { id: x.id, annonce: x.annonce, version: x.version, empreinte: x.empreinte, etat };
            if (etat === 'contre-offre') {
              const prix = prompt('Montant de la contre-offre en euros');
              if (prix === null) return;
              try { d.contre = centimesOffre(prix); } catch (e) { return toast(e.message); }
            }
            suivreOffres(d);
          } } })))));
  } catch (e) { toast(e.message); }
}
$('offre-form').onsubmit = e => {
  e.preventDefault();
  const d = { id: Number($('offre-liste').value), etat: 'préparée' };
  try { for (const [k,v] of new FormData(e.target)) d[k] = centimesOffre(v); }
  catch (err) { return toast(err.message); }
  suivreOffres(d);
};

async function loadRevente() {
  suivreOffres();
  const [deals, brouillons, ia, cal] = await settle([api('api/crm/inventaire'), api('api/revente/brouillons'), api('api/ia/statut'), api('api/revente/calendrier')], 'revente');
  renderCalendrier(cal);
  if (deals) {
    S.inventaire = deals;
    const sel = $('rv-deal'), garde = sel.value;
    sel.replaceChildren(h('option', { value: '', text: 'Formulaire libre' }), ...deals.map(d => h('option', { value: String(d.id), text: (d.titre || '') + ' · ' + (STATUT_LABEL[d.statut] || d.statut || '') })));
    if (garde) sel.value = garde;
  }
  if (brouillons) renderBrouillons(brouillons);
  else $('rv-drafts-status').textContent = 'Chargement des brouillons impossible.';
  if (ia) {
    const g = ia.chatgpt_gratuit || {};
    const etats = { desactive: 'désactivé', connexion_requise: 'connexion requise', pret: 'prêt', limite: 'limite atteinte', captcha: 'vérification requise', occupe: 'fenêtre ouverte', indisponible: 'indisponible' };
    const libelle = g.chatgpt_gratuit
      ? ('ChatGPT gratuit · ' + (etats[g.connexion] || g.connexion || 'inconnu'))
      : ('IA · ' + (ia.mode || 'deterministe') + (ia.fournisseur ? ' · ' + ia.fournisseur : '') + (ia.ia_active ? '' : ' · désactivée'));
    $('ia-statut').textContent = libelle;
    if ($('chatgpt-gratuit-actif')) $('chatgpt-gratuit-actif').checked = !!g.chatgpt_gratuit;
    if ($('chatgpt-gratuit-etat')) $('chatgpt-gratuit-etat').textContent = g.message || ia.message || 'ChatGPT gratuit désactivé. Les textes restent générés en local.';
  }
}
if ($('chatgpt-gratuit-actif')) {
  $('chatgpt-gratuit-actif').onchange = async () => {
    const actif = $('chatgpt-gratuit-actif').checked;
    try {
      const g = await api('api/ia/chatgpt-gratuit', { actif }, 'POST', 8000);
      $('chatgpt-gratuit-etat').textContent = g.message || '';
      toast(actif ? 'ChatGPT gratuit activé' : 'ChatGPT gratuit désactivé');
      loadRevente();
    } catch (err) {
      $('chatgpt-gratuit-actif').checked = !actif;
      $('chatgpt-gratuit-etat').textContent = err.message;
    }
  };
}
if ($('chatgpt-gratuit-connexion')) {
  $('chatgpt-gratuit-connexion').onclick = async () => {
    const btn = $('chatgpt-gratuit-connexion');
    btn.disabled = true;
    try {
      const g = await api('api/ia/chatgpt-gratuit/connexion', { action_explicite: true }, 'POST', 10000);
      $('chatgpt-gratuit-etat').textContent = g.message || 'Fenêtre Edge-ChatGPT ouverte. Connecte-toi à ChatGPT, puis reviens ici.';
      toast('Edge-ChatGPT ouvert');
    } catch (err) {
      $('chatgpt-gratuit-etat').textContent = err.message;
    } finally {
      btn.disabled = false;
    }
  };
}
function renderBrouillons(list) {
  const box = $('brouillons');
  $('rv-drafts-status').textContent = list.length
    ? num(list.length) + (list.length === 1 ? ' brouillon' : ' brouillons')
    : 'Aucun brouillon enregistré.';
  box.replaceChildren(...list.map(b => {
    const edgeBtn = h('button', {
      type: 'button',
      class: 'btn sm',
      title: 'Ouvre le formulaire Vinted et le remplit. Tu relis et tu enregistres toi-même.',
      text: 'Remplir dans Edge',
      on: {
        click: async () => {
          edgeBtn.disabled = true;
          try {
            await api('api/revente/brouillons/' + b.id + '/edge', { action_explicite: true }, 'POST', 10000);
            loadView(true);
          } catch (err) {
            edgeBtn.disabled = false;
            $('rv-meta').textContent = err.message;
          }
        },
      },
    });
    return h('article', { class: 'draft' },
      h('strong', { text: b.titre || b.id }),
      h('span', { class: 'muted small', text: (b.categorie || '') }),
      (b.a_confirmer || []).length ? h('p', { class: 'muted small', text: 'À confirmer : ' + b.a_confirmer.join(', ') }) : null,
      b.edge ? h('p', { class: 'muted small', text: 'Edge · ' + (b.edge.message || '') }) : null,
      b.edge && (b.edge.remplis || []).length ? h('p', { class: 'muted small', text: 'Rempli : ' + b.edge.remplis.join(', ') }) : null,
      b.edge && (b.edge.a_la_main || []).length ? h('p', { class: 'muted small', text: 'À remplir à la main : ' + b.edge.a_la_main.join(' · ') }) : null,
      h('div', { class: 'row-end' },
        h('span', {}, h('b', { class: 'tnum', text: eur(b.prix_conseille) }), ' ', badge('brouillon local', 'neutral'), (b.photos || []).length ? badge((b.photos || []).length + ' photo(s)', 'info') : ''),
        h('span', {},
          edgeBtn,
          h('button', { type: 'button', class: 'btn ghost sm', title: 'Copier titre + description', on: { click: () => copier((b.titre || '') + '\n\n' + (b.description || ''), 'Brouillon copié') } }, icon('copy')),
          boutonConfirm('Supprimer', async () => { await api('api/revente/brouillons/' + b.id, undefined, 'DELETE'); toast('Brouillon supprimé'); loadView(true); })))
    );
  }));
}
$('rv-deal').onchange = () => {
  const id = $('rv-deal').value; if (!id) return;
  const d = S.inventaire.find(x => String(x.id) === String(id));
  if (!d) return;
  $('rv-titre').value = d.titre || ''; $('rv-niche').value = d.niche || 'ddr5'; $('rv-notes').value = d.notes || '';
  $('rv-achat').value = d.prix_achat_cts ? String(d.prix_achat_cts / 100).replace('.', ',') : '';
  $('rv-pieces').value = d.cout_reparation_cts ? String(d.cout_reparation_cts / 100).replace('.', ',') : '';
};
async function photoBase64(f) {
  if (f.size > 5900000) throw Error(f.name + ' dépasse 5,9 Mo');
  const bytes = new Uint8Array(await f.arrayBuffer());
  let bin = '';
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin);
}
async function genererRevente(sauver) {
  if (!$('rv-deal').value && !$('rv-titre').value.trim() && !$('rv-notes').value.trim()) {
    $('rv-titre').focus();
    throw new Error("Écris un titre ou choisis un article du stock.");
  }
  const payload = { inventaire_id: $('rv-deal').value || undefined, titre: $('rv-titre').value, niche: $('rv-niche').value, etat: $('rv-etat') ? $('rv-etat').value : '', notes: $('rv-notes').value, sauver: !!sauver, ratio: $('rv-ratio').value, badge: $('rv-badge').checked };
  const x = await api('api/revente/generer', payload, 'POST', 120000);
  $('rv-out-titre').value = x.titre || ''; $('rv-out-desc').value = x.description || '';
  $('rv-copy-titre').disabled = !$('rv-out-titre').value;
  $('rv-copy-desc').disabled = !$('rv-out-desc').value;
  let photos = 0; const refus = [];
  if (sauver) for (const f of ($('rv-photo').files || [])) {
    $('rv-meta').textContent = 'Mise au propre de ' + f.name + '…';
    try { await api('api/revente/photo', { photo: await photoBase64(f), brouillon: x.id, ratio: $('rv-ratio').value, badge: $('rv-badge').checked }, 'POST', 30000); photos++; }
    catch (err) { refus.push(f.name + ' (' + err.message + ')'); }
  }
  const infos = [x.categorie || '', 'prix conseillé ' + eur(x.prix_conseille), sauver ? ('brouillon enregistré, ' + photos + ' photo(s)') : 'aperçu'];
  if (x.hashtags) infos.push(Array.isArray(x.hashtags) ? x.hashtags.join(' ') : String(x.hashtags));
  if (refus.length) infos.push('Photo refusée : ' + refus.join(', '));
  if (x.alerte) infos.push(x.alerte);
  if (x.ia_info) infos.push(x.ia_info);
  if (x.prix_ia) infos.push('avis de prix IA ' + eur(x.prix_ia));
  if ((x.a_confirmer || []).length) infos.push('À confirmer avant de publier : ' + x.a_confirmer.join(', '));
  $('rv-meta').textContent = infos.join(' · ');
  courbePrix(x).catch(() => {});
  if (sauver) { toast('Brouillon enregistré'); loadView(true); }
}
async function courbePrix(annonce) {
  const achat = euros($('rv-achat').value), pieces = euros($('rv-pieces').value);
  const c = await api('api/revente/courbe-prix', { niche: $('rv-niche').value, titre: $('rv-titre').value || annonce.titre, etat: $('rv-notes').value, prix_achat: achat || 0, cout_pieces: pieces || 0 });
  const pts = [c.cout_total, c.prix_vente_rapide, c.prix_marche, c.prix_marge_max].map(Number);
  const lo = Math.min(...pts) * 0.95, hi = Math.max(...pts) * 1.03, pos = v => ((v - lo) / ((hi - lo) || 1) * 100).toFixed(2) + '%';
  const range = h('div', { class: 'range' }, h('div', { class: 'rail' }),
    h('div', { class: 'fill', style: { left: pos(c.prix_vente_rapide), width: 'calc(' + pos(c.prix_marge_max) + ' - ' + pos(c.prix_vente_rapide) + ')' } }),
    h('div', { class: 'tick cost', style: { left: pos(c.cout_total) }, title: 'Coût de revient ' + eur(c.cout_total) }),
    ...[c.prix_vente_rapide, c.prix_marche, c.prix_marge_max].map(v => h('div', { class: 'tick', style: { left: pos(v) }, title: eur(v) })));
  $('rv-courbe').replaceChildren(
    h('div', { class: 'price-ladder' },
      h('div', {}, h('span', { text: 'Vente rapide · ' + (c.delai_vente_rapide || '') }), h('b', { text: eur(c.prix_vente_rapide) }), h('small', { class: tone(c.marge_nette_rapide), text: signeE(c.marge_nette_rapide) + ' net' })),
      h('div', {}, h('span', { text: 'Prix marché' }), h('b', { text: eur(c.prix_marche) }), h('small', { class: tone(c.marge_nette_marche), text: signeE(c.marge_nette_marche) + ' net · ROI ' + pct(c.roi_pct_marche) })),
      h('div', {}, h('span', { text: 'Marge max' }), h('b', { text: eur(c.prix_marge_max) }), h('small', { class: tone(c.marge_nette_max), text: signeE(c.marge_nette_max) + ' net' }))),
    range,
    h('div', { class: 'range-labels' }, h('span', { text: 'Coût de revient ' + eur(c.cout_total) + ' · état ' + String(c.etat || '').replace(/_/g, ' ') }), h('span', { text: c.modele || '' }))
  );
}
$('rv-generer').onclick = () => genererRevente(false).catch(err => { $('rv-meta').textContent = err.message; });
$('rv-sauver').onclick = () => genererRevente(true).catch(err => { $('rv-meta').textContent = err.message; });
async function copier(txt, msg) {
  try { await navigator.clipboard.writeText(txt); toast(msg); } catch (e) { toast('Copie impossible : sélectionne le texte manuellement'); }
}
$('rv-copy-titre').onclick = () => { if ($('rv-out-titre').value) copier($('rv-out-titre').value, 'Titre copié'); else $('rv-out-titre').select(); };
$('rv-copy-desc').onclick = () => { if ($('rv-out-desc').value) copier($('rv-out-desc').value, 'Description copiée'); else $('rv-out-desc').select(); };
$('rv-studio').onclick = () => {
  const f = $('rv-photo').files && $('rv-photo').files[0];
  if (!f) { $('rv-meta').textContent = 'Choisis une vraie photo.'; return; }
  if (f.size > 5.5 * 1024 * 1024) { $('rv-meta').textContent = 'Photo trop lourde (5,5 Mo max).'; return; }
  const btn = $('rv-studio'); btn.disabled = true;
  const lecteur = new FileReader();
  lecteur.onload = async () => {
    try {
      const x = await api('api/revente/photo', { photo: lecteur.result, ratio: $('rv-ratio').value, badge: $('rv-badge').checked });
      const img = $('studio-apercu'); img.src = x.apercu; img.hidden = false; $('studio-ph').hidden = true;
      $('rv-meta').textContent = x.pillow ? 'Photo studio prête' : 'Photo recopiée (Pillow absent)';
    } catch (err) { $('rv-meta').textContent = err.message; }
    finally { btn.disabled = false; }
  };
  lecteur.onerror = () => { $('rv-meta').textContent = 'Lecture de la photo impossible'; btn.disabled = false; };
  lecteur.readAsDataURL(f);
};

/* =====================================================================
   Onglet Réparation (/api/reparations/opportunites, POST /simuler)
   ===================================================================== */
const RP = { source: 'tout', pannes: new Set(['ecran_casse']), pret: false };
const MENTION_URSSAF_ZERO = 'Marge avant URSSAF (taux à 0 % — à configurer)';
function mentionUrssaf(taux, sinon) { return Number(taux || 0) <= 0 ? MENTION_URSSAF_ZERO : sinon; }
const RISQUE_TONE = { faible: 'ok', moyen: 'warn', eleve: 'bad' };
/* Comme le serveur : ni les notes privées ni la raison d'une décision ne disent quel téléphone c'est. */
function detecterModeleTelephone(x) {
  const m = texteIdentite(x).match(/\bi\s*phone\s*(11|12|13|14|15)\s*(pro\s*max|pro|plus|mini)?\b/);
  return m ? m[0] : '';
}
function texteIdentite(x) {
  return x ? sansAccent([x.modele, x.modele_iphone, x.titre, x.description].filter(Boolean).join(' ')) : '';
}
function estTelephoneAReparer(x) {
  if (!x) return false;
  const niche = String(x.niche || '').toLowerCase();
  const texte = sansAccent([x.modele, x.modele_iphone, x.titre, x.notes, x.description, x.raison].filter(Boolean).join(' '));
  if (niche === 'ddr5' || niche === 'ram' || niche === 'ram_ddr5' || (/\bddr\s*5\b|\bram\b/.test(texteIdentite(x)) && !detecterModeleTelephone(x) && niche !== 'iphone')) return false;
  const tel = niche === 'iphone' || Boolean(detecterModeleTelephone(x));
  if (!tel) return false;
  if (x.statut === 'vendu' || x.statut === 'annule') return false;
  if (x.statut === 'en_reparation') return true;
  if (Number(x.cout_reparation_cts || 0) > 0) return true;
  if (/aucun defaut|rien a signaler/.test(texte)) return false;
  if (/casse|fissure|\bhs\b|pour pieces|a reparer|oxyd|face id hs|batterie (faible|hs|a changer|a remplacer)|ecran (casse|hs|fissure)|vitre|connecteur|camera hs/.test(texte)) return true;
  if (/bloque(?:e)?\s+icloud|icloud\s+bloque|fmi bloque/.test(texte)) return true;
  return false;
}
function queryReparation() {
  const q = new URLSearchParams();
  q.set('source', RP.source);
  if ($('rp-modele').value) q.set('modele', $('rp-modele').value);
  if ($('rp-risque').value) q.set('risque_max', $('rp-risque').value);
  for (const [id, k] of [['rp-benefice', 'benefice_net_min'], ['rp-temps', 'temps_max']]) {
    const v = euros($(id).value), faux = v !== null && (isNaN(v) || (k === 'temps_max' && v < 0));
    $(id).setAttribute('aria-invalid', faux ? 'true' : 'false');
    if (v !== null && !faux) q.set(k, String(v));
  }
  q.set('tri', $('rp-tri').value || 'benefice_net');
  if ($('rp-hist').checked) q.set('historique', '1');
  return q.toString();
}
/** Une table encore vide dit pourquoi ; une table déjà remplie garde ses lignes. */
function attenteReparation(texte) {
  for (const [id, colonnes] of [['rp-table', 10], ['rp-donneurs', 5]]) {
    const tb = $(id) && $(id).querySelector('tbody');
    if (tb && !tb.querySelector('tr:not(.attente)')) {
      emptyRow(tb, colonnes, texte);
      tb.firstElementChild.classList.add('attente');
    }
  }
}
async function loadReparation() {
  if (!$('rp-table').querySelector('tbody tr')) attenteReparation('Analyse des annonces en cours…');
  // L'atelier s'affiche dès qu'il est lu, sans attendre l'analyse des annonces.
  const [data] = await settle([
    api('api/reparations/opportunites?' + queryReparation()), api(urlAtelier()).then(renderAtelier), chargerPanier(), chargerColis(), chargerPrevuReel()
  ], 'reparation');
  if (!data) { attenteReparation('Le CRM met trop de temps à répondre. Nouvel essai automatique.'); return; }
  renderReparation(data);
  if (!RP.pret) preparerSimulateur(data);
  simulerReparation();
}
// Le bénéfice part de la revente retenue ; la cote marché est là pour comparer.
const coteReparation = x => 'revente ' + eur(x.prix_revente_eur) + (x.cote_marche_eur ? ' · marché ' + eur(x.cote_marche_eur) : '');
// D'où vient le coût des pièces ; le port est à part, il n'est pas déduit du prix max.
const sourcePieces = x => x.source_pieces_libelle || '';
const portPieces = x => x.port_pieces_max_cts ? 'port non compté : jusqu’à ' + euro(x.port_pieces_max_cts) + ' en plus' : '';
const detailPieces = x => (x.detail_cout_pieces || []).map(d => d.libelle + ' ' + euro(d.cout_cts) + ' (' + (d.fournisseur || 'grille') + (d.ancien ? ', tarif >60 j' : '') + ')').join(' · ');
function renderReparation(p) {
  p = p || {};
  const k = p.kpis || {}, risque = k.risque || {};
  $('nav-reparation').textContent = k.nb_telephones || '';
  $('rp-kpis').replaceChildren(
    tile('À réparer', num(k.nb_telephones), 'téléphones uniquement'),
    tile('Budget nécessaire', eur(k.budget_total_eur), 'achat + pièces + frais'),
    tile('Temps estimé', k.temps_total_minutes ? (num(k.temps_total_heures) + ' h') : '—', num(k.temps_total_minutes) + ' min au total'),
    tile('Bénéfice net possible', signeE(k.benefice_net_cumule_eur), mentionUrssaf(p.taux_urssaf, 'URSSAF ' + pct((p.taux_urssaf || 0) * 100)), { cls: tone(k.benefice_net_cumule_eur) }),
    tile('Risque faible', num(risque.faible), 'score < 35'),
    tile('Risque moyen', num(risque.moyen), 'score 35–64'),
    tile('Risque élevé', num(risque.eleve), num(k.nb_a_eviter) + ' à éviter', { cls: risque.eleve ? 'neg' : '' })
  );
  $('rp-sub').textContent = (p.nb || 0) + ' téléphone(s)' + (p.source === 'annonces' ? ' · annonces détectées' : p.source === 'stock' ? ' · stock atelier' : '');
  const sel = $('rp-modele');
  if (sel.options.length <= 1) {
    (p.modeles || []).forEach(m => sel.append(h('option', { value: m, text: m })));
  }
  $('rp-risque-aide').replaceChildren(
    h('p', { text: 'Le score va de 0 à 100. Un iCloud / FMI bloqué, une carte mère suspecte ou un flip non rentable passe en risque élevé et « À éviter ».' }),
    h('ul', {},
      h('li', { text: 'Faible : réparation simple, marge correcte, pièces disponibles.' }),
      h('li', { text: 'Moyen : Face ID inconnu, iCloud non confirmé, pièce à commander ou 3 pannes.' }),
      h('li', { text: 'Élevé : iCloud bloqué, oxydation / carte mère, cumul lourd ou bénéfice net négatif.' })
    )
  );
  const tb = $('rp-table').querySelector('tbody');
  const rows = p.opportunites || [];
  renderDonneurs(rows);
  if (!rows.length) { emptyRow(tb, 10, 'Aucun téléphone à réparer pour ces filtres. Les DDR5 et les téléphones sains restent exclus.'); return; }
  tb.replaceChildren(...rows.map(x => h('tr', {},
    h('td', { class: 'title', title: x.titre || '' }, x.titre || x.modele, x.a_eviter ? h('div', {}, badge('À éviter', 'bad')) : null, badgeDonneur(x)),
    h('td', {}, badge(x.source === 'stock' ? 'Stock atelier' : 'Annonce', x.source === 'stock' ? 'info' : 'accent')),
    h('td', {}, h('div', { class: 'rp-pannes' }, (x.pannes_libelles || []).map(l => badge(l, 'neutral')))),
    h('td', { class: 'num', title: (x.prix_achat_inconnu || x.prix_achat_eur == null ? "Prix d'achat inconnu" : 'Achat ' + eur(x.prix_achat_eur)) + ' · pièces ' + eur(x.cout_pieces_eur) + (x.pieces_en_stock ? ' · pièces en stock' : ' · pièces à commander') }, eur(x.cout_total_eur), h('div', {}, h('small', { class: 'muted', text: 'pièces ' + eur(x.cout_pieces_eur) + ' · ' + (x.source_cout_pieces === 'reel' ? 'réel' : 'estimé') })),
      x.source_cout_pieces !== 'reel' && sourcePieces(x) ? h('div', {}, h('small', { class: 'muted', title: [detailPieces(x), portPieces(x)].filter(Boolean).join(' · '), text: sourcePieces(x) })) : null),
    h('td', { class: 'num', title: 'Prix d’achat maximum pour garder ' + eur(x.benefice_net_cible_eur == null ? 40 : x.benefice_net_cible_eur) + ' de bénéfice net' }, x.prix_max_a_payer_eur == null ? '—' : eur(x.prix_max_a_payer_eur)),
    h('td', { class: 'num' }, num(x.temps_minutes) + ' min', badgePastilleTemps(x) ? h('div', { class: 'rp-pastille' }, badgePastilleTemps(x)) : null),
    h('td', {}, badge((x.niveau_risque_libelle || x.niveau_risque) + ' · ' + num(x.score_risque), RISQUE_TONE[x.niveau_risque] || 'neutral'), h('small', { class: 'muted', text: (x.facteurs_risque || []).slice(0, 2).join(' · ') })),
    h('td', { class: 'num ' + tone(x.benefice_net_eur), title: coteReparation(x) }, x.benefice_net_eur == null ? '—' : signeE(x.benefice_net_eur), h('div', {}, h('small', { class: 'muted', text: coteReparation(x) }))),
    h('td', { class: 'num', text: eur(x.euro_par_heure) }),
    h('td', { class: 'nego-cell' }, (x.source !== 'stock' && !x.historique && x.prix_achat_eur != null && Number(x.prix_achat_eur) > 0) ? boutonNegocier(demandeNegoReparation(x)) : null)
  )));
}

function badgeDonneur(x) {
  const d = (x && x.donneur) || {};
  const signaux = d.signaux || [];
  if (d.classe === 'donneur') return h('div', {}, badge('Donneur de pièces', 'info'));
  if (d.classe === 'a_verifier') return h('div', {}, badge('Donneur à vérifier', 'warn'));
  if (d.classe === 'exclu' && signaux.length) return h('div', {}, badge('Jamais donneur · iCloud, vol ou IMEI', 'bad'));
  return null;
}
function renderDonneurs(rows) {
  const tb = $('rp-donneurs') && $('rp-donneurs').querySelector('tbody');
  if (!tb) return;
  const liste = (rows || []).filter(x => {
    const d = x.donneur || {};
    return d.classe === 'donneur' || d.classe === 'a_verifier' || (d.classe === 'exclu' && (d.signaux || []).length);
  });
  if (!liste.length) { emptyRow(tb, 5, 'Aucun téléphone donneur dans cette liste.'); return; }
  const lib = { donneur: ['Donneur de pièces', 'info'], a_verifier: ['À vérifier (iCloud non précisé)', 'warn'], exclu: ['Exclu · jamais iCloud bloqué, volé ou blacklisté', 'bad'] };
  tb.replaceChildren(...liste.map(x => {
    const d = x.donneur || {};
    const [txt, toneB] = lib[d.classe] || [d.classe || '—', 'neutral'];
    return h('tr', {},
      h('td', { class: 'title', text: x.titre || x.modele || '—' }),
      h('td', {}, badge(txt, toneB)),
      h('td', { class: 'dim', text: d.motif || '—' }),
      h('td', { class: 'num', text: d.classe === 'exclu' ? '—' : eur(d.valeur_pieces_eur) }),
      h('td', { class: 'num', text: d.classe === 'exclu' ? '—' : eur(d.prix_max_donneur_eur) })
    );
  }));
}
function renderCommandes(liste) {
  const tb = $('rp-commandes') && $('rp-commandes').querySelector('tbody');
  if (!tb) return;
  const lignes = liste.lignes || [];
  if (!lignes.length) { emptyRow(tb, 7, 'Aucune pièce à commander pour les téléphones achetés.'); return; }
  tb.replaceChildren(...lignes.map(l => h('tr', {},
    h('td', { class: 'title', text: l.modele || '—' }),
    h('td', { text: l.libelle || l.piece || '—' }),
    h('td', { class: 'num', text: num(l.besoin) }),
    h('td', { class: 'num', text: num(l.en_stock) }),
    h('td', { class: 'num' }, h('b', { class: l.a_commander ? 'neg' : 'pos', text: num(l.a_commander) })),
    h('td', { class: 'num', text: l.prix_unitaire_eur == null ? '—' : eur(l.prix_unitaire_eur) }),
    h('td', { class: 'num', text: l.cout_total_eur == null ? '—' : eur(l.cout_total_eur) })
  )));
}
/* Panier par fournisseur (/api/reparations/fournisseurs/panier) : calculé par le serveur, tu commandes toi-même. */
const PN = { mode: 'prix', choix: new Map(), lecture: 0, envoi: false }; // choix : « modèle|pièce » → tarif imposé
const clePanier = l => l.modele + '|' + l.piece;
async function chargerPanier() {
  const n = ++PN.lecture, q = new URLSearchParams({ mode: PN.mode });
  if (PN.choix.size) q.set('choix', [...PN.choix.values()].join(','));
  let p;
  try { p = await api('api/reparations/fournisseurs/panier?' + q); }
  catch (err) {
    if (n === PN.lecture) $('rp-panier').replaceChildren(empty('Panier illisible : ' + err.message));
    return;
  }
  if (n !== PN.lecture) return; // une lecture plus récente est en route
  for (const [cle, id] of PN.choix) if (!p.choix.includes(id)) PN.choix.delete(cle);
  renderPanier(p);
}
function choixTarif(l) {
  const s = h('select', { 'aria-label': 'Tarif pour ' + l.libelle + ' ' + l.modele, on: { change: () => {
    if (s.value) PN.choix.set(clePanier(l), Number(s.value)); else PN.choix.delete(clePanier(l));
    chargerPanier();
  } } },
  h('option', { value: '', text: l.tarif_id ? 'Recommandé' : 'Choisir un tarif' }),
  l.options.map(o => h('option', { value: String(o.id), text: o.fournisseur + ' · ' + o.libelle + ' ' + o.qualite_libelle + ' · ' + euro(o.prix_cts) + ' · ' + num(o.delai_jours) + ' j' })));
  s.value = l.impose ? String(l.tarif_id) : '';
  return s;
}
function messagePort(p) {
  if (!p.port_connu) return 'Port non renseigné : prix comptés comme livrés.';
  if (p.manque_franco_cts) return 'Il manque ' + euro(p.manque_franco_cts) + ' pour économiser ' + euro(p.port_cts) + ' de port (offert dès ' + euro(p.franco_cts) + ').';
  if (p.franco_cts && !p.port_cts && p.frais_port_cts) return 'Port offert : seuil de ' + euro(p.franco_cts) + ' atteint.';
  return p.franco_cts || !p.frais_port_cts ? '' : 'Ce fournisseur n’offre jamais le port.';
}
/** Ce que l'écran a vu du téléphone : l'atelier est parfois plus récent que le panier (contrôle coché depuis). */
function marqueTelephone(t) {
  const vu = AT.data && telAtelier(t.id), x = vu && vu.version > t.version ? vu : t;
  return { id: x.id, version: x.version, empreinte: x.empreinte };
}
/** Note au carnet la commande que tu viens de passer. Aucun prix n'est envoyé : le serveur recalcule et vérifie tout. */
async function commanderPanier(p, tout) {
  if (PN.envoi) return;
  PN.envoi = true;
  const boutons = [...document.querySelectorAll('#rp-panier [data-action=commander]')], actifs = boutons.filter(b => !b.disabled);
  boutons.forEach(b => { b.disabled = true; });
  try {
    if (AT.qcEnvoi) await AT.qcEnvoi; // les dernières coches changent la fiche du téléphone
    const r = await api('api/reparations/fournisseurs/panier/commander', { fournisseur: p.cle, mode: tout.mode, choix: tout.choix.join(','),
      empreinte: p.empreinte, telephones: p.telephones.map(marqueTelephone) }, 'POST', 20000);
    toast(r.deja ? 'Commande ' + r.fournisseur + ' déjà enregistrée' : 'Commande ' + r.fournisseur + ' enregistrée : ' + num(r.nb_pieces) + ' pièce(s), ' + euro(r.total_cts));
  } catch (err) {
    toast(err.message);
    actifs.forEach(b => { b.disabled = false; }); // renvoyer la même commande ne l'écrit jamais deux fois
  } finally {
    PN.envoi = false;
    loadView(true);
  }
}
function cartePanier(p, tout) {
  const texte = h('textarea', { rows: String(Math.min(12, p.lignes.length + 6)), readOnly: true, 'aria-label': 'Commande ' + p.nom, text: p.texte });
  const detail = h('details', {}, h('summary', { text: 'Voir le texte' }), texte);
  return h('section', { class: 'pn', dataset: { fournisseur: p.cle } },
    h('div', { class: 'pn-tete' },
      h('strong', { text: p.nom }),
      h('small', { class: 'muted', text: num(p.nb_pieces) + ' pièce(s) · ' + num(p.delai_jours) + ' j ' + (p.delai_observe ? 'observés' : 'annoncés') }),
      h('button', { type: 'button', class: 'btn primary sm', dataset: { action: 'copier' }, on: { click: () => {
        detail.open = true; // le champ doit être visible si la copie se rabat sur la sélection
        copierChamp(texte, 'Commande ' + p.nom + ' copiée');
      } } }, icon('copy'), 'Copier la commande'),
      h('button', { type: 'button', class: 'btn sm', dataset: { action: 'commander' }, disabled: PN.envoi || p.nb_sans_telephone > 0,
        title: 'Une fois la commande passée : note les pièces au carnet et le téléphone en « Pièce commandée »',
        on: { click: () => commanderPanier(p, tout) } }, icon('check'), 'Marquer comme commandé')),
    p.telephones.length ? h('p', { class: 'muted', text: 'Pour : ' + p.telephones.map(t => '#' + t.id).join(', ') }) : null,
    p.nb_sans_telephone ? h('p', { class: 'pn-franco', text: num(p.nb_sans_telephone) + ' pièce(s) viennent d’un contrôle sans téléphone au CRM : ajoute-le à l’atelier pour pouvoir noter la commande.' }) : null,
    h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
      h('thead', {}, h('tr', {}, ['Modèle', 'Pièce', 'Quantité', 'Prix', 'Total', 'Tarif retenu'].map((t, i) => h('th', { class: i > 1 && i < 5 ? 'num' : '', text: t })))),
      h('tbody', {}, p.lignes.map(l => h('tr', {},
        h('td', { class: 'title', text: l.modele }),
        h('td', {}, l.libelle, h('small', { class: 'muted', text: ' ' + l.qualite_libelle }), l.port_a_verifier ? h('div', {}, badge('Prix à revérifier hors port', 'warn')) : null),
        h('td', { class: 'num', text: num(l.quantite) }),
        h('td', { class: 'num', text: euro(l.prix_cts) }),
        h('td', { class: 'num', text: euro(l.total_cts) }),
        h('td', {}, choixTarif(l))))))),
    h('p', { class: 'pn-total' },
      h('span', { text: 'Pièces ' + euro(p.sous_total_cts) }),
      h('span', { text: p.port_connu ? (p.port_cts || !p.frais_port_cts ? 'Port ' + euro(p.port_cts) : 'Port offert') : 'Port inclus' }),
      h('b', { text: 'Total ' + euro(p.total_cts) })),
    h('p', { class: p.manque_franco_cts ? 'pn-franco' : 'muted', text: messagePort(p) }),
    detail);
}
function renderPanier(p) {
  renderCommandes(p.pieces_a_commander);
  $('rp-commandes-sub').textContent = p.nb_pieces
    ? num(p.nb_pieces) + ' pièce(s) · ' + euro(p.total_cts) + ' dont ' + euro(p.port_cts) + ' de port' + (p.sans_tarif.length ? ', hors pièces sans tarif' : '') + (p.exact ? '' : ' · bonne répartition, pas forcément la meilleure')
    : 'rien à commander pour les téléphones achetés';
  $('rp-panier').replaceChildren(...p.paniers.map(x => cartePanier(x, p)),
    p.sans_tarif.length ? h('section', { class: 'pn', dataset: { sansTarif: '' } },
      h('div', { class: 'pn-tete' }, h('strong', { text: 'Sans tarif' }), h('small', { class: 'muted', text: 'à ajouter au carnet des fournisseurs, ou à choisir parmi les variantes' })),
      h('ul', { class: 'at-carnet' }, p.sans_tarif.map(l => h('li', {},
        h('div', {}, h('b', { text: l.quantite + ' × ' + l.libelle + ' ' + l.modele }), h('small', { class: 'muted', text: l.estimation_cts === null ? 'prix inconnu' : 'environ ' + euro(l.estimation_cts) })),
        l.options.length ? choixTarif(l) : null,
        h('button', { type: 'button', class: 'btn sm', text: 'Ajouter un tarif', on: { click: () => preparerTarif(l) } }))))) : '',
    p.nb_pieces ? '' : empty('Aucune pièce à commander pour les téléphones achetés.'));
}
/** Ouvre le carnet des fournisseurs avec le modèle et la pièce déjà choisis. */
async function preparerTarif(l) {
  await chargerTarifs();
  modifierTarif(null);
  $('at-fournisseurs').open = true;
  $('at-tf-modele').value = l.modele;
  $('at-tf-type').value = l.piece === 'ecran_lcd' ? 'ecran_incell' : l.piece;
  $('at-tf-form').elements.fournisseur.focus();
}
document.querySelectorAll('#rp-panier-mode button').forEach(b => b.onclick = () => {
  PN.mode = b.dataset.mode;
  document.querySelectorAll('#rp-panier-mode button').forEach(x => { x.classList.toggle('on', x === b); x.setAttribute('aria-pressed', String(x === b)); });
  chargerPanier();
});
function preparerSimulateur(p) {
  const sel = $('rp-sim-modele');
  if (!sel.options.length) {
    (p.modeles || []).forEach(m => sel.append(h('option', { value: m, text: m })));
    sel.value = (p.modeles || []).includes('iPhone 13') ? 'iPhone 13' : (p.modeles || [''])[0];
  }
  const catalogue = p.pannes || DEFAUTS.map(([k, lab]) => ({ cle: k, libelle: lab }));
  $('rp-sim-pannes').replaceChildren(...catalogue.map(d => h('button', {
    type: 'button', class: 'chip' + (RP.pannes.has(d.cle) ? ' on' : ''),
    'aria-pressed': RP.pannes.has(d.cle) ? 'true' : 'false', text: d.libelle,
    on: { click: e => {
      RP.pannes.has(d.cle) ? RP.pannes.delete(d.cle) : RP.pannes.add(d.cle);
      e.currentTarget.classList.toggle('on');
      e.currentTarget.setAttribute('aria-pressed', RP.pannes.has(d.cle));
      simulerReparation();
    } }
  })));
  RP.pret = true;
}
let rpTimer = 0;
function simulerReparation() {
  clearTimeout(rpTimer);
  rpTimer = setTimeout(async () => {
    const out = $('rp-sim-out');
    const achat = euros($('rp-sim-achat').value);
    const revente = euros($('rp-sim-revente').value);
    if (achat === null || !(achat >= 0)) {
      out.replaceChildren(h('p', { class: 'muted', text: "Indique un prix d'achat en euros." }));
      return;
    }
    const corps = { modele: $('rp-sim-modele').value, prix_achat: achat, defauts: [...RP.pannes] };
    if (revente !== null && revente > 0) corps.prix_revente_estime = revente;
    try {
      const r = await api('api/reparations/simuler', corps);
      const blocs = [
        h('div', { class: 'rp-sim-grid' },
          h('div', {}, h('span', { text: 'Coût total investi' }), h('b', { text: eur(r.cout_total_eur) }), h('small', { class: 'muted', text: 'pièces ' + eur(r.cout_pieces_eur) + (r.pieces_en_stock ? ' · en stock' : ' · à commander') }),
            sourcePieces(r) ? h('small', { class: 'muted', text: [sourcePieces(r), detailPieces(r), portPieces(r)].filter(Boolean).join(' · ') }) : null),
          h('div', {}, h('span', { text: 'Prix d’achat maximum' }), h('b', { text: eur(r.prix_max_a_payer_eur) }), h('small', { class: 'muted', text: 'pour garder ' + eur(r.benefice_net_cible_eur) + ' net' })),
          h('div', {}, h('span', { text: 'Temps estimé' }), h('b', { text: num(r.temps_minutes) + ' min' }), h('small', { class: 'muted', text: eur(r.euro_par_heure) + ' / h' })),
          h('div', {}, h('span', { text: 'Risque' }), h('b', { text: (r.niveau_risque_libelle || '') + ' · ' + num(r.score_risque) }), h('small', { class: 'muted', text: (r.facteurs_risque || []).slice(0, 2).join(' · ') })),
          h('div', {}, h('span', { text: 'Bénéfice net' }), h('b', { class: tone(r.benefice_net_eur), text: signeE(r.benefice_net_eur) }), h('small', { class: 'muted', text: coteReparation(r) + ' · marge ' + pct(r.marge_nette_pct) + (Number(r.taux_urssaf || 0) <= 0 ? ' · Marge avant URSSAF (taux à 0 % — à configurer)' : ' · URSSAF ' + pct(r.taux_urssaf * 100)) }))
        )
      ];
      blocs.push(outilsAnnonce(r.modele, 'iphone', Math.round(r.prix_revente_eur * 100),
        r.benefice_net_eur == null ? null : Math.round(r.benefice_net_eur * 100), 'Revente estimée', r.pannes_libelles));
      if (r.a_eviter) blocs.push(h('p', { class: 'bad', text: 'À éviter : ' + (r.facteurs_risque || []).join(' · ') }));
      else blocs.push(h('ul', { class: 'rp-facteurs' }, (r.facteurs_risque || []).map(f => h('li', { text: f }))));
      out.replaceChildren(...blocs);
    } catch (err) { out.replaceChildren(h('p', { class: 'muted', text: err.message })); }
  }, 180);
}
document.querySelectorAll('#rp-source button').forEach(b => b.onclick = () => {
  RP.source = b.dataset.s;
  document.querySelectorAll('#rp-source button').forEach(x => x.classList.toggle('on', x === b));
  loadView(true);
});
['rp-modele', 'rp-risque', 'rp-tri', 'rp-hist'].forEach(id => { if ($(id)) $(id).onchange = () => loadView(true); });
['rp-benefice', 'rp-temps'].forEach(id => { if ($(id)) $(id).onchange = () => loadView(true); });
if ($('rp-sim-modele')) $('rp-sim-modele').onchange = simulerReparation;
if ($('rp-sim-achat')) $('rp-sim-achat').oninput = simulerReparation;
if ($('rp-sim-revente')) $('rp-sim-revente').oninput = simulerReparation;

/* =====================================================================
   Atelier : étapes, carnet de pièces, contrôle qualité, vente et annonce (/api/reparations/atelier)
   ===================================================================== */
const AT = {
  data: null, tel: null, annonce: null, site: 'vinted', occupe: false,
  tarifs: [], tarif: null, // carnet des fournisseurs, tarif en cours de modification
  fournisseurs: [], fiche: null, // port et garantie par fournisseur, fiche en cours de modification
  suivi: null, tousVendus: false, // id de la pièce suivie dans le volet
  ecrits: new Map(), // id → dernière fiche écrite ici : une lecture partie avant ne la remplace pas
  qcAttente: new Map(), qcVol: null, qcEnvoi: null // coches rapides : à envoyer, en cours d'envoi, envoi en cours
};
const urlAtelier = () => 'api/reparations/atelier' + (AT.tousVendus ? '?vendus=tous' : '');
const libelleAt = (liste, cle) => (((AT.data || {})[liste] || []).find(x => x.cle === cle) || {}).libelle || cle;
const VENTE_AT = { reelle: 'vente réelle', estimee: 'vente estimée', cote: 'vente estimée, cote prudente', manquante: 'prix de vente à saisir' };
function etapeSuivante(t) {
  const cles = AT.data.etapes.map(e => e.cle);
  return cles[cles.indexOf(t.etape) + 1] || '';
}
function chiffreAt(label, valeur, aide, cls) {
  return h('div', {}, h('span', { text: label }), h('b', { class: cls || '', text: valeur }), h('small', { class: 'muted', text: aide }));
}
function chiffresAtelier(t) {
  const ecart = t.ecart_cts;
  return h('div', { class: 'at-chiffres' },
    chiffreAt('Coût de revient ' + (t.revient_reel ? 'réel' : 'estimé'), euro(t.revient_cts),
      t.revient_reel ? 'pièces ' + euro(t.pieces_cts) : 'aucune pièce au carnet'),
    chiffreAt('Coût prévu', t.revient_estime_cts === null ? '—' : euro(t.revient_estime_cts),
      ecart === null ? 'écart connu dès la première pièce' : ecart ? 'écart ' + signe(ecart) : 'aucun écart', ecart > 0 ? 'neg' : ''),
    chiffreAt('Marge nette' + (t.revient_reel && t.source_vente === 'reelle' ? ' réelle' : ' estimée'),
      t.marge_nette_cts === null ? '—' : signe(t.marge_nette_cts),
      (VENTE_AT[t.source_vente] || 'prix de vente inconnu') + (t.vente_cts === null ? '' : ' ' + euro(t.vente_cts)) + ' · URSSAF ' + pct(AT.data.taux_urssaf * 100),
      tone(t.marge_nette_cts)));
}
function ligneAtelier(t) {
  const rang = AT.data.etapes.findIndex(e => e.cle === t.etape), suite = etapeSuivante(t);
  const sansPrix = t.source_vente === 'manquante';
  return h('article', { class: 'at-tel' + (t.bloque ? ' bloque' : ''), dataset: { id: String(t.id) } },
    h('div', { class: 'at-tete' },
      h('strong', { text: t.titre }),
      t.bloque ? h('span', { class: 'badge bad' }, icon('alert'), 'Bloqué depuis ' + t.jours + ' j') : null,
      badgeQc(t),
      t.modele ? null : h('span', { class: 'badge warn', dataset: { modele: 'inconnu' }, title: 'Sans modèle reconnu : ni cote, ni pièces à commander. Les notes ne sont pas lues.', text: 'Modèle à préciser dans le titre' }),
      h('small', { class: 'muted', text: '#' + t.id + ' · étape ' + ilya(t.depuis) })),
    h('ol', { class: 'at-etapes' }, AT.data.etapes.map((e, i) => h('li', {
      class: i < rang ? 'fait' : i === rang ? 'ici' : '', 'aria-current': i === rang ? 'step' : null, text: e.libelle }))),
    chiffresAtelier(t),
    h('div', { class: 'at-actions' },
      suite || sansPrix ? h('button', { type: 'button', class: 'btn primary sm', dataset: { action: 'suite' },
        text: sansPrix ? 'Saisir le prix de vente' : 'Passer à : ' + libelleAt('etapes', suite),
        on: { click: e => suite && suite !== 'vendu' ? avancerAtelier(t, suite, e.currentTarget) : ouvrirAtelier(t, 'vente') } }) : null,
      t.etape === 'vendu' ? null : h('button', { type: 'button', class: 'btn sm', dataset: { action: 'qc' }, text: 'Contrôle ' + t.qc.score + '/10', on: { click: () => ouvrirAtelier(t, 'qc') } }),
      h('button', { type: 'button', class: 'btn sm', dataset: { action: 'pieces' }, text: 'Pièces (' + t.pieces.length + ')', on: { click: () => ouvrirAtelier(t, 'pieces') } }),
      t.etape === 'teste' || t.etape === 'en_vente'
        ? h('button', { type: 'button', class: 'btn sm', dataset: { action: 'annonce' }, on: { click: e => ouvrirAnnonce(t, e.currentTarget) } }, icon('copy'), 'Annonce') : null,
      t.etape === 'vendu' ? null : h('button', { type: 'button', class: 'btn sm', dataset: { action: 'annonce-complete' }, text: 'Préparer l\'annonce (Vinted / LBC)',
        on: { click: e => ouvrirAnnonceComplete(t, e.currentTarget) } })));
}
function renderAtelier(p) {
  // Une lecture partie avant la dernière écriture arrive parfois après elle.
  p.telephones = p.telephones.map(x => {
    const e = AT.ecrits.get(x.id);
    return e && Date.now() - e.quand < 20000 && e.tel.version > x.version ? e.tel : x;
  });
  AT.data = p;
  $('at-sub').textContent = num(p.nb_atelier) + ' en atelier · ' + num(p.nb_en_vente) + ' en vente · ' + euro(p.immobilise_cts) + ' immobilisés' +
    (p.nb_bloques ? ' · ' + num(p.nb_bloques) + ' bloqué(s) depuis plus de 7 jours' : '');
  $('at-liste').replaceChildren(...(p.telephones.length ? p.telephones.map(ligneAtelier)
    : [empty('Aucun téléphone acheté pour l’instant. Ajoute le premier pour suivre ses pièces et sa marge.')]));
  $('at-vendus').hidden = !p.nb_vendus_masques && !AT.tousVendus;
  $('at-vendus').textContent = AT.tousVendus ? 'Masquer les anciens vendus' : 'Voir ' + num(p.nb_vendus_masques) + ' autre(s) vendu(s)';
  renderAlertes(p.alertes);
  renderSav(p);
  for (const [id, liste] of [['at-type', p.types], ['at-piece-etat', p.etats], ['at-suivi-motif', p.motifs_panne]]) {
    if (!$(id).options.length) $(id).append(...liste.map(x => h('option', { value: x.cle, text: x.libelle })));
  }
}
$('at-vendus').onclick = () => { AT.tousVendus = !AT.tousVendus; loadView(true); };
function texteGarantie(p) {
  const j = p.garantie_restante;
  if (j === null) return p.garantie_jours === null ? 'garantie non renseignée' : 'garantie sans date de départ';
  return j > 0 ? 'garantie : ' + j + ' j restants' : j === 0 ? 'dernier jour de garantie' : 'garantie finie depuis ' + -j + ' j';
}
/** Alertes du matin, les mêmes que sur Discord : une ligne par sujet, trois liens au plus, rien si tout va bien. */
function renderAlertes(a) {
  const piece = x => ({ id: x.id, texte: x.piece + ' · ' + x.titre });
  const lignes = [
    ['warn', a.bloques, num(a.bloques.length) + ' bloqué(s) depuis plus de 7 jours', x => ({ id: x.id, texte: x.titre + ' · ' + x.jours + ' j' })],
    ['warn', a.colis, num(a.colis.length) + ' colis en retard', x => ({ id: x.telephones[0].id,
      texte: x.fournisseur + ' · ' + x.jours + ' j au lieu de ' + num(x.delai_jours) + (x.delai_observe ? ' observés' : ' annoncés') })],
    ['bad', a.garanties, num(a.garanties.length) + ' garantie(s) à faire jouer · ' + euro(a.garanties_cts), x => ({ id: x.id, texte: piece(x).texte + ' · ' + x.garantie_restante + ' j' })],
    ['info', a.remboursements, euro(a.remboursements_cts) + ' de remboursements attendus', piece]
  ].filter(([, liste]) => liste.length);
  $('at-alertes').hidden = !lignes.length;
  $('at-alertes').replaceChildren(h('h3', { text: 'Alertes atelier' }), h('ul', { class: 'at-carnet' }, lignes.map(([ton, liste, titre, vue]) => h('li', {},
    badge(titre, ton),
    h('div', {}, liste.slice(0, 3).map(vue).map(x => h('button', { type: 'button', class: 'btn ghost sm', text: x.texte,
      on: { click: () => { const t = telAtelier(x.id); if (t) ouvrirAtelier(t, 'pieces'); } } })),
    liste.length > 3 ? h('small', { class: 'muted', text: 'et ' + num(liste.length - 3) + ' autre(s)' }) : null)))));
}
/* Colis en attente (/api/reparations/fournisseurs/commandes-en-cours) : tout le colis se reçoit d'un clic. */
const URL_COLIS = 'api/reparations/fournisseurs/commandes-en-cours';
const CL = { data: null, vu: '', saisie: new Map(), lecture: 0, envoi: false }; // saisie : clé du colis → date et pièces signalées
function saisieColis(c) {
  if (!CL.saisie.has(c.cle)) CL.saisie.set(c.cle, { date: '', motifs: new Map() });
  return CL.saisie.get(c.cle);
}
async function chargerColis() {
  const n = ++CL.lecture;
  let p;
  try { p = await api(URL_COLIS); }
  catch (err) {
    if (n !== CL.lecture || CL.envoi) return;
    CL.vu = '';
    $('at-colis').hidden = false;
    $('at-colis').replaceChildren(empty('Colis en attente illisibles : ' + err.message));
    return;
  }
  if (n !== CL.lecture || CL.envoi) return; // la vue est relue après l'envoi
  for (const cle of [...CL.saisie.keys()]) if (!p.colis.some(c => c.cle === cle)) CL.saisie.delete(cle);
  CL.data = p;
  const vu = JSON.stringify(p);
  if (vu === CL.vu) return; // rien de neuf : la saisie en cours garde le curseur
  CL.vu = vu;
  renderColis();
}
function pieceColis(p, c) {
  const s = saisieColis(c), tel = c.telephones.find(t => t.id === p.deal_id) || {};
  const motif = h('select', { hidden: !s.motifs.has(p.id), disabled: CL.envoi, 'aria-label': 'Problème sur ' + p.libelle, on: { change: () => s.motifs.set(p.id, motif.value) } },
    CL.data.motifs.map(m => h('option', { value: m.cle, text: m.libelle })));
  if (s.motifs.has(p.id)) motif.value = s.motifs.get(p.id);
  return h('li', { dataset: { piece: String(p.id) } },
    h('div', {}, h('b', { text: p.libelle }), h('small', { class: 'muted', text: '#' + p.deal_id + ' ' + (tel.titre || '') })),
    h('label', {}, h('input', { type: 'checkbox', checked: s.motifs.has(p.id), disabled: CL.envoi, on: { change: e => {
      motif.hidden = !e.currentTarget.checked;
      if (e.currentTarget.checked) s.motifs.set(p.id, motif.value); else s.motifs.delete(p.id);
    } } }), 'Cassée / manquante'),
    motif);
}
function carteColis(c) {
  const s = saisieColis(c);
  const attente = c.jours === null ? 'date de commande inconnue' : 'commandé il y a ' + num(c.jours) + ' j'
    + (c.delai_jours === null ? '' : ' · délai ' + (c.delai_observe ? 'observé ' : 'annoncé ') + num(c.delai_jours) + ' j');
  return h('section', { class: 'at-lot', dataset: { colis: c.cle } },
    h('div', { class: 'pn-tete' },
      h('strong', { text: c.fournisseur }),
      h('small', { class: 'muted', text: num(c.nb_pieces) + ' pièce(s) · ' + attente }),
      c.retard_jours > 0 ? badge('En retard de ' + num(c.retard_jours) + ' j', 'warn') : null,
      h('input', { type: 'date', value: s.date || CL.data.aujourdhui, min: c.commande_le || null, max: CL.data.aujourdhui, disabled: CL.envoi,
        'aria-label': 'Date de réception du colis ' + c.fournisseur, on: { change: e => { s.date = e.currentTarget.value; } } }),
      h('button', { type: 'button', class: 'btn primary sm', dataset: { action: 'recevoir' }, disabled: CL.envoi,
        title: 'Note toutes les pièces reçues ; un téléphone complet passe en réparation', on: { click: () => recevoirColis(c) } }, icon('check'), 'Colis reçu')),
    h('ul', { class: 'at-carnet' }, c.pieces.map(p => pieceColis(p, c))));
}
function renderColis() {
  const colis = CL.data.colis;
  $('at-colis').hidden = !colis.length;
  $('at-colis').replaceChildren(h('h3', { text: 'Colis en attente' }), ...colis.map(carteColis));
}
/** Le serveur vérifie tout sous verrou ; renvoyer la même réception ne l'écrit jamais deux fois. */
async function recevoirColis(c) {
  if (CL.envoi) return;
  const s = saisieColis(c), affiche = x => JSON.stringify({ ...x, version: 0, empreinte: '' });
  CL.envoi = true;
  renderColis();
  try {
    if (AT.qcEnvoi) await AT.qcEnvoi;
    // Une coche du contrôle change la fiche du téléphone, pas le colis : on repart de la version à jour si l'écran dit toujours vrai.
    const lu = (await api(URL_COLIS)).colis.find(x => x.cle === c.cle);
    if (lu && affiche(lu) !== affiche(c)) throw Error('Colis modifié entre-temps : il vient d’être rechargé, vérifie-le');
    const x = lu || c, corps = { cle: x.cle, version: x.version, empreinte: x.empreinte,
      anomalies: x.pieces.filter(p => s.motifs.has(p.id)).map(p => ({ piece_id: p.id, motif: s.motifs.get(p.id) })) };
    if (s.date) corps.date = s.date;
    const r = await api('api/reparations/fournisseurs/commandes/recevoir', corps, 'POST', 20000);
    CL.data.colis = CL.data.colis.filter(y => y.cle !== c.cle);
    toast(r.deja ? 'Colis ' + r.fournisseur + ' déjà enregistré' : [
      'Colis ' + r.fournisseur + ' : ' + num(r.nb_recues) + ' pièce(s) reçue(s)',
      r.nb_anomalies ? num(r.nb_anomalies) + ' à recommander' : '',
      ...r.avances.map(t => t.titre + ' → En réparation'),
      ...r.en_attente.map(t => t.titre + ' : ' + t.raison)
    ].filter(Boolean).join(' · '), 9000);
  } catch (err) { toast(err.message); }
  finally {
    CL.envoi = false;
    CL.vu = '';
    renderColis();
    if ($('at-fournisseurs').open) chargerTarifs(); // le délai réel du fournisseur a pu changer
    loadView(true);
  }
}
/** Copie la réclamation préparée par le serveur ; presse-papiers refusé : le texte s'affiche, déjà sélectionné. */
function boutonMessageSav(l) {
  const bouton = h('button', { type: 'button', class: 'btn sm', dataset: { action: 'message-sav' }, title: 'Réclamation à coller dans ton message au fournisseur', text: 'Copier message SAV' });
  bouton.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(l.message_sav); bouton.textContent = 'Copié'; }
    catch (e) {
      const ligne = bouton.closest('li');
      let zone = ligne.querySelector('textarea');
      if (!zone) {
        zone = h('textarea', { rows: 12, readonly: true, 'aria-label': 'Message SAV à copier' });
        zone.value = l.message_sav;
        ligne.append(zone);
      }
      zone.focus(); zone.select();
      bouton.textContent = 'Fais Ctrl+C';
    }
    setTimeout(() => { bouton.textContent = 'Copier message SAV'; }, 1800);
  });
  return bouton;
}
/** Pièces en panne ou renvoyées, vendus compris : celles que le fournisseur doit encore rembourser d'abord. */
function renderSav(p) {
  $('at-sav').hidden = !p.sav.length;
  $('at-sav').replaceChildren(
    h('h3', {}, 'Pièces en panne', p.nb_remboursables ? badge(num(p.nb_remboursables) + ' à renvoyer sous garantie · ' + euro(p.remboursable_cts), 'bad') : null),
    h('ul', { class: 'at-carnet' }, p.sav.map(l => h('li', { dataset: { sav: String(l.piece_id) } },
      h('div', {}, h('b', { text: libelleAt('types', l.type) + ' · ' + l.titre }),
        h('small', { class: 'muted', text: [l.fournisseur, libelleAt('motifs_panne', l.panne_motif), 'panne le ' + jourFr(l.panne_le), euro(l.cout_cts)].filter(Boolean).join(' · ') })),
      badge(l.etat_sav === 'rma_envoye' ? 'Renvoyée, remboursement attendu' : texteGarantie(l), l.remboursable ? 'bad' : l.etat_sav === 'rma_envoye' ? 'info' : 'neutral'),
      boutonMessageSav(l),
      h('button', { type: 'button', class: 'btn sm', text: 'Suivre', on: { click: () => { const t = telAtelier(l.deal_id); if (t) { ouvrirAtelier(t, 'pieces'); ouvrirSuivi(l.piece_id); } } } })))));
}
const telAtelier = id => AT.data.telephones.find(x => x.id === id);
/** Écrit puis relit. 409 : la fiche a changé ailleurs, on montre la version à jour sans rien rejouer. */
async function ecrireAtelier(route, t, champs) {
  if (route !== 'qc' && AT.qcEnvoi) {
    // Les dernières coches partent d'abord, puis l'action avec la fiche qu'elles ont donnée.
    if (!await AT.qcEnvoi) throw Error('Contrôle non enregistré : vérifie la fiche puis recommence');
    t = telAtelier(t.id) || t;
  }
  if (AT.occupe) return null;
  AT.occupe = true;
  try {
    const r = await api('api/reparations/atelier/' + route, { id: t.id, version: t.version, empreinte: t.empreinte, ...champs });
    AT.ecrits.set(t.id, { tel: r.telephone, quand: Date.now() });
    AT.data.telephones = AT.data.telephones.map(x => x.id === t.id ? r.telephone : x);
    // Le volet a pu passer à un autre téléphone pendant l'envoi.
    if (!AT.tel || AT.tel.id === t.id) AT.tel = r.telephone;
    return r.telephone;
  } catch (err) {
    if (err.status === 409) {
      const p = await api(urlAtelier()).catch(() => null);
      if (p) {
        AT.ecrits.delete(t.id);
        renderAtelier(p);
        if (AT.tel && AT.tel.id === t.id) {
          AT.tel = telAtelier(t.id) || AT.tel;
          if ($('at-modal').open) { dessinerPieces(); dessinerQc(); }
        }
      }
    }
    throw err;
  } finally {
    AT.occupe = false;
    // Une coche ne relance pas l'analyse des annonces : seule la liste de l'atelier est redessinée.
    if (route === 'qc') renderAtelier(AT.data); else loadView(true);
  }
}
async function avancerAtelier(t, etape, bouton) {
  bouton.disabled = true;
  try { if (etape === 'en_vente' && await alerterQc(t)) bouton.disabled = false; else if (await ecrireAtelier('etape', t, { etape })) toast(t.titre + ' → ' + libelleAt('etapes', etape)); }
  catch (err) { toast(err.message); bouton.disabled = false; }
}
const jourFr = iso => (iso || '').split('-').reverse().join('/');
/** Un clic à l'arrivée du colis : c'est lui qui donne le délai réel du fournisseur. */
function boutonRecue(p) {
  return h('button', { type: 'button', class: 'btn sm' + (p.recue_le ? ' on' : ''), 'aria-pressed': String(Boolean(p.recue_le)), title: p.recue_le ? 'Annuler la réception' : 'Pièce arrivée aujourd’hui', text: p.recue_le ? 'Reçue' : 'Reçue ?',
    on: { click: async e => {
      e.currentTarget.disabled = true;
      try { if (await ecrireAtelier('piece/recue', AT.tel, { piece_id: p.id, recue: !p.recue_le })) chargerTarifs(); }
      catch (err) { toast(err.message); }
      dessinerPieces();
    } } });
}
function dessinerPieces() {
  const t = AT.tel;
  $('at-titre').textContent = t.titre;
  $('at-etat').textContent = libelleAt('etapes', t.etape) + ' · coût de revient ' + euro(t.revient_cts) + (t.revient_reel ? '' : ' (estimé)');
  $('at-pieces').replaceChildren(t.pieces.length ? h('ul', { class: 'at-carnet' }, t.pieces.map(p => h('li', {},
    h('div', {}, h('b', { text: libelleAt('types', p.type) }), h('small', { class: 'muted', text: [libelleAt('etats', p.etat), p.fournisseur, jourFr(p.date), p.recue_le ? 'reçue le ' + jourFr(p.recue_le) : p.commande && !p.panne_le ? 'colis attendu' : '', p.port_cts ? 'dont ' + euro(p.port_cts) + ' de port' : '', p.garantie_jours === null ? '' : texteGarantie(p), p.note].filter(Boolean).join(' · ') }), badgeSav(p)),
    h('span', { class: 'num', text: euro(p.cout_net_cts) }),
    p.fournisseur ? boutonRecue(p) : null,
    h('button', { type: 'button', class: 'btn sm', dataset: { action: 'suivi' }, title: 'Panne, retour au fournisseur, remboursement et garantie', text: 'Panne / garantie', on: { click: () => ouvrirSuivi(p.id) } }),
    boutonConfirm('Supprimer cette pièce', async () => {
      if (await ecrireAtelier('piece/supprimer', AT.tel, { piece_id: p.id })) { dessinerPieces(); toast('Pièce supprimée'); }
    })))) : empty('Carnet vide : note ici chaque pièce achetée pour ce téléphone.'));
  $('at-etape').replaceChildren(...AT.data.etapes.map(e => h('option', { value: e.cle, text: e.libelle })));
  $('at-etape').value = t.etape;
  dessinerGuideAtelier(t);
}
/** Bloc pliable « Guide rapide & outils » : rendu texte uniquement, jamais repris dans l'annonce. */
function dessinerGuideAtelier(t) {
  const bloc = $('at-guide');
  if (!bloc) return;
  const g = t && t.guide;
  if (!g || !t.temps_estime_min) { bloc.hidden = true; bloc.replaceChildren(); return; }
  bloc.hidden = false;
  const outils = Array.isArray(g.outils) ? g.outils : [];
  const vigilances = Array.isArray(g.vigilances) ? g.vigilances : [];
  const horaire = Number.isInteger(g.rentabilite_horaire_cts) && g.rentabilite_horaire_cts > 0
    ? Math.round(g.rentabilite_horaire_cts / 100) + ' €/h' : '';
  bloc.replaceChildren(
    h('summary', { text: 'Guide rapide & outils · ' + (t.pastille_temps || g.resume_court || '') }),
    h('p', { class: 'muted', text: 'Temps estimé : ~' + num(t.temps_estime_min) + ' min (ouverture et fermeture comprises une seule fois) · Difficulté : '
      + (g.difficulte_libelle || t.difficulte_libelle || '') + (horaire ? ' · Rentabilité horaire estimée : ' + horaire : '')
      + ' · Calculé depuis ' + (g.source === 'pieces' ? 'les pièces du carnet' : 'les pannes détectées') }),
    outils.length ? h('div', {}, h('b', { text: 'Outils requis' }), h('ul', { class: 'at-guide-liste' }, outils.map(o => h('li', { text: o })))) : null,
    vigilances.length ? h('div', {}, h('b', { text: 'Points de vigilance' }), h('ul', { class: 'at-guide-liste' }, vigilances.map(v => h('li', { text: v })))) : null
  );
}
/* Suivi d'une pièce : panne, retour, remboursement, garantie. Rien de tout cela n'entre dans l'annonce. */
const ECHANGEE = 'echangee';
/** Choix affiché : une pièce échangée est « ok » en base, avec sa panne passée. */
const choixSav = p => p.etat_sav === 'ok' && p.panne_le ? ECHANGEE : p.etat_sav;
const pieceSuivie = () => AT.tel && AT.tel.pieces.find(p => p.id === AT.suivi);
function badgeSav(p) {
  const c = choixSav(p);
  if (c === 'ok') return null;
  if (c === ECHANGEE) return badge('Échangée par le fournisseur', 'ok');
  return badge(libelleAt('etats_sav', c) + ' · ' + libelleAt('motifs_panne', p.panne_motif) + (c === 'remboursee' ? ' · ' + euro(p.rembourse_cts) : ''), c === 'defectueuse' ? 'bad' : 'info');
}
function fermerSuivi() { AT.suivi = null; $('at-suivi').hidden = true; }
function ouvrirSuivi(id) {
  AT.suivi = id;
  const p = pieceSuivie(), f = $('at-suivi').elements;
  if (!p) return fermerSuivi();
  const actuel = choixSav(p), ouvert = p.etat_sav === 'defectueuse' || p.etat_sav === 'rma_envoye';
  $('at-suivi').reset(); $('at-suivi').querySelector('output').textContent = '';
  $('at-suivi-titre').textContent = 'Suivi : ' + libelleAt('types', p.type) + (p.fournisseur ? ' · ' + p.fournisseur : '');
  f.etat.replaceChildren(...AT.data.etats_sav.map(e => h('option', { value: e.cle, text: e.cle === 'ok' && actuel !== 'ok' ? 'En service (annuler la panne)' : e.libelle })));
  if (ouvert || actuel === ECHANGEE) f.etat.append(h('option', { value: ECHANGEE, text: 'Échangée par le fournisseur' }));
  // L'état actuel, jamais « En panne » d'office : corriger la garantie ne déclare pas une panne.
  f.etat.value = actuel;
  f.garantie.value = p.garantie_jours === null ? '' : String(p.garantie_jours);
  if (p.etat_sav !== 'ok') { f.motif.value = p.panne_motif; f.jour.value = p.panne_le; }
  if (p.rembourse_cts !== null) f.rembourse.value = enEuros(p.rembourse_cts);
  $('at-suivi').hidden = false;
  adapterSuivi();
  f.etat.focus();
}
function adapterSuivi() {
  const etat = $('at-suivi-etat').value, enPanne = etat !== 'ok' && etat !== ECHANGEE;
  $('at-suivi').querySelectorAll('[data-panne]').forEach(x => { x.hidden = !enPanne; });
  $('at-suivi').querySelector('[data-rembourse]').hidden = etat !== 'remboursee';
  $('at-suivi-aide').textContent = {
    ok: (pieceSuivie() || {}).panne_le ? 'La panne est effacée, statistiques du fournisseur comprises.' : 'Choisis « En panne » si elle a lâché.',
    [ECHANGEE]: 'La pièce est de nouveau en service. Sa panne reste comptée pour ce fournisseur.',
    remboursee: 'Le coût du téléphone baisse du montant remboursé.'
  }[etat] || 'La pièce revient dans les pièces à commander, sauf si une autre la remplace déjà.';
}
$('at-suivi-etat').onchange = adapterSuivi;
$('at-suivi-fermer').onclick = fermerSuivi;
function joursGarantie(texte) {
  const t = (texte || '').trim();
  if (!t) return null;
  if (!/^\d{1,4}$/.test(t)) throw Error('Garantie invalide : un nombre entier de jours');
  return Number(t);
}
/** Champs à envoyer, null si l'état ne change pas. */
function changementSav(p, d) {
  if (d.etat === choixSav(p) && (d.etat === 'ok' || d.etat === ECHANGEE)) return null;
  if (d.etat === 'ok') return p.panne_le ? { etat_sav: 'ok' } : null;
  if (d.etat === ECHANGEE) return { etat_sav: 'ok', echangee: true };
  const c = { etat_sav: d.etat, panne_motif: d.motif };
  if (d.jour) c.panne_le = d.jour;
  if (d.etat === 'remboursee') c.rembourse_cts = d.rembourse.trim() ? centimesOffre(d.rembourse) : p.cout_cts - (p.port_cts || 0);
  const pareil = c.etat_sav === p.etat_sav && c.panne_motif === p.panne_motif && d.jour === p.panne_le && (c.rembourse_cts === undefined || c.rembourse_cts === p.rembourse_cts);
  return pareil ? null : c;
}
/* Contrôle qualité : dix points, trois états. Les critiques manquants s'affichent partout où le téléphone apparaît. */
const nomQc = cle => libelleAt('points_qc', cle);
function badgeQc(t) {
  const m = t.qc.critiques_manquants;
  if (!m.length || (t.etape !== 'teste' && t.etape !== 'en_vente')) return null;
  return h('span', { class: 'badge bad', dataset: { qc: 'manque' }, title: 'À valider : ' + m.map(nomQc).join(', ') },
    icon('alert'), m.includes('icloud') ? 'iCloud non vérifié' : 'QC critique incomplet');
}
/** État affiché : les clics pas encore enregistrés passent avant la fiche. */
function etatQc(t, cle) {
  const lots = [AT.qcAttente.get(t.id), AT.qcVol && AT.qcVol.id === t.id ? AT.qcVol.lot : null];
  const lot = lots.find(l => l && cle in l.points);
  return lot ? { true: 'valide', false: 'defaut', null: '' }[lot.points[cle]] : t.qc.points[cle].etat;
}
function boutonQc(cle, nom, texte, classe, etat, valeur) {
  return h('button', { type: 'button', class: 'btn sm ' + classe, dataset: { etat }, 'aria-pressed': 'false', 'aria-label': nom + ' : ' + texte, text: texte,
    on: { click: () => noterQc(cle, etatQc(AT.tel, cle) === etat ? null : valeur) } });
}
/** Les lignes sont créées une fois puis mises à jour sur place : le focus clavier ne se perd pas entre deux coches. */
function dessinerQc() {
  const t = AT.tel, boite = $('at-qc-points');
  if (!boite.children.length) {
    boite.append(...AT.data.points_qc.map(p => h('div', { class: 'at-qc', role: 'group', 'aria-label': p.libelle, dataset: { point: p.cle } },
      h('div', {}, h('b', { text: p.libelle }), p.critique ? badge('Indispensable', 'info') : null, h('span', { class: 'badge warn', dataset: { revoir: '' }, text: 'À revérifier' })),
      p.cle === 'batterie' ? h('label', {}, h('input', { id: 'at-qc-pct', inputmode: 'numeric', maxlength: '3', placeholder: '87', 'aria-label': 'Santé de la batterie en %',
        on: { change: () => { const e = etatQc(AT.tel, 'batterie'); if (e === 'valide' || e === 'defaut') noterQc('batterie', e === 'valide'); } } }), '%') : null,
      h('div', { class: 'at-qc-choix' }, boutonQc(p.cle, p.libelle, 'OK', 'bon', 'valide', true), boutonQc(p.cle, p.libelle, 'Défaut', 'mauvais', 'defaut', false)))));
  }
  const etats = AT.data.points_qc.map(p => [p.cle, etatQc(t, p.cle)]);
  for (const [cle, etat] of etats) {
    const ligne = boite.querySelector('[data-point="' + cle + '"]');
    ligne.querySelector('[data-revoir]').hidden = etat !== 'a_revoir';
    ligne.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.etat === etat)));
  }
  $('at-qc-score').textContent = etats.filter(([, etat]) => etat === 'valide').length + '/10';
}
function noterQc(cle, valeur) {
  const t = AT.tel, lot = AT.qcAttente.get(t.id) || { points: {} };
  if (cle === 'batterie') {
    const pct = $('at-qc-pct').value.trim().replace(/\s*%$/, '');
    delete lot.batterie_pct;
    if (valeur !== null && pct) {
      if (!/^\d{1,3}$/.test(pct) || Number(pct) > 100) { toast('Santé de la batterie : un nombre entier de 0 à 100'); $('at-qc-pct').focus(); return; }
      lot.batterie_pct = Number(pct);
    }
  }
  lot.points[cle] = valeur;
  AT.qcAttente.set(t.id, lot);
  dessinerQc();
  if (!AT.qcEnvoi) AT.qcEnvoi = envoyerQc();
}
/** Un envoi à la fois, chacun avec la version et l'empreinte rendues par le précédent. Vrai si tout est enregistré. */
async function envoyerQc() {
  let tout = true;
  while (AT.qcAttente.size) {
    if (AT.occupe) { await new Promise(ok => setTimeout(ok, 40)); continue; }
    const [id, lot] = AT.qcAttente.entries().next().value;
    AT.qcAttente.delete(id);
    AT.qcVol = { id, lot };
    try { await ecrireAtelier('qc', telAtelier(id), lot); }
    catch (err) { tout = false; AT.qcAttente.delete(id); toast(err.message); }
    AT.qcVol = null;
    if (AT.tel) dessinerQc();
  }
  AT.qcEnvoi = null;
  return tout;
}
/** Ouvre l'alerte si un point critique manque ; faux si la mise en vente peut se faire. */
async function alerterQc(t) {
  if (AT.qcEnvoi) await AT.qcEnvoi;
  t = telAtelier(t.id) || t;
  if (!t.qc.critiques_manquants.length) return false;
  ouvrirAtelier(t, 'alerte');
  return true;
}
function dessinerAlerte() {
  const m = AT.tel.qc.critiques_manquants;
  $('at-alerte-points').replaceChildren(
    h('b', { text: 'Contrôle incomplet : ne mets pas encore ce téléphone en vente.' }),
    h('ul', {}, m.map(cle => h('li', { text: nomQc(cle) + ({ defaut: ' : défaut noté', a_revoir: ' : à revérifier depuis la dernière pièce' }[AT.tel.qc.points[cle].etat] || ' : non contrôlé') }))));
  $('at-alerte-icloud').checked = false;
  $('at-alerte-icloud-bloc').hidden = !m.includes('icloud');
  $('at-alerte-forcer').disabled = m.includes('icloud');
  $('at-alerte-erreur').textContent = '';
}
$('at-alerte-icloud').onchange = e => { $('at-alerte-forcer').disabled = !e.target.checked; };
$('at-alerte-controle').onclick = () => ouvrirAtelier(AT.tel, 'qc');
$('at-alerte-forcer').onclick = async () => {
  const manquants = AT.tel.qc.critiques_manquants, bouton = $('at-alerte-forcer');
  bouton.disabled = true;
  try {
    const t = await ecrireAtelier('etape', AT.tel, { etape: 'en_vente', confirmation_qc: manquants, confirmation_icloud: $('at-alerte-icloud').checked });
    if (!t) { bouton.disabled = false; return; }
    $('at-modal').close();
    toast('En vente sans validation : ' + manquants.map(nomQc).join(', '));
  } catch (err) { dessinerAlerte(); $('at-alerte-erreur').textContent = err.message; $('at-alerte-erreur').className = 'bad'; }
};
function ouvrirAtelier(t, pan) {
  AT.tel = t;
  const ident = $('at-identite');
  if (ident) {
    ident.elements.imei.value = t.imei || '';
    ident.elements.plateforme_vente.value = t.plateforme_vente || '';
    ident.querySelector('output').textContent = '';
  }
  dessinerPieces();
  dessinerQc();
  const mesure = t.qc.points.batterie;
  $('at-qc-pct').value = mesure.valeur === null || mesure.etat === 'a_revoir' ? '' : String(mesure.valeur);
  if (pan === 'alerte') dessinerAlerte();
  $('at-pan-qc').hidden = pan !== 'qc';
  $('at-pan-alerte').hidden = pan !== 'alerte';
  const manquants = t.qc.critiques_manquants, autres = manquants.filter(c => c !== 'icloud').map(nomQc).join(', ');
  $('at-vente-qc').hidden = !manquants.length;
  $('at-vente-qc').textContent = [manquants.includes('icloud') ? 'iCloud non vérifié : l’acheteur pourrait recevoir un téléphone bloqué.' : '',
    autres ? 'QC critique incomplet : ' + autres + '.' : ''].filter(Boolean).join(' ');
  $('at-pan-pieces').hidden = pan !== 'pieces';
  $('at-vente').hidden = pan !== 'vente';
  $('at-pan-annonce').hidden = pan !== 'annonce';
  if (pan !== 'annonce-complete') fermerAnnonceComplete();
  for (const f of [$('at-form'), $('at-vente')]) { f.reset(); f.querySelector('output').textContent = ''; }
  fermerSuivi();
  $('at-port-info').hidden = true;
  if (pan === 'pieces') { dessinerPuces(); chargerTarifs(); }
  if (!$('at-modal').open) $('at-modal').showModal();
  const champ = { pieces: 'at-type', vente: 'at-prix', alerte: 'at-alerte-controle' }[pan];
  if (champ) $(champ).focus();
}
/** Envoi d'un formulaire de l'atelier ; l'erreur reste affichée à côté du bouton. */
function envoiAtelier(form, envoyerForm) {
  form.onsubmit = async e => {
    e.preventDefault();
    const out = form.querySelector('output'), bouton = form.querySelector('button.primary');
    out.textContent = ''; bouton.disabled = true;
    try { await envoyerForm(Object.fromEntries(new FormData(form))); }
    catch (err) { out.textContent = err.message; out.className = 'bad'; }
    finally { bouton.disabled = false; }
  };
}
envoiAtelier($('at-form'), async d => {
  const { cout, garantie, ...champs } = d;
  if (!await ecrireAtelier('piece', AT.tel, { ...champs, cout_cts: centimesOffre(cout), garantie_jours: joursGarantie(garantie) })) return;
  $('at-form').reset();
  $('at-port-info').hidden = true;
  dessinerPieces();
  toast('Pièce ajoutée au carnet');
});
envoiAtelier($('at-suivi'), async d => {
  const p = pieceSuivie();
  if (!p) throw Error('Pièce supprimée entre-temps');
  const jours = joursGarantie(d.garantie), sav = changementSav(p, d);
  // Tout est vérifié avant le premier envoi ; la garantie part d'abord, l'état ensuite.
  if (jours !== p.garantie_jours && !await ecrireAtelier('piece/garantie', AT.tel, { piece_id: p.id, garantie_jours: jours })) return;
  if (sav && !await ecrireAtelier('piece/sav', AT.tel, { piece_id: p.id, ...sav })) return;
  fermerSuivi();
  dessinerPieces();
  toast('Suivi de la pièce enregistré');
});
envoiAtelier($('at-vente'), async d => {
  const t = await ecrireAtelier('etape', AT.tel, { etape: 'vendu', prix_vente_cts: centimesOffre(d.prix) });
  if (!t) return;
  $('at-modal').close();
  toast('Vendu · marge nette ' + signe(t.marge_nette_cts));
});
$('at-etape').onchange = async () => {
  const etape = $('at-etape').value;
  if (etape === 'vendu') return ouvrirAtelier(AT.tel, 'vente');
  try { if (etape === 'en_vente' && await alerterQc(AT.tel)) return; if (await ecrireAtelier('etape', AT.tel, { etape })) toast('Étape : ' + libelleAt('etapes', etape)); }
  catch (err) { toast(err.message); }
  dessinerPieces();
};
/** Un tarif de plus de 60 jours sert encore au prix max d'achat : à revérifier. */
function badgeAncien(t) {
  if (!t.ancien) return null;
  const b = badge('Tarif >60 j', 'warn');
  b.title = t.maj_le ? 'Mis à jour le ' + jourFr(t.maj_le) + ', il y a ' + num(t.age_jours) + ' jours' : 'Date de mise à jour inconnue';
  return h('div', {}, b);
}
/* Carnet des fournisseurs (/api/reparations/fournisseurs) : tarifs saisis à la main, rien n'est commandé. */
async function chargerTarifs() {
  let p;
  try { p = await api('api/reparations/fournisseurs'); } catch (err) { toast('Tarifs illisibles : ' + err.message); return; }
  AT.tarifs = p.tarifs;
  AT.fournisseurs = p.fournisseurs;
  if (AT.fiche) AT.fiche = p.fournisseurs.find(x => x.cle === AT.fiche.cle) || null;
  renderFournisseurs();
  if (AT.tarif) AT.tarif = p.tarifs.find(x => x.id === AT.tarif.id) || null;
  libellerTarif();
  for (const [id, liste] of [['at-tf-modele', p.modeles.map(m => ({ cle: m, libelle: m }))], ['at-tf-type', p.types], ['at-tf-qualite', p.qualites]]) {
    if (!$(id).options.length) $(id).append(...liste.map(x => h('option', { value: x.cle, text: x.libelle })));
  }
  $('at-tf-sub').textContent = p.tarifs.length ? num(p.tarifs.length) + ' tarif(s)' : 'tes vrais prix, repris en un clic dans une pièce';
  const tb = $('at-tf-table').querySelector('tbody');
  if (!p.tarifs.length) emptyRow(tb, 6, 'Aucun tarif : ajoute les pièces que tu commandes le plus.');
  else tb.replaceChildren(...p.tarifs.map(t => h('tr', { dataset: { tarif: String(t.id) } },
    h('td', { class: 'title', text: t.modele }),
    h('td', {}, t.libelle, h('small', { class: 'muted', text: ' ' + libelleAt('etats', t.qualite) })),
    h('td', { text: t.fournisseur }),
    h('td', { class: 'num' }, euro(t.prix_cts), t.port_a_verifier ? h('div', {}, badge('À revérifier hors port', 'warn')) : null, badgeAncien(t)),
    h('td', { text: delaiTarif(t) }),
    h('td', { class: 'row-actions' },
      h('button', { type: 'button', class: 'btn ghost sm', title: 'Modifier ce tarif', on: { click: () => modifierTarif(t) } }, icon('edit'), 'Modifier'),
      boutonConfirm('Supprimer ce tarif', async () => { await ecrireTarif('supprimer', { id: t.id, version: t.version, empreinte: t.empreinte }); toast('Tarif supprimé'); })))));
  dessinerPuces();
  if ($('at-fournisseurs').open) chargerGrille();
}
/* Grille fixe contre coût réel (/api/reparations/fournisseurs/comparatif-grille) : hors port, pannes non remboursées comprises. */
const TON_GRILLE = { plus_cher: 'bad', moins_cher: 'ok', proche: 'neutral', inconnu: 'warn' };
async function chargerGrille() {
  const tb = $('at-cg-table').querySelector('tbody');
  let p;
  try { p = await api('api/reparations/fournisseurs/comparatif-grille'); }
  catch (err) { emptyRow(tb, 6, 'Comparaison illisible : ' + err.message); return; }
  const verdicts = Object.fromEntries(p.verdicts.map(v => [v.cle, v.libelle]));
  $('at-cg-sub').textContent = [
    p.nb_plus_chers ? num(p.nb_plus_chers) + ' pièce(s) plus chères que la grille : la marge estimée est trop belle.' : '',
    p.nb_moins_chers ? num(p.nb_moins_chers) + ' moins chères : tu peux payer le téléphone un peu plus.' : '',
    'Hors port. Écart signalé dès ' + num(p.seuil_pct) + ' %, pannes comptées dès ' + num(p.fiabilite_min) + ' pièces reçues.'].filter(Boolean).join(' ');
  if (!p.lignes.length) { emptyRow(tb, 6, 'Rien à comparer : ajoute un tarif d’écran, de batterie ou d’une autre pièce de la grille.'); return; }
  tb.replaceChildren(...p.lignes.map(l => h('tr', { dataset: { verdict: l.verdict } },
    h('td', { class: 'title', text: l.modele }),
    h('td', {}, l.libelle, h('div', {}, h('small', { class: 'muted', text: l.fournisseur + ' · ' + l.qualite_libelle }))),
    h('td', { class: 'num', text: euro(l.grille_cts) }),
    h('td', { class: 'num' }, l.cout_reel_cts === null ? '—' : euro(l.cout_reel_cts), h('div', {}, h('small', { class: 'muted',
      text: 'tarif ' + euro(l.prix_cts) + ' · ' + (l.fiabilite_connue ? num(l.nb_pannes) + ' panne(s) sur ' + num(l.nb_pieces) : 'fiabilité pas encore connue') })),
      l.port_seul_cts ? h('div', {}, h('small', { class: 'muted', text: '+ ' + euro(l.port_seul_cts) + ' de port si commandée seule' })) : null),
    h('td', { class: 'num ' + (l.verdict === 'plus_cher' ? 'neg' : l.verdict === 'moins_cher' ? 'pos' : ''),
      text: l.ecart_cts === null ? '—' : signe(l.ecart_cts) + ' (' + (l.ecart_pct > 0 ? '+' : '') + pct(l.ecart_pct) + ')' }),
    h('td', {}, badge(verdicts[l.verdict], TON_GRILLE[l.verdict])))));
}
const delaiTarif = t => t.delai_jours + ' j annoncés' + (t.delai_reel_jours === null ? '' : ' · ' + num(t.delai_reel_jours) + ' j réels (' + t.nb_livraisons + (t.nb_livraisons > 1 ? ' livraisons)' : ' livraison)'));
const enEuros = cts => Math.floor(cts / 100) + ',' + String(cts % 100).padStart(2, '0');
/** Tarifs du téléphone ouvert, le moins cher d'abord : un clic remplit la pièce, tout reste modifiable. */
function dessinerPuces() {
  if (!AT.tel) return;
  const liste = AT.tarifs.filter(t => t.modele === AT.tel.modele).sort((a, b) => a.prix_cts - b.prix_cts);
  $('at-tarifs').replaceChildren(...liste.map(t => h('button', { type: 'button', class: 'chip', dataset: { tarif: String(t.id) }, title: libelleAt('etats', t.qualite) + ' · ' + delaiTarif(t),
    on: { click: () => {
      const f = $('at-form').elements;
      f.type.value = t.type_piece; f.etat.value = t.qualite; f.cout.value = enEuros(t.prix_cts); f.fournisseur.value = t.fournisseur;
      const fiche = AT.fournisseurs.find(x => x.cle === t.cle_fournisseur);
      $('at-port-info').hidden = !(fiche && fiche.frais_port_cts);
      if (fiche && fiche.frais_port_cts) $('at-port-info').textContent = 'Prix hors port : ajoute au coût livré ta part des ' + euro(fiche.frais_port_cts) + ' de port de ' + fiche.nom + '.';
      $('at-form').querySelector('button.primary').focus();
    } } }, t.libelle + ' · ' + t.fournisseur, h('b', { text: euro(t.prix_cts) }))));
}
async function ecrireTarif(route, champs) {
  try { return await api('api/reparations/fournisseurs/' + route, champs); }
  finally { await chargerTarifs(); chargerPanier(); }
}
const pannesFournisseur = b => b.nb_pieces ? b.nb_pannes + ' sur ' + b.nb_pieces + ' (' + num(b.taux_panne_pct) + ' %)' : 'aucune pièce reçue';
function renderFournisseurs() {
  const tb = $('at-fr-table').querySelector('tbody');
  if (!AT.fournisseurs.length) { emptyRow(tb, 7, 'Aucun fournisseur : il apparaît dès son premier tarif ou sa première pièce.'); return; }
  tb.replaceChildren(...AT.fournisseurs.map(f => h('tr', { dataset: { fournisseur: f.cle } },
    h('td', { class: 'title', text: f.nom }),
    h('td', { text: f.frais_port_cts === null ? 'non renseigné' : euro(f.frais_port_cts) + (f.franco_cts ? ', offert dès ' + euro(f.franco_cts) : '') }),
    h('td', { text: f.garantie_jours === null ? '—' : f.garantie_jours + ' j' }),
    h('td', { text: f.delai_reel_jours === null ? '—' : num(f.delai_reel_jours) + ' j (' + f.nb_livraisons + ')' }),
    h('td', {}, pannesFournisseur(f), f.perte_cts ? h('div', {}, h('small', { class: 'muted', text: euro(f.perte_cts) + ' non remboursés' })) : null),
    h('td', { class: 'num' }, f.cout_moyen_reel_cts === null ? '—' : euro(f.cout_moyen_reel_cts),
      f.par_type.map(b => h('div', {}, h('small', { class: 'muted', text: b.libelle + ' : ' + (b.cout_moyen_reel_cts === null ? 'aucune en service' : euro(b.cout_moyen_reel_cts)) })))),
    h('td', { class: 'row-actions' }, h('button', { type: 'button', class: 'btn ghost sm', on: { click: () => modifierFiche(f) } }, icon('edit'), f.id === null ? 'Renseigner' : 'Modifier')))));
}
function modifierFiche(fiche) {
  const form = $('at-fr-form'), f = form.elements;
  AT.fiche = fiche;
  form.reset(); form.querySelector('output').textContent = '';
  $('at-fr-annuler').hidden = !fiche;
  f.nom.readOnly = Boolean(fiche); // tarifs et pièces portent ce nom
  if (!fiche) return;
  f.nom.value = fiche.nom;
  if (fiche.id !== null) {
    f.port.value = enEuros(fiche.frais_port_cts);
    f.franco.value = fiche.franco_cts ? enEuros(fiche.franco_cts) : '';
    f.garantie.value = fiche.garantie_jours === null ? '' : String(fiche.garantie_jours);
  }
  f.port.focus();
}
$('at-fr-annuler').onclick = () => modifierFiche(null);
envoiAtelier($('at-fr-form'), async d => {
  const f = AT.fiche;
  await ecrireTarif('fiche', { nom: d.nom, frais_port_cts: centimesOffre(d.port), franco_cts: d.franco.trim() ? centimesOffre(d.franco) : 0,
    garantie_jours: joursGarantie(d.garantie), ...(f && f.id !== null ? { id: f.id, version: f.version, empreinte: f.empreinte } : {}) });
  modifierFiche(null);
  toast('Fournisseur enregistré');
});
function modifierTarif(t) {
  const f = $('at-tf-form');
  AT.tarif = t;
  f.reset(); f.querySelector('output').textContent = '';
  if (t) {
    for (const k of ['modele', 'type', 'qualite', 'fournisseur']) f.elements[k].value = t[k];
    f.elements.prix.value = enEuros(t.prix_cts); f.elements.delai.value = String(t.delai_jours);
    f.elements.prix.focus();
  }
  libellerTarif();
}
function libellerTarif() {
  $('at-tf-envoi').textContent = AT.tarif ? 'Enregistrer la modification' : 'Ajouter le tarif';
  $('at-tf-annuler').hidden = !AT.tarif;
}
$('at-tf-annuler').onclick = () => modifierTarif(null);
$('at-fournisseurs').ontoggle = () => { if ($('at-fournisseurs').open) chargerTarifs(); };
envoiAtelier($('at-tf-form'), async d => {
  const { prix, delai, ...champs } = d, t = AT.tarif;
  if (!/^\d{1,3}$/.test(delai.trim())) throw Error('Délai invalide : un nombre entier de jours');
  await ecrireTarif('enregistrer', { ...champs, prix_cts: centimesOffre(prix), delai_jours: Number(delai), ...(t ? { id: t.id, version: t.version, empreinte: t.empreinte } : {}) });
  // Même modèle pour la ligne suivante : on saisit souvent plusieurs pièces d'affilée.
  modifierTarif(null);
  $('at-tf-modele').value = champs.modele;
  toast(t ? 'Tarif modifié' : 'Tarif ajouté');
});
/* Liste de prix collée (/api/reparations/fournisseurs/importer) : lue par le serveur, rien n'est écrit avant « Appliquer ». */
const IMP = { demande: null, empreinte: '', saisie: 0, envoi: false }; // saisie : change à chaque frappe, périme l'aperçu
const ACTIONS_IMPORT = { creation: ['Nouveau', 'info'], maj: ['Mis à jour', 'warn'], confirme: ['Inchangé, date rafraîchie', 'ok'] };
function oublierImport() {
  IMP.demande = null; IMP.empreinte = '';
  $('at-imp-appliquer').hidden = true;
  $('at-imp-apercu').replaceChildren();
}
function dessinerImport(r) {
  const nb = r.lignes.length;
  $('at-imp-appliquer').hidden = !nb;
  $('at-imp-appliquer').textContent = 'Appliquer ' + num(nb) + ' tarif(s)';
  $('at-imp-apercu').replaceChildren(
    h('p', { class: 'muted', text: r.fournisseur + ' : ' + [num(r.nb_creations) + ' nouveau(x)', num(r.nb_maj) + ' mis à jour', num(r.nb_confirmes) + ' inchangé(s)',
      num(r.nb_invalides) + ' ligne(s) invalide(s)', num(r.nb_ignorees) + ' ignorée(s)'].join(' · ') }),
    nb ? h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
      h('thead', {}, h('tr', {}, h('th', { class: 'num', text: 'Ligne' }), h('th', { text: 'Modèle' }), h('th', { text: 'Pièce' }), h('th', { class: 'num', text: 'Ancien prix' }),
        h('th', { class: 'num', text: 'Nouveau prix' }), h('th', { text: 'Délai' }), h('th', {}))),
      h('tbody', {}, r.lignes.map(l => h('tr', { dataset: { action: l.action } },
        h('td', { class: 'num', text: num(l.ligne) }),
        h('td', { class: 'title', text: l.modele }),
        h('td', {}, l.libelle, h('small', { class: 'muted', text: ' ' + l.qualite_libelle })),
        h('td', { class: 'num', text: l.ancien_prix_cts === null ? '—' : euro(l.ancien_prix_cts) }),
        h('td', { class: 'num' }, euro(l.prix_cts), l.ecart_cts ? h('div', {}, h('small', { class: l.ecart_cts > 0 ? 'neg' : 'pos', text: signe(l.ecart_cts) })) : null),
        h('td', { text: num(l.delai_jours) + ' j' }),
        h('td', {}, badge(...ACTIONS_IMPORT[l.action]))))))) : empty('Aucune ligne valide : rien à appliquer.'),
    r.rejets.length ? h('ul', { class: 'at-carnet' }, r.rejets.map(x => h('li', { dataset: { rejet: x.statut } },
      badge(x.statut === 'invalide' ? 'Invalide' : 'Ignorée', x.statut === 'invalide' ? 'bad' : 'neutral'),
      h('div', { text: 'Ligne ' + num(x.ligne) + ' : ' + x.raison })))) : '');
}
$('at-imp-form').oninput = () => { IMP.saisie++; oublierImport(); };
envoiAtelier($('at-imp-form'), async d => {
  if (IMP.envoi) return;
  const saisie = IMP.saisie, delai = d.delai.trim();
  if (delai && !/^\d{1,3}$/.test(delai)) throw Error('Délai invalide : un nombre entier de jours');
  oublierImport();
  // Pas de maxlength sur le champ : il couperait la liste collée sans rien dire.
  if (d.texte.length > 40000) throw Error('Liste trop longue : 200 lignes au plus par import');
  const demande = { fournisseur: d.fournisseur, texte: d.texte, ...(delai ? { delai_jours: Number(delai) } : {}) };
  const r = await api('api/reparations/fournisseurs/importer', { ...demande, previsualiser: true });
  if (saisie !== IMP.saisie) return; // la liste a changé pendant la lecture : cet aperçu ne vaut plus rien
  IMP.demande = demande; IMP.empreinte = r.empreinte;
  dessinerImport(r);
});
/** Le serveur refait le calcul et refuse si un tarif a bougé depuis l'aperçu ; renvoyer la même liste ne l'écrit pas deux fois. */
async function appliquerImport() {
  if (IMP.envoi || !IMP.demande) return;
  const form = $('at-imp-form'), out = form.querySelector('output'), saisie = IMP.saisie;
  IMP.envoi = true;
  $('at-imp-appliquer').disabled = $('at-imp-voir').disabled = true;
  out.textContent = '';
  try {
    const r = await ecrireTarif('importer', { ...IMP.demande, appliquer: true, empreinte: IMP.empreinte });
    toast(r.deja ? 'Liste ' + r.fournisseur + ' déjà enregistrée' : r.fournisseur + ' : ' + num(r.nb_creations) + ' tarif(s) ajouté(s), ' + num(r.nb_maj) + ' mis à jour, ' + num(r.nb_confirmes) + ' confirmé(s)');
    if (saisie === IMP.saisie) { form.reset(); oublierImport(); }
  } catch (err) {
    if (err.status === 409) oublierImport();
    out.textContent = err.message; out.className = 'bad';
  } finally {
    IMP.envoi = false;
    $('at-imp-appliquer').disabled = $('at-imp-voir').disabled = false;
  }
}
$('at-imp-appliquer').onclick = appliquerImport;
/* Prévu contre réel (/api/reparations/atelier/prevu-reel) : téléphones vendus avec un carnet, lecture seule. */
const TON_PREVU = { plus_cher: 'bad', proche: 'neutral', moins_cher: 'ok' };
function tableauPrevu(titre, lignes, verdicts) {
  return [h('h3', { text: titre }), h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
    h('thead', {}, h('tr', {}, h('th', { text: titre }), h('th', { class: 'num', text: 'Prévu' }), h('th', { class: 'num', text: 'Réel' }),
      h('th', { class: 'num', text: 'Écart' }), h('th', { class: 'num', text: 'Marge nette moyenne' }), h('th', {}))),
    h('tbody', {}, lignes.map(l => h('tr', { dataset: { verdict: l.verdict } },
      h('td', { class: 'title' }, l.libelle, h('small', { class: 'muted', text: ' ' + num(l.nb) + ' vente(s)' + (l.indicatif ? ', indicatif' : '') })),
      h('td', { class: 'num', text: euro(l.prevu_cts) }),
      h('td', { class: 'num', text: euro(l.reel_cts) }),
      h('td', { class: 'num ' + (l.ecart_cts > 0 ? 'neg' : l.ecart_cts < 0 ? 'pos' : ''), text: signe(l.ecart_cts) + (l.ecart_pct === null ? '' : ' (' + (l.ecart_pct > 0 ? '+' : '') + pct(l.ecart_pct) + ')') }),
      h('td', { class: 'num ' + tone(l.marge_moyenne_cts), text: l.marge_moyenne_cts === null ? '—' : signe(l.marge_moyenne_cts) }),
      h('td', {}, badge(verdicts[l.verdict], TON_PREVU[l.verdict])))))))];
}
function appareilPrevu(a) {
  const etat = !a.modele ? 'modèle à préciser dans le titre, hors totaux'
    : a.pannes_sans_piece.length ? 'carnet incomplet, hors totaux : ' + a.pannes_sans_piece.join(', ') + ' sans pièce notée'
      : a.source_prevu === 'annonce' ? 'prévu d’après les pannes annoncées' : 'prévu d’après les pièces posées';
  return h('li', { dataset: { vendu: String(a.id) } },
    h('div', {}, h('b', { text: a.titre }), h('small', { class: 'muted', text: '#' + a.id + ' · ' + etat + (a.sav_ouvert ? ' · remboursement encore possible' : '') })),
    h('div', {}, h('small', { class: 'muted', text: 'pièces ' + euro(a.reel_cts) + (a.prevu_cts === null ? '' : ' pour ' + euro(a.prevu_cts) + ' prévus') }),
      h('small', { class: tone(a.marge_nette_cts), text: a.marge_nette_cts === null ? 'prix de vente manquant' : 'marge nette ' + signe(a.marge_nette_cts) })));
}
function dessinerPrevuReel(p) {
  const zone = $('at-pr-contenu');
  if (!p.disponible) { zone.replaceChildren(empty('Bilan illisible : la base du CRM ne répond pas.')); return; }
  if (!p.nb_vendus) { zone.replaceChildren(empty('Aucune vente avec un carnet atelier pour l’instant.')); return; }
  const verdicts = Object.fromEntries(p.verdicts.map(v => [v.cle, v.libelle]));
  const avant = (titre, liste, ton) => liste.length ? h('li', {}, badge(titre, ton),
    h('div', { text: liste.map(l => l.libelle + ' (' + signe(l.ecart_cts) + (l.indicatif ? ', indicatif' : '') + ')').join(' · ') })) : null;
  const ecartes = [p.nb_carnets_incomplets ? num(p.nb_carnets_incomplets) + ' carnet(s) incomplet(s)' : '', p.nb_sans_modele ? num(p.nb_sans_modele) + ' sans modèle' : ''].filter(Boolean);
  zone.replaceChildren(
    h('div', { class: 'at-chiffres' },
      chiffreAt('Pièces prévues', euro(p.total.prevu_cts), num(p.nb_compares) + ' vente(s) comparée(s)'),
      chiffreAt('Pièces payées', euro(p.total.reel_cts), 'port compris, remboursements déduits'),
      chiffreAt('Écart', signe(p.total.ecart_cts), p.total.ecart_cts > 0 ? 'plus cher que prévu' : 'dans le prévu', p.total.ecart_cts > 0 ? 'neg' : p.total.ecart_cts < 0 ? 'pos' : ''),
      chiffreAt('Marge nette réelle', signe(p.total.marge_nette_cts), 'URSSAF ' + pct(p.taux_urssaf * 100) + (p.nb_sans_prix ? ' · ' + num(p.nb_sans_prix) + ' sans prix de vente' : ''), tone(p.total.marge_nette_cts))),
    p.pieges.length || p.meilleures.length ? h('ul', { class: 'at-carnet' }, avant('Pièges à éviter', p.pieges, 'bad'), avant('Meilleures affaires', p.meilleures, 'ok')) : '',
    ...(p.nb_compares ? [...tableauPrevu('Par modèle', p.par_modele, verdicts), ...tableauPrevu('Par panne', p.par_panne, verdicts)] : []),
    h('p', { class: 'muted', text: 'Prévu : grille fixe. « Indicatif » sous ' + num(p.ventes_min) + ' ventes. Un téléphone à deux pannes compte dans les deux lignes : leurs marges ne s’additionnent pas.'
      + (ecartes.length ? ' Hors totaux : ' + ecartes.join(', ') + '.' : '') }),
    h('ul', { class: 'at-carnet' }, p.appareils.map(appareilPrevu)),
    p.nb_appareils_masques ? h('p', { class: 'muted', text: 'et ' + num(p.nb_appareils_masques) + ' vente(s) plus ancienne(s), comptées dans les totaux' }) : '');
}
async function chargerPrevuReel() {
  if (!$('at-prevu-reel').open) return;
  try { dessinerPrevuReel(await api('api/reparations/atelier/prevu-reel')); }
  catch (err) { $('at-pr-contenu').replaceChildren(empty('Bilan illisible : ' + err.message)); }
}
$('at-prevu-reel').ontoggle = () => { chargerPrevuReel(); };
async function ouvrirAnnonce(t, bouton) {
  bouton.disabled = true;
  try { AT.annonce = await api('api/reparations/atelier/annonce?id=' + t.id); ouvrirAtelier(t, 'annonce'); dessinerAnnonce(); }
  catch (err) { toast(err.message); }
  finally { bouton.disabled = false; }
}
function dessinerAnnonce() {
  const a = AT.annonce, texte = a[AT.site];
  document.querySelectorAll('#at-site button').forEach(b => b.classList.toggle('on', b.dataset.site === AT.site));
  $('at-annonce-titre').value = texte.titre;
  $('at-annonce-texte').value = texte.description;
  $('at-prix-info').replaceChildren(
    h('p', {}, 'Prix conseillé ', h('b', { text: a.prix_conseille_cts === null ? '—' : euro(a.prix_conseille_cts) }),
      h('small', { class: 'muted', text: ' · ' + a.source_prix + (a.marge_nette_cts === null ? '' : ' · marge nette ' + signe(a.marge_nette_cts)) + (a.seuil_cts === null ? '' : ' · à perte sous ' + euro(a.seuil_cts)) })),
    a.alerte ? h('p', { class: 'bad', text: a.alerte }) : '',
    a.a_confirmer.length ? h('p', { class: 'warn', text: 'À vérifier avant de publier : ' + a.a_confirmer.join(', ') + '.' }) : '');
}
document.querySelectorAll('#at-site button').forEach(b => b.onclick = () => { AT.site = b.dataset.site; dessinerAnnonce(); });
/** Presse-papiers, sinon copie du champ sélectionné, sinon consigne clavier. */
async function copierChamp(champ, msg) {
  try { await navigator.clipboard.writeText(champ.value); toast(msg); return; } catch (e) { /* repli ci-dessous */ }
  champ.focus(); champ.select();
  let copie = false;
  try { copie = document.execCommand('copy'); } catch (e) { /* indisponible */ }
  toast(copie ? msg : 'Texte sélectionné : fais Ctrl+C');
}
$('at-copier-titre').onclick = () => copierChamp($('at-annonce-titre'), 'Titre copié');
$('at-copier-texte').onclick = () => copierChamp($('at-annonce-texte'), 'Description copiée');
$('at-close').onclick = $('at-x').onclick = () => $('at-modal').close();
$('at-ajouter').onclick = () => { ouvrirDeal(null); $('deal-form').elements.niche.value = 'iphone'; };

/* Annonce complète prête à copier (/api/reparations/atelier/<id>/annonce-complete) : lecture seule, copie manuelle. */
const AC = { id: null, data: null, site: 'vinted' };
function fermerAnnonceComplete() {
  const bloc = $('at-annonce-complete');
  if (bloc) { bloc.hidden = true; bloc.open = false; }
}
function eurosAc(cts) { return typeof cts === 'number' ? euro(cts) : '—'; }
async function ouvrirAnnonceComplete(t, bouton) {
  if (bouton) bouton.disabled = true;
  try {
    const data = await api('api/reparations/atelier/' + encodeURIComponent(t.id) + '/annonce-complete');
    ouvrirAtelier(t, 'annonce-complete');
    AC.id = t.id; AC.data = data;
    const bloc = $('at-annonce-complete');
    bloc.hidden = false; bloc.open = true;
    dessinerAnnonceComplete();
    bloc.scrollIntoView({ block: 'nearest' });
  } catch (err) { toast(err.message); }
  finally { if (bouton) bouton.disabled = false; }
}
function dessinerAnnonceComplete() {
  const a = AC.data, zone = $('at-ac-contenu');
  if (!a || !zone) return;
  const enfants = [];
  if (a.pret_a_publier === false) {
    enfants.push(h('p', { class: 'at-ac-alerte', role: 'alert', text: 'Pas encore prêt à poster : ' + ((a.qc_manquants || []).join(' · ') || 'contrôle qualité incomplet') + '.' }));
  } else {
    enfants.push(h('p', { class: 'at-ac-pret', text: 'Contrôle qualité complet : annonce prête à copier et à poster toi-même.' }));
  }
  const paliers = (a.paliers_prix && a.paliers_prix.paliers) || [];
  enfants.push(h('div', { class: 'at-ac-paliers', role: 'list', 'aria-label': 'Paliers de prix conseillés' }, paliers.map(p =>
    h('div', { class: 'at-ac-palier' + (p.cle === 'equilibre' ? ' conseille' : ''), role: 'listitem', title: p.conseil || '' },
      h('span', { class: 'at-ac-palier-nom', text: p.libelle }),
      h('b', { class: 'at-ac-palier-prix', text: eurosAc(p.prix_cts) }),
      h('small', { class: p.alerte_marge ? 'bad' : 'muted', text: 'marge nette ' + (p.marge_nette_cts === null || p.marge_nette_cts === undefined ? '—' : signe(p.marge_nette_cts))
        + (typeof p.roi_pct === 'number' ? ' · ROI ' + p.roi_pct + ' %' : '') + (p.alerte_marge ? ' · sous 30 €' : '') })))));
  const onglets = h('div', { class: 'segmented seg-full', role: 'tablist', 'aria-label': 'Site de vente' },
    [['vinted', 'Vinted'], ['leboncoin', 'Leboncoin']].map(([cle, nom]) => h('button', { type: 'button', role: 'tab',
      class: AC.site === cle ? 'on' : '', 'aria-selected': AC.site === cle ? 'true' : 'false', dataset: { site: cle }, text: nom,
      on: { click: () => { AC.site = cle; dessinerAnnonceComplete(); } } })));
  enfants.push(onglets);
  const texte = a[AC.site] || {};
  const complet = (texte.titre || '') + '\n\n' + (texte.description || '');
  const copier = h('button', { type: 'button', class: 'btn primary sm', text: "Copier l'annonce" });
  copier.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(complet); copier.textContent = 'Copié'; }
    catch (e) { copier.textContent = 'Copie impossible'; }
    setTimeout(() => { copier.textContent = "Copier l'annonce"; }, 1800);
  });
  enfants.push(h('div', { class: 'at-ac-texte' },
    h('p', { class: 'at-ac-titre' }, h('small', { class: 'muted', text: 'Titre (' + (texte.titre || '').length + '/80)' }), h('b', { text: texte.titre || '' })),
    h('pre', { class: 'at-ac-description', text: texte.description || '' }),
    h('div', { class: 'at-actions' }, copier, h('small', { class: 'muted', text: 'Copie le titre et le texte. Rien n\'est publié automatiquement.' }))));
  const photos = a.checklist_photos || [];
  if (photos.length) {
    enfants.push(h('div', { class: 'at-ac-photos' }, h('b', { text: 'Photos qui font vendre vite' }),
      h('ol', {}, photos.map(ph => h('li', { text: ph.texte })))));
  }
  zone.replaceChildren(...enfants);
}

/* =====================================================================
   Argus & réparation
   ===================================================================== */
async function loadArgus() {
  const statut = $('argus-status');
  if (statut && !S.prete.argus) {
    statut.hidden = false;
    statut.textContent = 'Chargement de l’argus…';
  }
  const [argus, couts, pieces, diag] = await settle([api('api/argus/resume'), S.couts ? Promise.resolve(S.couts) : api('api/reparation/couts'), api('api/pieces/stock?limite=8'), api('api/reparation/diagnostics')], 'argus');
  renderDiagnostics(diag);
  if (pieces) { PC.data = pieces; renderPieces(pieces); }
  else if (!PC.data) {
    $('pc-kpis').replaceChildren();
    $('pc-capacite').querySelector('tbody') && $('pc-capacite').querySelector('tbody').replaceChildren();
    $('pc-table').querySelector('tbody').replaceChildren();
    $('pc-cap-sub').textContent = 'Pièces indisponibles. Réessaie dans un instant.';
  }
  const box = $('argus');
  const mods = (argus && argus.modeles) || [];
  const argusAffiche = !!box.querySelector('tbody tr');
  if (statut && (argus || !argusAffiche)) {
    statut.hidden = !!argus;
    statut.textContent = argus ? '' : 'Argus indisponible. Réessaie dans un instant.';
  }
  if (!argus) {
    if (!argusAffiche) box.replaceChildren(empty('Argus illisible pour le moment.'));
  } else if (!mods.length) box.replaceChildren(empty('L’argus se remplit au fil de la veille : aucune annonce enregistrée pour l’instant.'));
  else {
    const max = Math.max(...mods.map(m => m.mediane_cts || 0), 1);
    box.replaceChildren(h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
      h('thead', {}, h('tr', {}, ['Modèle', 'Capacité', 'Échantillon', 'P25 ventes rapides', 'Médiane', 'Prix max conseillé', 'Cote prudente', 'Cote marché', 'Fourchette'].map((t, i) => h('th', { class: i >= 2 && i <= 7 ? 'num' : '', text: t })))),
      h('tbody', {}, mods.map(m => h('tr', {},
        h('td', { class: 'title', text: m.modele || '—' }),
        h('td', { class: 'dim', text: m.capacite_go ? m.capacite_go + ' Go' : '—' }),
        h('td', { class: 'num', text: num(m.echantillon) }),
        h('td', { class: 'num', text: m.p25_vente_rapide_cts !== null ? euro(m.p25_vente_rapide_cts) : '—' }),
        h('td', { class: 'num', text: m.mediane_cts !== null ? euro(m.mediane_cts) : '—' }),
        h('td', { class: 'num' }, h('b', { class: 'pos', text: m.prix_max_conseille_cts !== null ? euro(m.prix_max_conseille_cts) : '—' })),
        h('td', { class: 'num', title: COTES_AIDE, text: m.cote_prudente_cts ? euro(m.cote_prudente_cts) : '—' }),
        h('td', { class: 'num dim', title: COTES_AIDE, text: m.cote_marche_cts ? euro(m.cote_marche_cts) : '—' }),
        h('td', { style: { minWidth: '160px' } }, h('div', { class: 'score-bar', title: 'Médiane comparée au modèle le plus cher', style: { gridTemplateColumns: '1fr' } }, h('span', { class: 'track' }, h('i', { style: { width: (100 * (m.mediane_cts || 0) / max).toFixed(1) + '%' } }))))
      ))))));
  }
  if (couts) { S.couts = couts; renderCouts(couts); }
  else if (!S.couts) $('rep-out').replaceChildren(h('p', { class: 'muted', text: 'Coûts de réparation indisponibles. Réessaie dans un instant.' }));
}
function renderCouts(c) {
  $('rep-frais').textContent = 'Frais Vinted ' + nf.format(c.frais.vinted_pct) + ' % · port ' + eur(c.frais.port);
  const sel = $('rep-modele');
  if (!sel.options.length) {
    sel.append(...c.modeles.map(m => h('option', { value: m.modele, text: m.modele + ' · ' + (m.ecran_type || '').toUpperCase() })));
    sel.value = c.modeles.some(m => m.modele === 'iPhone 13') ? 'iPhone 13' : c.modeles[0].modele;
    $('rep-defauts').replaceChildren(...DEFAUTS.map(([k, lab]) => h('button', { type: 'button', class: 'chip' + (S.defauts.has(k) ? ' on' : ''), 'aria-pressed': S.defauts.has(k) ? 'true' : 'false', text: lab, on: { click: e => { S.defauts.has(k) ? S.defauts.delete(k) : S.defauts.add(k); e.currentTarget.classList.toggle('on'); e.currentTarget.setAttribute('aria-pressed', S.defauts.has(k)); calculMarge(); } } })));
  }
  const maxs = PIECES.map(([k]) => Math.max(...c.modeles.map(m => m.pieces[k] || 0), 1));
  const t = $('rep-table');
  t.querySelector('thead').replaceChildren(h('tr', {}, h('th', { text: 'Modèle' }), ...PIECES.map(([, lab]) => h('th', { class: 'num', text: lab }))));
  t.querySelector('tbody').replaceChildren(...c.modeles.map(m => h('tr', {},
    h('td', { class: 'title' }, m.modele, ' ', badge((m.ecran_type || '').toUpperCase(), m.ecran_type === 'oled' ? 'accent' : 'neutral')),
    ...PIECES.map(([k], i) => h('td', { class: 'heat', text: eur(m.pieces[k]), style: { background: 'color-mix(in srgb, var(--series-1) ' + Math.round(4 + 22 * (m.pieces[k] || 0) / maxs[i]) + '%, transparent)' } }))
  )));
  calculMarge();
}
let margeTimer = 0;
function calculMarge() {
  clearTimeout(margeTimer);
  margeTimer = setTimeout(async () => {
    const out = $('rep-out'), achat = euros($('rep-achat').value), revente = euros($('rep-revente').value);
    if (!(achat >= 0 && revente > 0) || achat === null) {
      out.replaceChildren(h('p', { class: 'muted', text: "Indique un prix d'achat et une revente en euros." }));
      return;
    }
    try {
      const r = await api('api/reparation/marge', { modele: $('rep-modele').value, defauts: [...S.defauts], prix_achat: achat, prix_revente_estime: revente });
      out.replaceChildren(h('div', { class: 'price-ladder' },
        h('div', {}, h('span', { text: 'Marge nette' }), h('b', { class: tone(r.marge_nette), text: signeE(r.marge_nette) }), h('small', { text: 'ROI ' + pct(r.roi_pct) })),
        h('div', {}, h('span', { text: 'Pièces' }), h('b', { text: eur(r.cout_pieces) }), h('small', { class: 'muted', text: S.defauts.size + ' défaut(s)' })),
        h('div', {}, h('span', { text: 'Frais Vinted + port' }), h('b', { text: eur((r.frais_vinted || 0) + (r.frais_port || 0)) }), h('small', { class: 'muted', text: eur(r.frais_vinted) + ' + ' + eur(r.frais_port) }))));
    } catch (err) { out.replaceChildren(h('p', { class: 'muted', text: err.message })); }
  }, 180);
}
$('rep-modele').onchange = calculMarge;
$('rep-achat').oninput = $('rep-revente').oninput = calculMarge;

/* Pièces détachées iPhone & capacité de réparation
   (/api/pieces/stock, POST /api/pieces/mouvement). Clés alignées sur
   stock_pieces.TYPES_PIECES / TYPES_MOUVEMENT ; le serveur revalide tout. */
const PIECES_STOCK = {
  ecran_oled: 'Écran OLED',
  ecran_lcd: 'Écran LCD',
  batterie: 'Batterie',
  vitre_arriere: 'Vitre arrière',
  connecteur_charge: 'Connecteur de charge',
  camera: 'Caméra',
  kit_joints: 'Kit joints'
};
const PIECES_MOUVEMENTS = {
  entree: ['Entrée', 'recalcule le PMP'],
  sortie_reparation: ['Sortie réparation', 'décrémente le stock'],
  ajustement: ['Inventaire', 'fixe la quantité comptée']
};
// Défaut iPhone → pièce consommée (l'écran suit le type du modèle : OLED ou LCD).
const PIECES_DEFAUTS = [['ecran', 'Écran cassé'], ['batterie', 'Batterie faible'], ['vitre_arriere', 'Dos cassé'], ['connecteur_charge', 'Connecteur'], ['camera', 'Caméra HS'], ['kit_joints', 'Joints']];
const PC = { filtre: 'stock', type: 'entree', data: null };
const pieceLabel = k => PIECES_STOCK[k] || String(k || '—').replace(/_/g, ' ');
function renderPieces(p) {
  const articles = p.articles || [], alertes = p.alertes || [], caps = p.capacite_reparation || [];
  const ruptures = alertes.filter(a => a.niveau === 'rupture').length;
  const reparables = caps.reduce((a, c) => a + (Number(c.capacite) || 0), 0);
  const meilleur = caps.slice().sort((a, b) => (b.capacite || 0) - (a.capacite || 0))[0];
  const unites = articles.reduce((a, x) => a + (Number(x.quantite) || 0), 0);
  $('pc-kpis').replaceChildren(
    tile('Valeur immobilisée', eur(p.valeur_immobilisee_eur), num(unites) + ' pièce(s) au PMP'),
    tile('Références suivies', num(p.nb_articles), 'modèle × type de pièce'),
    tile('Alertes stock', num(p.nb_alertes), ruptures ? num(ruptures) + ' rupture(s)' : 'aucune rupture', { cls: p.nb_alertes ? 'neg' : '' }),
    tile('Réparables maintenant', num(reparables), 'remises à neuf complètes', { cls: reparables ? 'pos' : '' }),
    tile('Meilleure capacité', meilleur && meilleur.capacite ? meilleur.modele : '—', meilleur && meilleur.capacite ? num(meilleur.capacite) + ' téléphone(s) complets' : 'aucun kit complet')
  );
  // Matrice modèle × défaut : chaque cellule = réparations possibles pour ce défaut.
  const qte = (c, k) => Number((c.pieces || {})[k === 'ecran' ? c.ecran : k]) || 0;
  const lignes = PC.filtre === 'tous' ? caps : caps.filter(c => PIECES_DEFAUTS.some(([k]) => qte(c, k) > 0));
  const maxQ = Math.max(1, ...caps.flatMap(c => PIECES_DEFAUTS.map(([k]) => qte(c, k))));
  const t = $('pc-capacite');
  t.querySelector('thead').replaceChildren(h('tr', {}, h('th', { text: 'Modèle' }), ...PIECES_DEFAUTS.map(([, lab]) => h('th', { class: 'num', text: lab })), h('th', { class: 'num', text: 'Remise à neuf' })));
  $('pc-cap-sub').textContent = PC.filtre === 'tous' ? caps.length + ' modèles gérés' : lignes.length + ' modèle(s) avec pièces en stock';
  const tb = t.querySelector('tbody');
  if (!lignes.length) emptyRow(tb, PIECES_DEFAUTS.length + 2, 'Aucune pièce en stock. Enregistre une entrée pour calculer la capacité de réparation.');
  else tb.replaceChildren(...lignes.map(c => h('tr', {},
    h('td', { class: 'title' }, c.modele, ' ', badge(c.ecran === 'ecran_lcd' ? 'LCD' : 'OLED', c.ecran === 'ecran_lcd' ? 'neutral' : 'accent')),
    ...PIECES_DEFAUTS.map(([k, lab]) => {
      const n = qte(c, k);
      return h('td', { class: 'heat' + (n ? '' : ' nul'), title: lab + ' · ' + pieceLabel(k === 'ecran' ? c.ecran : k) + ' : ' + n + ' en stock', text: String(n), style: n ? { background: 'color-mix(in srgb, var(--series-1) ' + Math.round(6 + 22 * n / maxQ) + '%, transparent)' } : null });
    }),
    h('td', { class: 'num' }, c.capacite ? badge(num(c.capacite) + ' prêt(s)', 'ok') : h('span', { class: 'dim', text: '0' })))));
  // Stock & PMP
  const etat = new Map(alertes.map(a => [a.modele + '|' + a.piece, a.niveau]));
  $('pc-valeur').textContent = eur(p.valeur_immobilisee_eur) + ' immobilisés · PMP recalculé à chaque entrée';
  const tbs = $('pc-table').querySelector('tbody');
  if (!articles.length) emptyRow(tbs, 7, 'Inventaire vide.');
  else tbs.replaceChildren(...articles.map(a => {
    const niv = etat.get(a.modele + '|' + a.piece);
    return h('tr', { class: niv ? 'has-alert' : null },
      h('td', { class: 'title', text: a.modele }),
      h('td', { class: 'dim', text: pieceLabel(a.piece) }),
      h('td', { class: 'num' }, h('b', { text: num(a.quantite) })),
      h('td', { class: 'num dim', text: num(a.seuil_alerte) }),
      h('td', { class: 'num', text: a.quantite ? eur(a.pmp_eur) : '—' }),
      h('td', { class: 'num', text: eur(a.valeur_eur) }),
      h('td', {}, niv === 'rupture' ? badge('Rupture', 'bad') : niv === 'stock_bas' ? badge('Stock bas', 'warn') : badge('OK', 'ok')));
  }));
  // Alertes
  const cnt = $('pc-alertes-count');
  cnt.className = 'badge ' + (ruptures ? 'bad' : alertes.length ? 'warn' : 'ok');
  cnt.textContent = alertes.length ? num(alertes.length) + ' à réassortir' : 'Stock sain';
  $('pc-alertes').replaceChildren(alertes.length
    ? h('div', { class: 'mini' }, alertes.slice(0, 6).map(a => h('div', {},
      h('strong', { text: a.modele + ' · ' + pieceLabel(a.piece) }),
      h('small', { text: (a.niveau === 'rupture' ? 'Rupture' : 'Stock bas') + ' · seuil ' + num(a.seuil_alerte) + (a.pmp_eur ? ' · PMP ' + eur(a.pmp_eur) : '') }),
      h('span', { class: 'num ' + (a.niveau === 'rupture' ? 'neg' : 'warn'), text: num(a.quantite) }))))
    : empty('Aucune pièce sous son seuil d’alerte.'));
  // Mouvements
  const mv = p.mouvements || [];
  $('pc-mouvements').replaceChildren(mv.length
    ? h('div', { class: 'mini' }, mv.slice(0, 6).map(m => h('div', { title: m.note || '' },
      h('strong', { text: m.modele + ' · ' + pieceLabel(m.piece) }),
      h('small', { text: (PIECES_MOUVEMENTS[m.type] || [m.type])[0] + ' · ' + (m.horodatage ? new Date(m.horodatage).toLocaleString('fr-FR', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : '—') + (m.prix_unitaire !== null && m.prix_unitaire !== undefined ? ' · ' + eur(m.prix_unitaire) + ' / u' : '') }),
      h('span', { class: 'num ' + (m.quantite_apres > m.quantite_avant ? 'pos' : m.quantite_apres < m.quantite_avant ? 'neg' : ''), text: num(m.quantite_avant) + ' → ' + num(m.quantite_apres) }))))
    : empty('Aucun mouvement enregistré.'));
  // Formulaire : listes servies par le backend (modèles et types gérés).
  const selM = $('pc-modele'), selP = $('pc-piece');
  if (!selM.options.length && (p.modeles || []).length) {
    selM.replaceChildren(...p.modeles.map(m => h('option', { value: m, text: m })));
    selM.value = p.modeles.includes('iPhone 13') ? 'iPhone 13' : p.modeles[0];
  }
  if (!selP.options.length && (p.types_pieces || []).length) selP.replaceChildren(...p.types_pieces.map(k => h('option', { value: k, text: pieceLabel(k) })));
  majTypeMouvement();
}
function majTypeMouvement() {
  const t = PC.type, [lab, aide] = PIECES_MOUVEMENTS[t];
  document.querySelectorAll('#pc-type button').forEach(b => b.classList.toggle('on', b.dataset.t === t));
  $('pc-type-hint').textContent = lab + ' · ' + aide;
  $('pc-qte-label').textContent = t === 'ajustement' ? 'Quantité comptée' : 'Quantité';
  $('pc-prix').required = t === 'entree';
  $('pc-prix').placeholder = t === 'entree' ? '38,50' : 'Optionnel';
  $('pc-prix-field').hidden = t === 'sortie_reparation';
}
document.querySelectorAll('#pc-type button').forEach(b => b.onclick = () => { PC.type = b.dataset.t; majTypeMouvement(); });
document.querySelectorAll('#pc-filtre button').forEach(b => b.onclick = () => {
  PC.filtre = b.dataset.f;
  document.querySelectorAll('#pc-filtre button').forEach(x => {
    x.classList.toggle('on', x === b);
    x.setAttribute('aria-pressed', String(x === b));
  });
  if (PC.data) renderPieces(PC.data);
});
$('pc-form').onsubmit = async e => {
  e.preventDefault();
  const f = e.target, out = $('pc-out'), d = Object.fromEntries(new FormData(f));
  const corps = { type: PC.type, modele: d.modele, piece: d.piece, quantite: String(d.quantite || '').trim(), note: d.note || '' };
  if (PC.type !== 'sortie_reparation' && String(d.prix_unitaire || '').trim()) {
    const prix = euros(d.prix_unitaire);
    if (isNaN(prix) || prix < 0) { out.textContent = 'Prix unitaire invalide'; out.className = 'bad'; return; }
    corps.prix_unitaire = prix;
  }
  if (String(d.article_crm_id || '').trim()) corps.article_crm_id = String(d.article_crm_id).trim();
  out.textContent = ''; out.className = '';
  $('pc-go').disabled = true;
  try {
    const r = await api('api/pieces/mouvement', corps);
    const m = r.mouvement || {}, a = r.article || {};
    out.textContent = pieceLabel(m.piece) + ' ' + m.modele + ' : ' + num(m.quantite_avant) + ' → ' + num(m.quantite_apres) + ' · PMP ' + eur(a.pmp_eur);
    out.className = 'ok';
    toast((PIECES_MOUVEMENTS[m.type] || [m.type])[0] + ' enregistrée · ' + m.modele + ' · ' + pieceLabel(m.piece));
    f.elements.quantite.value = ''; f.elements.prix_unitaire.value = ''; f.elements.note.value = ''; f.elements.article_crm_id.value = '';
    if (r.stock) { PC.data = r.stock; renderPieces(r.stock); }
  } catch (err) { out.textContent = err.message; out.className = 'bad'; }
  finally { $('pc-go').disabled = false; }
};

/* =====================================================================
   Croissance du capital & top opportunités
   (/api/croissance/simulation, /api/opportunites/classement)
   ===================================================================== */
const CR = { horizon: 90 };
const eur0 = new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'EUR', maximumFractionDigits: 0 });
const eurE = v => (v === null || v === undefined || isNaN(Number(v))) ? '—' : eur0.format(Number(v));
const compact = new Intl.NumberFormat('fr-FR', { notation: 'compact', maximumFractionDigits: 1 });
const eurAxe = v => Math.abs(v) >= 10000 ? compact.format(v) + ' €' : eur0.format(v);
const VERDICT = { pepite: ['Pépite', 'ok'], interessant: ['Intéressant', 'accent'], a_verifier: ['À vérifier', 'warn'], eviter: ['À éviter', 'bad'] };
document.querySelectorAll('#cr-horizon button').forEach(b => b.onclick = () => {
  CR.horizon = Number(b.dataset.j);
  document.querySelectorAll('#cr-horizon button').forEach(x => {
    x.classList.toggle('on', x === b);
    x.setAttribute('aria-pressed', String(x === b));
  });
  loadView(true);
});
let crTimer = 0;
for (const id of ['cr-capital', 'cr-marge', 'cr-rotation', 'cr-flips']) {
  $(id).addEventListener('input', () => {
    const v = euros($(id).value);
    $(id).setAttribute('aria-invalid', v !== null && (isNaN(v) || v < 0) ? 'true' : 'false');
    clearTimeout(crTimer); crTimer = setTimeout(() => loadView(true), 300);
  });
}
$('cr-reinvestir').onchange = () => loadView(true);
async function loadCroissance() {
  const q = new URLSearchParams({ horizon: String(CR.horizon), reinvestir: $('cr-reinvestir').checked ? '1' : '0' });
  for (const [id, k] of [['cr-capital', 'capital'], ['cr-marge', 'marge'], ['cr-rotation', 'rotation'], ['cr-flips', 'flips']]) {
    const v = euros($(id).value);
    if (v !== null && !isNaN(v) && v >= 0) q.set(k, String(v));
  }
  // Le radar relit l'historique CRM : inutile de le recalculer à chaque frappe des paramètres.
  const radarFrais = Date.now() - RADAR.at > 30000;
  const [sim, op, radar, ob] = await settle([api('api/croissance/simulation?' + q), api('api/opportunites/classement?limite=15'), radarFrais ? api('api/marche/tendances') : Promise.resolve(null), api('api/objectifs/progression')], 'croissance');
  renderObjectifs(ob);
  await chargerCapital().catch(e => { S.erreur.croissance = S.erreur.croissance || e; renderCapital(null); });
  if (sim) {
    renderCroissance(sim);
  } else {
    delete S.redraw.croissance;
    $('cr-calib').textContent = '';
    $('cr-status').textContent = 'Projection indisponible. Réessaie dans un instant.';
    $('cr-status').hidden = false;
    for (const id of ['cr-kpis', 'cr-chart', 'cr-legend']) $(id).hidden = true;
    $('cr-jalons').parentElement.hidden = true;
  }
  if (op) renderOpportunites(op);
  if (radar) { RADAR.at = Date.now(); renderRadar(radar); }
}
function renderCroissance(sim) {
  const sc = sim.scenarios || {}, re = sim.courbe || [], pr = (sc.prudent || {}).courbe || [], ag = (sc.agressif || {}).courbe || [];
  $('cr-capital').placeholder = nf.format(sim.capital_depart_eur);
  const cal = sim.calibration_reelle;
  $('cr-marge').placeholder = cal ? nf.format(sim.marge_nette_moyenne_eur) : '';
  $('cr-rotation').placeholder = cal ? nf.format(sim.rotation_jours) : '';
  $('cr-flips').placeholder = String(sim.flips_simultanes_max);
  const manque = sim.ventes_min_projection - sim.nb_ventes_reelles, dispo = sim.projection_disponible;
  $('cr-calib').textContent = sim.hypothese ? 'Simulation fondée sur tes hypothèses' : cal ? 'Au rythme de tes ' + cal.nb_ventes + ' ventes réelles' : '';
  $('cr-status').textContent = dispo ? '' : 'Ventes enregistrées : ' + sim.nb_ventes_reelles + ' sur ' + sim.ventes_min_projection + '. Il en manque ' + manque + '. Renseigne la marge et la rotation pour simuler sans historique.';
  $('cr-status').hidden = dispo;
  for (const id of ['cr-kpis', 'cr-chart', 'cr-legend']) $(id).hidden = !dispo;
  $('cr-jalons').parentElement.hidden = !dispo;
  const j2 = sim.jours_pour_doubler;
  $('cr-kpis').replaceChildren(
    tile('Capital final', eurE(sim.capital_final_eur), 'départ ' + eurE(sim.capital_depart_eur) + ' · J' + sim.horizon_jours),
    tile('Profit cumulé', signeE(sim.profit_cumule_eur), 'ROI ' + pct(sim.roi_pct), { cls: tone(sim.profit_cumule_eur) }),
    tile('Multiplicateur', '×' + nf.format(sim.multiplicateur || 0), 'prudent ×' + nf.format((sc.prudent || {}).multiplicateur || 0) + ' · agressif ×' + nf.format((sc.agressif || {}).multiplicateur || 0)),
    tile('Capital doublé', j2 !== null && j2 !== undefined ? 'J' + j2 : '—', j2 !== null && j2 !== undefined ? 'scénario réaliste' : 'pas sur cet horizon'),
    tile('Profit mensuel', eurE(sim.profit_mensuel_estime_eur), 'estimation lissée sur 30 j'),
    tile('Reventes', num(sim.flips_cumules), 'ticket ' + eurE(sim.ticket_moyen_eur) + ' · ' + sim.flips_simultanes_max + ' en parallèle')
  );
  $('cr-legend').replaceChildren(h('span', {}, h('i', { class: 'l1' }), 'Réaliste'), h('span', {}, h('i', { class: 'lband' }), 'Prudent – agressif'), h('span', {}, h('i', { class: 'lref' }), 'Capital de départ'));
  const xs = re.map(p => p.jour), val = (c, i) => c[i] ? c[i].capital_eur : null;
  S.redraw.croissance = () => C.projection($('cr-chart'), {
    x: xs, line: re.map(p => p.capital_eur),
    lo: pr.length === re.length ? pr.map(p => p.capital_eur) : null,
    hi: ag.length === re.length ? ag.map(p => p.capital_eur) : null,
    ref: sim.capital_depart_eur, height: 260, fmt: eurAxe, xfmt: j => 'J' + j,
    label: 'Projection du capital sur ' + sim.horizon_jours + ' jours',
    title: i => 'Jour ' + xs[i],
    rows: i => [
      { label: 'Réaliste', value: eurE(val(re, i)), cls: 'series-1' },
      { label: 'Prudent', value: eurE(val(pr, i)) },
      { label: 'Agressif', value: eurE(val(ag, i)) },
      { label: 'Profit cumulé', value: signeE(re[i].profit_cumule_eur) },
      { label: 'Reventes', value: num(re[i].flips_cumules) }
    ],
    empty: 'Projection indisponible.'
  });
  if (!dispo) delete S.redraw.croissance;
  if (dispo && S.view === 'croissance') S.redraw.croissance();
  const hz = sim.horizon_jours;
  const jalons = [7, 14, 30, 60, 90, 180, 270].filter(d => d < hz && d >= hz / 8).slice(-3).concat([hz]);
  const ligne = (c, d) => { const p = c.find(x => x.jour === d); return p ? p.capital_eur : null; };
  $('cr-jalons').querySelector('tbody').replaceChildren(...jalons.map(d => {
    const p = re.find(x => x.jour === d) || {};
    return h('tr', {}, h('td', { class: 'dim', text: 'J' + d }), h('td', { class: 'num', text: eurE(ligne(pr, d)) }), h('td', { class: 'num' }, h('b', { text: eurE(p.capital_eur) })), h('td', { class: 'num', text: eurE(ligne(ag, d)) }), h('td', { class: 'num', text: num(p.flips_cumules) }));
  }));
}
function renderOpportunites(op) {
  const rows = op.opportunites || [], top = rows[0];
  $('op-kpis').replaceChildren(
    tile('Annonces scorées', num(op.total_analysees), 'dernières annonces de la veille'),
    tile('Pépites', num(op.nb_pepites), 'score ≥ 80, risque faible', { cls: op.nb_pepites ? 'pos' : '' }),
    tile('Marge potentielle', eurE(op.marge_potentielle_totale_eur), 'hors annonces à éviter'),
    tile('Meilleur score', top ? top.score_opportunite + ' / 100' : '—', top ? top.titre : 'aucune annonce')
  );
  const tb = $('op-table').querySelector('tbody');
  if (!rows.length) return emptyRow(tb, 9, 'Aucune annonce à scorer pour l’instant : le classement se remplit avec la veille.');
  tb.replaceChildren(...rows.map((x, i) => {
    const [vlab, vton] = VERDICT[x.verdict] || [x.verdict || '—', 'neutral'], f = x.facteurs || {}, s = Number(x.score_opportunite) || 0;
    const score = h('div', { class: 'score-bar ' + (vton === 'accent' ? '' : vton) }, h('b', { text: String(s) }), h('span', { class: 'track' }, h('i', { style: { width: Math.max(0, Math.min(100, s)) + '%' } })));
    const tipRows = [{ label: 'Marge', value: nf.format(f.marge || 0) + ' / 100' }, { label: 'Confiance vendeur', value: nf.format(f.confiance_vendeur || 0) + ' / 100' }, { label: 'Rapidité de revente', value: nf.format(f.rapidite_revente || 0) + ' / 100' }, { label: 'Risque piège', value: nf.format(f.risque_piege || 0) + ' / 100' }];
    score.addEventListener('mouseenter', e => C.showTip(e, 'Score ' + s + ' / 100', tipRows));
    score.addEventListener('mousemove', C.moveTip);
    score.addEventListener('mouseleave', C.hideTip);
    const cat = String(x.categorie || '').toLowerCase();
    return h('tr', {},
      h('td', { class: 'num dim', text: String(i + 1) }),
      h('td', { class: 'title', text: x.titre || '—', title: (x.titre || '') + (x.vendeur ? ' · ' + x.vendeur : '') }),
      h('td', {}, cat ? badge(cat === 'iphone' ? 'iPhone' : cat.toUpperCase(), cat === 'iphone' ? 'info' : 'accent') : '—'),
      h('td', { class: 'num', text: eur(x.prix_eur) }),
      h('td', { class: 'num dim', title: COTES_AIDE, text: deuxCotes(x) }),
      h('td', { class: 'num ' + tone(x.marge_estimee_eur), text: x.marge_estimee_eur === null || x.marge_estimee_eur === undefined ? '—' : signeE(x.marge_estimee_eur) }),
      h('td', {}, score),
      h('td', {}, badge(vlab, vton)),
      h('td', { class: 'row-actions' }, boutonOuvrir(x.url)));
  }));
}

/* Radar tendances marché & heures d'or (/api/marche/tendances).
   Niches alignées sur radar_tendances.NICHES ; heures en Europe/Paris. */
const RADAR = { at: 0 };
const fleche = v => v === null || v === undefined ? '' : v > 0.5 ? '↑ ' : v < -0.5 ? '↓ ' : '→ ';
const pctSigne = v => v === null || v === undefined || isNaN(Number(v)) ? '—' : (v > 0 ? '+' : '') + nf.format(v) + ' %';
const nicheBadge = n => badge(n, /^iPhone/.test(n || '') ? 'info' : 'accent');
function renderRadar(r) {
  const hd = r.heures_dor || {}, arb = r.arbitrage || {}, top = (hd.heures || [])[0];
  const seuil = r.seuil_sous_cote_pct || arb.seuil_pct || 25;
  $('mt-kpis').replaceChildren(
    tile('Observations', num(r.nb_observations), 'DDR5 16/32 Go · iPhone 11–15'),
    tile('Pépites repérées', num(hd.nb_pepites), '> ' + seuil + ' % sous la médiane'),
    tile('Heure d’or n° 1', top ? top.creneau : '—', top ? num(top.nb_pepites) + ' pépite(s) · ' + (hd.fuseau || 'Europe/Paris') : 'pas assez d’historique'),
    tile('Sous-cotes', num(arb.nb_sous_cotes), num((arb.lots_fort_levier || []).length) + ' lot(s) à fort levier', { cls: arb.nb_sous_cotes ? 'pos' : '' })
  );
  $('mt-sub').textContent = 'prix unitaire · lots ramenés à la pièce · ' + (r.genere_le ? 'calculé à ' + new Date(r.genere_le).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' }) : '');
  const tb = $('mt-tendances').querySelector('tbody');
  const tend = r.tendances || [];
  if (!tend.length) emptyRow(tb, 6, 'Aucune niche suivie.');
  else tb.replaceChildren(...tend.map(t => {
    const v = t.variation_7j_vs_30j_pct;
    return h('tr', { class: t.echantillon_30j ? null : 'is-empty' },
      h('td', {}, nicheBadge(t.niche)),
      h('td', { class: 'num' }, h('b', { text: eur(t.mediane_7j) })),
      h('td', { class: 'num', text: eur(t.mediane_30j) }),
      h('td', { class: 'num trend-cell', title: 'Médiane 7 j comparée à la médiane 30 j', text: v === null || v === undefined ? '—' : fleche(v) + pctSigne(v) }),
      h('td', { class: 'dim nowrap', text: t.p25_7j !== null && t.p25_7j !== undefined ? eurE(t.p25_7j) + ' – ' + eurE(t.p75_7j) : '—' }),
      h('td', { class: 'num dim', title: 'Annonces vues sur 7 j · sur 30 j', text: num(t.echantillon_7j) + ' · ' + num(t.echantillon_30j) }));
  }));
  // Heures d'or : grille 24 créneaux (2 × 12), intensité = pépites sous-cotées vues à cette heure.
  const rep = hd.repartition && hd.repartition.length === 24 ? hd.repartition : Array.from({ length: 24 }, (_, i) => ({ heure: i, nb_pepites: ((hd.heures || []).find(x => x.heure === i) || {}).nb_pepites || 0 }));
  const rang = new Map((hd.heures || []).map((x, i) => [x.heure, i + 1]));
  const hh = n => String(n).padStart(2, '0');
  $('mt-heures-sub').textContent = (hd.fuseau || 'Europe/Paris') + ' · ' + num(hd.nb_pepites) + ' pépite(s)';
  $('mt-legend').replaceChildren(h('span', { class: 'ramp-legend' }, 'moins', h('i', { class: 'ramp', 'aria-hidden': 'true' }), 'plus'));
  const cells = rep.map(x => ({
    label: hh(x.heure), value: x.nb_pepites, title: hh(x.heure) + 'h – ' + hh((x.heure + 1) % 24) + 'h',
    rows: [{ label: 'Pépites > ' + seuil + ' %', value: num(x.nb_pepites) }].concat(rang.has(x.heure) ? [{ label: 'Classement', value: 'n° ' + rang.get(x.heure) }] : [])
  }));
  const liste = (hd.heures || []).length
    ? h('ol', { class: 'gold-list' }, hd.heures.map((x, i) => h('li', {}, h('span', { class: 'gold-rank', text: String(i + 1) }), h('b', { text: x.creneau }), h('span', { class: 'muted', text: num(x.nb_pepites) + ' pépite(s)' }))))
    : empty('Les heures d’or apparaissent dès que la veille a vu des annonces sous-cotées.');
  $('mt-heures').replaceChildren(C.heatmap(cells, { cols: 12, label: 'Pépites sous-cotées par heure, Europe/Paris', unit: 'pépite(s)' }), liste);
  // Top sous-cotes
  const sc = arb.sous_cotes || [];
  $('mt-sc-sub').textContent = 'plus de ' + seuil + ' % sous la médiane récente · ' + num(arb.nb_sous_cotes) + ' au total';
  const tbs = $('mt-sous-cotes').querySelector('tbody');
  if (!sc.length) return emptyRow(tbs, 8, 'Aucune annonce à plus de ' + seuil + ' % sous la médiane pour l’instant.');
  tbs.replaceChildren(...sc.slice(0, 12).map(x => {
    const d = Math.max(0, Math.min(100, Number(x.decote_pct) || 0));
    return h('tr', {},
      h('td', { class: 'title', text: x.titre || '—', title: x.titre || '' }),
      h('td', {}, nicheBadge(x.niche)),
      h('td', { class: 'num' }, h('b', { text: eur(x.prix_unitaire_eur) }), x.lot ? h('small', { class: 'muted', text: ' (' + eur(x.prix_eur) + ')' }) : ''),
      h('td', { class: 'num dim', text: eur(x.mediane_eur) }),
      h('td', {}, h('div', { class: 'score-bar decote ok', title: 'Décote ' + pctSigne(-d) }, h('b', { text: '−' + nf.format(d) + ' %' }), h('span', { class: 'track' }, h('i', { style: { width: d + '%' } })))),
      h('td', {}, x.lot ? badge('Lot ×' + x.quantite_lot, 'accent') : h('span', { class: 'dim', text: '—' })),
      h('td', { class: 'num dim', text: x.heure !== undefined && x.heure !== null ? hh(x.heure) + ' h' : '—', title: x.horodatage ? new Date(x.horodatage).toLocaleString('fr-FR') : '' }),
      h('td', { class: 'row-actions' }, boutonOuvrir(x.url)));
  }));
}

/* =====================================================================
   Objectifs, capital, temps, contrôle iPhone, étiquettes, calendrier
   ===================================================================== */
const NICHES_CAPITAL = { ram_ddr5: 'RAM DDR5', iphone_repare: 'iPhone', autre: 'Autre' };
const OBJECTIFS = {
  objectif_profit_net: ['Profit net', 'profit_net_eur', 'profit_net_pct', eur],
  objectif_ca: ['Chiffre d’affaires', 'ca_eur', 'ca_pct', eur],
  objectif_flips: ['Ventes', 'flips', 'flips_pct', num],
  objectif_roi_pct: ['ROI', 'roi_pct', 'roi_pct', pct]
};
const RYTHMES = { avance: ['En avance', 'ok'], dans_les_temps: ['Dans les temps', 'ok'], retard: ['En retard', 'warn'] };
const OB = { data: null };
function renderObjectifs(o) {
  const box = $('ob-jauges'), st = $('ob-statut');
  if (!o) { box.replaceChildren(empty('Objectifs illisibles pour le moment.')); $('ob-plan').textContent = ''; st.hidden = true; return; }
  OB.data = o;
  const but = o.objectifs || {}, fait = o.realise || {}, pr = o.progression || {}, proj = o.projection || {};
  const mois = new Date(o.mois + '-15T12:00:00').toLocaleDateString('fr-FR', { month: 'long', year: 'numeric' });
  $('ob-sub').textContent = mois + ' · jour ' + num(o.jour) + ' sur ' + num(o.jours_dans_mois);
  const suivis = Object.entries(OBJECTIFS).filter(([k]) => Number(but[k]) > 0);
  const rythme = suivis.length ? RYTHMES[(o.rythme || {}).statut] : null;
  st.hidden = !rythme;
  if (rythme) { st.className = 'badge ' + rythme[1]; st.textContent = rythme[0]; }
  if (!suivis.length) {
    box.replaceChildren(empty('Aucun objectif fixé. Ce mois-ci : ' + num(fait.flips) + ' vente(s), ' + eur(fait.profit_net_eur) + ' de profit net.'));
    $('ob-plan').textContent = 'Fixe un objectif pour voir si tu es en avance ou en retard.';
    return;
  }
  // Le trait marque où il faudrait en être aujourd'hui (le ROI, lui, ne se cumule pas).
  const attendu = Math.round((Number(o.fraction_ecoulee) || 0) * 100);
  box.replaceChildren(...suivis.map(([k, [lab, cle, clePct, fmt]]) => C.gauge({
    label: lab, value: Math.max(0, Number(pr[clePct]) || 0), display: pct(pr[clePct]), tone: '',
    marks: k === 'objectif_roi_pct' ? [] : [attendu],
    foot: [fmt(fait[cle]) + ' sur ' + fmt(but[k]), k === 'objectif_roi_pct' ? '' : 'fin de mois à ce rythme : ' + fmt(k === 'objectif_flips' ? Math.round(proj[cle] || 0) : proj[cle])].filter(Boolean)
  })));
  $('ob-plan').textContent = Number(but.objectif_profit_net) > 0 ? (o.plan_action || {}).texte || '' : 'Ajoute un objectif de profit net pour savoir combien de ventes il te reste à faire.';
}
$('ob-edit').onclick = async () => {
  // Sans les valeurs actuelles, enregistrer effacerait les objectifs déjà fixés.
  if (!OB.data) renderObjectifs(await api('api/objectifs/progression').catch(() => null));
  if (!OB.data) return toast('Objectifs illisibles pour le moment.');
  const f = $('ob-form'), but = (OB.data || {}).objectifs || {}; f.reset();
  const out = f.querySelector('output'); out.textContent = ''; out.className = '';
  for (const k of Object.keys(OBJECTIFS)) f.elements[k].value = Number(but[k]) > 0 ? String(but[k]).replace('.', ',') : '';
  $('ob-modal').showModal();
};
$('ob-close').onclick = $('ob-x').onclick = () => $('ob-modal').close();
$('ob-form').onsubmit = async e => {
  e.preventDefault();
  const f = e.target, out = f.querySelector('output'), corps = {};
  for (const [k, [lab]] of Object.entries(OBJECTIFS)) {
    const n = euros(f.elements[k].value);
    if (n !== null && (isNaN(n) || n < 0)) { out.textContent = lab + ' : nombre invalide'; out.className = 'bad'; return; }
    corps[k] = n === null ? 0 : n;
  }
  try {
    await api('api/objectifs/definir', corps);
    $('ob-modal').close();
    toast('Objectifs du mois enregistrés');
    renderObjectifs(await api('api/objectifs/progression'));
  } catch (err) { out.textContent = err.message; out.className = 'bad'; }
};

/* Répartition du capital (/api/capital/allocation) : un conseil, jamais un ordre d'achat. */
function renderCapital(a) {
  if (!a) { $('al-kpis').replaceChildren(); $('al-parts').replaceChildren(empty('Calcul impossible pour le moment.')); $('al-plan').replaceChildren(); $('al-alertes').replaceChildren(); $('al-count').textContent = ''; return; }
  const t = a.tresorerie || {}, r = a.repartition || {}, ni = a.niches || {}, plan = (a.plan_achat || {}).achats || [], al = a.alertes || [];
  $('al-budget').placeholder = nf.format(t.budget_libre_eur || 0);
  $('al-kpis').replaceChildren(
    tile('Argent disponible', eur(t.budget_libre_eur), $('al-budget').value.trim() ? 'montant saisi' : 'budget du jour par défaut'),
    tile('Capital en stock', eur(t.capital_immobilise_eur), num(a.stock_nb) + ' article(s) non vendus'),
    tile('Qui dort > 14 j', eur(t.capital_dormant_eur), 'à baisser ou à republier', { cls: t.capital_dormant_eur ? 'neg' : '' }),
    tile('À garder de côté', eur(t.reserve_securite_eur), 'pièces, frais, imprévus'),
    tile('Liquidité', num(a.indice_liquidite) + ' / 100', '100 = tout tourne bien', { cls: a.indice_liquidite < 40 ? 'neg' : '' })
  );
  const lignes = Object.keys(r.budgets_eur || {}).map((k, i) => {
    const s = ni[k] || {};
    return { label: NICHES_CAPITAL[k] || k, value: r.budgets_eur[k], display: eur(r.budgets_eur[k]), color: i ? 'var(--series-2)' : 'var(--series-1)', tip: [
      { label: 'Part', value: pct((r.parts || {})[k]) },
      { label: s.roi_observe ? 'ROI de tes ventes' : 'ROI supposé (pas de vente)', value: pct(s.roi_pct) },
      { label: s.rotation_observee ? 'Rotation observée' : 'Rotation supposée', value: nf.format(s.rotation_jours || 0) + ' j' }
    ] };
  });
  $('al-parts').replaceChildren(t.budget_investissable_eur > 0 ? C.hbars(lignes) : empty('Rien à investir : garde ce qu’il te reste pour les pièces et les frais.'));
  $('al-sub').textContent = eur(t.budget_investissable_eur) + ' à investir';
  $('al-plan').replaceChildren(plan.length
    ? h('div', { class: 'mini' }, plan.map(p => h('div', {}, h('strong', { text: p.rang + '. ' + (NICHES_CAPITAL[p.niche] || p.niche) }), h('small', { text: p.motif || '' }), h('span', { class: 'num', text: eur(p.budget_max_unitaire_eur) + ' max' }))))
    : empty('Pas assez pour un achat aujourd’hui.'));
  const urgent = al.some(x => x.niveau === 'urgent');
  $('al-count').className = 'badge ' + (urgent ? 'bad' : al.length ? 'warn' : 'ok');
  $('al-count').textContent = al.length ? num(al.length) + ' point(s)' : 'Rien à signaler';
  $('al-alertes').replaceChildren(al.length
    ? h('div', { class: 'mini' }, al.map(x => h('div', {}, h('strong', { class: 'wrap', text: x.message }), (x.articles || []).length ? h('small', { text: x.articles.slice(0, 4).map(z => z.titre + ' (' + Math.round(z.jours_en_stock) + ' j)').join(' · ') }) : null)))
    : empty('Stock équilibré, rien ne dort.'));
}
async function chargerCapital() {
  const v = euros($('al-budget').value);
  if (v !== null && (isNaN(v) || v < 0)) return toast('Argent disponible : nombre invalide');
  renderCapital(await api('api/capital/allocation' + (v === null ? '' : '?budget_libre=' + v)));
}
$('al-budget').onchange = () => chargerCapital().catch(err => toast(err.message));

/* Gain par heure (/api/rentabilite/horaire) : durée saisie, sinon durée type. */
const TRAVAUX = { ram_ddr5: 'RAM DDR5', iphone_batterie: 'iPhone · batterie', iphone_ecran: 'iPhone · écran', iphone_vitre_arriere: 'iPhone · vitre arrière', iphone_complet: 'iPhone · complet', autre: 'Autre' };
function renderRentabilite(p) {
  const tb = $('rh-table').querySelector('tbody');
  if (!p) { $('rh-kpis').replaceChildren(); return emptyRow(tb, 6, 'Calcul impossible pour le moment.'); }
  const g = p.global || {}, ventes = p.ventes || [], best = (p.classement_niches || [])[0];
  const saisis = ventes.filter(v => v.source_temps === 'saisie_reelle').length;
  $('rh-kpis').replaceChildren(
    tile('Gain par heure', g.nb_ventes ? eur(g.taux_horaire_net) : '—', p.nb_ventes_sans_prix ? num(p.nb_ventes_sans_prix) + ' vente(s) sans prix exclue(s)' : 'profit ÷ temps passé', { cls: tone(g.taux_horaire_net) }),
    tile('Après URSSAF', g.nb_ventes ? eur(g.taux_horaire_net_net) : '—', 'cotisations ' + pct((p.taux_urssaf || 0) * 100) + ' du CA', { cls: tone(g.taux_horaire_net_net) }),
    tile('Temps passé', g.nb_ventes ? duree(g.minutes * 60) : '—', num(saisis) + ' durée(s) saisie(s) sur ' + num(ventes.length)),
    tile('Le plus rentable', best ? NICHES_CAPITAL[best.niche] || best.niche : '—', best ? eur(best.taux_horaire_net_net) + ' par heure' : 'aucune vente')
  );
  if (!ventes.length) return emptyRow(tb, 6, 'Le calcul démarre à ta première vente.');
  tb.replaceChildren(...ventes.slice(0, 15).map(v => {
    const mesure = v.source_temps === 'saisie_reelle';
    const champ = h('input', { class: 'w-min', inputmode: 'numeric', value: String(v.minutes), 'aria-label': 'Minutes passées sur ' + v.titre });
    champ.onchange = async () => {
      champ.disabled = true;
      try {
        await api('api/rentabilite/temps', { lot_id: v.id, minutes: champ.value.trim(), type_reparation: v.type_reparation });
        toast('Temps enregistré · ' + v.titre);
        renderRentabilite(await api('api/rentabilite/horaire'));
      } catch (err) { toast(err.message); champ.disabled = false; champ.value = String(v.minutes); }
    };
    return h('tr', {},
      h('td', { class: 'title', text: v.titre, title: v.titre }),
      h('td', { class: 'dim', text: TRAVAUX[v.type_reparation] || v.type_reparation }),
      h('td', {}, champ, ' ', badge(mesure ? 'saisi' : 'durée type', mesure ? 'ok' : 'neutral')),
      h('td', { class: 'num ' + tone(v.profit_net_eur), text: signeE(v.profit_net_eur) }),
      h('td', { class: 'num', text: eur(v.taux_horaire_net) }),
      h('td', { class: 'num' }, h('b', { text: eur(v.taux_horaire_net_net) })));
  }));
}

/* Étiquettes (/api/stock/etiquette.svg et .html) */
const codeLot = id => 'RSL-' + String(id).padStart(4, '0');
function ouvrirEtiquette(x) {
  const svg = '/api/stock/etiquette.svg?code=' + encodeURIComponent(codeLot(x.id));
  $('et-titre').textContent = codeLot(x.id) + ' · ' + (x.titre || '');
  $('et-apercu').src = svg;
  $('et-fiche').onclick = () => window.open('/api/stock/etiquette.html?id=' + encodeURIComponent(x.id), '_blank', 'noopener');
  $('et-svg').onclick = () => telecharger(svg, codeLot(x.id) + '.svg');
  $('et-modal').showModal();
}
$('et-x').onclick = () => $('et-modal').close();

/* Contrôle qualité iPhone (/api/reparation/diagnostics) */
const COSMETIQUES = { excellent: 'Comme neuf', tres_bon: 'Très bon', bon: 'Bon', correct: 'Correct', use: 'Usé' };
const DG = { data: null };
function renderDiagnostics(p) {
  const tb = $('dg-table').querySelector('tbody');
  if (!p) { $('dg-kpis').replaceChildren(); return emptyRow(tb, 8, 'Contrôles illisibles pour le moment.'); }
  DG.data = p;
  const g = p.grades || {}, libelles = new Map((p.points_controle || []).map(x => [x.cle, x.libelle]));
  const avecDefaut = d => d.statut === 'pret_revente' && Object.values(d.points || {}).some(ok => !ok);
  const nbDefauts = p.diagnostics.filter(avecDefaut).length;
  $('dg-kpis').replaceChildren(
    tile('Contrôlés', num(p.nb), num((p.points_controle || []).length) + ' points par téléphone'),
    tile('Prêts à vendre', num(p.nb_prets), nbDefauts ? 'dont ' + num(nbDefauts) + ' avec un défaut à annoncer' : 'aucun défaut', { cls: p.nb_prets ? 'pos' : '' }),
    tile('À reprendre', num(p.nb_a_reprendre), 'vente suspendue', { cls: p.nb_a_reprendre ? 'neg' : '' }),
    tile('Grades', ['A+', 'A', 'B', 'C'].map(k => num(g[k] || 0)).join(' · '), 'A+ · A · B · C')
  );
  $('dg-sub').textContent = 'les défauts trouvés sont écrits dans le texte d’annonce';
  if (!p.diagnostics.length) return emptyRow(tb, 8, 'Aucun téléphone contrôlé. Teste-le avant de le mettre en vente : tu évites les retours et les litiges.');
  tb.replaceChildren(...p.diagnostics.map(d => {
    const pret = d.statut === 'pret_revente', rates = Object.entries(d.points || {}).filter(([, ok]) => !ok).map(([k]) => libelles.get(k) || k);
    return h('tr', { class: pret ? null : 'has-alert' },
      h('td', { class: 'title' }, d.modele, d.reference_lot ? h('small', { class: 'muted', text: ' #' + d.reference_lot }) : null),
      h('td', { class: 'mono', text: d.identifiant || '—' }),
      h('td', { class: 'num', text: pct(d.batterie_pct) }),
      h('td', {}, badge(d.grade, /^A/.test(d.grade) ? 'ok' : d.grade === 'B' ? 'accent' : 'warn')),
      h('td', { class: 'num', text: num(d.nb_points_ok) + ' / ' + num(libelles.size) }),
      h('td', { class: 'dim', title: rates.join(' · '), text: rates.length ? rates.slice(0, 2).join(' · ') + (rates.length > 2 ? ' · +' + (rates.length - 2) : '') : 'rien' }),
      h('td', {}, badge(!pret ? 'À reprendre' : rates.length ? 'À vendre avec défaut' : 'Prêt à vendre', !pret ? 'bad' : rates.length ? 'warn' : 'ok')),
      h('td', { class: 'row-actions' },
        h('button', { type: 'button', class: 'btn ghost sm', title: 'Ouvrir le certificat imprimable', on: { click: () => window.open('/api/reparation/diagnostics/fiche.html?id=' + encodeURIComponent(d.id), '_blank', 'noopener') } }, icon('external'), 'Certificat'),
        h('button', { type: 'button', class: 'btn ghost sm icon-only', title: 'Copier le texte d’annonce', 'aria-label': 'Copier le texte d’annonce de ' + d.modele, on: { click: () => copier(d.texte_vinted || '', 'Texte d’annonce copié') } }, icon('copy')),
        h('button', { type: 'button', class: 'btn ghost sm icon-only', title: 'Modifier le contrôle', 'aria-label': 'Modifier le contrôle de ' + d.modele, on: { click: () => ouvrirDiagnostic(d) } }, icon('edit'))));
  }));
}
async function ouvrirDiagnostic(d) {
  const f = $('dg-form'), p = DG.data;
  if (!p) return toast('Contrôles illisibles pour le moment.');
  const lots = await api('api/crm/inventaire?niche=iphone').catch(() => []);
  $('dg-modele').replaceChildren(...p.modeles.map(m => h('option', { value: m, text: m })));
  $('dg-cosmetique').replaceChildren(...p.cosmetiques.map(k => h('option', { value: k, text: COSMETIQUES[k] || k })));
  $('dg-lot').replaceChildren(h('option', { value: '', text: 'Aucun' }), ...lots.filter(x => x.statut !== 'annule').map(x => h('option', { value: String(x.id), text: '#' + x.id + ' · ' + x.titre })));
  $('dg-points').replaceChildren(h('legend', { text: 'Points testés et conformes' }), ...p.points_controle.map(x => h('label', { class: 'check' }, h('input', { type: 'checkbox', name: x.cle }), ' ' + x.libelle, x.bloquant ? h('small', { class: 'muted', text: ' bloquant' }) : null)));
  f.reset();
  const out = f.querySelector('output'); out.textContent = ''; out.className = '';
  f.dataset.id = d ? d.id : '';
  f.elements.modele.value = d ? d.modele : p.modeles.includes('iPhone 13') ? 'iPhone 13' : p.modeles[0];
  f.elements.etat_cosmetique.value = d ? d.etat_cosmetique : 'bon';
  if (d) {
    // Un article supprimé du CRM reste rattaché au contrôle.
    if (d.reference_lot && !lots.some(x => String(x.id) === String(d.reference_lot))) $('dg-lot').append(h('option', { value: d.reference_lot, text: d.reference_lot }));
    for (const k of ['reference_lot', 'identifiant', 'batterie_pct', 'notes']) f.elements[k].value = d[k] ?? '';
    for (const x of p.points_controle) f.elements[x.cle].checked = !!(d.points || {})[x.cle];
  }
  $('dg-modal').showModal();
}
$('dg-add').onclick = () => ouvrirDiagnostic(null);
$('dg-close').onclick = $('dg-x').onclick = () => $('dg-modal').close();
$('dg-form').onsubmit = async e => {
  e.preventDefault();
  const f = e.target, out = f.querySelector('output'), corps = { points: {} };
  for (const k of ['modele', 'reference_lot', 'identifiant', 'batterie_pct', 'etat_cosmetique', 'notes']) corps[k] = f.elements[k].value.trim();
  for (const x of DG.data.points_controle) corps.points[x.cle] = f.elements[x.cle].checked;
  if (f.dataset.id) corps.id = f.dataset.id;
  out.textContent = ''; out.className = '';
  try {
    const r = await api('api/reparation/diagnostics/enregistrer', corps);
    $('dg-modal').close();
    toast(r.modele + ' · grade ' + r.grade + (r.statut === 'pret_revente' ? ' · prêt à vendre' : ' · à reprendre avant la vente'));
    renderDiagnostics(await api('api/reparation/diagnostics'));
  } catch (err) { out.textContent = err.message; out.className = 'bad'; }
};

/* Calendrier de publication (/api/revente/calendrier) : des horaires conseillés, rien n'est publié. */
function renderCalendrier(p) {
  const box = $('cp-semaine');
  if (!p) { box.replaceChildren(empty('Calendrier illisible pour le moment.')); $('cp-note').textContent = ''; return; }
  const reste = (p.non_places || []).length;
  $('cp-sub').textContent = num(p.nb_creneaux) + ' annonce(s) à placer sur 7 jours';
  $('cp-note').textContent = 'Heures où Vinted est le plus fréquenté, ' + num(p.max_publications_jour) + ' par jour au plus, espacées de ' + num(p.espacement_min_min) + ' min.' + (reste ? ' ' + num(reste) + ' article(s) de plus la semaine d’après.' : '') + ' Clique sur un créneau pour préparer l’annonce.';
  if (!p.nb_creneaux) { box.replaceChildren(empty('Rien à publier : aucun article reçu, et aucune annonce en ligne depuis plus de ' + num(p.jours_republication) + ' jours.')); return; }
  box.replaceChildren(...p.planning.map((j, i) => h('div', { class: 'day' + (i ? '' : ' today') },
    h('small', { text: i ? new Date(j.date + 'T12:00:00').toLocaleDateString('fr-FR', { weekday: 'short', day: 'numeric', month: 'short' }) : 'Aujourd’hui' }),
    j.creneaux.map(c => h('button', { type: 'button', class: 'slot' + (c.action === 'republication' ? ' again' : ''), title: c.titre, on: { click: () => preparerAnnonce(c.article_id) } },
      h('b', { text: c.heure }), h('span', { text: c.titre }), h('small', { text: c.action === 'republication' ? 'à republier · ' + Math.round(c.jours_en_ligne) + ' j' : 'à publier' }))))));
}
function preparerAnnonce(id) {
  const sel = $('rv-deal');
  sel.value = String(id);
  if (!sel.value) return toast('Article introuvable dans le CRM');
  sel.onchange();
  $('view-revente').scrollIntoView({ block: 'start' });
  $('rv-generer').focus({ preventScroll: true });
}

/* =====================================================================
   Compta & export
   ===================================================================== */
/* Fiscalité URSSAF (/api/fiscalite/resume) : CA encaissé, cotisations, net-net et plafonds annuels. */
const FISC = { periode: 'mois', label: '' };
const NICHE_FISC = { ram_ddr5: ['RAM DDR5', 'accent'], iphone_repare: ['iPhone réparé', 'info'], autre: ['Autre', 'neutral'] };
const fiscQ = () => new URLSearchParams({ periode: FISC.periode, acre: $('fisc-acre').checked ? '1' : '0', vl: $('fisc-vl').checked ? '1' : '0' }).toString();
function etatPlafond(p) {
  const v = Number(p && p.progression_pct) || 0;
  if (p && p.depasse) return ['Dépassé', 'bad', 3];
  if (v >= 90) return ['Seuil proche', 'bad', 2];
  if (v >= 70) return ['Vigilance', 'warn', 1];
  return ['Sous le seuil', 'ok', 0];
}
function afficherErreurFiscalite(e) {
  const box = $('fisc-erreur');
  if (!box) return;
  const msg = (e && e.message) || 'le serveur ne répond pas';
  box.hidden = false;
  box.textContent = 'Déclaration URSSAF impossible à lire : ' + msg + '. Aucun montant à 0 € n’est affiché tant que la base CRM est illisible ou occupée.';
  if ($('fisc-kpis')) $('fisc-kpis').replaceChildren();
}
function masquerErreurFiscalite() {
  const box = $('fisc-erreur');
  if (!box) return;
  box.hidden = true;
  box.textContent = '';
}
/* Trésorerie & runway (/api/tresorerie/resume) : cash libre, prochain achat, immobilisé, objectif. */
const TR = { reglages: null };
const ctsE = c => (c === null || c === undefined || isNaN(Number(c))) ? '—' : eur(Number(c) / 100);
function eurosEnCts(v) {
  const n = euros(v);
  if (n === null || !isFinite(n) || n < 0) return null;
  return Math.round(n * 100);
}
async function loadTresorerie() {
  if (!$('tr-kpis')) return;
  try {
    const r = await api('api/tresorerie/resume');
    $('tr-erreur').hidden = true;
    renderTresorerie(r);
  } catch (e) {
    $('tr-erreur').hidden = false;
    $('tr-erreur').textContent = 'Trésorerie impossible à lire : ' + ((e && e.message) || 'serveur hors ligne') + '.';
    $('tr-kpis').replaceChildren();
  }
}
function renderTresorerie(r) {
  TR.reglages = { version: r.version, empreinte: r.empreinte };
  const immo = Number(r.immobilise_total_cts) || 0;
  $('tr-kpis').replaceChildren(
    tile('Cash libre', ctsE(r.cash_disponible_cts), r.cash_negatif ? 'Négatif : capital initial sous-évalué ou dépenses non saisies' : 'capital initial ' + ctsE(r.capital_initial_cts) + ' + ventes nettes ' + ctsE(r.ventes_nettes_cts) + ' − stock non vendu', { cls: r.cash_negatif ? 'bad' : '' }),
    tile('Budget max prochain achat', ctsE(r.budget_prochain_achat_cts), 'cash libre − réserve ' + ctsE(r.reserve_securite_cts)),
    tile('Capital immobilisé', ctsE(immo), 'atelier ' + ctsE(r.immobilise_atelier_cts) + ' · en vente ' + ctsE(r.immobilise_en_vente_cts) + ' · RAM ' + ctsE(r.immobilise_ram_cts) + ' · SAV en attente ' + ctsE(r.sav_en_attente_cts)),
    tile('Progression objectif', pct(r.progression_pct), 'valeur actuelle ' + ctsE(r.valeur_totale_cts) + ' / ' + ctsE(r.objectif_cts), { meter: Math.max(0, Math.min(1, (Number(r.progression_pct) || 0) / 100)) })
  );
  const cycles = r.cycles_restants_estimes;
  const txtCycles = cycles === 0 ? 'Objectif atteint' : cycles === null || cycles === undefined ? 'Non estimable (marge moyenne nulle ou négative)' : '≈ ' + cycles + ' cycle(s) restant(s)';
  $('tr-source').textContent = r.mention_source_projection || '';
  const badgeEl = $('tr-prog-badge');
  badgeEl.textContent = pct(r.progression_pct);
  badgeEl.className = 'badge ' + (Number(r.progression_pct) >= 100 ? 'ok' : 'info');
  $('tr-meter-bar').style.width = Math.max(0, Math.min(100, Number(r.progression_pct) || 0)).toFixed(1) + '%';
  const lignes = [
    ['Cycles restants estimés', txtCycles],
    ['Marge par cycle utilisée', ctsE(r.marge_cycle_utilisee_cts)],
    ['Délai moyen de vente', r.delai_moyen_jours === null || r.delai_moyen_jours === undefined ? '—' : String(r.delai_moyen_jours).replace('.', ',') + ' j'],
    ['Ventes nettes (après frais et URSSAF)', ctsE(r.ventes_nettes_cts)],
    ['SAV en attente', ctsE(r.sav_en_attente_cts) + ' (déjà dans le stock)'],
    ...(Number(r.cash_en_transit_cts) > 0 ? [['En transit (Vinted/LBC)', ctsE(r.cash_en_transit_cts) + ' · ' + (Number(r.nb_ventes_en_transit) || 0) + ' vente(s) pas encore encaissée(s)']] : []),
  ];
  $('tr-detail').replaceChildren(...lignes.map(([k, v]) => h('div', {}, h('span', { text: k }), h('b', { text: v }))));
  $('tr-urssaf').textContent = r.mention_marge_urssaf || '';
  const actif = document.activeElement;
  for (const [id, cle] of [['tr-capital', 'capital_initial_cts'], ['tr-objectif', 'objectif_cts'], ['tr-reserve', 'reserve_securite_cts']]) {
    if ($(id) && actif !== $(id)) $(id).value = String((Number(r[cle]) || 0) / 100).replace('.', ',');
  }
  $('tr-etat').textContent = r.source_reglages === 'enregistre' ? 'Réglages enregistrés' : 'Valeurs par défaut (230 € → 1 000 €)';
}
if ($('tr-sauver')) $('tr-sauver').onclick = async () => {
  const capital = eurosEnCts($('tr-capital').value), objectif = eurosEnCts($('tr-objectif').value), reserve = eurosEnCts($('tr-reserve').value);
  if (capital === null || objectif === null || reserve === null || objectif <= 0) return toast('Montants invalides : euros positifs, objectif supérieur à 0');
  if (!TR.reglages) return toast('Trésorerie pas encore chargée');
  try {
    await api('api/tresorerie/reglages', { capital_initial_cts: capital, objectif_cts: objectif, reserve_securite_cts: reserve, version: TR.reglages.version, empreinte: TR.reglages.empreinte });
    toast('Réglages de trésorerie enregistrés');
    loadTresorerie();
  } catch (err) { toast(err.message); if (err.status === 409) loadTresorerie(); }
};
if ($('livre-police-csv')) $('livre-police-csv').onclick = () => {
  const d = new Date(), jour = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  telecharger('/api/compta/livre-police.csv', 'livre-police-indicatif-' + jour + '.csv');
};

async function loadExport() {
  // Un clic pendant le chargement est ignoré par loadView : on relit tant que les filtres ont bougé.
  try {
    for (let essai = 0; essai < 3; essai++) {
      const q = fiscQ(), r = await api('api/fiscalite/resume?' + q);
      if (q === fiscQ()) { masquerErreurFiscalite(); await loadTresorerie(); await loadSuiviVentes(); return renderFiscalite(r); }
    }
  } catch (e) {
    afficherErreurFiscalite(e);
    await loadTresorerie();
    await loadSuiviVentes();
    throw e;
  }
}
function renderFiscalite(r) {
  FISC.label = r.periode_demandee === FISC.periode ? String(r.periode || '') : '';
  const couts = (Number(r.cout_achat_eur) || 0) + (Number(r.cout_pieces_eur) || 0) + (Number(r.frais_port_emballage_eur) || 0);
  const tauxPct = (Number(r.taux_cotisations) || 0) * 100;
  const tauxTxt = 'URSSAF (' + pct(tauxPct) + ')' + (r.acre ? ' · ACRE' : '') + (r.versement_liberatoire ? ' + VL 1 %' : '');
  if ($('fisc-taux-saisie') && document.activeElement !== $('fisc-taux-saisie')) $('fisc-taux-saisie').value = String(Math.round(tauxPct * 10) / 10);
  $('fisc-regime').textContent = (r.regime || 'micro-BIC') + ' · période ' + (r.periode === 'tout' ? 'complète' : r.periode);
  $('fisc-kpis').replaceChildren(
    tile('CA encaissé', eur(r.ca_encaisse_eur), num(r.nb_ventes) + ' vente(s) · ' + (r.nb_ventes_sans_prix ? num(r.nb_ventes_sans_prix) + ' sans prix de vente, à compléter' : 'montant encaissé, pas la marge')),
    tile('Cotisations URSSAF', eur(r.total_urssaf_eur), tauxTxt + ' · configurable'),
    tile('Coûts & frais', eur(couts), 'achat ' + eurE(r.cout_achat_eur) + ' · pièces ' + eurE(r.cout_pieces_eur) + ' · frais ' + eurE(r.frais_port_emballage_eur)),
    tile('Bénéfice net', signeE(r.benefice_net_net_eur), Number(r.taux_cotisations || r.taux_urssaf || 0) <= 0 ? 'Marge avant URSSAF (taux à 0 % — à configurer)' : 'marge nette ' + pct(r.marge_nette_pct) + ' après URSSAF', { cls: tone(r.benefice_net_net_eur) })
  );
  const plafonds = [['Micro-BIC marchandises', r.plafond_micro_bic], ['Franchise en base de TVA', r.seuil_franchise_tva]].filter(x => x[1]);
  let pire = ['Sous le seuil', 'ok', 0];
  $('fisc-plafonds').replaceChildren(...plafonds.map(([label, p]) => {
    const etat = etatPlafond(p);
    if (etat[2] > pire[2]) pire = etat;
    return C.gauge({
      label, value: p.progression_pct, display: pct(p.progression_pct), marks: [70, 90],
      tone: etat[1] === 'ok' ? '' : etat[1], badge: badge(etat[0], etat[1]),
      foot: [eurE(p.ca_eur) + ' encaissés', 'reste ' + eurE(p.reste_eur) + ' · plafond ' + eurE(p.plafond_eur)],
      tip: [{ label: 'CA annuel', value: eur(p.ca_eur) }, { label: 'Plafond', value: eur(p.plafond_eur) }, { label: 'Reste', value: eur(p.reste_eur) }, { label: 'Utilisé', value: pct(p.progression_pct) }]
    });
  }));
  if (plafonds.length) $('fisc-plafonds').append(h('p', { class: 'gauge-note', text: 'Repères à 70 % et 90 % du plafond, calculés sur le CA encaissé de l’année civile.' }));
  else $('fisc-plafonds').replaceChildren(empty('Plafonds non calculés.'));
  $('fisc-annee').textContent = 'CA civil ' + (r.annee_plafonds || '');
  const etat = $('fisc-etat');
  etat.className = 'badge ' + pire[1];
  etat.textContent = pire[0];
  $('fisc-taux').textContent = 'taux ' + tauxTxt;
  const tb = $('fisc-niches').querySelector('tbody');
  const niches = (r.par_niche || []).filter(n => n.nb_ventes);
  if (!niches.length) return emptyRow(tb, 7, 'Aucune vente encaissée sur la période. Passe un deal en « Vendu » avec sa revente réelle.');
  tb.replaceChildren(...niches.map(n => {
    const [lab, ton] = NICHE_FISC[n.niche] || [n.niche, 'neutral'];
    const c = (Number(n.cout_achat_eur) || 0) + (Number(n.cout_pieces_eur) || 0) + (Number(n.frais_port_emballage_eur) || 0);
    return h('tr', {},
      h('td', {}, badge(lab, ton)),
      h('td', { class: 'num' }, h('b', { class: tone(n.benefice_net_net_eur), text: signeE(n.benefice_net_net_eur) })),
      h('td', { class: 'num dim', text: pct(n.marge_nette_pct) }),
      h('td', { class: 'num', text: num(n.nb_ventes) }),
      h('td', { class: 'num', text: eur(n.ca_encaisse_eur) }),
      h('td', { class: 'num', text: eur(n.total_urssaf_eur) }),
      h('td', { class: 'num', text: eur(c) }));
  }));
}
document.querySelectorAll('#fisc-periode button').forEach(b => b.onclick = () => {
  FISC.periode = b.dataset.p; FISC.label = '';
  document.querySelectorAll('#fisc-periode button').forEach(x => { x.classList.toggle('on', x === b); x.setAttribute('aria-pressed', x === b); });
  loadView(true);
});
$('fisc-acre').onchange = $('fisc-vl').onchange = () => loadView(true);
$('fisc-taux-sauver').onclick = async () => {
  const brut = String($('fisc-taux-saisie').value || '').trim().replace(',', '.');
  const n = Number(brut);
  if (brut === '' || !Number.isFinite(n) || n < 0 || n > 100) return toast('Taux URSSAF : entre 0 % et 100 %');
  try {
    await api('api/fiscalite/taux', { taux_pct: n });
    toast('Taux URSSAF enregistré : ' + pct(n));
    loadView(true);
  } catch (err) { toast(err.message); }
};
$('fisc-csv').onclick = () => {
  const nom = 'urssaf-' + String(FISC.label || FISC.periode).replace(/[^\w-]/g, '') + '.csv';
  telecharger('/api/fiscalite/declaration.csv?' + fiscQ(), nom);
};
async function telecharger(path, nom) {
  try {
    const r = await fetch(path); if (!r.ok) throw Error('Export indisponible');
    const blob = await r.blob(), url = URL.createObjectURL(blob);
    const a = document.createElement('a'); a.href = url; a.download = nom; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast(nom + ' téléchargé');
  } catch (err) { toast(err.message); }
}
const moisQ = () => $('compta-mois').value ? '?mois=' + encodeURIComponent($('compta-mois').value) : '';
$('csv').onclick = () => telecharger('/api/crm/export.csv', 'export.csv');
$('compta-csv').onclick = () => telecharger('/api/compta/export.csv' + moisQ(), 'compta' + ($('compta-mois').value ? '-' + $('compta-mois').value : '') + '.csv');
$('compta-html').onclick = () => window.open('/api/compta/export.html' + moisQ(), '_blank', 'noopener');

/* =====================================================================
   Règles Autocop
   ===================================================================== */
function majPause(snap) {
  $('nav-pause').textContent = snap.pause_urgence ? 'Pause' : '';
  $('pause-banner').hidden = !snap.pause_urgence;
}
async function loadRegles() {
  const statut = $('regles-status');
  if (statut && !S.prete.regles) {
    statut.hidden = false;
    statut.textContent = 'Chargement des règles…';
  }
  let snap;
  try {
    snap = await api('api/autocop/regles');
  } catch (err) {
    if (S.prete.regles) throw err;
    S.erreur.regles = S.erreur.regles || err;
    $('presets').replaceChildren();
    $('regles-liste').replaceChildren(empty('Règles indisponibles. Réessaie dans un instant.'));
    if (statut) {
      statut.hidden = false;
      statut.textContent = 'Règles indisponibles. Réessaie dans un instant.';
    }
    return;
  }
  S.regles = snap; majPause(snap);
  const presets = snap.presets || [];
  if (statut) {
    const actives = (snap.regles || []).filter(r => r.actif).length;
    statut.hidden = false;
    statut.textContent = snap.pause_urgence
      ? 'Pause d’urgence active. ' + actives + ' règle(s) en pause.'
      : actives + ' règle(s) active(s) sur ' + (snap.regles || []).length + '.';
  }
  const parId = new Map((snap.regles || []).map(r => [r.id, r]));
  if (!presets.length) {
    $('presets').replaceChildren(empty('Aucun preset disponible.'));
  } else $('presets').replaceChildren(...presets.map(p => {
    const r = parId.get(p.id), on = !!(r && r.actif);
    const t = h('button', { type: 'button', class: 'toggle' + (on ? ' on' : ''), role: 'switch', 'aria-checked': on ? 'true' : 'false', 'aria-label': (on ? 'Désactiver ' : 'Activer ') + p.nom });
    t.onclick = async () => { try { await api('api/autocop/presets/' + p.id, { actif: !on }); toast(p.nom + (on ? ' désactivé' : ' activé')); } catch (err) { toast(err.message); } loadView(true); };
    return h('div', { class: 'preset' },
      h('div', { class: 'preset-top' }, h('strong', { text: p.nom }), t),
      h('div', { class: 'chips' }, badge((p.niche || '').toUpperCase(), p.niche === 'iphone' ? 'info' : 'accent'), badge(p.mode, p.mode === 'autobuy' ? 'warn' : 'neutral'), p.actif_defaut ? badge('par défaut', 'neutral') : ''));
  }));
  const regles = snap.regles || [];
  const box = $('regles-liste');
  if (!regles.length) { box.replaceChildren(empty('Aucune règle. Active un preset pour commencer.')); return; }
  const cols = ['', 'Règle', 'Niche', 'Mode', 'Prix max', 'Livré max', 'Revente est.', 'Marge min', 'ROI min', 'Budget / j', 'Achats / j', 'Priorité', ''];
  box.replaceChildren(h('table', { class: 'table' },
    h('thead', {}, h('tr', {}, cols.map((c, i) => h('th', { class: i >= 4 && i <= 11 ? 'num' : '', text: c })))),
    h('tbody', {}, regles.slice().sort((a, b) => (b.priorite || 0) - (a.priorite || 0)).map(r => {
      const t = h('button', { type: 'button', class: 'toggle' + (r.actif ? ' on' : ''), role: 'switch', 'aria-checked': r.actif ? 'true' : 'false', 'aria-label': (r.actif ? 'Désactiver ' : 'Activer ') + r.nom });
      t.onclick = async () => { try { await api('api/autocop/regles', Object.assign({}, r, { actif: !r.actif })); } catch (err) { toast(err.message); } loadView(true); };
      return h('tr', {},
        h('td', {}, t),
        h('td', {}, h('div', { class: 'title', style: { fontWeight: '550' }, text: r.nom }), h('small', { class: 'muted', text: r.id })),
        h('td', {}, badge((r.niche || '').toUpperCase(), r.niche === 'iphone' ? 'info' : 'accent')),
        h('td', {}, badge(r.mode, r.mode === 'autobuy' ? 'warn' : 'neutral')),
        h('td', { class: 'num', text: eur(r.prix_max_article || 0) }),
        h('td', { class: 'num', text: eur(r.prix_max_livre || 0) }),
        h('td', { class: 'num', text: eur(r.prix_revente_estime || 0) }),
        h('td', { class: 'num', text: eur(r.marge_min_euros || 0) }),
        h('td', { class: 'num', text: pct(r.roi_min_pct || 0) }),
        h('td', { class: 'num', text: eur(r.budget_jour_regle || 0) }),
        h('td', { class: 'num', text: num(r.max_achats_jour) }),
        h('td', { class: 'num', text: num(r.priorite) }),
        h('td', { class: 'row-actions' }, boutonConfirm('Supprimer', async () => { await api('api/autocop/regles/' + r.id, undefined, 'DELETE'); toast('Règle supprimée'); loadView(true); })));
    }))));
}
$('pause-autocop').onclick = async () => { try { await api('api/autocop/pause', { actif: true }); toast('Pause d’urgence Autocop activée'); } catch (err) { toast(err.message); } loadView(true); };
$('reprendre-autocop').onclick = async () => { try { await api('api/autocop/pause', { actif: false }); toast('Règles Autocop reprises'); } catch (err) { toast(err.message); } loadView(true); };
// Les passages de l'annonce qui expliquent un refus ou un doute.
function lectureAnnonce(lu) {
  if (lu.erreur) return h('p', { class: 'small', text: 'Lecture de l’annonce indisponible (' + lu.erreur + ') : ce verdict ne tient compte que des règles.' });
  const passages = (lu.refus || []).length ? lu.refus : lu.doutes || [];
  const [texte, ton] = { refus: ['Refusée', 'bad'], doute: ['À vérifier', 'warn'], ok: ['Rien d’inquiétant', 'ok'] }[lu.verdict] || [lu.verdict, 'neutral'];
  return h('div', { id: 'sim-lecture' },
    h('p', {}, 'Lecture de l’annonce : ', badge(texte, ton)),
    passages.length ? h('ul', { class: 'small' }, passages.slice(0, 6).map(p => h('li', { text: p.raison + (p.extrait && p.extrait !== p.raison ? ' : « ' + p.extrait + ' »' : '') }))) : '',
    lu.motif ? h('p', { class: 'small', text: 'Le chercheur l’écarte avant les règles : ' + lu.motif }) : '');
}
const DECISION_VERDICT = { autobuy: 'ok', autocop: 'ok', achete: 'ok', alerte: 'warn', rejet: 'bad' };
$('sim-go').onclick = async () => {
  const box = $('sim-out'), btn = $('sim-go');
  btn.disabled = true; btn.textContent = 'Simulation…';
  try {
    const fiche = { prix: $('sim-prix').value, titre: $('sim-titre').value, description: $('sim-desc').value, avis_vendeur: $('sim-avis').value, note_vendeur: $('sim-note').value };
    const [x, lu] = await Promise.all([api('api/autocop/simuler', fiche, 'POST', 20000), api('api/annonce/lecture', fiche, 'POST', 20000).catch(err => ({ erreur: err.message }))]);
    // Les règles ne voient pas tout : le chercheur peut écarter l'annonce avant elles.
    const ecartee = !!lu.motif && x.decision !== 'rejet';
    const ring = h('div', { class: 'score-ring', title: 'Score de confiance', style: { '--v': String(x.score_confiance || 0) } }, h('span', { text: String(x.score_confiance ?? '—') }));
    ring.style.setProperty('--v', String(x.score_confiance || 0));
    box.replaceChildren(h('div', { class: 'verdict' },
      h('div', { class: 'verdict-head' }, h('div', {}, h('strong', { text: 'Verdict · ' + (ecartee ? 'écartée' : x.decision || '') }), ' ', badge(((x.regle || {}).nom) || 'aucune règle', ecartee ? 'neutral' : DECISION_VERDICT[x.decision] || 'neutral')), ring),
      h('div', { class: 'verdict-body' },
        lectureAnnonce(lu),
        h('p', { text: (ecartee ? 'Règles seules : ' : '') + (x.texte || '').replace(/\*\*/g, '') }),
        dl([
          ['Modèle détecté', [x.modele, x.stockage_go ? x.stockage_go + ' Go' : '', x.batterie_pct ? 'batterie ' + x.batterie_pct + ' %' : ''].filter(Boolean).join(' · ') || '—'],
          ['Coût réparation', eur(x.cout_reparation || 0)],
          ['Coût total · revente', eur(x.cout_total) + ' → ' + eur(x.prix_revente)],
          ['Marge nette · ROI', h('b', { class: tone(x.marge_nette), text: signeE(x.marge_nette || 0) + ' · ' + pct(x.roi_pct || 0) })],
          ['Défauts', (x.defauts || []).join(', ') || ((lu.refus || []).length ? 'voir ce qui a été lu, au-dessus' : 'aucun')],
          ['Red flags', (x.red_flags || []).length ? h('span', {}, ...(x.red_flags || []).map(f => badge(f, 'bad'))) : 'aucun'],
          x.vague && ['Description', badge('vague', 'warn')]
        ]),
        x.raison_downgrade ? h('p', { class: 'small', text: x.raison_downgrade }) : '',
        (x.explications || []).length ? h('p', { class: 'muted small', text: (x.explications || []).join(' · ') }) : '')));
  } catch (err) { box.replaceChildren(h('p', { class: 'muted', text: err.message })); }
  finally { btn.disabled = false; btn.textContent = 'Simuler'; }
};
$('bt-go').onclick = async () => {
  const btn = $('bt-go'), out = $('bt-out');
  btn.disabled = true;
  out.replaceChildren(h('p', { class: 'muted small', text: 'Rejeu des règles en cours…' }));
  try {
    const snap = S.regles || await api('api/autocop/regles');
    const actives = (snap.regles || []).filter(r => r.actif);
    const r = await api('api/argus/backtest', { regles: actives, limite: Number($('bt-limite').value) });
    const c = r.compte || {};
    const liste = (titre, rows, extra) => rows.length ? h('div', {}, h('h3', { class: 'section-title', text: titre }), h('div', { class: 'mini' }, rows.slice(0, 5).map(f => h('div', {},
      h('strong', { text: f.modele || f.url || '—', title: f.raison || '' }), h('small', { text: (f.capacite_go ? f.capacite_go + ' Go · ' : '') + (f.decision || '') + (extra ? ' · ' + extra(f) : '') }), h('span', { class: 'num', text: eur(f.prix_eur) }))))) : '';
    out.replaceChildren(
      h('div', { class: 'bt-grid' },
        h('div', {}, h('span', { text: 'Achetées' }), h('b', { class: 'pos', text: num(c.achetees) })),
        h('div', {}, h('span', { text: 'Bloquées anti-piège' }), h('b', { text: num(c.bloquees_anti_piege) })),
        h('div', {}, h('span', { text: 'Ratées à 5 € près' }), h('b', { class: c.ratees_a_5_euros ? 'neg' : '', text: num(c.ratees_a_5_euros) }))),
      h('p', { class: 'muted small', text: num(r.total) + ' annonce(s) rejouée(s) · ' + num(c.ignorees) + ' ignorée(s) · ' + actives.length + ' règle(s) active(s)' }),
      liste('Achetées', r.achetees || []),
      liste('Bloquées anti-piège', r.bloquees_anti_piege || [], f => (f.anti_piege || []).join(', ')),
      liste('Ratées à 5 € près', r.ratees_a_5_euros || [], f => 'écart ' + euro(f.ecart_cts)));
  } catch (err) { out.replaceChildren(h('p', { class: 'muted', text: err.message })); }
  finally { btn.disabled = false; }
};

/* =====================================================================
   Checkouts
   ===================================================================== */
const ACHATS = { simulation: ['Simulation', 'ok'], paiement: ['Paiement lancé', 'info'], abort: ['Abandonné', 'neutral'], erreur: ['Erreur', 'bad'], inconnu: ['Inconnu', 'neutral'] };
const statutAchat = s => ACHATS[s] ? ACHATS[s][0] : motEtat(s);
const tonAchat = s => ACHATS[s] ? ACHATS[s][1] : /ok|achete|succes|simul/i.test(s || '') ? 'ok' : /echec|erreur|captcha|3ds|refus/i.test(s || '') ? 'bad' : 'neutral';
async function loadCheckouts() {
  const r = await api('api/checkouts/historique?limite=100');
  const st = r.stats || {}, d = st.detection_ms || {}, co = st.checkout_ms || {}, rows = r.checkouts || [];
  $('co-graph').hidden = !rows.length;
  $('co-kpis').replaceChildren(
    tile('Tentatives', num(st.n), r.dry_run ? 'mode simulation' : 'mode réel'),
    tile('Temps de détection', ms(d.p50 || null), d.p95 ? '95 % en moins de ' + ms(d.p95) : 'temps médian'),
    tile('Temps d’achat', ms(co.p50 || null), co.p95 ? '95 % en moins de ' + ms(co.p95) : 'temps médian'),
    tile('En moins d’une seconde', !st.n ? '—' : pct((st.taux_sous_seconde || 0) <= 1 ? (st.taux_sous_seconde || 0) * 100 : st.taux_sous_seconde), st.n ? num(st.sous_seconde) + ' sur ' + num(st.n) : ''),
    tile('Dernier résultat', statutAchat(st.dernier_statut), rows.length && rows[0].horodatage ? dateHeure(rows[0].horodatage) : '')
  );
  const series = [{ name: 'Détection', cls: 's1', var: 'series-1' }, { name: 'Achat', cls: 's2', var: 'series-2' }];
  $('co-legend').replaceChildren(h('span', {}, h('i', { class: 'l1' }), 'Détection'), h('span', {}, h('i', { class: 'l2' }), 'Achat'));
  const buckets = rows.slice(0, 40).reverse().map(x => ({ label: x.horodatage > 0 ? new Date(x.horodatage * 1000).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' }) : '', title: (x.titre || x.annonce_id || 'Tentative') + ' · ' + statutAchat(x.statut), values: [Number(x.detection_ms) || 0, Number(x.checkout_ms) || 0] }));
  S.redraw.checkouts = () => C.bars($('co-chart'), { buckets, series, height: 190, fmt: v => ms(v), empty: '', label: 'Temps par tentative' });
  if (S.view === 'checkouts' && rows.length) S.redraw.checkouts();
  const tb = $('co-table').querySelector('tbody');
  if (!rows.length) return emptyRow(tb, 7, 'Aucune tentative d’achat pour l’instant. Chaque essai, même simulé, apparaîtra ici.');
  tb.replaceChildren(...rows.map(x => h('tr', {},
    h('td', { class: 'dim', text: x.horodatage ? dateHeure(x.horodatage) : '—' }),
    h('td', { class: 'title', text: x.titre || x.annonce_id || '—', title: x.titre || '' }),
    h('td', {}, badge((x.niche || '').toUpperCase(), x.niche === 'iphone' ? 'info' : 'accent')),
    h('td', { class: 'num', text: typeof x.prix === 'number' ? euro(x.prix) : (x.prix || '—') }),
    h('td', { class: 'num', text: ms(x.detection_ms || null) }),
    h('td', { class: 'num' }, h('span', { class: x.checkout_ms > 0 && x.checkout_ms < 1000 ? 'pos' : '', text: ms(x.checkout_ms || null) })),
    h('td', { title: x.resultat || '' }, badge(statutAchat(x.statut), tonAchat(x.statut)))
  )));
}

/* =====================================================================
   Niches
   ===================================================================== */
/* ['iPhone 12', 'iPhone 12 mini'] -> [['iPhone 12', 'standard, mini']] */
function modelesParGeneration(modeles) {
  const groupes = new Map();
  for (const m of modeles) {
    const [, base, version] = /^(\S+ \d+)\s*(.*)$/.exec(m) || ['', m, ''];
    groupes.set(base, [...(groupes.get(base) || []), version || 'standard']);
  }
  return [...groupes].map(([base, versions]) => [base, versions.join(', ')]);
}

async function loadNiches() {
  const rows = await api('api/crm/niches');
  if (!rows.length) { $('niches').replaceChildren(h('div', { class: 'card' }, empty('Aucune niche configurée.'))); return; }
  $('niches').replaceChildren(...rows.map(n => h('div', { class: 'card niche' },
    h('div', { class: 'card-head' }, h('div', { class: 'card-title' }, h('h2', { text: n.nom })), badge(n.actif ? 'Active' : 'Désactivée', n.actif ? 'ok' : 'neutral')),
    h('p', { text: n.description || '' }),
    (n.modeles || []).length ? h('div', {}, h('h3', { text: 'Modèles' }), dl(modelesParGeneration(n.modeles))) : null,
    h('div', {}, h('h3', { text: !n.actif ? 'Recherches prévues si tu l’actives' : n.collecte ? 'Recherches sur Vinted' : 'Recherches configurées (collecte Vinted désactivée : import de fichiers)' }),
      (n.requetes || []).length ? h('ul', { class: 'niche-mots' }, n.requetes.map(q => h('li', { text: q }))) : empty('Aucune recherche.'))
  )));
}

/* =====================================================================
   Santé & alertes
   ===================================================================== */
async function loadSysteme(force) {
  const [o, s, alertes, sec] = await settle([api('api/crm/overview'), api('api/systeme/sante'), api('api/crm/alertes'), api('api/securite/vinted')], 'alertes');
  const profils = $('sys-profils');
  try {
    const lignes = await api('api/crm/profils');
    profils.hidden = !lignes.length;
    profils.replaceChildren(h('div', { class: 'card-head' }, h('div', { class: 'card-title' }, h('h2', { text: 'Profils' }), h('span', { class: 'muted', text: 'achats du jour' }))),
      dl(lignes.map(x => [x.nom, h('b', {}, badge(motEtat(x.sante), statutTone(etatConnu(x.sante))), ' ' + num(x.utilise) + ' / ' + num(x.quota))])));
  } catch { profils.hidden = false; profils.replaceChildren(empty('Profils illisibles pour le moment.')); }
  renderSecuriteSysteme(sec);
  // Vue live (5 s) : la liste des backups recalcule chaque SHA-256, on la relit au plus toutes les 60 s.
  if (force || Date.now() - GARDE.at > 60000) chargerGarde().catch(() => {});
  if (s) {
    const al = s.alertes || {}, wd = s.watchdog || {}, hor = s.horaire_adaptatif || {}, ss = s.session_checkout_perso || {};
    $('sys-kpis').replaceChildren(
      tile('En marche depuis', duree(s.uptime_s), s.dry_run ? 'mode simulation' : 'mode réel'),
      tile('Vitesse de détection', ms(s.latence_moyenne_detection_ms || null), 'moyenne glissante'),
      tile('Erreurs consécutives', num(s.erreurs_consecutives), num(wd.erreurs) + ' erreur(s) au total', { cls: s.erreurs_consecutives ? 'neg' : '' }),
      tile('Redémarrages', num(wd.redemarrages), wd.dernier_backoff_s ? 'dernière attente ' + duree(wd.dernier_backoff_s) : 'aucune attente'),
      tile('Captcha · 3DS', num(al.captcha) + ' · ' + num(al['3ds']), num(al.expiration_session) + ' expiration(s) de session'),
      tile('Dernier scan Edge', s.dernier_scan_iso ? new Date(s.dernier_scan_iso).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' }) : '—', s.source_annonces ? 'source : ' + s.source_annonces : '')
    );
    $('sys-details').replaceChildren(dl([
      ['Plage horaire', hor.plage || '—'],
      ['Heure locale · fuseau', (hor.heure_locale !== undefined ? heureDecimale(hor.heure_locale) : '—') + ' · ' + (hor.fuseau || '')],
      ['Intervalle de scan', nf.format(hor.intervalle_s || 0) + ' s' + (hor.bornes_s ? ' (' + hor.bornes_s.join('–') + ' s)' : '')],
      ['Intervalle recherche Edge', nf.format(hor.intervalle_recherche_s || 0) + ' s'],
      ['Scan adaptatif', badge(hor.scan_adaptatif ? 'activé' : 'désactivé', hor.scan_adaptatif ? 'ok' : 'neutral')],
      ['Session d’achat', motEtat(ss.etat) + (ss.profil ? ' · ' + ss.profil : '')],
      ['Contrôles de la surveillance', num(wd.scans)],
      ['Tests GitHub de master', h('span', {}, badge(...CI[(S.ci || {}).etat || 'inconnu']), S.ci && S.ci.verifie_a ? h('small', { class: 'muted', text: ' ' + ilya(S.ci.verifie_a) }) : '')],
      !sec && ['Autocop', badge(s.autocop ? 'activé' : 'désactivé', s.autocop ? 'accent' : 'neutral')]
    ]), ss.detail ? h('p', { class: 'muted small', style: { marginTop: '10px' }, text: ss.detail }) : '');
  }
  // Premier chargement sans réponse : le dire, plutôt qu'une carte blanche.
  for (const [id, recu] of [['sys-details', s], ['sys-composants', o]])
    if (!recu && !$(id).childElementCount) $(id).replaceChildren(empty('Pas encore de réponse. Nouvel essai automatique.'));
  if (o) {
    const comps = o.sante || {};
    const noms = Array.from(new Set(['searcher', 'edge_recherche', 'edge_achat', 'discord', ...Object.keys(comps)]));
    $('sys-composants').replaceChildren(h('div', { class: 'dl' }, noms.map(n => {
      const c = comps[n] || { statut: 'ko' };
      const etat = etatConnu(c.statut);
      return h('div', {}, h('span', {}, h('i', { class: 'dot ' + statutTone(etat) }), nomComposant(n)),
        h('b', {}, badge(motEtat(etat), statutTone(etat)), h('small', { class: 'muted', text: [c.age_s !== undefined ? 'il y a ' + duree(c.age_s) : '', c.detail].filter(Boolean).join(' · ') })));
    })));
  }
  if (alertes) {
    const box = $('alertes');
    if (!alertes.length) box.replaceChildren(empty('Aucune alerte enregistrée.'));
    else box.replaceChildren(...alertes.map(a => {
      const t = String(a.type || '').toLowerCase();
      const ton = /crit|erreur|error|bloq|stop/.test(t) ? 'bad' : /warn|avert|captcha|3ds/.test(t) ? 'warn' : 'ok';
      return h('div', {}, h('i', { class: 'dot ' + ton }),
        h('div', {}, h('strong', { text: (a.type || '') + ' · ' + (a.composant || '') }), h('p', { class: 'muted small', text: a.texte || '' })),
        h('small', { text: ilya(a.ts), title: new Date((a.ts || 0) * 1000).toLocaleString('fr-FR') }));
    }));
  }
}

/* Bouclier Litiges Vinted (/api/litiges/dossiers, POST /api/litiges/enregistrer,
   GET /api/litiges/export?id=…) et Backups CRM SHA-256 (/api/systeme/backups,
   POST /api/systeme/backups/creer). Clés alignées sur dossier_litige.STATUTS /
   CHECKLIST_CLES / CATEGORIES ; la validation (Luhn, suivi, poids) reste côté serveur. */
const LITIGE_STATUTS = {
  pret_expedition: ['Prêt à expédier', 'info'],
  expedie: ['Expédié', 'accent'],
  litige_ouvert: ['Litige ouvert', 'bad'],
  clos: ['Clos', 'neutral']
};
const LITIGE_PREUVES = {
  photo_identifiant: ['Photo IMEI / S/N', 'ID'],
  photo_test_fonctionnel: ['Photo du test fonctionnel', 'TF'],
  photo_emballage_etiquette: ['Photo emballage + étiquette', 'EM'],
  video_fermeture: ['Vidéo de fermeture du colis', 'VI']
};
const LITIGE_CATEGORIES = {
  iphone: ['iPhone', 'info'],
  ram_ddr5: ['RAM DDR5', 'accent'],
  autre: ['Autre', 'neutral']
};
// Même pondération que dossier_litige.score_completude (aperçu seulement).
const LITIGE_POIDS = { identifiant: 15, poids: 10, suivi: 10, transporteur: 5, preuve: 15 };
const GARDE = { at: 0 };
function luhn(ch) {
  if (!/^\d+$/.test(ch)) return false;
  let t = 0;
  for (let i = 0; i < ch.length; i++) { let n = Number(ch[ch.length - 1 - i]); if (i % 2) { n *= 2; if (n > 9) n -= 9; } t += n; }
  return t % 10 === 0;
}
function octets(n) {
  n = Number(n) || 0;
  if (n < 1024) return n + ' o';
  if (n < 1048576) return nf.format(n / 1024) + ' Ko';
  return nf.format(n / 1048576) + ' Mo';
}
const dateCourte = iso => iso ? new Date(iso).toLocaleString('fr-FR', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—';
function renderLitiges(p) {
  const tb = $('lt-table').querySelector('tbody');
  if (!p) { $('lt-chips').replaceChildren(); return emptyRow(tb, 7, 'Dossiers de litige illisibles pour le moment.'); }
  const dossiers = p.dossiers || [];
  $('lt-sub').textContent = num(p.nb) + ' dossier(s) · preuves horodatées ' + (p.fuseau || 'Europe/Paris');
  const chips = [];
  if (p.nb_litiges_ouverts) chips.push(badge(num(p.nb_litiges_ouverts) + ' litige(s) ouvert(s)', 'bad'));
  if (p.nb_incomplets) chips.push(badge(num(p.nb_incomplets) + ' dossier(s) incomplet(s)', 'warn'));
  for (const [k, n] of Object.entries(p.compteurs || {})) if (n) chips.push(h('span', { class: 'chip' }, (LITIGE_STATUTS[k] || [k])[0], h('b', { text: num(n) })));
  $('lt-chips').replaceChildren(...chips);
  if (!dossiers.length) return emptyRow(tb, 7, 'Aucun dossier. Enregistre IMEI, poids et preuves avant chaque expédition.');
  tb.replaceChildren(...dossiers.map(d => {
    const [cl, ct] = LITIGE_CATEGORIES[d.categorie] || [d.categorie || '—', 'neutral'];
    const [sl, st] = LITIGE_STATUTS[d.statut] || [d.statut || '—', 'neutral'];
    const s = Math.max(0, Math.min(100, Number(d.score_completude) || 0));
    const ck = d.checklist || {};
    const preuves = h('span', { class: 'proof-dots', role: 'list', 'aria-label': 'Preuves fournies' }, Object.entries(LITIGE_PREUVES).map(([k, [lab, abbr]]) => {
      const ok = !!(ck[k] && ck[k].present);
      return h('i', { class: ok ? 'on' : '', role: 'listitem', title: lab + (ok ? ' · fournie ' + dateCourte(ck[k].horodatage) : ' · manquante'), 'aria-label': lab + (ok ? ' fournie' : ' manquante'), text: abbr });
    }));
    const exp = [d.transporteur, d.numero_suivi, d.poids_grammes ? d.poids_grammes + ' g' : ''].filter(Boolean).join(' · ');
    const nom = 'dossier-litige-' + String(d.id || '').replace(/[^\w.-]/g, '') + '.html';
    return h('tr', { class: d.statut === 'litige_ouvert' ? 'has-alert' : null },
      h('td', { class: 'title', title: (d.titre || '') + (d.numero_commande ? ' · commande ' + d.numero_commande : '') }, badge(cl, ct), ' ', d.titre || '—'),
      h('td', { class: 'mono', title: d.type_identifiant === 'imei' ? 'IMEI vérifié (Luhn)' : 'N° de série / référence', text: d.identifiant_materiel || '—' }),
      h('td', { class: 'dim', text: exp || '—' }),
      h('td', {}, preuves),
      h('td', {}, h('div', { class: 'score-bar ' + (s >= 100 ? 'ok' : s >= 60 ? 'warn' : 'bad') }, h('b', { text: String(s) }), h('span', { class: 'track' }, h('i', { style: { width: s + '%' } })))),
      h('td', {}, badge(sl, st)),
      h('td', { class: 'row-actions' },
        h('button', { type: 'button', class: 'btn ghost sm', title: 'Télécharger le dossier HTML imprimable', 'aria-label': 'Exporter le dossier ' + (d.titre || ''), on: { click: () => telecharger('/api/litiges/export?id=' + encodeURIComponent(d.id), nom) } }, icon('download'), 'Export HTML'),
        h('button', { type: 'button', class: 'btn ghost sm icon-only', title: 'Copier le texte pour le support Vinted', 'aria-label': 'Copier le texte support Vinted', on: { click: () => copier(d.texte_vinted || '', 'Texte support Vinted copié') } }, icon('copy')),
        h('button', { type: 'button', class: 'btn ghost sm icon-only', title: 'Compléter le dossier', 'aria-label': 'Compléter le dossier ' + (d.titre || ''), on: { click: () => ouvrirLitige(d) } }, icon('edit'))));
  }));
}
function renderBackups(p) {
  const tb = $('bk-table').querySelector('tbody');
  if (!p) { $('bk-chips').replaceChildren(); return emptyRow(tb, 6, 'Liste des sauvegardes illisible pour le moment.'); }
  const snaps = p.snapshots || [], ko = snaps.filter(x => x.integrite_ok === false).length;
  $('bk-sub').textContent = num(p.nb) + ' copie(s), sans secret';
  $('bk-sub').title = p.dossier || '';
  const dernier = snaps[0];
  $('bk-chips').replaceChildren(...[
    dernier ? h('span', { class: 'chip' }, 'Dernier', h('b', { text: dateCourte(dernier.horodatage) })) : null,
    snaps.length ? badge(ko ? num(ko) + ' copie(s) abîmée(s)' : 'Toutes les copies sont intactes', ko ? 'bad' : 'ok') : null,
    h('span', { class: 'chip' }, 'Exclus', h('b', { text: 'config.toml · .env · jetons · profils Edge' }))
  ].filter(Boolean));
  if (!snaps.length) return emptyRow(tb, 6, 'Aucune sauvegarde. Crée la première pour protéger ton stock et tes ventes.');
  tb.replaceChildren(...snaps.map(x => {
    const hash = String(x.empreinte_sha256 || '');
    const ok = x.integrite_ok !== false;
    return h('tr', { class: ok ? null : 'has-alert' },
      h('td', { class: 'nowrap', title: x.nom || '', text: dateCourte(x.horodatage) }),
      h('td', { class: 'num', text: octets(x.taille_totale) }),
      h('td', { class: 'num', text: num(x.nb_fichiers) }),
      h('td', {}, hash ? h('span', { class: 'hash' }, h('code', { title: 'SHA-256 du manifeste : ' + hash, text: hash.slice(0, 12) + '…' + hash.slice(-4) }),
        h('button', { type: 'button', class: 'btn ghost sm icon-only', title: 'Copier l’empreinte complète', 'aria-label': 'Copier l’empreinte SHA-256', on: { click: () => copier(hash, 'Empreinte SHA-256 copiée') } }, icon('copy'))) : h('span', { class: 'dim', text: '—' })),
      h('td', { class: 'dim', text: x.sqlite || '—' }),
      h('td', {}, ok ? h('span', { class: 'badge ok' }, icon('check'), 'Vérifié') : h('span', { class: 'badge bad', title: (x.erreurs || []).join(' · ') }, icon('alert'), 'Altéré')));
  }));
}
async function chargerGarde() {
  // Noté avant l'appel : la vue se recharge toutes les 5 s, sans relancer une vérification déjà en cours.
  GARDE.at = Date.now();
  for (const [id, n] of [['lt-table', 7], ['bk-table', 6]]) { const tb = $(id).querySelector('tbody'); if (!tb.children.length) emptyRow(tb, n, 'Chargement…'); }
  const [lt, bk] = await settle([api('api/litiges/dossiers'), api('api/systeme/backups', undefined, undefined, 15000)]);
  renderLitiges(lt);
  renderBackups(bk);
}
$('bk-creer').onclick = async () => {
  const b = $('bk-creer');
  b.disabled = true;
  b.replaceChildren(icon('refresh'), 'Sauvegarde en cours…');
  try {
    const r = await api('api/systeme/backups/creer', {}, 'POST', 60000);
    toast('Sauvegarde ' + (r.nom || '') + ' vérifiée · ' + num(r.nb_fichiers) + ' fichier(s) · SHA-256 ' + String(r.empreinte_sha256 || '').slice(0, 12));
    await chargerGarde();
  } catch (err) { toast(err.message); }
  finally { b.disabled = false; b.replaceChildren(icon('shield'), 'Créer une sauvegarde'); }
};
$('lt-statut').replaceChildren(...Object.entries(LITIGE_STATUTS).map(([k, [lab]]) => h('option', { value: k, text: lab })));
$('lt-transporteur').replaceChildren(h('option', { value: '', text: 'Non renseigné' }), ...Object.values(COLIS_TRANSPORTEURS).map(([lab]) => h('option', { value: lab, text: lab })));
$('lt-preuves').append(...Object.entries(LITIGE_PREUVES).map(([k, [lab]]) => h('label', { class: 'check' }, h('input', { type: 'checkbox', name: k }), ' ' + lab)));
function majIdentLitige() {
  const f = $('lt-form'), cat = $('lt-categorie').value, input = $('lt-ident');
  $('lt-ident-label').textContent = cat === 'iphone' ? 'IMEI (15 chiffres)' : cat === 'ram_ddr5' ? 'N° de série / référence' : 'IMEI ou n° de série';
  input.inputMode = cat === 'iphone' ? 'numeric' : 'text';
  input.placeholder = cat === 'iphone' ? '35 209900 176148 1' : 'ex. CMK32GX5M2B5600C36';
  const ch = input.value.replace(/\D/g, '');
  input.setCustomValidity(cat === 'iphone' && input.value && !(ch.length === 15 && luhn(ch)) ? 'IMEI invalide : 15 chiffres et formule de Luhn' : '');
  // Aperçu du score de complétude (le serveur fait foi).
  let s = 0;
  if (input.value.trim()) s += LITIGE_POIDS.identifiant;
  if (Number(String(f.elements.poids_grammes.value).replace(',', '.')) > 0) s += LITIGE_POIDS.poids;
  if (f.elements.numero_suivi.value.trim()) s += LITIGE_POIDS.suivi;
  if (f.elements.transporteur.value) s += LITIGE_POIDS.transporteur;
  for (const k of Object.keys(LITIGE_PREUVES)) if (f.elements[k].checked) s += LITIGE_POIDS.preuve;
  $('lt-score').replaceChildren('Complétude estimée ', h('b', { text: s + ' / 100' }), s >= 100 ? ' · dossier complet' : ' · complète les preuves manquantes avant expédition');
}
$('lt-form').addEventListener('input', majIdentLitige);
function ouvrirLitige(d) {
  const f = $('lt-form'); f.reset();
  const out = f.querySelector('output'); out.textContent = ''; out.className = '';
  f.dataset.id = d ? d.id : '';
  if (d) {
    for (const k of ['titre', 'categorie', 'identifiant_materiel', 'poids_grammes', 'numero_suivi', 'numero_commande', 'reference_lot', 'statut']) if (f.elements[k]) f.elements[k].value = d[k] ?? '';
    if (d.transporteur && ![...f.elements.transporteur.options].some(o => o.value === d.transporteur)) f.elements.transporteur.append(h('option', { value: d.transporteur, text: d.transporteur }));
    f.elements.transporteur.value = d.transporteur || '';
    for (const k of Object.keys(LITIGE_PREUVES)) f.elements[k].checked = !!((d.checklist || {})[k] || {}).present;
  }
  majIdentLitige();
  $('lt-modal').showModal();
  f.elements.titre.focus();
}
$('lt-add').onclick = () => ouvrirLitige(null);
$('lt-close').onclick = $('lt-x').onclick = () => $('lt-modal').close();
$('lt-form').onsubmit = async e => {
  e.preventDefault();
  const f = e.target, out = f.querySelector('output'), d = Object.fromEntries(new FormData(f));
  const corps = { titre: d.titre, categorie: d.categorie, identifiant_materiel: d.identifiant_materiel, statut: d.statut, transporteur: d.transporteur || '', numero_suivi: d.numero_suivi || '', numero_commande: d.numero_commande || '', reference_lot: d.reference_lot || '', checklist: {} };
  if (String(d.poids_grammes || '').trim()) corps.poids_grammes = d.poids_grammes;
  for (const k of Object.keys(LITIGE_PREUVES)) corps.checklist[k] = f.elements[k].checked;
  if (f.dataset.id) corps.id = f.dataset.id;
  out.textContent = ''; out.className = '';
  try {
    const r = await api('api/litiges/enregistrer', corps);
    $('lt-modal').close();
    toast('Dossier « ' + r.titre + ' » enregistré · complétude ' + r.score_completude + ' / 100');
    if (S.view === 'alertes') chargerGarde().catch(() => {});
  } catch (err) { out.textContent = err.message; out.className = 'bad'; }
};

/* =====================================================================
   Vendeurs
   ===================================================================== */
const NIVEAUX = [['fiable', 'Fiable', 'var(--ok)', 'ok'], ['correct', 'Correct', 'var(--series-1)', 'accent'], ['prudent', 'Prudent', 'var(--warn)', 'warn'], ['suspect', 'Suspect', 'var(--bad)', 'bad']];
async function loadVendeurs() {
  const v = await api('api/systeme/vendeurs');
  const pn = v.par_niveau || {};
  $('vd-kpis').replaceChildren(
    tile('Vendeurs analysés', num(v.total), 'sur les ' + num(v.limite) + ' dernières annonces'),
    tile('Score moyen', v.total ? nf.format(v.score_moyen || 0) + ' / 100' : '—', 'plus haut = plus fiable'),
    tile('Achat auto bloqué', num(v.bloques_autocop), 'vendeurs à risque', { cls: v.bloques_autocop ? 'neg' : '' }),
    tile('Paiement hors Vinted', num(v.paiement_hors_vinted), 'signal d’arnaque', { cls: v.paiement_hors_vinted ? 'neg' : '' })
  );
  $('vd-legend').replaceChildren(...NIVEAUX.map(([k, lab, col]) => h('span', {}, h('i', { style: { background: col } }), lab + ' · ' + num(pn[k]))));
  $('vd-niveaux').hidden = !v.total;
  $('vd-bar').replaceChildren(C.stack(NIVEAUX.map(([k, lab, col]) => ({ value: pn[k] || 0, color: col, label: lab, tip: [{ label: 'Vendeurs', value: num(pn[k]) }] }))));
  const tb = $('vd-table').querySelector('tbody');
  const rows = v.recents || [];
  if (!rows.length) return emptyRow(tb, 5, 'Aucun vendeur analysé pour l’instant. Chaque annonce trouvée ajoute son vendeur ici.');
  const niv = Object.fromEntries(NIVEAUX.map(n => [n[0], n]));
  tb.replaceChildren(...rows.map(x => h('tr', {},
    h('td', { class: 'dim', text: x.vendeur || '—' }),
    h('td', { class: 'title', text: x.titre || '', title: x.titre || '' }),
    h('td', { class: 'num' }, h('b', { text: String(x.score ?? '—') })),
    h('td', {}, badge((niv[x.niveau] || [0, x.niveau || '—'])[1], (niv[x.niveau] || [0, 0, 0, 'neutral'])[3])),
    h('td', {}, x.bloquer_autocop ? badge('Achat auto bloqué', 'bad') : '', ' ', x.paiement_hors_vinted ? badge('Paiement hors Vinted', 'bad') : '', x.motif ? h('small', { class: 'muted', text: ' ' + x.motif }) : '')
  )));
}

/* =====================================================================
   Dialogues historiques : import, contrôle, arrêt
   ===================================================================== */
$('hist').onclick = () => { S.archive = !S.archive; S.before = 0; refresh(); };
$('next').onclick = () => { S.before = S.state.rows.at(-1).id; refresh(); };
$('close').onclick = () => $('dialog').close();
$('import-open').onclick = () => { $('in').querySelector('output').textContent = ''; $('import-dialog').showModal(); };
$('import-close').onclick = () => $('import-dialog').close();
$('notify').onclick = () => $('flux-notif').click();
$('stop').onclick = async () => {
  try {
    await api('stop', {});
    S.stopped = true;
    document.body.replaceChildren(h('div', { class: 'stopped' }, h('div', {}, icon('power'), el('h1', 'Arrêt demandé · Ferme les onglets Vinted ouverts.'), h('p', { class: 'muted', text: 'Le Searcher et le tableau local se ferment. Relance Lancer-Autobuy.bat pour redémarrer.' }))));
  } catch (e) { toast('Lance Urgence.bat pour arrêter les modules.'); }
};
$('demo').onclick = () => {
  if (S.view !== 'cockpit') go('cockpit');
  const f = $('in');
  f.elements.url.value = 'https://www.vinted.fr/items/123456789';
  f.elements.titre.value = 'DDR5 2x8 Go DIMM';
  f.elements.description.value = 'Kit testé et fonctionnel';
  f.elements.prix.value = '44';
  f.elements.disponible.checked = true;
  f.requestSubmit();
};
$('in').onsubmit = async e => {
  e.preventDefault();
  const out = e.target.querySelector('output');
  try {
    const x = await api('ajout', values(e.target));
    out.textContent = x.motif || 'Transmis au Searcher. Les doublons sont ignorés.';
    out.className = x.motif ? 'bad' : 'ok';
    if (!x.motif && $('import-dialog').open) setTimeout(() => $('import-dialog').close(), 900);
  } catch (err) { out.textContent = err.message; out.className = 'bad'; }
};
function calculVerify() {
  const f = $('verify'), p = euros(f.elements.prix.value), l = euros(f.elements.port.value), pr = euros(f.elements.protection.value);
  const box = $('verify-calc');
  if ([p, l, pr].some(v => v === null || isNaN(v))) { box.textContent = ''; return; }
  const somme = p + l + pr, plafond = (S.head ? S.head.budget : 0) / 100;
  box.replaceChildren('Somme calculée ', h('b', { text: eur(somme) }), ' · plafond livré ' + eur(plafond) + (somme > plafond ? ' · au-dessus du plafond' : ''));
}
$('verify').oninput = () => { const o = $('verify').querySelector('output'); o.textContent = ''; o.className = ''; calculVerify(); };
$('verify').onsubmit = async e => {
  e.preventDefault();
  const out = e.target.querySelector('output'), id = S.selected, d = values(e.target);
  try {
    const x = await api('controle', { ...d, id });
    if (id !== S.selected || JSON.stringify(d) !== JSON.stringify(values(e.target))) return;
    out.textContent = euro(x.total) + ' livré · ' + (!x.ok ? 'Budget dépassé.' : S.state.dry ? 'Simulation validée. Aucun achat.' : 'Dans le budget. Vérifie et confirme toi-même sur Vinted.');
    out.className = x.ok ? 'ok' : 'bad';
  } catch (err) { out.textContent = err.message; out.className = 'bad'; }
};
// Clic sur le fond d'un dialogue = fermeture (sauf palette gérée à part).
for (const d of document.querySelectorAll('dialog.modal')) {
  d.addEventListener('click', e => { if (e.target === d) d.close(); });
}

/* =====================================================================
   Thème, palette de commandes, raccourcis
   ===================================================================== */
function basculerTheme() {
  const n = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light';
  document.documentElement.dataset.theme = n;
  try { localStorage.setItem('crm-theme', n); } catch (e) { /* ignore */ }
  redrawAll();
}
$('theme').onclick = basculerTheme;

function commandes() {
  const cmds = [];
  navs().forEach(b => cmds.push({ groupe: 'Aller à', label: b.querySelector('span').textContent, icone: b.querySelector('use').getAttribute('href').slice(3), run: () => go(b.dataset.view), cle: b.dataset.key }));
  cmds.push(
    { groupe: 'Actions', label: 'Importer une annonce', icone: 'plus', run: () => { go('cockpit'); $('import-open').click(); } },
    { groupe: 'Actions', label: 'Ajouter un deal', icone: 'box', run: () => { go('stock'); ouvrirDeal(null); } },
    { groupe: 'Actions', label: S.archive ? 'Retour à la veille' : 'Historique de la veille', icone: 'history', run: () => { go('cockpit'); $('hist').click(); } },
    { groupe: 'Actions', label: 'Télécharger export.csv', icone: 'download', run: () => $('csv').click() },
    { groupe: 'Actions', label: 'Télécharger la déclaration CSV URSSAF', icone: 'receipt', run: () => $('fisc-csv').click() },
    { groupe: 'Actions', label: 'Enregistrer un colis', icone: 'box', run: () => { go('stock'); ouvrirColis(); } },
    { groupe: 'Actions', label: 'Enregistrer un dossier litige Vinted', icone: 'shield', run: () => { go('alertes'); ouvrirLitige(null); } },
    { groupe: 'Actions', label: 'Créer une sauvegarde', icone: 'shield', run: () => { go('alertes'); $('bk-creer').click(); } },
    { groupe: 'Actions', label: 'Entrée / sortie de pièce iPhone', icone: 'argus', run: () => { go('argus'); setTimeout(() => $('pc-quantite').focus(), 50); } },
    { groupe: 'Actions', label: 'Téléphones à réparer', icone: 'wrench', run: () => go('reparation') },
    { groupe: 'Actions', label: 'Fixer mes objectifs du mois', icone: 'trend', run: () => { go('croissance'); $('ob-edit').click(); } },
    { groupe: 'Actions', label: 'Contrôler un iPhone avant revente', icone: 'check', run: async () => { go('argus'); if (!DG.data) renderDiagnostics(await api('api/reparation/diagnostics').catch(() => null)); ouvrirDiagnostic(null); } },
    { groupe: 'Actions', label: 'Calendrier de publication', icone: 'studio', run: () => { go('revente'); setTimeout(() => $('calendrier').scrollIntoView({ block: 'start' }), 50); } },
    { groupe: 'Actions', label: 'Radar tendances & heures d’or', icone: 'trend', run: () => { go('croissance'); setTimeout(() => $('radar').scrollIntoView({ block: 'start' }), 50); } },
    { groupe: 'Actions', label: 'Pause d’urgence Autocop', icone: 'pause', run: () => $('pause-autocop').click() },
    { groupe: 'Actions', label: 'Reprendre les règles Autocop', icone: 'play', run: () => $('reprendre-autocop').click() },
    { groupe: 'Actions', label: 'Basculer le thème clair / sombre', icone: 'moon', run: basculerTheme },
    { groupe: 'Actions', label: 'Activer les notifications Edge', icone: 'bell', run: () => $('notify').click() }
  );
  if (S.dry && !$('demo').hidden) cmds.push({ groupe: 'Actions', label: 'Lancer un essai fictif', icone: 'play', run: () => $('demo').click() });
  return cmds;
}
let palSel = 0, palItems = [];
function renderPalette() {
  const q = sansAccent($('palette-q').value.trim());
  palItems = commandes().filter(c => !q || sansAccent(c.label + ' ' + c.groupe).includes(q));
  palSel = Math.min(palSel, Math.max(0, palItems.length - 1));
  const list = $('palette-list');
  list.replaceChildren();
  let groupe = '';
  palItems.forEach((c, i) => {
    if (c.groupe !== groupe) { groupe = c.groupe; list.append(h('div', { class: 'palette-group', text: groupe })); }
    list.append(h('button', { type: 'button', class: 'palette-item' + (i === palSel ? ' sel' : ''), role: 'option', 'aria-selected': i === palSel ? 'true' : 'false', on: { click: () => lancer(i), mousemove: () => { if (palSel !== i) { palSel = i; majSel(); } } } },
      icon(c.icone), h('span', { text: c.label }), c.cle ? h('kbd', { text: c.cle }) : ''));
  });
  if (!palItems.length) list.append(empty('Aucun résultat.'));
}
function majSel() {
  document.querySelectorAll('.palette-item').forEach((b, i) => { b.classList.toggle('sel', i === palSel); b.setAttribute('aria-selected', i === palSel); if (i === palSel) b.scrollIntoView({ block: 'nearest' }); });
}
function lancer(i) { const c = palItems[i]; if (!c) return; $('palette').close(); c.run(); }
function ouvrirPalette() {
  const p = $('palette');
  if (p.open) { p.close(); return; }
  $('palette-q').value = ''; palSel = 0; renderPalette(); p.showModal(); $('palette-q').focus();
}
$('palette-open').onclick = ouvrirPalette;
$('palette-q').oninput = () => { palSel = 0; renderPalette(); };
$('palette-q').onkeydown = e => {
  if (e.key === 'ArrowDown') { e.preventDefault(); palSel = Math.min(palItems.length - 1, palSel + 1); majSel(); }
  else if (e.key === 'ArrowUp') { e.preventDefault(); palSel = Math.max(0, palSel - 1); majSel(); }
  else if (e.key === 'Enter') { e.preventDefault(); lancer(palSel); }
};
$('palette').addEventListener('click', e => { if (e.target === $('palette')) $('palette').close(); });
document.addEventListener('keydown', e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); ouvrirPalette(); return; }
  const t = e.target, saisie = t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName));
  if (saisie || e.ctrlKey || e.metaKey || e.altKey || document.querySelector('dialog[open]')) return;
  if (e.key === '/') { e.preventDefault(); ouvrirPalette(); return; }
  const b = document.querySelector('button.nav[data-key="' + e.key + '"]');
  if (b) { e.preventDefault(); go(b.dataset.view); }
});

/* Tests GitHub de master (/api/systeme/ci) : le serveur les lit en fond et répond tout de suite. */
const CI = { vert: ['verts', 'ok'], rouge: ['rouges', 'bad'], inconnu: ['inconnus', 'neutral'] };
async function chargerCi() {
  if (S.stopped) return;
  const c = await api('api/systeme/ci').catch(() => null);
  if (!c || S.stopped) return;
  S.ci = c;
  $('ci-rouge').hidden = c.etat !== 'rouge';
  if (c.etat !== 'rouge') return;
  const d = new Date(c.date);
  const texte = 'Les tests de la version en ligne (master) sont rouges'
    + (isNaN(d) ? '' : ' depuis le ' + d.toLocaleString('fr-FR', { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' }))
    + '. Ne mets pas le bot à jour pour le moment.' + (c.en_cours ? ' Nouvelle vérification en cours.' : '');
  if ($('ci-texte').dataset.vu === texte + c.url) return;  // le lien garde le focus
  $('ci-texte').dataset.vu = texte + c.url;
  $('ci-texte').replaceChildren(texte + ' ', c.url ? h('a', { href: c.url, target: '_blank', rel: 'noopener noreferrer', text: 'Voir sur GitHub' }) : '');
}

/* =====================================================================
   Boucles
   ===================================================================== */
const REDRAW_VUE = { activity: 'cockpit', marges: 'stock', marges_mois: 'marges', croissance: 'croissance', checkouts: 'checkouts' };
function redrawAll() { if (S.stopped) return; for (const k in S.redraw) { try { if (S.view === REDRAW_VUE[k]) S.redraw[k](); } catch (e) { /* ignore */ } } }
let resizeTimer = 0;
window.addEventListener('resize', () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(redrawAll, 150); });
setInterval(() => {
  const s = $('sync');
  if (S.stopped || !s) return;
  if (!S.lastOk) { s.textContent = ''; return; }
  const d = (Date.now() - S.lastOk) / 1000;
  s.textContent = d < 2 ? 'Synchro live' : 'Synchro il y a ' + Math.round(d) + ' s';
}, 1000);
$('env-port').textContent = location.port || '80';

// Squelette KPI le temps du premier chargement.
$('kpis').replaceChildren(...['Annonces scannées', 'Achetés', 'Budget restant', 'Latence détection', 'Capital investi', 'P&L réalisé', 'ROI'].map(k => { const t = tile(k, '—', ' '); t.classList.add('skeleton'); return t; }));

const depart = (location.hash || '').slice(1);
if (depart && $('view-' + depart)) go(depart, { silent: true }); else loadView(true);
refresh();
setInterval(refresh, 600);
chargerCi();
setInterval(chargerCi, 15000);

/* =====================================================================
   Flux live optimisé (delta 1 s) + AUTOBUY + Réglages parité Discord
   ===================================================================== */
const FLUX = {
  niche: 'iphone',
  plateforme: 'toutes',
  admissibles: false,
  dernierId: 0,
  items: [],
  vu: new Set(),
  enCours: false,
  initialise: false,
};

function urlPhotoValide(u) {
  const s = String(u || '').trim();
  if (!s) return '';
  try {
    const p = new URL(s);
    if (p.protocol !== 'https:') return '';
    return p.href;
  } catch (e) {
    return '';
  }
}

function formaterEurosFloat(v) {
  if (v === null || v === undefined || !isFinite(Number(v))) return '—';
  return Number(v).toFixed(2).replace('.', ',') + ' €';
}

function formaterCentimes(cts) {
  if (cts === null || cts === undefined || !isFinite(Number(cts))) return '—';
  const n = Math.trunc(Number(cts));
  const abs = Math.abs(n);
  return (n < 0 ? '-' : '') + Math.floor(abs / 100) + ',' + String(abs % 100).padStart(2, '0') + ' €';
}

function ligneDiagnosticReparation(a) {
  const d = a && a.diagnostic_reparation && typeof a.diagnostic_reparation === 'object' ? a.diagnostic_reparation : a;
  if (!d || (d.exclu_reparation === undefined && d.est_pepite_reparation === undefined)) return null;
  if (d.exclu_reparation) {
    const raisons = Array.isArray(d.raisons_exclusion_libelles) && d.raisons_exclusion_libelles.length ? ' : ' + d.raisons_exclusion_libelles.join(', ') : '';
    return h('div', { class: 'flux-defauts flux-reparation exclu', text: 'Exclu réparation' + raisons });
  }
  const pannes = Array.isArray(d.pannes_libelles) && d.pannes_libelles.length ? d.pannes_libelles.join(', ') : 'aucune panne détectée';
  // Marge et prix max déjà affichés par le moteur de rentabilité : ne pas en donner une seconde version.
  if (Number.isFinite(a.reparation_estimee_eur)) return h('div', { class: 'flux-defauts flux-reparation', text: 'Pannes : ' + pannes + ' · réparation estimée ' + formaterEurosFloat(a.reparation_estimee_eur) });
  return h('div', { class: 'flux-defauts flux-reparation', text: 'Pannes : ' + pannes + ' · pièces estimées ' + formaterCentimes(d.cout_pieces_estime_cts) + ' · tout compris ' + formaterCentimes(d.cout_total_estime_cts) + ' · marge nette estimée ' + formaterCentimes(d.marge_nette_estimee_cts) });
}


function verdictFlux(a) {
  if (!a || a.niche !== 'iphone') return null;
  const v = a.verdict && typeof a.verdict === 'object' ? a.verdict : null;
  let code = v ? v.code : '';
  let libelle = v ? v.libelle : '';
  let raison = v ? (v.raison || '') : '';
  if (!libelle) {
    const st = String(a.statut_rentabilite || '');
    if (a.pepite) { code = 'pepite'; libelle = 'Pépite'; }
    else if (a.suspect) { code = 'suspect'; libelle = 'Suspect'; }
    else if (st === 'confirmee') { code = 'bonne'; libelle = 'Bonne affaire'; }
    else if (st === 'rejet') { code = 'rejet'; libelle = 'Rejeté'; }
    else { code = 'revue'; libelle = 'Revue'; }
    raison = a.motif || a.raison_rejet || '';
  }
  const box = h('div', { class: 'flux-verdict flux-verdict-' + code });
  box.append(h('strong', { text: libelle }));
  if (raison) box.append(h('span', { text: ' · ' + raison }));
  return box;
}

function plateformeAnnonce(a) {
  if (!a || typeof a !== 'object') return 'vinted';
  const p = String(a.plateforme || '').trim().toLowerCase();
  if (p === 'leboncoin') return 'leboncoin';
  if (p === 'vinted') return 'vinted';
  if (String(a.source_collecte || '').trim().toLowerCase() === 'chatgpt_lbc') return 'leboncoin';
  try {
    const hote = new URL(String(a.url || '')).hostname.toLowerCase();
    if (hote === 'leboncoin.fr' || hote.endsWith('.leboncoin.fr')) return 'leboncoin';
  } catch {}
  return 'vinted';
}

// Mêmes badges partout : Leboncoin s'achète toujours à la main.
function badgesPlateforme(a) {
  const lbc = plateformeAnnonce(a) === 'leboncoin';
  const liste = [badge(lbc ? 'Leboncoin · Manuel' : 'Vinted', lbc ? 'warn' : 'neutral')];
  if (a && a.source_collecte === 'chatgpt_lbc') liste.push(badge('ChatGPT × LBC', 'info'));
  return liste;
}

// Fenêtre de confirmation de l'AUTOBUY : article, prix et mode relu à l'instant. Renvoie true si confirmé.
function confirmerAchat(a, reglages) {
  const reel = reglages.dry_run !== true;
  const annuler = h('button', { type: 'button', class: 'btn', text: 'Annuler' });
  const valider = h('button', { type: 'button', class: 'btn ' + (reel ? 'danger' : 'primary'), id: 'achat-valider',
    text: reel ? 'Confirmer l’achat réel' : 'Lancer la simulation' });
  const d = h('dialog', { id: 'achat-modal', class: 'modal', 'aria-labelledby': 'achat-titre' },
    h('div', { class: 'modal-head' }, h('h2', { id: 'achat-titre', text: reel ? 'Acheter cette annonce ?' : 'Simuler cet achat ?' }),
      h('span', { class: 'badge ' + (reel ? 'bad' : 'info'), text: reel ? 'Mode réel' : 'Simulation' })),
    h('div', { class: 'modal-body' },
      h('strong', { text: a.titre || 'Annonce Vinted' }),
      dl([['Prix de l’article', formaterEurosFloat(a.prix)],
        ['Livraison', a.frais_port > 0 ? formaterEurosFloat(a.frais_port) : 'inconnue'],
        ['Plafond livré', formaterEurosFloat(reglages.plafond_livre_euros)]]),
      h('p', { class: 'muted', text: reel
        ? 'Un vrai paiement peut partir, frais Vinted compris, dans la limite du plafond livré. Un captcha ou un 3D Secure met l’achat en pause et t’alerte.'
        : 'Aucun achat ne part. Le CRM vérifie seulement la demande.' })),
    h('div', { class: 'modal-foot' }, annuler, valider));
  return new Promise(ok => {
    let confirme = false;
    annuler.onclick = () => d.close();
    valider.onclick = () => { confirme = true; d.close(); };
    d.addEventListener('click', e => { if (e.target === d) d.close(); });
    d.addEventListener('close', () => { d.remove(); ok(confirme); }, { once: true });
    document.body.append(d);
    d.showModal();
    annuler.focus(); // Entrée par réflexe ne doit rien acheter
  });
}

// L'avis arrive quelques minutes après l'annonce : la carte déjà affichée est complétée.
function remplirAvisFlux(zone, a) {
  const r = (FLUX.avis || {})[a.url];
  if (!r || zone.dataset.ts === String(r.ts)) return;
  zone.dataset.ts = String(r.ts);
  zone.replaceChildren(avisClaude(r));
}
function creerCarteFlux(a, estNouveau) {
  const card = h('article', { class: 'flux-card' + (estNouveau ? ' is-new' : ''), 'data-id': String(a.id) });

  const media = h('div', { class: 'flux-media' });
  const photoUrl = urlPhotoValide(a.photo);
  if (photoUrl) {
    const img = h('img', { alt: a.titre || 'Annonce sans titre', loading: 'lazy' });
    img.src = photoUrl;
    img.onerror = () => {
      img.remove();
      media.append(h('div', { class: 'flux-media-fallback', text: a.niche === 'iphone' ? 'Téléphone sans aperçu' : 'Annonce sans aperçu' }));
    };
    media.append(img);
  } else {
    media.append(h('div', { class: 'flux-media-fallback', text: a.niche === 'iphone' ? 'Téléphone sans aperçu' : 'Annonce sans aperçu' }));
  }

  const badgesTop = h('div', { class: 'flux-badges-top' });
  badgesTop.append(h('span', { class: 'badge ' + (a.niche === 'iphone' ? 'info' : 'neutral'), text: a.niche === 'iphone' ? 'iPhone' : a.niche === 'ddr4' ? 'DDR4' : 'DDR5' }));
  if (a.niche === 'iphone' && a.exclu_reparation) {
    // À la place de « Admissible » ou du score : un iPhone exclu n'est jamais une bonne affaire.
    badgesTop.append(h('span', { class: 'badge bad', text: 'Exclu' }));
  } else if (a.score_affaire) {
    const cls = a.score_affaire === 'EXCELLENTE' ? 'ok' : (a.score_affaire === 'BONNE' ? 'info' : 'neutral');
    badgesTop.append(h('span', { class: 'badge ' + cls, text: a.score_affaire }));
  } else {
    badgesTop.append(h('span', { class: 'badge ' + (a.admissible ? 'ok' : 'bad'), text: a.admissible ? 'Admissible' : 'Écartée' }));
  }
  badgesTop.append(...badgesPlateforme(a));
  media.append(badgesTop);

  const body = h('div', { class: 'flux-body' });
  const verdict = verdictFlux(a);
  if (verdict) body.append(verdict);
  body.append(h('h3', { class: 'flux-title', text: a.titre || 'Annonce sans titre' }));
  const description = String(a.description || '').trim();
  body.append(h('p', { class: 'flux-description', text: description || 'Description indisponible' }));

  const sub = h('div', { class: 'flux-sub' });
  if (a.modele) sub.append(h('span', { text: a.modele }));
  if (a.localisation) sub.append(h('span', { text: '· ' + a.localisation }));
  if (a.detecte_a) sub.append(h('span', { text: '· ' + a.detecte_a }));
  if (a.vendeur_note !== null && a.vendeur_note !== undefined) {
    const avisTxt = a.vendeur_avis !== null && a.vendeur_avis !== undefined ? ' (' + a.vendeur_avis + ' avis)' : '';
    sub.append(h('span', { text: '· ★ ' + Number(a.vendeur_note).toFixed(1) + avisTxt }));
  }
  body.append(sub);

  const priceRow = h('div', { class: 'flux-price-row' });
  priceRow.append(h('span', { class: 'flux-price', text: formaterEurosFloat(a.prix) }));
  if (a.frais_port > 0) {
    priceRow.append(h('span', { class: 'muted', text: 'Livré ' + formaterEurosFloat(a.prix_total) }));
  }
  body.append(priceRow);

  const metrics = h('div', { class: 'flux-metrics' });
  if (a.prix_max_a_payer_eur !== null && a.prix_max_a_payer_eur !== undefined) {
    metrics.append(h('span', { class: 'badge neutral', text: 'Prix max : ' + formaterEurosFloat(a.prix_max_a_payer_eur) }));
  }
  if (a.marge_estimee_eur !== null && a.marge_estimee_eur !== undefined) {
    const mCls = Number(a.marge_estimee_eur) > 0 ? 'ok' : 'bad';
    const signe = Number(a.marge_estimee_eur) > 0 ? '+' : '';
    metrics.append(h('span', { class: 'badge ' + mCls, text: 'Marge ' + signe + formaterEurosFloat(a.marge_estimee_eur) }));
  }
  if (a.donneur_pieces) {
    metrics.append(h('span', { class: 'badge info', text: 'Donneur pièces' }));
  }
  const cash = a.tresorerie;
  if (cash && cash.budget_prochain_achat_cts !== undefined && cash.budget_prochain_achat_cts !== null) {
    metrics.append(cash.financable
      ? h('span', { class: 'badge ok', text: 'Finançable cash libre (budget ' + formaterCentimes(cash.budget_prochain_achat_cts) + ')' })
      : h('span', { class: 'badge warn', text: 'Dépasse ton cash libre (manque ' + formaterCentimes(cash.manque_cts || 0) + ')' }));
  }
  if (a.niche === 'iphone' && a.est_pepite_reparation && !a.achat_manuel) {
    badgesTop.append(h('span', { class: 'badge ok', text: 'Pépite réparation' }));
  }
  if (metrics.childNodes.length) body.append(metrics);

  const avis = h('div', { class: 'flux-avis' });
  remplirAvisFlux(avis, a);
  body.append(avis);

  const diagReparation = a.niche === 'iphone' && !a.achat_manuel ? ligneDiagnosticReparation(a) : null;
  if (diagReparation) {
    body.append(diagReparation);
  } else if (Array.isArray(a.defauts) && a.defauts.length) {
    body.append(h('div', { class: 'flux-defauts', text: 'Pannes : ' + a.defauts.join(', ') }));
  }
  if (!verdict && !a.admissible && a.raison_rejet) { // sinon le verdict le dit déjà
    body.append(h('div', { class: 'flux-rejet', text: a.raison_rejet }));
  }

  const actions = h('div', { class: 'flux-actions' });
  const resOut = h('div', { class: 'flux-autobuy-res' });
  const lienVinted = urlVinted(a.url), lienLeboncoin = urlLeboncoin(a.url);

  if (lienVinted) {
    const nomBouton = S.dry === false ? 'AUTOBUY' : 'AUTOBUY · simulation';
    const btnBuy = h('button', { type: 'button', class: 'btn primary sm', text: nomBouton });
    const dire = (cls, texte) => resOut.replaceChildren(h('span', { class: 'badge ' + cls, text: texte }));
    btnBuy.onclick = async () => {
      btnBuy.disabled = true;
      resOut.replaceChildren();
      let envoye = false;
      try {
        const reglages = await api('api/crm/reglages');
        if (!await confirmerAchat(a, reglages)) { btnBuy.disabled = false; btnBuy.focus(); return; }
        btnBuy.textContent = 'Envoi…';
        envoye = true;
        const rep = await api('api/crm/autobuy', {
          id: a.id,
          url: lienVinted,
          titre: a.titre,
          prix: a.prix,
          niche: a.niche,
          confirme: true,
          mode_confirme: reglages.dry_run === true ? 'simulation' : 'reel',
        }, 'POST', 20000);
        const simule = rep.mode === 'simulation';
        dire(simule ? 'info' : 'ok', rep.message || 'Demande transmise');
        btnBuy.textContent = simule ? 'Simulé, aucun achat' : 'Demande transmise';
      } catch (err) {
        btnBuy.textContent = nomBouton;
        // Sans réponse, la demande est peut-être partie : pas de deuxième clic possible.
        if (envoye && !err.status) { dire('warn', 'Pas de réponse du CRM. Vérifie l’onglet Checkouts avant de recommencer.'); return; }
        dire('bad', err.message || 'Refusé');
        btnBuy.disabled = false;
      }
    };
    // Le moteur refuse une annonce écartée : pas de bouton d'achat, le lien reste.
    if (!a.raison_rejet && !a.exclu_reparation && !a.achat_manuel) actions.append(btnBuy);

    const ext = h('a', { class: 'btn ghost sm', text: 'Vinted', title: 'Ouvrir sur Vinted' });
    ext.href = lienVinted;
    ext.target = '_blank';
    ext.rel = 'noopener noreferrer';
    actions.append(ext);
  } else if (lienLeboncoin) {
    // Jamais d'AUTOBUY hors Vinted : lien seul, achat à la main.
    const ext = h('a', { class: 'btn sm', text: 'Leboncoin', title: 'Ouvrir sur Leboncoin · achat manuel' });
    ext.href = lienLeboncoin;
    ext.target = '_blank';
    ext.rel = 'noopener noreferrer';
    actions.append(ext);
  }
  if (a.niche === 'iphone' || a.niche === 'ddr4' || a.niche === 'ddr5') actions.append(boutonNegocier(demandeNegoFlux(a), { ghost: true }));
  actions.append(resOut);
  body.append(actions);

  card.append(media, body);
  return card;
}

function majCompteurFlux() {
  const el = $('flux-compteur');
  if (!el) return;
  const n = FLUX.items.length;
  el.textContent = n ? n + ' annonce' + (n > 1 ? 's' : '') : '';
}

function messageFluxVide() {
  const quoi = { iphone: 'Aucun iPhone', ddr5: 'Aucune barrette DDR5', ddr4: 'Aucune barrette DDR4' }[FLUX.niche] || 'Aucune annonce';
  const ou = { vinted: ' sur Vinted', leboncoin: ' sur Leboncoin' }[FLUX.plateforme] || '';
  return quoi + (FLUX.admissibles ? ' admissible' : '') + ou + ' pour le moment. '
    + (FLUX.plateforme === 'leboncoin' ? 'Tu peux importer une recherche ChatGPT dans le bloc Leboncoin.' : 'Les nouvelles annonces s’affichent ici toutes seules.');
}

function afficherFluxComplet() {
  const box = $('flux-live-cards');
  if (!box) return;
  box.removeAttribute('aria-busy');
  box.replaceChildren(...(FLUX.items.length ? FLUX.items.map(a => creerCarteFlux(a, false)) : [empty(messageFluxVide())]));
  majCompteurFlux();
}

// Tant que la réponse du nouveau filtre n'est pas là, on n'affiche plus les cartes de l'ancien.
function attendreFlux(texte) {
  const box = $('flux-live-cards');
  box.setAttribute('aria-busy', 'true');
  box.replaceChildren(empty(texte));
  $('flux-compteur').textContent = '';
}

let contexteSon;
function alerterFlux(lignes) {
  const titre = lignes.length === 1 ? lignes[0].titre : lignes.length + ' nouvelles annonces';
  if ($('flux-notif').checked && window.Notification?.permission === 'granted') {
    try { new Notification('Flux CRM', { body: titre, tag: 'flux-crm' }); }
    catch { $('flux-notif').checked = false; toast('Notifications indisponibles'); }
  }
  if ($('flux-son').checked && contexteSon?.state === 'running') {
    const onde = contexteSon.createOscillator(), gain = contexteSon.createGain();
    gain.gain.value = 0.05;
    gain.gain.exponentialRampToValueAtTime(0.001, contexteSon.currentTime + 0.16);
    onde.connect(gain).connect(contexteSon.destination);
    onde.start();
    onde.stop(contexteSon.currentTime + 0.17);
  }
}

function afficherDelta(data, reinitialiser) {
    const lat = $('flux-latence');
    if (lat) {
      const txt = data.mode_pause ? 'Flux en pause' : (FLUX.source ? 'Direct SSE' : 'Secours · 1 s');
      if (lat.textContent !== txt) lat.textContent = txt;
      const cls = data.mode_pause ? 'badge warn' : 'badge info';
      if (lat.className !== cls) lat.className = cls;
    }

    if (data.avis_claude) {
      FLUX.avis = data.avis_claude;
      for (const a of FLUX.items) {
        const zone = document.querySelector(`#flux-live-cards [data-id="${Number(a.id)}"] .flux-avis`);
        if (zone) remplirAvisFlux(zone, a);
      }
    }

    if (typeof data.dernier_id === 'number' && data.dernier_id > FLUX.dernierId) {
      FLUX.dernierId = data.dernier_id;
    }
    const recues = Array.isArray(data.annonces) ? data.annonces : [];
    if (reinitialiser || !FLUX.initialise) {
      FLUX.initialise = true;
      FLUX.items = recues.slice(0, 60);
      FLUX.vu = new Set(FLUX.items.map(x => x.id));
      afficherFluxComplet();
      return;
    }
    const nouvelles = recues.filter(x => !FLUX.vu.has(x.id));
    if (!nouvelles.length) return; // Zéro mutation DOM si rien de neuf !

    if (!data.mode_pause) alerterFlux(nouvelles);
    const box = $('flux-live-cards');
    if (!box) return;
    if (!FLUX.items.length) box.replaceChildren();
    // Prépendre uniquement les nouvelles cartes (ordre chronologique inversé)
    for (let i = nouvelles.length - 1; i >= 0; i--) {
      const item = nouvelles[i];
      FLUX.vu.add(item.id);
      FLUX.items.unshift(item);
      box.prepend(creerCarteFlux(item, true));
    }
    while (FLUX.items.length > 60) {
      const old = FLUX.items.pop();
      if (old) FLUX.vu.delete(old.id);
      if (box.lastElementChild) box.lastElementChild.remove();
    }
    majCompteurFlux();
}

function fermerFlux() {
  FLUX.source?.close();
  FLUX.source = null;
  if (FLUX.poll) { clearInterval(FLUX.poll); FLUX.poll = null; }
  FLUX.generation = (FLUX.generation || 0) + 1;
  FLUX.enCours = false;
}

function filtresFlux() {
  return '?' + new URLSearchParams({ depuis_id: FLUX.dernierId, niche: FLUX.niche, plateforme: FLUX.plateforme,
    limit: 40, admissibles: FLUX.admissibles ? 1 : 0 });
}

async function chargerFluxDelta(reinitialiser) {
  if (reinitialiser) {
    fermerFlux();
    FLUX.initialise = false;
    FLUX.dernierId = 0;
    FLUX.reprise = 0;
    attendreFlux('Chargement des annonces…');
  }
  if (S.stopped || S.view !== 'cockpit') {
    if (FLUX.source || FLUX.enCours) fermerFlux();
    return;
  }
  if (FLUX.source) {
    // SSE peut rester ouvert sans pousser : un sondage léger rattrape les nouvelles cartes.
    if (!FLUX.poll) {
      FLUX.poll = setInterval(() => {
        if (S.stopped || S.view !== 'cockpit') return;
        const generation = FLUX.generation;
        api('api/flux/annonces' + filtresFlux()).then(data => {
          // Une réponse demandée avant un changement de filtre ne doit pas s'afficher sous le nouveau.
          if (generation === FLUX.generation && data && data.ok && !S.stopped && S.view === 'cockpit') afficherDelta(data, false);
        }).catch(() => {});
      }, 4000);
    }
    return;
  }
  if (FLUX.enCours) return;
  const generation = FLUX.generation;
  const qs = filtresFlux();
  if (window.EventSource && Date.now() >= (FLUX.reprise || 0)) {
    const source = FLUX.source = new EventSource('api/flux/direct' + qs);
    source.onmessage = e => {
      if (source === FLUX.source && !S.stopped && S.view === 'cockpit')
        afficherDelta(JSON.parse(e.data), false);
    };
    source.onerror = () => {
      if (source !== FLUX.source) return;
      fermerFlux();
      FLUX.reprise = Date.now() + 15000;
      chargerFluxDelta(false);
    };
    return;
  }
  FLUX.enCours = true;
  try {
    const data = await api('api/flux/annonces' + qs);
    if (generation === FLUX.generation && !S.stopped && S.view === 'cockpit' && data?.ok)
      afficherDelta(data, false);
  } catch {
    if (generation === FLUX.generation) {
      $('flux-latence').textContent = 'Reconnexion…';
      if (!FLUX.initialise) attendreFlux('Annonces indisponibles pour le moment. Nouvel essai automatique.');
    }
  } finally {
    if (generation === FLUX.generation) FLUX.enCours = false;
  }
}

/** Réglages affichés, tels que le serveur les attend. */
function lireReglagesCrm() {
  return {
    dry_run: $('reg-dry-run').value === 'true',
    source_annonces: $('reg-source').value,
    plafond_euros: Number($('reg-plafond').value),
    max_autocops_par_jour: Number($('reg-max-autocops').value),
    format_ram: $('reg-format-ram').value,
    niches_actives: ['iphone', 'ddr4', 'ddr5'].filter(n => $('reg-niche-' + n).checked),
    alerte_etat_a_demander: $('reg-alerte-etat').checked,
    autocop: $('reg-autocop').checked,
    pause: $('reg-pause').checked,
  };
}
let reglagesConnus = null;
/** Seuls les champs modifiés partent : renvoyer « Autocop » inchangé reposerait la pause d’urgence. */
function reglagesModifies() {
  if (!reglagesConnus) return {};
  const lus = lireReglagesCrm();
  return {
    ...Object.fromEntries(Object.entries(lus).filter(([k, v]) => JSON.stringify(v) !== JSON.stringify(reglagesConnus[k]))),
    ...(window.ReglagesExtra ? window.ReglagesExtra.changements() : {}),
  };
}

async function chargerReglagesCrm(recu) {
  if (S.stopped) return;
  try {
    const r = recu || await api('api/crm/reglages');
    if (!r || !r.ok) return;
    $('reg-dry-run').value = r.dry_run ? 'true' : 'false';
    $('reg-source').value = r.source_annonces || 'dossier';
    $('reg-plafond').value = String(r.plafond_livre_euros ?? r.plafond_euros ?? 50);
    $('reg-limites').textContent = `AutoCop DDR5 Vinted · budget du jour : ${eurFmt.format(r.budget_jour)}. La limite la plus basse entre la règle et le plafond livré s’applique.`;
    $('reg-max-autocops').value = String(r.max_autocops_par_jour ?? 2);
    $('reg-format-ram').value = r.format_ram || 'tous';
    const niches = Array.isArray(r.niches_actives) ? r.niches_actives : ['ddr5'];
    $('reg-niche-iphone').checked = niches.includes('iphone');
    $('reg-niche-ddr4').checked = niches.includes('ddr4');
    $('reg-niche-ddr5').checked = niches.includes('ddr5');
    $('reg-alerte-etat').checked = r.alerte_etat_a_demander !== false;
    $('reg-autocop').checked = !!r.autocop;
    $('reg-pause').checked = !!r.pause;
    reglagesConnus = lireReglagesCrm();
    if (window.ReglagesExtra) window.ReglagesExtra.remplir(r);
    const badge = $('reg-etat-badge');
    if (badge) {
      badge.textContent = r.pause ? 'En pause' : (r.dry_run ? 'Simulation' : 'Mode réel');
      badge.className = 'badge ' + (r.pause ? 'warn' : (r.dry_run ? 'info' : 'ok'));
    }
  } catch (e) { /* ignore */ }
}

function initAlertesFlux() {
  $('flux-son').onchange = async function () {
    if (!this.checked) return;
    try {
      contexteSon ??= new AudioContext();
      await contexteSon.resume();
    } catch { this.checked = false; toast('Son indisponible'); }
  };
  $('flux-notif').onchange = async function () {
    // Une préférence explicite remplace les anciennes alertes globales du tableau.
    FLUX.alertesReglees = true;
    if (!this.checked) { toast('Notifications désactivées'); return; }
    try {
      if (await Notification.requestPermission() === 'granted') {
        if (this.checked) toast('Notifications du flux activées');
        return;
      }
    } catch {}
    this.checked = false;
    toast('Notifications non autorisées');
  };
  window.addEventListener('pagehide', fermerFlux);
}

function initValidationLeboncoin() {
  const bouton = $('lbc-valider');
  if (!bouton) return;
  let minuterie, version = 0;
  async function actualiser(lancer = false) {
    clearTimeout(minuterie);
    const requete = ++version;
    if (lancer) bouton.disabled = true;
    try {
      const etat = lancer
        ? await api('api/leboncoin/validation', {})
        : await api('api/leboncoin/etat');
      if (requete !== version) return;
      if (!lancer) {
        $('lbc-etat').textContent = 'Leboncoin · ' + etat.statut;
        const date = etat.derniere_validation_ts;
        $('lbc-date').textContent = 'Dernière validation · ' +
          (date ? new Date(date * 1000).toLocaleString('fr-FR') : 'aucune enregistrée');
      }
      bouton.disabled = etat.validation_en_cours;
      $('lbc-message').textContent = etat.validation_en_cours
        ? 'Terminez la validation dans Edge.'
        : etat.code_validation ? 'Validation non confirmée. Réessayez.' : '';
    } catch (e) {
      if (requete !== version) return;
      bouton.disabled = false;
      if (!lancer) $('lbc-etat').textContent = 'État Leboncoin indisponible';
      $('lbc-message').textContent = '';
      if (lancer) toast(e.message);
    }
    minuterie = setTimeout(() => actualiser(), bouton.disabled ? 2000 : 15000);
  }
  bouton.onclick = () => actualiser(true);
  actualiser();
}

function initFluxEtReglages() {
  initValidationLeboncoin();
  const groupeFiltres = (id, cle) => {
    const boutons = [...$(id).querySelectorAll('.flux-pill')];
    boutons.forEach(btn => btn.addEventListener('click', () => {
      FLUX[cle] = btn.dataset[cle];
      boutons.forEach(b => { b.classList.toggle('on', b === btn); b.setAttribute('aria-pressed', String(b === btn)); });
      chargerFluxDelta(true);
    }));
  };
  groupeFiltres('flux-filtres', 'niche');
  groupeFiltres('flux-plateformes', 'plateforme');
  const adm = $('flux-f-admissibles');
  if (adm) {
    adm.onchange = () => {
      FLUX.admissibles = !!adm.checked;
      FLUX.dernierId = 0;
      chargerFluxDelta(true);
    };
  }
  const form = $('crm-reglages-form');
  if (form) {
    let confirmation = '';
    form.onsubmit = async (ev) => {
      ev.preventDefault();
      const msg = $('reg-msg');
      const saveBtn = $('reg-save');
      const refus = texte => { msg.textContent = texte; msg.className = 'reg-msg bad'; };
      if (!reglagesConnus) { refus('Réglages pas encore lus. Nouvelle lecture, réessaie.'); chargerReglagesCrm(); return; }
      if (!lireReglagesCrm().niches_actives.length) { refus('Sélectionne au moins une niche.'); return; }
      const modifs = reglagesModifies();
      if (!Object.keys(modifs).length) { msg.textContent = 'Aucun changement à enregistrer'; msg.className = 'reg-msg'; return; }
      // Ce qui permet de dépenser se confirme par un deuxième clic, sans rien changer entre-temps.
      const sensible = modifs.dry_run === false ? 'Paiement réel' : modifs.pilote_arme === true ? 'Pilote armé' : '';
      if (sensible && confirmation !== JSON.stringify(modifs)) {
        confirmation = JSON.stringify(modifs);
        refus(sensible + ' : enregistre une deuxième fois pour confirmer.');
        return;
      }
      confirmation = '';
      saveBtn.disabled = true;
      msg.textContent = 'Enregistrement…';
      msg.className = 'reg-msg';
      const etaitArme = !!(window.ReglagesExtra && window.ReglagesExtra.arme());
      try {
        const rep = await api('api/crm/reglages', modifs, 'POST', 20000);
        msg.textContent = etaitArme && !rep.pilote_arme ? 'Enregistré · Pilote désarmé, réarme-le pour confirmer le budget'
          : rep.pause ? 'Enregistré · Bot en pause' : 'Réglages enregistrés';
        msg.className = 'reg-msg ok';
        chargerReglagesCrm(rep); // déjà à jour : une relecture écraserait une saisie en cours
        chargerFluxDelta(true);
      } catch (err) {
        msg.textContent = err.message || 'Erreur lors de l’enregistrement';
        msg.className = 'reg-msg bad';
      } finally {
        saveBtn.disabled = false;
      }
    };
  }
  chargerReglagesCrm();
  chargerFluxDelta(true);
  setInterval(() => chargerFluxDelta(false), 1000);
}


/* =====================================================================
   Assistant de négociation (Boucle nuit 3) : préparation locale, copie
   1 clic et suivi local. Aucun message n'est envoyé automatiquement.
   ===================================================================== */
const NEGO = { demande: null, plan: null };
const NEGO_TONES = { deja_pepite: 'ok', negociable: 'accent', trop_cher: 'warn', a_eviter: 'bad' };
// Panne de l'onglet Réparation → panne connue de la négociation.
const NEGO_PANNES = { ecran_casse: 'ecran', batterie_faible: 'batterie', dos_casse: 'vitre_arriere', connecteur_charge: 'connecteur_charge', camera_hs: 'camera', face_id_hs: 'face_id' };

function negoDialogue() {
  let d = $('nego-modal');
  if (d) return d;
  d = h('dialog', { id: 'nego-modal', class: 'modal nego-modal', 'aria-labelledby': 'nego-titre' },
    h('div', { class: 'modal-head' },
      h('div', {}, h('h2', { id: 'nego-titre', text: 'Négocier' }), h('p', { class: 'muted', id: 'nego-sous-titre' })),
      h('button', { type: 'button', class: 'btn ghost icon-only', id: 'nego-x', 'aria-label': 'Fermer', text: '✕', on: { click: () => d.close() } })),
    h('div', { class: 'modal-body', id: 'nego-corps' }),
    h('div', { class: 'modal-foot' },
      h('button', { type: 'button', class: 'btn primary', id: 'nego-enregistrer', text: "Enregistrer dans le suivi d'offres" }),
      h('button', { type: 'button', class: 'btn', text: 'Fermer', on: { click: () => d.close() } }),
      h('output', { id: 'nego-sortie' })));
  d.addEventListener('click', e => { if (e.target === d) d.close(); });
  d.querySelector('#nego-enregistrer').addEventListener('click', enregistrerNego);
  document.body.append(d);
  return d;
}

function boutonNegocier(demande, opts) {
  opts = opts || {};
  return h('button', { type: 'button', class: 'btn sm nego-btn' + (opts.ghost ? ' ghost' : ''), text: 'Négocier',
    title: "Préparer une offre et des messages à copier (aucun envoi)",
    on: { click: ev => { ev.stopPropagation(); ouvrirNego(demande); } } });
}

function negoLigne(label, valeur, cls) {
  return h('div', { class: 'nego-stat' }, h('span', { class: 'muted', text: label }), h('b', { class: cls || '', text: valeur }));
}

/** Badge « Finançable cash libre » : offre d'ouverture comparée au budget du prochain achat. */
function badgeCashLibre(t) {
  if (!t || t.budget_prochain_achat_cts === null || t.budget_prochain_achat_cts === undefined) return null;
  if (t.offre_ouverture_cts === null || t.offre_ouverture_cts === undefined) return null;
  if (t.financable_offre) return badge('Finançable cash libre (budget ' + formaterCentimes(t.budget_prochain_achat_cts) + ')', 'ok');
  return badge('Dépasse ton cash libre (manque ' + formaterCentimes(t.manque_offre_cts || 0) + ')', 'warn');
}

function rendreNego(plan) {
  const corps = $('nego-corps');
  const sortie = $('nego-sortie');
  sortie.textContent = '';
  const btnSave = $('nego-modal').querySelector('#nego-enregistrer');
  if (!plan.faisable) {
    btnSave.hidden = true;
    const refus = [
      h('div', { class: 'nego-verdict' }, badge(plan.statut_libelle || 'À éviter', 'bad'),
        plan.risque && plan.risque.niveau === 'rouge' ? badge('Risque d’arnaque élevé', 'bad') : null),
      blocRisqueNego(plan),
      h('p', { class: 'nego-refus', text: plan.motif_refus || 'Annonce à éviter.' }),
      h('p', { class: 'muted', text: "Aucun message n'est proposé pour une annonce exclue." })];
    corps.replaceChildren(...refus.filter(Boolean));
    return;
  }
  btnSave.hidden = false;
  const pannes = plan.type_annonce === 'iphone'
    ? ((plan.pannes_libelles || []).join(', ') || 'aucune panne détectée')
    : ('RAM ' + (plan.ram_go || '?') + ' Go');
  const stats = h('div', { class: 'nego-stats' },
    negoLigne('Pannes détectées', pannes),
    negoLigne('Coût pièces estimé', plan.cout_pieces_texte || '—'),
    sourcePieces(plan) ? negoLigne('Source du coût des pièces', sourcePieces(plan)) : null,
    negoLigne('Plafond rentable', plan.prix_max_rentable_texte, 'accent'),
    negoLigne("Offre d'ouverture", plan.offre_ouverture_texte, 'pos'),
    negoLigne("Contre-offre max", plan.contre_offre_max_texte),
    negoLigne("Marge nette à l'ouverture", plan.marge_ouverture_texte, tone((plan.marge_ouverture_centimes || 0) / 100)),
    negoLigne('Marge nette au plafond', plan.marge_plafond_texte, tone((plan.marge_plafond_centimes || 0) / 100)),
    negoLigne('Budget tout compris', formaterCentimes(plan.budget_max_centimes)));
  const rouge = plan.risque && plan.risque.niveau === 'rouge';
  const enfants = [
    h('div', { class: 'nego-verdict' }, badge(plan.statut_libelle, NEGO_TONES[plan.statut_prix] || 'neutral'),
      rouge ? badge('Risque d’arnaque élevé', 'bad') : null,
      h('span', { class: 'muted', text: plan.statut_prix === 'deja_pepite' ? 'Le prix affiché est déjà sous le plafond rentable : une offre reste possible.'
        : plan.statut_prix === 'negociable' ? 'Réduction à obtenir : ' + String(plan.reduction_necessaire_pct).replace('.', ',') + ' %.'
        : 'Le prix demandé est très au-dessus du plafond : tente une offre basse.' })),
    stats,
    h('p', { class: 'muted nego-mention', text: plan.mention_marge_urssaf || '' }),
  ];
  if (detailPieces(plan)) enfants.push(h('p', { class: 'muted nego-mention', text: 'Pièces : ' + [detailPieces(plan), portPieces(plan)].filter(Boolean).join(' · ') }));
  (plan.messages || []).forEach(msg => {
    const zone = h('textarea', { class: 'nego-texte', rows: 3, readonly: true, 'aria-label': msg.libelle });
    zone.value = msg.texte;
    const copierBtn = h('button', { type: 'button', class: 'btn sm', text: 'Copier' });
    copierBtn.addEventListener('click', async () => {
      try { await navigator.clipboard.writeText(msg.texte); copierBtn.textContent = 'Copié'; }
      catch (e) { zone.focus(); zone.select(); copierBtn.textContent = 'Sélectionné'; }
      setTimeout(() => { copierBtn.textContent = 'Copier'; }, 1800);
    });
    enfants.push(h('div', { class: 'nego-msg' },
      h('div', { class: 'nego-msg-head' }, h('b', { text: msg.libelle }), copierBtn), zone));
  });
  const badgeCash = badgeCashLibre(plan.tresorerie);
  if (badgeCash) enfants.splice(1, 0, h('div', { class: 'nego-cash' }, badgeCash));
  const risqueBloc = blocRisqueNego(plan);
  if (risqueBloc) enfants.splice(1, 0, risqueBloc);
  enfants.push(h('p', { class: 'muted', text: "Préparation locale : copie le message et envoie-le toi-même depuis Vinted ou Leboncoin." }));
  corps.replaceChildren(...enfants);
}

async function ouvrirNego(demande) {
  const d = negoDialogue();
  NEGO.demande = demande;
  NEGO.plan = null;
  $('nego-sous-titre').textContent = (demande.titre || 'Annonce') + ' · ' + (demande.plateforme === 'leboncoin' ? 'Leboncoin' : 'Vinted');
  $('nego-corps').replaceChildren(h('p', { class: 'muted', text: 'Calcul du plan de négociation…' }));
  $('nego-sortie').textContent = '';
  d.querySelector('#nego-enregistrer').hidden = true;
  if (!d.open) d.showModal();
  try {
    const plan = await api('api/nego/calculer', demande);
    NEGO.plan = plan;
    rendreNego(plan);
  } catch (e) {
    $('nego-corps').replaceChildren(h('p', { class: 'nego-refus', text: e.message || 'Calcul impossible' }));
  }
}

async function enregistrerNego() {
  const sortie = $('nego-sortie');
  if (!NEGO.demande || !NEGO.plan || !NEGO.plan.faisable) return;
  try {
    const corps = Object.assign({}, NEGO.demande, { enregistrer: true, ton: 'argumente' });
    const r = await api('api/nego/suivi', corps);
    sortie.textContent = 'Offre enregistrée dans le suivi local (' + (r.offres || []).length + ' offre(s) préparée(s)). Rien n’a été envoyé.';
  } catch (e) { sortie.textContent = e.message || 'Enregistrement impossible'; }
}

function demandeNegoFlux(a) {
  const d = { titre: String(a.titre || '').slice(0, 300), plateforme: a.plateforme === 'leboncoin' ? 'leboncoin' : 'vinted' };
  if (a.niche) d.niche = a.niche;
  if (a.url && /^https:\/\/(www\.)?(vinted\.fr|leboncoin\.fr)\//.test(a.url)) d.url = a.url;
  const cts = a.diagnostic_reparation && Number.isInteger(a.diagnostic_reparation.prix_annonce_cts) ? a.diagnostic_reparation.prix_annonce_cts : null;
  if (cts && cts > 0) d.prix_annonce_centimes = cts;
  else d.prix_annonce_euros = String(Math.round(Number(a.prix || 0) * 100) / 100);
  return d;
}

function demandeNegoReparation(x) {
  const d = { titre: String(x.titre || x.modele || '').slice(0, 300), niche: 'iphone' };
  if (x.modele) d.modele = String(x.modele).slice(0, 60);
  const pannes = (Array.isArray(x.pannes) ? x.pannes : []).map(p => NEGO_PANNES[p]);
  // Une panne sans équivalent : rien n'est envoyé, le serveur relit l'annonce plutôt que d'en oublier une.
  if (pannes.length && pannes.every(Boolean)) d.pannes = pannes;
  d.plateforme = /leboncoin/i.test(String(x.url || '')) ? 'leboncoin' : 'vinted';
  if (x.url && /^https:\/\/(www\.)?(vinted\.fr|leboncoin\.fr)\//.test(x.url)) d.url = x.url;
  d.prix_annonce_euros = String(x.prix_achat_eur);
  return d;
}


/* =====================================================================
   Mes Négos (Boucle nuit 4) : suivi local, relances J+1, contre-offre, stock.
   Aucun envoi automatique : les messages se copient à la main.
   ===================================================================== */
const NEGOS_STATUTS = [
  ['a_envoyer', 'À envoyer'], ['envoyee', 'Envoyée'], ['contre_offre', 'Contre-offre reçue'],
  ['acceptee', 'Acceptée'], ['refusee', 'Refusée'], ['expiree', 'Expirée']
];
const NEGOS_TONS_VERDICT = { accepter: 'ok', contre_proposer: 'accent', abandonner: 'bad' };

async function negosPatch(n, corps) {
  return api('api/nego/suivi/' + encodeURIComponent(n.id), Object.assign({ version: n.version, empreinte: n.empreinte }, corps), 'PATCH');
}

function negosCarte(n) {
  const plat = n.plateforme === 'leboncoin' ? 'Leboncoin' : 'Vinted';
  const tete = h('div', { class: 'negos-tete' },
    h('b', { text: n.titre || 'Annonce' }),
    badge(n.statut_suivi_libelle || n.statut_suivi, n.statut_suivi === 'acceptee' ? 'ok' : (n.statut_suivi === 'refusee' || n.statut_suivi === 'expiree' ? 'neutral' : 'accent')),
    n.relance_conseillee ? badge('Relance conseillée', 'warn') : null);
  tete.append(h('span', { class: 'muted small negos-date', text: plat + ' · depuis ' + dureeStatut(n.heures_depuis_statut) }));
  const infos = h('dl', { class: 'negos-prix' }, [
    ['Prix affiché', n.prix_annonce_centimes], ['Ton offre', n.offre_ouverture_centimes], ['À ne pas dépasser', n.contre_offre_max_centimes],
    n.contre_offre_vendeur_centimes ? ['Prix du vendeur', n.contre_offre_vendeur_centimes] : null
  ].filter(Boolean).map(([nom, cts]) => h('div', {}, h('dt', { text: nom }), h('dd', { text: formaterCentimes(cts) }))));
  const actions = h('div', { class: 'negos-actions' });
  const sortie = h('output', { class: 'negos-sortie muted small' });

  if (n.message_relance) {
    const copier = h('button', { type: 'button', class: 'btn sm' + (n.relance_conseillee ? ' primary' : ''), text: 'Copier relance' });
    copier.addEventListener('click', async () => {
      try { await navigator.clipboard.writeText(n.message_relance); copier.textContent = 'Copié'; }
      catch (e) { sortie.textContent = 'Copie impossible : ' + n.message_relance; }
    });
    actions.append(copier);
  }
  const statut = h('select', {}, NEGOS_STATUTS.map(([code, lib]) => h('option', { value: code, text: lib })));
  statut.value = n.statut_suivi;
  statut.addEventListener('change', async () => {
    statut.disabled = true;
    try { await negosPatch(n, { statut: statut.value }); await loadNegos(true); }
    catch (e) {
      statut.value = n.statut_suivi; statut.disabled = false;
      if (e.status === 409) { toast('Négociation modifiée ailleurs : liste rechargée.'); await loadNegos(true); }
      else sortie.textContent = e.message || 'Modification impossible';
    }
  });
  actions.append(h('label', { class: 'field inline' }, h('span', { text: 'Statut' }), statut));
  const arch = h('button', { type: 'button', class: 'btn sm ghost', text: 'Archiver' });
  arch.addEventListener('click', async () => {
    try { await negosPatch(n, { archiver: true }); await loadNegos(true); }
    catch (e) { sortie.textContent = e.message || 'Archivage impossible'; }
  });
  actions.append(arch);

  const champ = h('input', { type: 'text', inputmode: 'decimal', class: 'negos-contre', placeholder: 'ex. 85', 'aria-label': 'Contre-offre vendeur (€)' });
  const verdictZone = h('div', { class: 'negos-verdict' });
  if (n.verdict_contre_offre) rendreVerdictNegos(verdictZone, n.verdict_contre_offre);
  const evaluer = h('button', { type: 'button', class: 'btn sm', text: 'Évaluer' });
  evaluer.addEventListener('click', async () => {
    const val = champ.value.trim();
    if (!val) { sortie.textContent = 'Indique le prix proposé par le vendeur.'; return; }
    try {
      const r = await negosPatch(n, { contre_offre_vendeur_euros: val });
      await loadNegos(true);
    } catch (e) { sortie.textContent = e.message || 'Évaluation impossible'; }
  });
  const contre = h('label', { class: 'negos-contre-zone' }, h('span', { class: 'muted small', text: 'Contre-offre vendeur (€)' }), champ, evaluer);

  if (n.statut_suivi === 'acceptee') {
    const stock = h('button', { type: 'button', class: 'btn sm primary', text: n.converti ? 'Déjà dans le stock' : 'Ajouter au stock', disabled: !!n.converti });
    stock.addEventListener('click', async () => {
      try {
        const r = await api('api/nego/suivi/' + encodeURIComponent(n.id) + '/convertir', {});
        toast(r.deja_converti ? 'Déjà présent dans le stock' : 'Ajouté au stock au prix négocié');
        await loadNegos(true);
      } catch (e) { sortie.textContent = e.message || 'Ajout au stock impossible'; }
    });
    actions.append(stock);
  }
  return h('article', { class: 'card negos-carte' + (n.relance_conseillee ? ' relance' : '') }, tete, infos, contre, verdictZone, actions, sortie);
}

function rendreVerdictNegos(zone, v) {
  const enfants = [badge(v.verdict_libelle || v.verdict, NEGOS_TONS_VERDICT[v.verdict] || 'neutral')];
  if (Number.isInteger(v.marge_nette_au_prix_vendeur_centimes)) {
    enfants.push(h('span', { text: 'Marge nette au prix vendeur : ' + formaterCentimes(v.marge_nette_au_prix_vendeur_centimes) }));
  }
  if (v.contre_proposition_centimes) {
    enfants.push(h('span', { text: 'Contre-proposition : ' + formaterCentimes(v.contre_proposition_centimes) }));
  }
  if (v.message) {
    const copier = h('button', { type: 'button', class: 'btn sm', text: 'Copier la réponse' });
    copier.addEventListener('click', async () => {
      try { await navigator.clipboard.writeText(v.message); copier.textContent = 'Copié'; } catch (e) { copier.textContent = 'Copie impossible'; }
    });
    enfants.push(h('span', { class: 'negos-message', text: v.message }), copier);
  }
  zone.replaceChildren(h('div', { class: 'negos-verdict-ligne' }, enfants));
}

async function loadNegos() {
  const liste = $('negos-liste'), kpis = $('negos-kpis');
  if (!liste) return;
  const r = await api('api/nego/suivi');
  const c = r.compteurs || {};
  kpis.replaceChildren(
    tile('En cours', num(c.actives || 0), 'pas encore terminées'),
    tile('À relancer', num(c.a_relancer || 0), 'sans réponse depuis plus de 24 h'),
    tile('Acceptées', num(c.acceptees || 0), 'à ajouter au stock'));
  const negos = Array.isArray(r.negos) ? r.negos : [];
  if (!negos.length) {
    liste.replaceChildren(h('div', { class: 'card' }, empty('Aucune négociation pour l’instant. Sur une annonce, clique sur « Négocier », puis sur « Enregistrer dans le suivi d’offres ».')));
    return;
  }
  liste.replaceChildren(...negos.map(negosCarte));
}

/* ---- Réponses aux acheteurs Vinted (lecture seule : tout se valide dans Discord) ---- */
const RV_ETATS = {
  nouveau: ['Réponse en préparation', 'accent'], relecture: ['Claude écrit la réponse', 'accent'], pret: ['Bientôt dans Discord', 'accent'],
  attend: ['À valider dans Discord', 'accent'], envoi: ['Envoi en cours', 'accent'], envoye: ['Envoyée', 'ok'], simule: ['Simulée', 'neutral'],
  incertain: ['À vérifier sur Vinted', 'warn'], refuse: ['Refusée par toi', 'neutral'], perime: ['Remplacée ou expirée', 'neutral']
};

function rvReponse(p) {
  if (!p || !p.action) return 'À écrire dans Discord';
  return p.action === 'accepter' ? 'Accepter ' + euro(p.cts) : p.action === 'contre_offre' ? 'Contre-offre à ' + euro(p.cts) : p.texte;
}

function rvCarte(x) {
  const lignes = [
    ['L’acheteur', [x.offre_cts ? 'Offre de ' + euro(x.offre_cts) : '', x.texte].filter(Boolean).join(' · ')],
    ['Réponse', rvReponse(x.proposition)], x.resultat ? ['Résultat', x.resultat] : null
  ].filter(Boolean).map(([nom, v]) => h('div', {}, h('dt', { text: nom }), h('dd', { text: v })));
  return h('article', { class: 'rv-carte' },
    h('div', { class: 'negos-tete' }, h('b', { text: x.titre || 'Annonce' }), badge(...(RV_ETATS[x.etat] || [x.etat, 'neutral'])),
      h('span', { class: 'muted small', text: maDate(x.cree_at) })),
    h('dl', { class: 'negos-prix' }, lignes));
}

const OF_ETATS = {
  en_cours: ['Envoi en cours', 'accent'], envoyee: ['Envoyée', 'ok'], incertaine: ['À vérifier sur Vinted', 'warn'],
  annulee: ['Pas partie', 'neutral'], simulee: ['Simulée', 'neutral']
};

function ofCarte(x, lecture) {
  const r = x.reponse, url = urlVinted(x.url);
  const lignes = [
    ['Ton offre', euro(x.cts)],
    r ? ['Réponse du vendeur', [r.cts ? 'Propose ' + euro(r.cts) : '', r.texte, maDate(r.cree_at)].filter(Boolean).join(' · ')]
      : x.etat === 'envoyee' ? ['Réponse du vendeur', lecture ? 'Rien de nouveau pour l’instant' : 'Le bot ne lit pas tes messages : regarde sur Vinted'] : null,
    x.detail && x.etat !== 'envoyee' ? ['Résultat', x.detail] : null
  ].filter(Boolean).map(([nom, v]) => h('div', {}, h('dt', { text: nom }), h('dd', { text: v })));
  return h('article', { class: 'rv-carte' },
    h('div', { class: 'negos-tete' }, url ? h('a', { href: url, target: '_blank', rel: 'noopener noreferrer', text: x.titre }) : h('b', { text: x.titre }),
      badge(...(OF_ETATS[x.etat] || [x.etat, 'neutral'])), h('span', { class: 'muted small', text: maDate(x.maj_at) })),
    h('dl', { class: 'negos-prix' }, lignes));
}

async function loadOffres() {
  const bloc = $('of-bloc');
  if (!bloc) return;
  const r = await api('api/offres-vinted');
  const liste = Array.isArray(r.offres) ? r.offres : [];
  bloc.hidden = !r.active && !liste.length;
  $('of-liste').replaceChildren(...(liste.length ? liste.map(x => ofCarte(x, r.lecture === true)) : [empty('Aucune offre pour l’instant.')]));
}

function loadNegosEtReponses() { return Promise.all([loadNegos(), loadOffres(), loadReponses()]); }

async function loadReponses() {
  const bloc = $('rv-bloc');
  if (!bloc) return;
  const r = await api('api/reponses-vinted');
  const liste = Array.isArray(r.reponses) ? r.reponses : [];
  bloc.hidden = !r.active && !liste.length;
  $('rv-liste').replaceChildren(...(liste.length ? liste.map(rvCarte) : [empty('Aucun message d’acheteur pour l’instant.')]));
}

/* ---- Mes annonces en vente : rapports du gestionnaire (lecture seule) ---- */
const MA_ETATS = {
  attend: ['À valider dans Discord', 'accent'], envoi: ['En cours', 'accent'], fait: ['Appliqué', 'ok'], simule: ['Simulé', 'neutral'],
  incertain: ['À vérifier sur Vinted', 'warn'], refuse: ['Rien n’a changé', 'warn'], perime: ['Périmé', 'neutral']
};

function maChangement(a) {
  return a.genre === 'prix' ? 'Prix : ' + euro(a.avant) + ' → ' + euro(a.apres) : 'Titre : « ' + a.apres + ' »';
}

function maCarte(x, actions) {
  const infos = [
    ['Prix', euro(x.prix_cts)], ['En vente depuis', num(x.jours) + ' j'],
    x.vues === null ? null : ['Vues', num(x.vues)], x.favoris === null ? null : ['Favoris', num(x.favoris)],
    x.offres ? ['Offres reçues', num(x.offres) + ' (max ' + euro(x.meilleure_offre_cts) + ')'] : null,
    x.similaires_cts ? ['Prix médian des similaires', euro(x.similaires_cts) + ' (' + num(x.similaires_n) + ' annonces)'] : null,
    ['Ton minimum', x.minimum_cts === null ? 'inconnu' : euro(x.minimum_cts)]
  ].filter(Boolean).map(([nom, v]) => h('div', {}, h('dt', { text: nom }), h('dd', { text: v })));
  const lignes = actions.map(a => h('li', {}, h('span', { text: maChangement(a) + ' · ' + a.raison + ' ' }), badge(...(MA_ETATS[a.etat] || [a.etat, 'neutral']))))
    .concat((x.conseils || []).map(c => h('li', { text: c })));
  return h('article', { class: 'card negos-carte' }, h('div', { class: 'negos-tete' }, h('b', { text: x.titre })), h('dl', { class: 'negos-prix' }, infos),
    lignes.length ? h('ul', { class: 'ma-conseils' }, lignes) : h('p', { class: 'muted small', text: 'Rien à changer.' }));
}

async function loadMesAnnonces() {
  const liste = $('ma-liste');
  if (!liste) return;
  const r = await api('api/mes-annonces');
  const [dernier, ...anciens] = Array.isArray(r.rapports) ? r.rapports : [];
  $('ma-historique').hidden = !anciens.length;
  $('ma-kpis').hidden = !dernier;
  if (!dernier) {
    liste.replaceChildren(h('div', { class: 'card' }, empty(r.active ? 'Pas encore de rapport. Le premier arrive au prochain passage.' : 'Le gestionnaire d’annonces est désactivé.')));
    return;
  }
  const fiches = dernier.annonces, actions = dernier.actions;
  $('ma-kpis').replaceChildren(
    tile('En vente', num(fiches.length), 'rapport du ' + maDate(dernier.ts)),
    tile('Prix affichés', euro(fiches.reduce((t, x) => t + x.prix_cts, 0)), 'au total'),
    tile('À valider', num(actions.filter(a => a.etat === 'attend').length), 'dans Discord'));
  if (fiches.length) liste.replaceChildren(...fiches.map(x => maCarte(x, actions.filter(a => a.article === x.article))));
  else liste.replaceChildren(h('div', { class: 'card' }, empty('Plus aucune annonce en vente au dernier passage.')));
  $('ma-rapports').replaceChildren(h('ul', { class: 'ma-conseils' }, anciens.map(p => h('li', {
    text: maDate(p.ts) + ' : ' + num(p.annonces.length) + ' en vente, ' + num(p.actions.filter(a => a.etat === 'fait').length) + ' appliqué(s) sur ' + num(p.actions.length) + ' conseillé(s)'
  }))));
}

function maDate(ts) {
  return new Date(ts * 1000).toLocaleString('fr-FR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
}
initAlertesFlux();
initFluxEtReglages();
setInterval(() => loadView(false), 5000);

/* ---- Radar unifié « Pépites du jour » (lecture seule) ---- */
const PEPITES = { filtre: 'tout', cashOnly: false, tri: '', donnees: null, chargement: false };

function urlHttpSure(u) {
  return typeof u === 'string' && /^https?:\/\/[^\s<>"'\\]+$/i.test(u) ? u : '';
}

function pepitesDemandeNego(p) {
  const d = { titre: String(p.titre || '').slice(0, 300), plateforme: p.plateforme === 'leboncoin' ? 'leboncoin' : 'vinted' };
  if (p.niche) d.niche = p.niche;
  if (p.url && /^https:\/\/(www\.)?(vinted\.fr|leboncoin\.fr)\//.test(p.url)) d.url = p.url;
  if (Number.isInteger(p.prix_annonce_cts) && p.prix_annonce_cts > 0) d.prix_annonce_centimes = p.prix_annonce_cts;
  if (typeof p.description === 'string' && p.description) d.description = p.description.slice(0, 5000);
  return d;
}

/** Bandeau de risque sobre + bouton « Copier questions de vérif » (aucun envoi). */
function blocRisqueNego(plan) {
  const r = plan && plan.risque;
  if (!r || typeof r !== 'object') return null;
  const niveau = r.niveau === 'rouge' || r.niveau === 'ambre' ? r.niveau : 'vert';
  const signaux = Array.isArray(r.signaux) ? r.signaux.filter(x => typeof x === 'string' && x) : [];
  const message = typeof r.message_verif === 'string' ? r.message_verif : '';
  if (niveau === 'vert' && !message) return null;
  const bloc = h('div', { class: 'nego-risque nego-risque-' + niveau, role: niveau === 'rouge' ? 'alert' : 'status' });
  if (niveau === 'rouge') {
    bloc.append(h('b', { class: 'nego-risque-titre', text: 'Risque d’arnaque élevé' }));
    if (plan.verdict_risque) bloc.append(h('p', { class: 'nego-risque-verdict', text: String(plan.verdict_risque) }));
  } else if (niveau === 'ambre') {
    bloc.append(h('b', { class: 'nego-risque-titre', text: 'Vigilance avant achat' }));
  } else {
    bloc.append(h('b', { class: 'nego-risque-titre', text: 'Vérification avant achat' }));
  }
  if (signaux.length && niveau !== 'vert') {
    bloc.append(h('ul', { class: 'nego-risque-signaux' }, signaux.slice(0, 6).map(sig => h('li', { text: sig }))));
  }
  if (message) {
    const btn = h('button', { type: 'button', class: 'btn sm', text: 'Copier questions de vérif' });
    btn.addEventListener('click', async () => {
      try { await navigator.clipboard.writeText(message); btn.textContent = 'Copié'; }
      catch (e) { btn.textContent = 'Copie impossible'; }
      setTimeout(() => { btn.textContent = 'Copier questions de vérif'; }, 1800);
    });
    bloc.append(h('div', { class: 'nego-risque-actions' }, btn));
  }
  return bloc;
}

function badgeRisquePepite(p) {
  const r = p && p.risque;
  if (!r || (r.niveau !== 'ambre' && r.niveau !== 'rouge')) return null;
  const motif = Array.isArray(r.signaux) && r.signaux.length ? String(r.signaux[0]) : '';
  if (r.niveau === 'rouge') return badge('Risque élevé' + (motif ? ' · ' + motif : ''), 'bad');
  return badge('Vigilance' + (motif ? ' · ' + motif : ''), 'warn');
}

/** Pastille sobre « ~40 min · 90 €/h · Facile » (réparation iPhone uniquement). */
function badgePastilleTemps(p) {
  const txt = p && typeof p.pastille_temps === 'string' ? p.pastille_temps : '';
  if (!txt) return null;
  const outils = p.guide && Array.isArray(p.guide.outils) ? p.guide.outils.join(', ') : '';
  return h('span', { class: 'badge neutral pastille-temps', title: outils ? 'Outils : ' + outils : null, text: txt });
}

function lignePepite(p) {
  const badges = h('div', { class: 'pepite-badges' },
    badge('#' + p.rang, 'neutral'),
    ...badgesPlateforme(p),
    badge(p.categorie_libelle || '', p.categorie === 'reparation' ? 'accent' : 'neutral'),
    p.financable_cash
      ? badge('Finançable cash libre', 'ok')
      : badge('Hors cash libre (manque ' + formaterCentimes(p.manque_cash_cts || 0) + ')', 'warn'),
    badgeRisquePepite(p),
    badgePastilleTemps(p));
  const chiffres = h('div', { class: 'pepite-chiffres' },
    h('span', {}, h('small', { class: 'muted', text: 'Prix affiché' }), h('b', { text: formaterCentimes(p.prix_annonce_cts) })),
    h('span', {}, h('small', { class: 'muted', text: 'Tout compris' }), h('b', { text: formaterCentimes(p.cout_total_cts) })),
    h('span', {}, h('small', { class: 'muted', text: 'Marge nette estimée' }), h('b', { class: (p.marge_nette_cts || 0) > 0 ? 'pos' : 'neg', text: formaterCentimes(p.marge_nette_cts) + ' · ROI ' + String(p.roi_pct).replace('.', ',') + ' %' })),
    h('span', {}, h('small', { class: 'muted', text: "Offre d'ouverture conseillée" }), h('b', { class: 'accent', text: p.offre_ouverture_cts === null || p.offre_ouverture_cts === undefined ? 'Aucune offre rentable' : formaterCentimes(p.offre_ouverture_cts) })));
  const actions = h('div', { class: 'pepite-actions' });
  const lien = urlHttpSure(p.url);
  if (lien) actions.append(h('a', { class: 'btn ghost sm', href: lien, target: '_blank', rel: 'noopener noreferrer', text: "Voir l'annonce" }));
  if (Number.isInteger(p.prix_annonce_cts) && p.prix_annonce_cts > 0) actions.append(boutonNegocier(pepitesDemandeNego(p)));
  const details = [];
  if (p.categorie === 'reparation' && Array.isArray(p.pannes_libelles) && p.pannes_libelles.length) details.push('Pannes : ' + p.pannes_libelles.join(', '));
  if (p.source_cout_pieces) details.push('Pièces : ' + p.source_cout_pieces);
  if (p.mention_marge_urssaf) details.push(p.mention_marge_urssaf);
  const niveauRisque = p.risque && (p.risque.niveau === 'rouge' || p.risque.niveau === 'ambre') ? ' risque-' + p.risque.niveau : '';
  return h('li', { class: 'pepite' + (p.financable_cash ? '' : ' hors-cash') + niveauRisque },
    h('div', { class: 'pepite-main' },
      badges,
      h('div', { class: 'pepite-titre', text: p.titre || 'Annonce' }),
      chiffres,
      details.length ? h('div', { class: 'muted pepite-details', text: details.join(' · ') }) : null),
    actions);
}

function rendrePepites() {
  const liste = $('pepites-liste');
  const entete = $('pepites-budget');
  if (!liste) return;
  const d = PEPITES.donnees;
  document.querySelectorAll('#pepites-tri [data-tri]').forEach(b => {
    const on = b.dataset.tri === (PEPITES.tri || 'marge');
    b.classList.toggle('on', on);
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
  document.querySelectorAll('#pepites-filtres [data-filtre]').forEach(b => {
    const on = b.dataset.filtre === PEPITES.filtre;
    b.classList.toggle('on', on);
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
  if (!d) { liste.replaceChildren(h('li', { class: 'muted', text: 'Chargement des pépites…' })); return; }
  if (d.erreur) {
    liste.replaceChildren(h('li', { class: 'empty', text: 'Pépites indisponibles. Réessaie dans un instant.' }));
    return;
  }
  if (entete) entete.textContent = 'Cash libre pour le prochain achat : ' + formaterCentimes(d.budget_prochain_achat_cts);
  const label = $('pepites-cash-label');
  if (label) label.textContent = 'Dans mon cash libre (' + formaterCentimes(d.budget_prochain_achat_cts) + ')';
  const items = Array.isArray(d.pepites) ? d.pepites : [];
  if (!items.length) {
    liste.replaceChildren(h('li', { class: 'empty', text: d.cash_only ? 'Aucune pépite finançable dans ton cash libre pour ce filtre.' : 'Aucune pépite active pour ce filtre.' }));
    return;
  }
  liste.replaceChildren(...items.map(lignePepite));
}

async function chargerPepites() {
  if (!$('pepites-liste')) return;
  // Un clic pendant le chargement n'est pas perdu : il repart dès la réponse.
  if (PEPITES.chargement) { PEPITES.encore = true; return; }
  PEPITES.chargement = true;
  PEPITES.encore = false;
  try {
    const q = 'api/radar/pepites?filtre=' + encodeURIComponent(PEPITES.filtre) + '&cash_only=' + (PEPITES.cashOnly ? '1' : '0') + '&limite=10'
      + (PEPITES.tri ? '&tri=' + encodeURIComponent(PEPITES.tri) : '');
    PEPITES.donnees = await api(q);
  } catch (e) {
    PEPITES.donnees = { pepites: [], budget_prochain_achat_cts: 0, erreur: true };
  } finally {
    PEPITES.chargement = false;
  }
  rendrePepites();
  if (PEPITES.encore) chargerPepites();
}

function initPepites() {
  const bloc = $('pepites-jour');
  if (!bloc) return;
  bloc.querySelectorAll('#pepites-filtres [data-filtre]').forEach(b => b.addEventListener('click', () => {
    PEPITES.filtre = b.dataset.filtre;
    chargerPepites();
  }));
  bloc.querySelectorAll('#pepites-tri [data-tri]').forEach(b => b.addEventListener('click', () => {
    PEPITES.tri = b.dataset.tri;
    chargerPepites();
  }));
  const cash = $('pepites-cash');
  if (cash) cash.addEventListener('change', () => { PEPITES.cashOnly = cash.checked; chargerPepites(); });
  const refreshBtn = $('pepites-refresh');
  if (refreshBtn) refreshBtn.addEventListener('click', () => chargerPepites());
  rendrePepites();
  chargerPepites();
  setInterval(() => { if (!document.hidden) chargerPepites(); }, 30000);
}


/* Ventes & colis en transit (suivi_ventes) : cash bloqué chez Vinted/Leboncoin, actions 1 clic. */
const VT_LIBELLES = { a_expedier: 'À expédier', en_transit: 'En transit', livre: 'Livré', encaisse: 'Encaissé' };
function vtJours(j) { return j === null || j === undefined ? '' : String(j).replace('.', ',') + ' j'; }
async function vtMaj(v, statut, numero) {
  const corps = { statut: statut, version: v.version, empreinte: v.empreinte };
  if (numero !== undefined) corps.numero_suivi = numero;
  await api('api/ventes/' + encodeURIComponent(v.id) + '/expedition', corps, 'PATCH');
}
function vtLigne(v, suivie) {
  const alertes = Array.isArray(v.alertes) ? v.alertes : [];
  const niveau = alertes.some(a => a.niveau === 'rouge') ? 'rouge' : alertes.length ? 'orange' : '';
  const plat = v.plateforme_vente === 'leboncoin' ? 'Leboncoin' : v.plateforme_vente === 'vinted' ? 'Vinted' : '';
  const details = [
    ctsE(v.montant_cts),
    plat,
    v.jours_depuis_vente !== null && v.jours_depuis_vente !== undefined ? 'vendu il y a ' + vtJours(v.jours_depuis_vente) : '',
    v.statut_expedition === 'livre' && v.jours_depuis_livraison !== null && v.jours_depuis_livraison !== undefined ? 'livré depuis ' + vtJours(v.jours_depuis_livraison) : '',
    v.numero_suivi ? 'suivi ' + v.numero_suivi : '',
  ].filter(Boolean).join(' · ');
  const ligne = h('div', { class: 'vt-ligne' + (niveau ? ' retard-' + niveau : '') });
  const infos = h('div', { class: 'vt-infos' },
    h('b', { text: v.titre || ('Vente #' + v.id) }), ' ',
    badge(suivie ? (VT_LIBELLES[v.statut_expedition] || v.statut_expedition) : 'Suivi non démarré', suivie ? (v.statut_expedition === 'livre' ? 'ok' : 'info') : 'neutral'),
    niveau ? h('span', {}, ' ', badge(niveau === 'rouge' ? 'À expédier en retard' : 'Encaissement en attente', niveau === 'rouge' ? 'bad' : 'warn')) : null,
    h('div', { class: 'muted small', text: details }));
  for (const a of alertes) infos.append(h('div', { class: 'small', text: a.texte || '' }));
  const actions = h('div', { class: 'vt-actions' });
  const champ = h('input', { class: 'vt-suivi', type: 'text', maxlength: 64, placeholder: 'N° de suivi', 'aria-label': 'Numéro de suivi', value: v.numero_suivi || '' });
  actions.append(champ);
  const boutons = suivie
    ? [['en_transit', 'Expédié'], ['livre', 'Livré'], ['encaisse', 'Encaissé']]
    : [['a_expedier', 'Suivre (à expédier)']];
  const sortie = h('output', { class: 'muted small' });
  for (const [code, lib] of boutons) {
    if (suivie && code === v.statut_expedition) continue;
    const b = h('button', { type: 'button', class: 'btn sm' + (code === 'encaisse' ? ' primary' : ''), text: lib });
    b.addEventListener('click', async () => {
      b.disabled = true;
      try {
        const num = champ.value.trim();
        await vtMaj(v, code, num !== (v.numero_suivi || '') ? num : undefined);
        toast('« ' + (v.titre || 'Vente') + ' » → ' + (VT_LIBELLES[code] || code));
        await loadSuiviVentes();
        await loadTresorerie();
      } catch (e) {
        b.disabled = false;
        sortie.textContent = e.status === 409 ? 'Vente modifiée ailleurs : liste rechargée.' : (e.message || 'Modification impossible');
        if (e.status === 409) await loadSuiviVentes();
      }
    });
    actions.append(b);
  }
  if (suivie) {
    const garder = h('button', { type: 'button', class: 'btn sm ghost', text: 'Enregistrer le n°' });
    garder.addEventListener('click', async () => {
      garder.disabled = true;
      try {
        await vtMaj(v, v.statut_expedition, champ.value.trim());
        toast('Numéro de suivi enregistré');
        await loadSuiviVentes();
      } catch (e) {
        garder.disabled = false;
        sortie.textContent = e.status === 409 ? 'Vente modifiée ailleurs : liste rechargée.' : (e.message || 'Enregistrement impossible');
        if (e.status === 409) await loadSuiviVentes();
      }
    });
    actions.append(garder);
  }
  actions.append(sortie);
  ligne.append(infos, actions);
  return ligne;
}
function renderSuiviVentes(r) {
  const liste = $('vt-liste'), zone = $('vt-alertes');
  if (!liste || !zone) return;
  const ventes = Array.isArray(r.ventes) ? r.ventes : [];
  const aSuivre = Array.isArray(r.ventes_a_suivre) ? r.ventes_a_suivre : [];
  const alertes = Array.isArray(r.alertes) ? r.alertes : [];
  $('vt-resume').textContent = 'En transit (Vinted/LBC) : ' + ctsE(r.montant_en_transit_cts)
    + ' · à expédier ' + (Number(r.nb_a_expedier) || 0)
    + ' · en transit ' + (Number(r.nb_en_transit) || 0)
    + ' · livrées ' + (Number(r.nb_livres) || 0);
  const b = $('vt-badge');
  b.textContent = alertes.length ? alertes.length + ' alerte(s)' : 'À jour';
  b.className = 'badge ' + (alertes.some(a => a.niveau === 'rouge') ? 'bad' : alertes.length ? 'warn' : 'ok');
  zone.replaceChildren(...alertes.map(a => h('div', { class: 'vt-alerte ' + (a.niveau === 'rouge' ? 'rouge' : 'orange'), text: (a.titre ? a.titre + ' — ' : '') + (a.texte || '') })));
  const noeuds = ventes.map(v => vtLigne(v, true));
  if (aSuivre.length) {
    noeuds.push(h('p', { class: 'muted small vt-vide', text: 'Ventes récentes sans suivi (comptées encaissées tant que le suivi n’est pas démarré) :' }));
    for (const v of aSuivre) noeuds.push(vtLigne(v, false));
  }
  if (!noeuds.length) noeuds.push(h('p', { class: 'muted vt-vide', text: 'Aucun colis en transit.' }));
  liste.replaceChildren(...noeuds);
}
async function loadSuiviVentes() {
  if (!$('vt-liste')) return;
  try {
    const r = await api('api/ventes/suivi');
    $('vt-erreur').hidden = true;
    renderSuiviVentes(r);
  } catch (e) {
    $('vt-erreur').hidden = false;
    $('vt-erreur').textContent = 'Suivi des ventes impossible à lire : ' + ((e && e.message) || 'serveur hors ligne') + '.';
  }
}


/* Mode Terrain (main propre) : contrôle avant paiement et recalcul du prix sur place. */
const MT_MODELES = ['iPhone 11', 'iPhone 11 Pro', 'iPhone 11 Pro Max', 'iPhone 12', 'iPhone 12 mini', 'iPhone 12 Pro', 'iPhone 12 Pro Max', 'iPhone 13', 'iPhone 13 mini', 'iPhone 13 Pro', 'iPhone 13 Pro Max', 'iPhone 14', 'iPhone 14 Plus', 'iPhone 14 Pro', 'iPhone 14 Pro Max', 'iPhone 15', 'iPhone 15 Plus', 'iPhone 15 Pro', 'iPhone 15 Pro Max'];
const MT_BLOQUANTS = [['icloud_off', 'iCloud / Localiser encore actif'], ['imei_ok', 'IMEI incohérent ou invalide'], ['sans_mdm', 'Blocage opérateur / profil MDM']];
const MT_DEFAUTS = [['batterie', 'Batterie < 80 %'], ['face_id', 'Face ID / Touch ID HS'], ['ecran', 'Écran'], ['camera', 'Caméra / micro / haut-parleur'], ['connecteur_charge', 'Connecteur de charge'], ['vitre_arriere', 'Vitre arrière'], ['chassis', 'Châssis']];
const MT_CHECKLIST = {
  stop: [
    ['Localiser / iCloud désactivé', 'Réglages : aucun identifiant Apple en haut, ou écran « Bonjour ». Le vendeur se déconnecte devant toi.'],
    ['IMEI cohérent et valide', 'Tape *#06# : même IMEI que le tiroir SIM et la boîte.'],
    ['Aucun blocage opérateur ni MDM', 'Réglages > Général > Informations : pas de « Gestion à distance ». Ta SIM doit capter un réseau.'],
  ],
  rapides: [
    ['Face ID / Touch ID fonctionnel', 'Configure un visage devant toi.'],
    ['Écran d’origine bien posé', 'True Tone présent, dalle bien ajustée, tactile partout.'],
    ['Santé batterie >= 80 %', 'Réglages > Batterie > État de la batterie.'],
    ['Caméras, micro et haut-parleur OK', 'Photo avant/arrière, vidéo avec son, haut-parleur au volume max.'],
    ['Charge réactive, vis et châssis sains', 'La charge démarre tout de suite ; vis du bas présentes, châssis droit.'],
  ],
};
function mtCases(zone, liste, prefixe) {
  if (!zone) return;
  zone.replaceChildren(...liste.map(([code, lib]) => h('label', { class: 'mt-case' },
    h('input', { type: 'checkbox', value: code, dataset: { mt: prefixe } }),
    h('span', { text: lib }))));
}
function mtCoches(prefixe) {
  return [...document.querySelectorAll('#mt-form input[type=checkbox][data-mt="' + prefixe + '"]:checked')].map(c => c.value);
}
function mtPrixCentimes(txt) {
  const t = String(txt || '').trim().replace(/\s|€/g, '').replace(',', '.');
  if (!/^\d{1,6}(\.\d{1,2})?$/.test(t)) return null;
  const [e, d = ''] = t.split('.');
  return Number(e) * 100 + Number((d + '00').slice(0, 2));
}
function mtChecklist() {
  const corps = $('mt-checklist-corps');
  if (!corps || corps.childNodes.length) return;
  const bloc = (titre, lignes, cls) => h('div', { class: 'mt-cl ' + cls },
    h('b', { text: titre }),
    h('ol', {}, ...lignes.map(([l, c]) => h('li', {}, h('span', { text: l }), h('span', { class: 'muted small', text: ' — ' + c })))));
  corps.replaceChildren(
    bloc('3 contrôles éliminatoires : un échec = STOP, on n’achète pas', MT_CHECKLIST.stop, 'stop'),
    bloc('5 contrôles rapides : un KO = décote automatique', MT_CHECKLIST.rapides, ''));
}
function renderTerrain(r) {
  const zone = $('mt-resultat');
  if (!zone) return;
  const v = r.verdict;
  const cls = v === 'ACHETER' ? 'acheter' : v === 'RENEGOCIER' ? 'renegocier' : 'stop';
  const badgeEtat = $('mt-badge');
  badgeEtat.textContent = r.verdict_libelle || v || '';
  badgeEtat.className = 'badge ' + (v === 'ACHETER' ? 'ok' : v === 'RENEGOCIER' ? 'warn' : 'bad');
  const chiffres = h('div', { class: 'mt-chiffres' },
    h('div', {}, h('span', { class: 'muted small', text: 'Prix convenu' }), h('b', { text: ctsE(r.prix_convenu_cts) })),
    h('div', {}, h('span', { class: 'muted small', text: 'Prix max recommandé' }), h('b', { text: ctsE(r.prix_max_recommande_cts) })),
    h('div', {}, h('span', { class: 'muted small', text: 'Pièces à prévoir' }), h('b', { text: ctsE(r.cout_pieces_cts) + (Number(r.decote_pieces_cts) > 0 ? ' (+' + ctsE(r.decote_pieces_cts) + ' sur place)' : '') })),
    h('div', {}, h('span', { class: 'muted small', text: 'Marge au prix convenu (pour toi)' }), h('b', { text: r.marge_au_prix_convenu_cts === null || r.marge_au_prix_convenu_cts === undefined ? '—' : ctsE(r.marge_au_prix_convenu_cts) })));
  const phrase = h('div', { class: 'mt-phrase' },
    h('span', { class: 'muted small', text: 'À dire au vendeur' }),
    h('p', { text: '« ' + (r.phrase_vendeur || '') + ' »' }));
  const copier = h('button', { type: 'button', class: 'btn sm', text: 'Copier la phrase' });
  copier.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(r.phrase_vendeur || ''); copier.textContent = 'Copié'; }
    catch (e) { copier.textContent = 'Copie impossible'; }
  });
  phrase.append(copier);
  zone.className = 'mt-resultat ' + cls;
  zone.replaceChildren(
    h('div', { class: 'mt-verdict', text: (r.verdict_libelle || v || '') + ' · ' + (r.modele || '') }),
    h('p', { class: 'mt-raison', text: r.raison || '' }),
    chiffres,
    phrase);
  zone.hidden = false;
}
async function calculerTerrain() {
  const err = $('mt-erreur');
  err.hidden = true;
  const prix = mtPrixCentimes($('mt-prix').value);
  if (prix === null) {
    err.hidden = false;
    err.textContent = 'Prix convenu invalide : indique un montant en euros, par exemple 120 ou 95,50.';
    return;
  }
  const corps = {
    modele: $('mt-modele').value,
    prix_convenu_cts: prix,
    bloquants_ko: mtCoches('bloquant'),
    pannes_prevues: mtCoches('prevue'),
    defauts_decouverts: mtCoches('decouvert'),
  };
  const imei = $('mt-imei').value.trim();
  if (imei) corps.imei = imei;
  const b = $('mt-calculer');
  b.disabled = true;
  try {
    renderTerrain(await api('api/terrain/verifier', corps, 'POST'));
  } catch (e) {
    err.hidden = false;
    err.textContent = 'Vérification impossible : ' + ((e && e.message) || 'serveur hors ligne') + '.';
  } finally {
    b.disabled = false;
  }
}
function initTerrain() {
  const form = $('mt-form');
  if (!form) return;
  const sel = $('mt-modele');
  sel.replaceChildren(...MT_MODELES.map(m => h('option', { value: m, text: m })));
  sel.value = 'iPhone 13';
  mtCases($('mt-bloquants'), MT_BLOQUANTS, 'bloquant');
  mtCases($('mt-prevues'), MT_DEFAUTS, 'prevue');
  mtCases($('mt-decouverts'), MT_DEFAUTS, 'decouvert');
  mtChecklist();
  form.addEventListener('submit', e => { e.preventDefault(); calculerTerrain(); });
  const ouvrir = $('terrain-ouvrir');
  if (ouvrir) ouvrir.addEventListener('click', () => {
    go('reparation');
    const carte = $('mode-terrain');
    if (carte) carte.scrollIntoView({ behavior: 'smooth', block: 'start' });
    const prix = $('mt-prix');
    if (prix) setTimeout(() => prix.focus({ preventScroll: true }), 250);
  });
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initPepites);
else initPepites();
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initTerrain);
else initTerrain();

})();
