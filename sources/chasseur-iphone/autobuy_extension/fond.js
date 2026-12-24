/*
 * AUTOBUY, partie « fond » : attend les messages du bot, ouvre l'annonce, clique UNE fois sur « Acheter ».
 *
 * Le message ne contient qu'un numéro d'annonce : l'extension fabrique elle-même l'adresse, elle ne peut donc
 * ouvrir que des annonces vinted.fr. Elle n'agit jamais sur la page de paiement : c'est toi qui paies.
 */
importScripts("config.js");

const NTFY = "ntfy.sh";
const VINTED = "https://www.vinted.fr";
// Le banc surete.py utilise exclusivement des adresses de bouclage.
const SIMULATION = !(VINTED.startsWith("http://127.0.0.1:") && NTFY.startsWith("127.0.0.1:"));
let ws = null;
let battement = null;
let ouverteLe = 0, dernierReveil = Date.now();

// -- liaison avec le bot

function badge(ok) {
  chrome.action.setBadgeText({ text: ok ? "ON" : "OFF" });
  chrome.action.setBadgeBackgroundColor({ color: ok ? "#1e8e3e" : "#c5221f" });
}

// forcer = refaire la liaison même si elle a l'air ouverte : après une veille ou une coupure, elle peut être morte sans que rien ne le dise.
function connecter(forcer = false) {
  if (SIMULATION) return;
  if (!self.SUJET) return badge(false);
  if (ws && ws.readyState <= 1 && !forcer) return; // déjà connecté, ou en train
  const ancienne = ws;
  const moi = (ws = new WebSocket(`wss://${NTFY}/${self.SUJET}/ws`));
  setTimeout(() => moi.readyState === 0 && moi.close(), 15000);
  moi.onopen = () => {
    badge(true);
    ouverteLe = Date.now();
    ancienne?.close(); // la nouvelle marche : on peut lâcher l'ancienne
    clearInterval(battement);
    battement = setInterval(() => moi.readyState === 1 && moi.send("."), 20000); // sinon le navigateur endort l'extension
  };
  moi.onmessage = (e) => {
    try {
      const m = JSON.parse(e.data);
      if (m.event === "message") recevoir(JSON.parse(m.message));
    } catch { /* message illisible : ignoré */ }
  };
  moi.onclose = () => {
    if (ws !== moi) return;
    ancienne?.close();
    ws = null;
    clearInterval(battement);
    badge(false);
    setTimeout(connecter, 3000);
  };
}

// Toutes les 30 secondes : reconnecte si besoin, et refait la liaison toutes les 10 minutes ou après un trou (PC en veille).
async function veiller() {
  const trou = Date.now() - dernierReveil > 90000;
  dernierReveil = Date.now();
  connecter(trou || (ouverteLe && Date.now() - ouverteLe > 600000));
  if (!chaud && echecsChaud < 3 && Date.now() - dernierePreparation > 300000 && (await chrome.idle.queryState(600)) === "active") preparer(); // onglet fermé à la main, navigateur lancé sans fenêtre...
}

async function recevoir({ id, note, code, prep, prix }) {
  if (SIMULATION) return;
  // « prep » : une bonne offre vient de sortir, on affiche l'annonce dans l'onglet caché SANS cliquer. L'ordre, lui, est dans « id ».
  // Deux champs différents exprès : une ancienne version, qui ne connaît pas « prep », ne fait rien du tout.
  if (prep !== undefined) return void (id === undefined && Number.isSafeInteger(prep) && prep > 0 && placer(prep));
  if (!Number.isSafeInteger(id) || id < 0) return;
  // Répond au bot : d'abord « reçu », puis ce qui s'est vraiment passé (paiement, clic, vendue, connexion, bloque, echec, deja)
  const dire = (suite) => {
    if (/^[0-9a-f]{8}$/.test(code || "")) fetch(`https://${NTFY}/${self.SUJET}-ok`, { method: "POST", body: `${code}${suite}` }).catch(() => {});
  };
  dire("");
  if (id > 0) await ouvrir(id, (r) => dire(` ${r}`), prix > 0 ? Number(prix) : 0);
  if (note) {
    chrome.notifications.create({ type: "basic", iconUrl: "icone.png", title: id ? "⚡ Autobuy : vérifie avant de payer" : "⚡ Autobuy", message: String(note).slice(0, 200) });
  }
}

// -- l'onglet chaud
//
// Charger une annonce de zéro prend plusieurs secondes. Un onglet Vinted épinglé reste donc prêt, déjà sur une annonce :
// passer à une autre dedans, comme quand on clique sur un article du site, prend moins d'une seconde.

let chaud = null; // { onglet, pret }
let dernierePreparation = 0, echecsChaud = 0; // trois échecs de suite : on arrête d'insister, jusqu'à un clic sur l'icône

let aPlacer = null; // { id, t } : la dernière bonne offre, si elle arrive pendant que l'onglet se prépare

// Met l'onglet caché sur l'annonce, sans cliquer. Au vrai ordre, il ne reste qu'à appuyer sur « Acheter ».
async function placer(id) {
  if (recents.has(id)) return; // déjà commandée
  aPlacer = { id, t: Date.now() };
  if (!chaud?.pret) return;
  await chrome.scripting.executeScript({ target: { tabId: chaud.onglet }, world: "MAIN", injectImmediately: true, func: seDeplacer, args: [String(id)] }).catch(() => {});
}

function seDeplacer(id) {
  if (!window.next?.router?.push || window.__autobuy) return; // un ordre est passé par cette page : on n'y touche plus
  window.__vif = performance.now() + 15000;
  if (!new RegExp(`/items/${id}(\\D|$)`).test(location.pathname)) window.next.router.push(`/items/${id}`);
}

async function preparer(forcer = false) {
  if (SIMULATION) return;
  if (chaud && !forcer) return;
  const avant = chaud?.onglet;
  dernierePreparation = Date.now();
  const moi = (chaud = { onglet: null, pret: false }); // tout de suite : deux appels en même temps n'ouvrent qu'un onglet
  try {
    const fenetres = await chrome.windows.getAll({ windowTypes: ["normal"] });
    if (!fenetres.length) throw new Error("aucune fenêtre");
    const ancien = avant ?? (await chrome.storage.session.get("chaud")).chaud ?? (await retrouver());
    const url = `${VINTED}/`;
    const reprendre = ancien && (await chrome.tabs.get(ancien).catch(() => null));
    const o = reprendre && reprendre.pinned && !reprendre.active
      ? await chrome.tabs.update(ancien, { url })
      : await chrome.tabs.create({ url, active: false, pinned: true });
    moi.onglet = o.id;
    await chrome.storage.session.set({ chaud: o.id });
    await chrome.tabs.update(o.id, { autoDiscardable: false }); // sinon le navigateur le met en veille
    for (let i = 0; i < 600 && chaud === moi && !moi.pret; i++) { // cinq minutes au plus, si le PC est très chargé
      await new Promise((r) => setTimeout(r, 500));
      await chrome.scripting.executeScript({ target: { tabId: o.id }, world: "MAIN", injectImmediately: true, func: reveiller }).catch(() => {});
      const [r] = await chrome.scripting.executeScript({ target: { tabId: o.id }, world: "MAIN", injectImmediately: true, func: chauffer }).catch((e) => [{ result: "erreur : " + e }]);
      moi.etat = r?.result; // la page n'a pas fini de charger : on redemande dans une demi-seconde
      moi.pret = r?.result === "pret";
    }
  } catch { /* onglet fermé, pas d'internet... */ }
  echecsChaud = moi.pret ? 0 : echecsChaud + 1;
  if (chaud === moi && !moi.pret) chaud = null;
  if (!chaud && echecsChaud > 0 && echecsChaud < 3) setTimeout(() => preparer(), 5000); // raté (onglet fermé, coupure) : on réessaie tout de suite
  if (chaud === moi && aPlacer && Date.now() - aPlacer.t < 600000) placer(aPlacer.id);
}

// Au redémarrage, le navigateur rouvre les onglets épinglés : on reprend le nôtre (il porte une marque) au lieu d'en ajouter un.
async function retrouver() {
  for (const t of await chrome.tabs.query({ pinned: true, url: `${VINTED}/*` })) {
    const [r] = await chrome.scripting.executeScript({ target: { tabId: t.id }, func: () => sessionStorage.getItem("autobuy_chaud") }).catch(() => [null]);
    if (r?.result && !t.active) return t.id;
  }
  return null;
}

// Un onglet caché ne reçoit pas requestAnimationFrame, et le site attend ce signal pour afficher ses blocs : sans ça, il ne se prépare
// jamais. Tant qu'il est caché, une minuterie le remplace (une fois par seconde environ : ça ne charge pas le PC).
// Après cinq minutes caché, Chrome ne laisse plus passer qu'une minuterie par minute : pendant qu'on place une annonce (__vif), un
// message que la page s'envoie à elle-même prend le relais, 900 fois au plus.
function reveiller() {
  if (window.__reveille) return;
  window.__reveille = true;
  try { sessionStorage.setItem("autobuy_chaud", "1"); } catch { /* pas grave */ }
  const vrai = window.requestAnimationFrame.bind(window), annuler = window.cancelAnimationFrame.bind(window);
  const attente = new Map(), canal = new MessageChannel(), VIF = 1e12;
  let numero = 0, reste = 0, jusqua = 0;
  canal.port1.onmessage = () => {
    const l = [...attente.values()];
    attente.clear();
    for (const f of l) try { f(performance.now()); } catch (e) { setTimeout(() => { throw e; }); }
  };
  window.requestAnimationFrame = (f) => {
    if (!document.hidden) return vrai(f);
    if ((window.__vif || 0) !== jusqua) { jusqua = window.__vif || 0; reste = 900; }
    if (performance.now() > jusqua || reste-- <= 0) return -setTimeout(() => f(performance.now()), 16);
    attente.set(++numero, f);
    if (attente.size === 1) canal.port2.postMessage(0);
    return -(VIF + numero);
  };
  window.cancelAnimationFrame = (n) => (n < -VIF ? attente.delete(-n - VIF) : n < 0 ? clearTimeout(-n) : annuler(n));
}

// Dans l'onglet épinglé : passe par deux annonces de l'accueil. La première fois, le navigateur doit préparer le code du site ;
// ensuite tout est en mémoire. Une annonce vendue n'a pas de bouton « Acheter » : au bout de 9 secondes, on passe à la suivante.
function chauffer() {
  if (!window.next?.router?.push) return "le site démarre";
  const e = (window.__chauffe ??= { liste: [], rang: 0, bonnes: 0, debut: 0, demande: 0 }), t = performance.now();
  if (e.rang >= e.liste.length) {
    e.liste = [...new Set([...document.querySelectorAll('a[href*="/items/"]')].map((a) => a.getAttribute("href").match(/items\/(\d+)/)?.[1]).filter(Boolean))]
      .filter((id) => !location.pathname.includes(id)).slice(0, 8);
    e.rang = e.debut = 0;
    if (!e.liste.length) return "pas encore d'annonce sur l'accueil";
  }
  const id = e.liste[e.rang], suivante = () => { e.rang++; e.debut = e.demande = 0; };
  if (location.pathname.includes(`/items/${id}`) && document.querySelector('[data-testid="item-buy-button"]')) {
    suivante();
    if (++e.bonnes >= 2) return "pret";
  } else if (e.debut && t - e.debut > 9000 && location.pathname.includes(`/items/${id}`)) {
    suivante(); // affichée depuis longtemps, mais rien à acheter
  } else if (!e.demande || t - e.demande > 8000) { // demandé trop tôt, il se perd : on redemande
    e.demande = t;
    e.debut ||= t;
    window.next.router.push(`/items/${id}`);
  }
  return `annonce ${e.bonnes + 1} sur 2`;
}

// -- ouvrir et cliquer

let suivi = null; // { onglet, depart } : pour mesurer le temps jusqu'à la page de paiement

// L'ordre est exécuté : regarde où ça a mené, et le dit au bot.
async function conclure(onglet, depart, r, dire) {
  self.dernier = { ...r, ordre_recu: r?.recu - depart, clic_a: r?.clique - depart, total: Date.now() - depart };
  if (r.deja) return dire("deja");
  if (r.prix) return dire("prix");
  if (!r.clic) return dire(r.bouton ? "bloque" : "vendue");
  for (let i = 0; i < 40; i++) {
    const t = await chrome.tabs.get(onglet).catch(() => null);
    if (!t) return dire("clic");
    if (t.url?.startsWith(`${VINTED}/checkout`)) return dire(`paiement ${Date.now() - depart}`);
    if (t.url?.startsWith(`${VINTED}/member/`)) return dire("connexion"); // Vinted demande de se connecter
    await new Promise((f) => setTimeout(f, 200));
  }
  dire("clic");
}

function arrivee() {
  self.dernier = { ...self.dernier, paiement: Date.now() - suivi.depart };
  suivi = null;
  chrome.action.setBadgeText({ text: (self.dernier.paiement / 1000).toFixed(1) + "s" }); // le temps total, sur l'icône
  setTimeout(() => badge(ws?.readyState === 1), 30000);
}

const recents = new Map(); // numéro d'annonce -> { t, onglet } : le même ordre reçu deux fois ne clique qu'une fois

async function ouvrir(id, dire = () => {}, prix = 0) {
  if (SIMULATION) return;
  const depart = Date.now(), deja = recents.get(id);
  if (deja) {
    const t = deja.onglet && (await chrome.tabs.get(deja.onglet).catch(() => null));
    const encore = t && (surAnnonce(t.url, id) || t.url?.startsWith(`${VINTED}/checkout`) || depart - deja.t < 60000);
    if (encore && !t.url?.startsWith(`${VINTED}/member/`)) { // toujours devant cette annonce ou son paiement : surtout pas un deuxième clic
      chrome.tabs.update(t.id, { active: true }).catch(() => {});
      chrome.windows.update(t.windowId, { focused: true }).catch(() => {});
      return dire("deja");
    }
    if (!deja.onglet && depart - deja.t < 8000) return; // doublon arrivé pendant l'ouverture. Si l'onglet a été fermé, on rouvre.
  }
  const moi = { t: depart, onglet: null };
  recents.set(id, moi);
  if (chaud?.pret) {
    const o = chaud.onglet;
    chaud = null;
    suivi = { onglet: o, depart };
    moi.onglet = o;
    chrome.storage.session.remove("chaud");
    setTimeout(preparer, 20000); // l'onglet sert maintenant à payer : on en prépare un autre
    try {
      const clic = lancer(o, id, true, prix);
      const t = await chrome.tabs.update(o, { active: true, pinned: false, autoDiscardable: true });
      chrome.windows.update(t.windowId, { focused: true }).catch(() => {});
      clic.then(async (r) => {
        if (r && !r.recharger) return conclure(o, depart, r, dire);
        const la = await chrome.tabs.get(o).catch(() => null);
        if (!la) return dire("echec");
        if (la.url?.startsWith(`${VINTED}/checkout`)) return conclure(o, depart, { clic: true }, dire); // déjà au paiement : ne surtout pas en sortir
        if (r?.recharger || !surAnnonce(la.url, id)) await chrome.tabs.update(o, { url: `${VINTED}/items/${id}` }).catch(() => {});
        insister(o, id, depart, dire, prix);
      });
      return;
    } catch { /* onglet fermé entre-temps : page complète */ }
  }
  const url = `${VINTED}/items/${id}`;
  let onglet;
  try {
    onglet = await chrome.tabs.create({ url, active: true });
    chrome.windows.update(onglet.windowId, { focused: true }).catch(() => {});
  } catch {
    onglet = (await chrome.windows.create({ url, focused: true })).tabs[0]; // le navigateur tourne sans aucune fenêtre
  }
  moi.onglet = onglet.id;
  insister(onglet.id, id, depart, dire, prix); // sans attendre : le bot reçoit sa confirmation tout de suite
}

const surAnnonce = (url, id) => (url || "").startsWith(`${VINTED}/items/${id}`) && !/\d/.test(url.slice(`${VINTED}/items/${id}`.length)[0] || "");

// Lance cliquerAcheter dans l'onglet. Renvoie son résultat, ou null si la page a été remplacée pendant ce temps (nouvelle version du site,
// session renouvelée...) : le navigateur ne prévient pas, alors on regarde si notre marque est toujours là.
async function lancer(tabId, id, doux, prix = 0) {
  const dans = (func, args = []) => chrome.scripting.executeScript({ target: { tabId }, world: "MAIN", injectImmediately: true, func, args });
  let fini = false, resultat = null, absente = 0;
  dans(cliquerAcheter, [String(id), doux, prix]).then(([r]) => { resultat = r?.result ?? null; fini = true; }, () => { fini = true; });
  while (!fini && absente < 2) {
    await new Promise((r) => setTimeout(r, 200));
    const [m] = await dans(() => window.__autobuy ?? "").catch(() => [null]);
    absente = !fini && m && m.result !== String(id) ? absente + 1 : 0;
  }
  return resultat;
}

// Page complète : essaie jusqu'à ce que ce soit fait, même si la page se recharge entre-temps. cliquerAcheter garantit un seul clic.
async function insister(tabId, id, depart, dire, prix = 0) {
  suivi = { onglet: tabId, depart };
  while (Date.now() - depart < 60000) {
    const t = await chrome.tabs.get(tabId).catch(() => null);
    if (!t) return dire("echec"); // onglet fermé
    if (t.url?.startsWith(`${VINTED}/checkout`)) return conclure(tabId, depart, { clic: true }, dire);
    if (t.url?.startsWith(`${VINTED}/member/`)) return dire("connexion");
    if (surAnnonce(t.url, id)) {
      const r = await lancer(tabId, id, false, prix);
      if (r) return conclure(tabId, depart, r, dire);
    }
    await new Promise((r) => setTimeout(r, 60));
  }
  dire("echec");
}

chrome.tabs.onUpdated.addListener((tabId, change) => {
  if (tabId === chaud?.onglet && change.status === "loading") {
    chrome.scripting.executeScript({ target: { tabId }, world: "MAIN", injectImmediately: true, func: reveiller }).catch(() => {});
  }
  if (suivi?.onglet === tabId && change.url?.startsWith(`${VINTED}/checkout`)) arrivee(); // on regarde seulement l'adresse
});
chrome.tabs.onRemoved.addListener((tabId) => { if (chaud?.onglet === tabId) chaud = null; });

// Cette fonction tourne dans l'annonce, et seulement là. doux = on est dans l'onglet chaud, sans recharger la page.
function cliquerAcheter(id, doux, prix = 0) {
  if (location.hostname !== "127.0.0.1") return { clic: false, bouton: true };
  const debut = performance.now(), recu = Date.now();
  if (window.__autobuy === id) return null; // déjà en cours dans cette page
  window.__autobuy = id;
  try { // déjà cliqué dans cet onglet il y a moins d'une minute, même si la page a été rechargée depuis
    const m = JSON.parse(sessionStorage.getItem("autobuy") || "null");
    if (m && m.id === id && Date.now() - m.t < 60000) return { deja: true };
  } catch { /* stockage coupé */ }

  const interne = (b, nom) => b[Object.keys(b).find((n) => n.startsWith(nom))];
  // Le bouton est dessiné avant de marcher. React y accroche ses réglages quand il est prêt : cliquer avant ne ferait rien.
  const pret = (b) => typeof interne(b, "__reactProps$")?.onClick === "function";
  // Le numéro de l'article auquel appartient VRAIMENT ce bouton : l'ancienne annonce peut rester affichée un instant.
  const article = (b) => {
    for (let f = interne(b, "__reactFiber$"), n = 0; f && n < 40; f = f.return, n++) {
      if (f.memoizedProps?.itemId) return String(f.memoizedProps.itemId);
    }
    return "";
  };
  const dessus = () => new RegExp(`/items/${id}(\\D|$)`).test(location.pathname);
  // Le prix affiché dans l'annonce, 0 s'il est illisible (dans le doute on ne bloque pas : la page de paiement le montre encore).
  const affiche = () => {
    const t = document.querySelector('[data-testid="item-sidebar-price-container"]')?.textContent.replace(/[^\d,.]/g, "").replace(/\.(?=\d{3})/g, "").replace(",", ".");
    return parseFloat(t) || 0;
  };
  const message = (texte) => {
    const d = document.createElement("div");
    d.id = "autobuy-message";
    d.textContent = texte;
    d.style.cssText = "position:fixed;top:12px;left:50%;transform:translateX(-50%);z-index:2147483647;padding:12px 18px;" +
      "border-radius:10px;background:#111;color:#fff;font:600 15px system-ui;box-shadow:0 4px 20px #0006";
    document.documentElement.append(d);
    setTimeout(() => d.remove(), 10000);
  };
  if (doux) {
    if (!window.next?.router?.push) return { recharger: true };
    window.__vif = performance.now() + 15000;
    if (!dessus()) window.next.router.push(`/items/${id}`); // déjà placée dessus en avance : rien à charger
  }
  // Vinted écrit « Vendu » ou « Réservé » dans un bandeau : on ne conclut que là-dessus. Un bouton lent à venir n'est pas une annonce vendue.
  const bandeau = () => [...document.querySelectorAll('[class*="Cell__cell"]')].some((e) => /^\s*(?:Vendu|Réservé|Supprimé|Masqué)\b/.test(e.textContent));
  return new Promise((fini) => {
    const essayer = () => {
      const b = document.querySelector('[data-testid="item-buy-button"]');
      const ici = dessus();
      const bon = b && ici && (article(b) === id || (!doux && !article(b)));
      const duree = performance.now() - debut;
      const vendue = ici && !b && duree > 300 && bandeau();
      if (bon && prix && affiche() > prix + 0.5) { // le vendeur a monté le prix entre l'alerte et l'ordre
        message(`⚡ Autobuy : le prix est passé de ${prix} € à ${affiche()} €. Je n'ai pas cliqué, à toi de voir.`);
        fini({ clic: false, prix: true, doux });
      } else if (bon && !b.disabled && pret(b)) {
        const chemin = location.pathname;
        try { sessionStorage.setItem("autobuy", JSON.stringify({ id, t: Date.now() })); } catch { /* pas grave */ }
        b.click();
        setTimeout(() => {
          if (location.pathname === chemin) message("⚡ Autobuy a cliqué sur Acheter. Si rien ne s'ouvre, clique toi-même.");
        }, 6000);
        fini({ clic: true, attente: Math.round(duree), doux, recu, clique: Date.now() });
      } else if (!vendue && doux && duree > 8000) {
        fini({ recharger: true });
      } else if (vendue || duree > 40000) {
        message(b ? "⚡ Autobuy : le bouton ne répond pas, clique toi-même sur Acheter."
                  : vendue ? "⚡ Autobuy : trop tard, l'article est vendu ou réservé." : "⚡ Autobuy : je ne trouve pas le bouton Acheter, regarde toi-même.");
        fini({ clic: false, bouton: Boolean(b) || !vendue, doux });
      } else {
        setTimeout(essayer, 15); // on clique dès que le bouton marche ; attendre n'envoie rien à Vinted
      }
    };
    essayer();
  });
}

if (SIMULATION) {
  chrome.action.setBadgeText({ text: "TEST" });
} else {
chrome.alarms.create("connexion", { periodInMinutes: 0.5 }); // rattrape une coupure ou une mise en veille
chrome.alarms.create("rechauffer", { periodInMinutes: 45 }); // l'onglet chaud ne doit pas vieillir
// Personne devant le PC depuis 10 minutes : inutile de visiter Vinted. On rafraîchit au retour.
let aRafraichir = false;
async function rechauffer() {
  aRafraichir = (await chrome.idle.queryState(600)) !== "active";
  if (!aRafraichir) preparer(true);
}
chrome.idle.setDetectionInterval(600);
chrome.idle.onStateChanged.addListener((etat) => {
  if (etat !== "active" || !aRafraichir) return;
  aRafraichir = false;
  preparer(true);
});
chrome.alarms.onAlarm.addListener((a) => (a.name === "rechauffer" ? rechauffer() : veiller()));
self.addEventListener("online", () => connecter(true));
const demarrer = () => { echecsChaud = 0; connecter(); preparer(); };
chrome.runtime.onStartup.addListener(demarrer);
chrome.runtime.onInstalled.addListener(demarrer);
chrome.action.onClicked.addListener(demarrer);
connecter();

}
