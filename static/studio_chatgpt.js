/* Studio Revente × ChatGPT : photos du téléphone → annonce ChatGPT → brouillon local.
   Rendu par textContent uniquement. Aucune publication Vinted. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  if (!$('sc-carte')) return;
  const BASE = 'api/revente/studio-chatgpt';
  let courante = null;
  let minuteur = 0;
  let versionPhotos = '';
  let selection = 0;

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

  async function montrerPhoto(d, nom, img, info, revision, absent) {
    img.hidden = true;
    img.removeAttribute('src');
    info.textContent = nom ? 'Chargement de la photo…' : absent;
    if (!nom) return;
    try {
      const { apercu } = await appel(BASE + '/demandes/' + d.id + '/image/' + nom);
      if (revision !== selection) return;
      img.src = apercu;
      img.hidden = false;
      info.textContent = '';
    } catch (e) {
      if (revision === selection) info.textContent = 'Photo indisponible.';
    }
  }

  function comparer(d) {
    const revision = ++selection;
    montrerPhoto(d, d.couverture ? 'couverture' : '', $('sc-image-couverture'), $('sc-couverture-info'), revision, 'Aucune couverture.');
    montrerPhoto(d, $('sc-original').value, $('sc-image-originale'), $('sc-original-info'), revision, 'Aucune photo d’origine.');
  }

  function photos(d) {
    const version = JSON.stringify([d.id, d.maj, d.couverture, d.photos]);
    if (version === versionPhotos) return;
    versionPhotos = version;
    const select = $('sc-original');
    const precedent = select.value;
    select.replaceChildren(...(d.photos || []).map((nom, i) => new Option('Photo ' + (i + 1), nom)));
    if ((d.photos || []).includes(precedent)) select.value = precedent;
    select.disabled = !select.options.length;
    $('sc-photos').hidden = !(d.couverture || select.options.length);
    comparer(d);
  }

  function controlesRelecture() {
    const d = courante;
    const res = d?.resultat || {};
    const prix = res.prix == null ? '' : String(res.prix).replace('.', ',');
    const modifie = $('sc-titre').value !== (res.titre || '') || $('sc-desc').value !== (res.description || '') || $('sc-prix').value !== prix;
    $('sc-valider').disabled = !d?.brouillon_a_jour || !!d.brouillon_relu_le || modifie;
    let message = '';
    if (d?.brouillon_id) {
      if (modifie || !d.brouillon_a_jour) message = 'Crée un brouillon à jour pour valider cette version.';
      else message = d.brouillon_relu_le ? 'Brouillon relu et validé.' : 'Brouillon local à relire.';
    }
    $('sc-brouillon-lien').textContent = message;
  }

  function montrer(d, actualiserChamps = false) {
    if (courante?.id !== d.id) {
      for (const id of ['sc-titre', 'sc-desc', 'sc-prix', 'sc-reponse', 'sc-couverture']) $(id).value = '';
    }
    courante = d;
    $('sc-demande').hidden = false;
    $('sc-etat-demande').textContent = (LIBELLES[d.etat] || d.etat) + ' · ' + (d.message || '');
    const res = d.resultat || null;
    const fini = d.etat === 'pret' || d.etat === 'brouillon' || d.etat === 'erreur';
    $('sc-resultat').hidden = !fini;
    if (fini && (actualiserChamps || !$('sc-resultat').contains(document.activeElement))) {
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
    controlesRelecture();
    photos(d);
    clearTimeout(minuteur);
    if (d.etat === 'en_file' || d.etat === 'en_cours') minuteur = setTimeout(rafraichir, 5000);
  }

  async function rafraichir() {
    if (!courante) return;
    const id = courante.id;
    try {
      const d = await appel(BASE + '/demandes/' + id);
      if (courante?.id === id) montrer(d);
    } catch (e) {
      if (courante?.id === id) statut(e.message, true);
    }
  }

  async function liste() {
    try {
      const x = await appel(BASE + '/demandes');
      $('sc-vinted').textContent = (x.vinted && x.vinted.message) || '';
      const box = $('sc-liste');
      box.replaceChildren();
      if (!x.demandes.length) { const p = document.createElement('p'); p.className = 'muted'; p.textContent = 'Aucune demande pour l\'instant.'; box.append(p); }
      for (const d of x.demandes) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'btn ghost sm sc-demande-vignette';
        const c = d.contexte || {};
        const libelle = document.createElement('span');
        libelle.textContent = (c.modele || 'Article') + ' · ' + (d.brouillon_relu_le ? 'validé' : LIBELLES[d.etat] || d.etat);
        b.append(libelle);
        const nom = d.couverture ? 'couverture' : d.photos?.[0];
        if (nom) appel(BASE + '/demandes/' + d.id + '/vignette/' + nom).then(({ apercu }) => {
          const img = document.createElement('img');
          img.src = apercu;
          img.alt = '';
          b.prepend(img);
        }).catch(() => {});
        b.addEventListener('click', () => { $('sc-titre').value = ''; $('sc-desc').value = ''; montrer(d); });
        box.append(b);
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
      montrer(d, true);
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
      montrer(x.demande, true);
      statut('Brouillon local créé. Rien n\'est publié sur Vinted.');
      liste();
    } catch (e) { statut(e.message, true); }
  });

  $('sc-original').addEventListener('change', () => { if (courante) comparer(courante); });
  for (const id of ['sc-titre', 'sc-desc', 'sc-prix']) $(id).addEventListener('input', controlesRelecture);
  $('sc-valider').addEventListener('click', async () => {
    const d = courante;
    if (!d || $('sc-valider').disabled) return;
    $('sc-valider').disabled = true;
    try {
      const valide = await appel(BASE + '/demandes/' + d.id + '/valider', { brouillon_id: d.brouillon_id });
      if (courante?.id === d.id) montrer(valide);
      liste();
    } catch (e) {
      if (courante?.id === d.id) statut(e.message, true);
    } finally { controlesRelecture(); }
  });
  liste();
})();
