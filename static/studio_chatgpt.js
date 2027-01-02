/* Studio Revente × ChatGPT : photos du téléphone → annonce ChatGPT → brouillon local.
   Rendu par textContent uniquement. Aucune publication Vinted. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  if (!$('sc-carte')) return;
  const BASE = 'api/revente/studio-chatgpt';
  let courante = null;
  let minuteur = 0;
  let reportOuvert = false;

  async function appel(chemin, data, method, delai) {
    const opt = { signal: AbortSignal.timeout(delai || 15000) };
    if (data !== undefined) {
      opt.method = method || 'POST';
      opt.headers = { 'Content-Type': 'application/json' };
      opt.body = JSON.stringify(data);
    } else if (method) opt.method = method;
    const r = await fetch('/' + chemin, opt);
    const x = await r.json().catch(() => ({}));
    if (!r.ok) throw Error((x && x.error) || 'Service indisponible');
    return x;
  }

  function statut(texte, erreur) {
    const el = $('sc-statut');
    el.textContent = texte || '';
    el.classList.toggle('sc-erreur', !!erreur);
  }

  /* Réduit la photo sur le téléphone : une photo d'iPhone dépasse vite la limite d'envoi. */
  async function reduire(fichier) {
    if (!/^image\//.test(fichier.type) && !/\.(jpe?g|png|webp|heic)$/i.test(fichier.name)) throw Error(fichier.name + ' : format non pris en charge');
    let bitmap;
    try { bitmap = await createImageBitmap(fichier, { imageOrientation: 'from-image' }); }
    catch (e) { bitmap = await new Promise((ok, ko) => { const i = new Image(); i.onload = () => ok(i); i.onerror = () => ko(Error(fichier.name + ' : photo illisible (convertis le HEIC en JPG)')); i.src = URL.createObjectURL(fichier); }); }
    const maxi = 1600;
    const ratio = Math.min(1, maxi / Math.max(bitmap.width, bitmap.height));
    const c = document.createElement('canvas');
    c.width = Math.max(1, Math.round(bitmap.width * ratio));
    c.height = Math.max(1, Math.round(bitmap.height * ratio));
    c.getContext('2d').drawImage(bitmap, 0, 0, c.width, c.height);
    return c.toDataURL('image/jpeg', 0.86);
  }

  function contexte() {
    return {
      modele: $('sc-modele').value, etat: $('sc-etat').value, defauts: $('sc-defauts').value,
      prix_achat: $('sc-achat').value, cout_pieces: $('sc-pieces').value, marge_cible: $('sc-marge').value,
      niche: $('sc-niche').value,
    };
  }

  const LIBELLES = { nouveau: 'photos à envoyer', en_file: 'en attente de ChatGPT', en_cours: 'ChatGPT travaille…', pret: 'à relire', erreur: 'erreur', brouillon: 'brouillon local créé' };

  async function imageDemande(id, nom) {
    const x = await appel(BASE + '/demandes/' + id + '/image/' + nom);
    const img = document.createElement('img');
    img.src = x.apercu;
    img.alt = nom === 'couverture' ? 'Photo de couverture ChatGPT' : 'Photo d\'origine ' + nom;
    img.className = nom === 'couverture' ? 'sc-vignette sc-couv' : 'sc-vignette';
    return img;
  }

  async function vignettes(d) {
    const comparaison = $('sc-comparaison');
    const couv = $('sc-couverture-vue');
    const box = $('sc-photos');
    couv.replaceChildren();
    box.replaceChildren();
    const photos = d.photos || [];
    comparaison.hidden = !(d.couverture || photos.length);
    if (d.couverture) {
      try { couv.append(await imageDemande(d.id, 'couverture')); }
      catch (e) { couv.textContent = 'Couverture absente.'; }
    } else {
      const p = document.createElement('p');
      p.className = 'muted';
      p.textContent = 'Pas encore de couverture.';
      couv.append(p);
    }
    if (!photos.length) {
      const p = document.createElement('p');
      p.className = 'muted';
      p.textContent = 'Aucune photo d\'origine.';
      box.append(p);
    }
    for (const nom of photos) {
      try { box.append(await imageDemande(d.id, nom)); }
      catch (e) { /* photo supprimée */ }
    }
  }

  function montrer(d) {
    courante = d;
    $('sc-demande').hidden = false;
    $('sc-etat-demande').textContent = (LIBELLES[d.etat] || d.etat) + ' · ' + (d.message || '');
    const res = d.resultat || null;
    const fini = d.etat === 'pret' || d.etat === 'brouillon' || d.etat === 'erreur';
    $('sc-resultat').hidden = !fini;
    if (fini && document.activeElement && !$('sc-resultat').contains(document.activeElement)) {
      if (res) {
        $('sc-titre').value = res.titre || '';
        $('sc-desc').value = res.description || '';
        $('sc-prix').value = res.prix != null ? String(res.prix).replace('.', ',') : '';
      }
    } else if (fini && res && !$('sc-titre').value && !$('sc-desc').value) {
      $('sc-titre').value = res.titre || '';
      $('sc-desc').value = res.description || '';
      $('sc-prix').value = res.prix != null ? String(res.prix).replace('.', ',') : '';
    }
    $('sc-brouillon').disabled = !(d.etat === 'pret' || d.etat === 'brouillon');
    $('sc-brouillon-lien').textContent = d.brouillon_id ? 'Brouillon local ' + d.brouillon_id + ' (rien n\'est publié).' : '';
    const peutValider = d.etat === 'brouillon' && !!d.brouillon_id && !d.relu && !d.brouillon_perime;
    $('sc-valider').disabled = !peutValider;
    $('sc-report').disabled = !(d.relu && d.brouillon_id && !d.brouillon_perime && reportOuvert);
    const relecture = $('sc-relecture');
    relecture.classList.toggle('sc-ok', !!d.relu);
    if (d.relu) relecture.textContent = 'Relu par toi. Le brouillon reste local, rien n\'est publié.';
    else if (d.brouillon_perime) relecture.textContent = 'Les photos ont changé. Recrée le brouillon local avant de valider.';
    else if (d.etat === 'brouillon') relecture.textContent = 'Compare la couverture et les photos, puis valide la relecture.';
    else relecture.textContent = '';
    vignettes(d);
    clearTimeout(minuteur);
    if (d.etat === 'en_file' || d.etat === 'en_cours') minuteur = setTimeout(rafraichir, 5000);
  }

  async function rafraichir() {
    if (!courante) return;
    try { montrer(await appel(BASE + '/demandes/' + courante.id)); } catch (e) { statut(e.message, true); }
  }

  async function liste() {
    try {
      const x = await appel(BASE + '/demandes');
      reportOuvert = !!(x.vinted && x.vinted.autorise);
      $('sc-vinted').textContent = (x.vinted && x.vinted.message) || '';
      if (courante) $('sc-report').disabled = !(courante.relu && courante.brouillon_id && !courante.brouillon_perime && reportOuvert);
      const box = $('sc-liste');
      box.replaceChildren();
      if (!x.demandes.length) { const p = document.createElement('p'); p.className = 'muted'; p.textContent = 'Aucune demande pour l\'instant.'; box.append(p); }
      for (const d of x.demandes) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'btn ghost sm sc-item';
        const vignette = document.createElement('span');
        vignette.className = 'sc-sans-photo';
        vignette.setAttribute('aria-hidden', 'true');
        const texte = document.createElement('span');
        const c = d.contexte || {};
        const etat = d.relu ? 'relu' : (LIBELLES[d.etat] || d.etat);
        texte.textContent = (c.modele || 'Article') + ' · ' + etat + ((d.resultat && d.resultat.prix) ? ' · ' + String(d.resultat.prix).replace('.', ',') + ' €' : '');
        b.append(vignette, texte);
        b.addEventListener('click', () => { $('sc-titre').value = ''; $('sc-desc').value = ''; montrer(d); });
        box.append(b);
        const nom = d.couverture ? 'couverture' : ((d.photos && d.photos[0]) || '');
        if (nom) {
          imageDemande(d.id, nom).then(img => {
            img.alt = '';
            vignette.replaceWith(img);
          }).catch(() => {});
        }
      }
    } catch (e) { statut(e.message, true); }
  }

  $('sc-envoyer').addEventListener('click', async () => {
    const fichiers = Array.from($('sc-fichiers').files || []);
    if (!fichiers.length) { statut('Choisis au moins une photo.', true); return; }
    if (fichiers.length > 10) { statut('10 photos maximum.', true); return; }
    const btn = $('sc-envoyer');
    btn.disabled = true;
    try {
      statut('Envoi des photos…');
      const d = await appel(BASE + '/demandes', contexte());
      let n = 0;
      for (const f of fichiers) {
        const photo = await reduire(f);
        await appel(BASE + '/photo', { demande: d.id, photo }, 'POST', 60000);
        n++;
        statut('Envoi des photos… ' + n + '/' + fichiers.length);
      }
      const lance = await appel(BASE + '/demandes/' + d.id + '/lancer', {});
      $('sc-titre').value = ''; $('sc-desc').value = '';
      montrer(lance);
      statut('Photos envoyées. ChatGPT prépare l\'annonce.');
      liste();
    } catch (e) { statut(e.message, true); }
    finally { btn.disabled = false; }
  });

  $('sc-relancer').addEventListener('click', async () => {
    if (!courante) return;
    try { montrer(await appel(BASE + '/demandes/' + courante.id + '/lancer', {})); } catch (e) { statut(e.message, true); }
  });

  $('sc-coller').addEventListener('click', async () => {
    if (!courante) return;
    try {
      const d = await appel(BASE + '/demandes/' + courante.id + '/resultat', { reponse_collee: $('sc-reponse').value });
      $('sc-titre').value = ''; $('sc-desc').value = '';
      montrer(d);
      statut('Réponse lue.');
    } catch (e) { statut(e.message, true); }
  });

  $('sc-sauver').addEventListener('click', async () => {
    if (!courante) return;
    try {
      const d = await appel(BASE + '/demandes/' + courante.id + '/resultat', { titre: $('sc-titre').value, description: $('sc-desc').value, prix: $('sc-prix').value });
      montrer(d);
      statut('Modifications enregistrées.');
      liste();
    } catch (e) { statut(e.message, true); }
  });

  $('sc-couverture').addEventListener('change', async () => {
    const f = $('sc-couverture').files && $('sc-couverture').files[0];
    if (!f || !courante) return;
    try {
      montrer(await appel(BASE + '/demandes/' + courante.id + '/couverture', { photo: await reduire(f) }, 'POST', 60000));
      statut('Couverture ajoutée.');
    } catch (e) { statut(e.message, true); }
  });

  $('sc-brouillon').addEventListener('click', async () => {
    if (!courante) return;
    try {
      await appel(BASE + '/demandes/' + courante.id + '/resultat', { titre: $('sc-titre').value, description: $('sc-desc').value, prix: $('sc-prix').value });
      const x = await appel(BASE + '/demandes/' + courante.id + '/brouillon', {});
      montrer(x.demande);
      statut('Brouillon local créé. Rien n\'est publié sur Vinted.');
      liste();
    } catch (e) { statut(e.message, true); }
  });

  $('sc-report').addEventListener('click', async () => {
    if (!courante) return;
    try {
      const x = await appel(BASE + '/demandes/' + courante.id + '/report', {
        brouillon_id: courante.brouillon_id,
        action_explicite: true,
      });
      statut((x.edge && x.edge.message) || 'Formulaire préparé. Rien n\'est publié.');
    } catch (e) { statut(e.message, true); }
  });

  $('sc-valider').addEventListener('click', async () => {
    if (!courante) return;
    try {
      const brouillonId = courante.brouillon_id;
      await appel(BASE + '/demandes/' + courante.id + '/resultat', { titre: $('sc-titre').value, description: $('sc-desc').value, prix: $('sc-prix').value });
      const x = await appel(BASE + '/demandes/' + courante.id + '/valider', { brouillon_id: brouillonId });
      montrer(x.demande);
      statut('Relecture validée. Le brouillon reste local.');
      liste();
    } catch (e) { statut(e.message, true); }
  });

  liste();
})();
