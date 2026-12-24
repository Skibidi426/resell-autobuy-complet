const sections=[
 ['Offres et négociations',{vendeur:'Vendeur',acheteur:'Acheteur',contact:'Autre contact',negociation:['Aucune','À contacter','Offre envoyée','Offre reçue','Contre-offre','Accord','Refus','Expirée'],offre_emise:'Offre envoyée (€)',offre_recue:'Offre reçue (€)'}],
 ['Annonce et diffusion',{plateforme:'Plateforme',reference:'Référence ou lien (texte)',prix_affiche:'Prix affiché (€)',etat_vente:['Très bon état','Bon état','Satisfaisant','Pour pièces'],couleur:'Couleur',sim:['Déverrouillé','Verrouillé'],publication:['Non publiée','Brouillon','En ligne','Réservée','Retirée','Vendue'],boost:'Boost payé (€)'}],
 ['Atelier, livraison et SAV',{numero_interne:'N° interne',lieu:'Emplacement',travaux:'Réparation effectuée',commande_piece:['À commander','Commandée','Reçue'],pieces_origine:['Compatible, non d’origine','Origine Apple','Origine inconnue'],controle:'Autres tests',livraison:['À préparer','En attente','En transit','Reçu','Expédié','Livré','Perdu','Retourné'],suivi_colis:'Suivi du colis',date_envoi:'Date d’envoi',sav:['Aucun','Retour demandé','Litige','Remboursé','Résolu'],recu_vendeur:'Reçu du vendeur (€)',remboursement:'Rendu à l’acheteur (€)'}]];
const chiffres=['offre_emise','offre_recue','prix_affiche','boost','recu_vendeur','remboursement'];
function initFlux(){
 onglets.push('Annonces','Brouillons','Négociations','Colis & SAV','Journal');
 icons.push('M4 3h16v18H4zM8 8h8M8 12h8M8 16h4','M5 19h14M5 16v-4L16 1l4 4L9 16z','M3 4h18v13H9l-6 4zM7 9h10m-10 4h5','M2 5h12v12H2zM14 9h5l3 5v3h-8M6 17a2 2 0 1 0 .1 0M18 17a2 2 0 1 0 .1 0','M12 3a9 9 0 1 0 .1 0M12 7v5l4 2');
 $('#extras').innerHTML='<details id="controles"><summary></summary><div></div><label class="ecart">Batterie (%)<input name="batterie" type="number" min="1" max="100"></label><input type="hidden" name="controles"><input type="hidden" name="pieces_inconnues"></details>'+sections.map(([nom,champs])=>`<details><summary>${nom}</summary><div class="grille">${Object.entries(champs).map(([k,t])=>`<label>${Array.isArray(t)?({negociation:'Négociation',publication:'Diffusion',livraison:'Colis',sav:'SAV',etat_vente:'État annoncé',sim:'Verrouillage opérateur',pieces_origine:'Pièce posée',commande_piece:'Pièce à poser'})[k]+'<select name="'+k+'"><option value="">—</option>'+t.map(v=>'<option>'+v+'</option>').join('')+'</select>':t+'<input maxlength="200" name="'+k+'" '+(chiffres.includes(k)?'type="number" step="0.01" min="0"':k==='date_envoi'?'type="date"':'')+'>'}</label>`).join('')}</div></details>`).join('')+'<label>Brouillon associé<select name="brouillon"></select></label>';
}
const TELEPHONE=/\b(iphone|samsung|galaxy|pixel|xiaomi|redmi|huawei|oppo|honor|oneplus)/i;
const lireControles=()=>new Map(el('controles').value.split(';').filter(Boolean).map(x=>x.split(':')));
function afficherControles(){
 const z=$('#controles');z.hidden=!db.controles||!TELEPHONE.test(el('modele').value);if(z.hidden)return;
 const etats=lireControles(),ko=[...etats.values()].filter(x=>x==='ko').length;
 z.querySelector('summary').textContent=`Contrôles du téléphone · ${etats.size} sur ${db.controles.length}${ko?` · ${ko} défaut${ko>1?'s':''}`:''}`;
 z.querySelector('div').innerHTML=db.controles.map(c=>`<div class="controle ${c.bloquant?'critique':''}"><span>${esc(c.libelle)}</span><div class="choix" role="group" aria-label="${esc(c.libelle)}">${[['ok','Bon'],['ko','Défaut']].map(([v,t])=>`<button type="button" class="${v}" data-controle="${c.cle}" data-etat="${v}" aria-pressed="${etats.get(c.cle)===v}">${t}</button>`).join('')}</div></div>`).join('')
}
$('#form').addEventListener('click',e=>{
 const b=e.target.closest('[data-controle]');if(!b)return;const m=lireControles(),{controle:k,etat:v}=b.dataset;
 m.get(k)===v?m.delete(k):m.set(k,v);el('controles').value=[...m].map(x=>x.join(':')).join(';');modifie=true;
 afficherControles();$(`[data-controle="${k}"][data-etat="${v}"]`).focus();simule();conseiller()
});
async function copier(texte,bouton){
 const avant=bouton.textContent;try{await navigator.clipboard.writeText(texte);bouton.textContent='Copié'}catch{bouton.textContent='Copie refusée'}
 setTimeout(()=>{bouton.textContent=avant},1500)
}
let minuterie,ticketConseil=0;
function conseiller(){clearTimeout(minuterie);minuterie=setTimeout(demanderConseil,250)}
async function demanderConseil(){
 const z=$('#conseil'),ticket=++ticketConseil;let c;
 try{c=await envoyer('/conseil',Object.fromEntries([...new FormData(form)].filter(([,v])=>typeof v==='string')))}catch{c=null}
 if(ticket!==ticketConseil)return;
 if(!c){z.innerHTML='';return}
 const message=(titre,texte,id)=>`<p>${titre}</p><textarea id="${id}" rows="4" aria-label="${titre}">${esc(texte)}</textarea><button type="button" data-copier="#${id}">Copier</button>`;
 const boites=c.alertes.map(a=>`<div class="boite ${/n’achète|régler/.test(a)?'stop':''}">${esc(a)}</div>`),n=c.negociation,v=c.vente;
 if(n)boites.push(`<div class="boite"><span class="hint">Négociation</span><b class="gros">${esc(n.avis)}${n.offre?' · '+money(n.offre):''}</b>${esc(n.detail)}${n.message?message('Message au vendeur',n.message,'mNego'):''}</div>`);
 if(c.questions)boites.push(`<div class="boite">${message('À demander avant d’acheter',c.questions,'mQuestions')}</div>`);
 if(v)boites.push(`<div class="boite"><span class="hint">Vente</span>${v.affiche?`<b class="gros">Affiche ${money(v.affiche)}</b>`:''}${v.a_perte?'<span class="neg">Au prix du marché, tu perds de l’argent. Aucun prix conseillé.</span><br>':v.serre?'<span class="neg">Ton bénéfice souhaité dépasse le prix du marché.</span><br>':''}Bénéfice souhaité atteint dès ${money(v.plancher)}.<br>Tu perds de l’argent sous ${money(v.perte)}.${edition.version&&!el('brouillon').value?'<br><button type="button" class="ecart" id="annoncer">Préparer l’annonce</button>':''}</div>`);
 if(c.photos)boites.push(`<details class="boite"><summary>Photos à prendre</summary><ul>${c.photos.map(x=>`<li>${esc(x)}</li>`).join('')}</ul></details>`);
 z.innerHTML=boites.join('')
}
$('#form').addEventListener('click',async e=>{
 const c=e.target.closest('[data-copier]');if(c)return copier($(c.dataset.copier).value,c);
 if(e.target.id!=='annoncer')return;
 if(modifie&&!confirm('Tes modifications ne sont pas enregistrées. Préparer l’annonce avec la fiche telle qu’elle était ?'))return;
 e.target.disabled=true;
 try{const {ref}=await envoyer('/annonce',{id:edition.id});await charger();$('#fiche').close();tab=7;render();await rediger(db.brouillons.findIndex(b=>b.id===ref))}
 catch(x){$('#err').textContent=x.message;e.target.disabled=false}
});
const actionSource=(id,i)=>db.liens['article'+id]?`<button class="link" data-id="${db.liens['article'+id]}">Fiche →</button>`:`<button class="link" data-import="${i}">Créer une piste →</button>`;
let sources=[],courant,periode=0;
function bilanArchive(a){
 if(a.categorie!=='iPhone')return money(a.marge);
 if(a.budget_pieces==null)return 'Cote à vérifier';
 const budget=a.budget_pieces<0?'Il manque '+money(-a.budget_pieces)+' avant réparation':'Budget pièces '+money(a.budget_pieces);
 const marge=a.marge_actuelle==null?(a.resume_seul?'Diagnostic à confirmer':'À vérifier'):prix(a.marge_actuelle)+'<small>Revente −10 % · '+money(a.marge_basse)+'</small>';
 return marge+'<small>'+budget+' · objectif '+money(a.objectif)+'</small>'
}
function annonces(){
 const actives=db.fiches.filter(r=>r.statut!=='Vendu'&&(['Brouillon','En ligne','Réservée'].includes(r.publication)||r.statut==='En ligne'));
 view.innerHTML=`<div class="panel"><div class="row"><h2>Mes annonces</h2><button class="link" data-tab="7">Brouillons →</button></div>${table(['Article','Diffusion','Plateforme','Prix','Boost'],actives.map(r=>`<tr data-id="${r.id}"><td><b>${esc(r.modele)}</b></td><td>${esc(r.publication||r.statut)}</td><td>${esc(r.plateforme||'—')}</td><td>${money((r.brouillon&&r.publication==='Brouillon'?Number(String(db.brouillons.find(b=>'brouillon'+b.id===r.brouillon)?.prix||'').replace(',','.')):0)||r.prix_affiche||r.cible)}</td><td>${money(r.boost||0)}</td></tr>`),'Renseigne la diffusion dans une fiche pour suivre tes annonces.')}</div>
 <div class="panel"><h2>Annonces repérées</h2><p class="sub">Archive locale du chercheur arrêté. Prix et disponibilité à revérifier.</p><div class="filters"><input id="aq" type="search" aria-label="Rechercher dans les archives" placeholder="Rechercher dans les archives"><select id="ac" aria-label="Catégorie"><option value="">Toutes les catégories</option>${db.categories.map(c=>`<option>${esc(c)}</option>`).join('')}</select><select id="as" aria-label="Statut"><option value="">Tous les statuts</option><option value="alerte">Alertes</option><option value="analyse">Analysées</option><option value="achete">Achetées</option><option value="vu">Vues</option></select></div><div id="aRows"></div></div>`;
 let timer;
 $('#aq').oninput=()=>{clearTimeout(timer);timer=setTimeout(()=>archives(0),250)};
 $('#ac').onchange=$('#as').onchange=()=>archives(0);
 archives(0)
}
async function archives(debut){
 const ticket=++periode;if(tab!==6)return;
 const q=new URLSearchParams({debut,q:$('#aq').value,categorie:$('#ac').value,statut:$('#as').value});
 const r=await fetch('/archives?'+q);if(tab!==6||ticket!==periode)return;
 if(!r.ok){$('#aRows').textContent='Archive non disponible';return}
 const {lignes,total}=await r.json();if(tab!==6||ticket!==periode)return;
 sources=lignes;
 $('#aRows').innerHTML=`<div class="row"><button aria-label="Page précédente" data-page="${debut-50}" ${debut?'':'disabled'}>←</button><span>${total?debut+1:0} – ${debut+lignes.length} sur ${total}</span><button aria-label="Page suivante" data-page="${debut+50}" ${debut+50>=total?'disabled':''}>→</button></div>`+
 table(['Article','Prix','Marge · iPhone recalculé','Statut',''],lignes.map((a,i)=>`<tr><td><b title="${esc(a.titre)}">${esc(a.titre)}</b><small>${a.categorie} · ${jour(a.vu_le)} · ${esc(a.etat)}</small></td><td>${money(a.prix)}</td><td>${bilanArchive(a)}</td><td>${esc(a.statut)}</td><td>${actionSource(a.id,i)}</td></tr>`),'Aucune annonce correspondante.')
}
function brouillons(){
 view.innerHTML=`<div class="panel"><h2>Mes brouillons locaux</h2><p class="sub">Les modifications restent sur ton PC. Aucune publication automatique.</p><div class="vignettes">${db.brouillons.map((b,i)=>`<article>${b.couverture||b.photos?`<img src="/brouillon/${b.id}/${b.couverture?'couverture.png':'0'}" loading="lazy" alt="">`:''}<h3>${esc(b.titre||'En attente')}</h3><p class="sub">${esc(b.prix||'—')} € · ${esc(b.taille)} · ${b.photos} photos · ${esc(b.statut)}</p><button data-draft="${i}">Ouvrir</button> ${db.liens['brouillon'+b.id]?`<button class="link" data-id="${db.liens['brouillon'+b.id]}">Fiche liée →</button>`:`<button class="link" data-lier="${i}">Créer une fiche →</button>`}</article>`).join('')||'<p class="empty">Crée un brouillon depuis Discord.</p>'}</div></div>`
}
async function rediger(i){
 const b=db.brouillons[i],url='/brouillon/'+b.id+'/';
 const r=await fetch(url+'brouillon.json');if(!r.ok)return;
 courant=await r.json();courant.id=b.id;
 const attente=courant.statut==='en attente';if(attente)courant.a_confirmer='';
 const champs={titre:'Titre',description:'Description',prix:'Prix (€)',taille:'Taille',etat:'État',categorie:'Catégorie',details:'Détails',a_confirmer:'À vérifier'};
 $('#editeur').innerHTML=`${attente?'<p class="bandeau">Codex n’a pas encore rédigé cette annonce. Tu peux l’écrire toi-même : ton texte sera gardé.</p>':''}<div class="photos">${[...(b.couverture?['couverture.png']:[]),...courant.photos.map((_,j)=>j)].map(j=>`<a href="${url+j}" target="_blank" rel="noopener"><img src="${url+j}" alt="Photo ${j}"></a>`).join('')}</div><div class="grille">${Object.entries(champs).map(([k,t])=>`<label class="${['titre','description','details','a_confirmer'].includes(k)?'large':''}"><span class="row">${t}${['titre','description','prix'].includes(k)?`<button type="button" class="link" data-champ="${k}">Copier</button>`:''}</span>${['description','details','a_confirmer'].includes(k)?`<textarea rows="${k==='description'?7:2}" name="${k}">${esc(courant[k])}</textarea>`:`<input name="${k}" value="${esc(courant[k])}">`}</label>`).join('')}<label>Boost envisagé<select name="boost"><option value="">Non</option><option ${courant.boost?'selected':''}>Oui</option></select></label><a class="link" href="${url}annonce.txt" download>Télécharger le texte ↓</a></div>`;
 $('#derreur').textContent='';$('#draft').showModal()
}
$('#draftform').addEventListener('click',e=>{const b=e.target.closest('[data-champ]');if(b){e.preventDefault();copier($('#draftform').elements[b.dataset.champ].value,b)}});
$('#draftform').onsubmit=async e=>{e.preventDefault();try{await envoyer('/brouillon/'+courant.id,{...Object.fromEntries(new FormData(e.target)),revision:courant.revision});await charger();$('#draft').close()}catch(e){$('#derreur').textContent=e.message}};
function negociations(){
 sources=db.negos;
 const fiches=db.fiches.filter(r=>(r.negociation&&r.negociation!=='Aucune')||r.offre_recue||r.offre_emise);
 view.innerHTML=`<div class="panel"><h2>Mes échanges</h2>${table(['Article','Étape','Offre envoyée','Offre reçue','Relancer'],fiches.map(r=>`<tr data-id="${r.id}"><td>${esc(r.modele)}</td><td>${esc(r.negociation)}</td><td>${money(r.offre_emise||null)}</td><td>${money(r.offre_recue||null)}</td><td>${quand(r.relance)}</td></tr>`),'Renseigne les offres dans une fiche. Aucun message envoyé.')}</div>
 <div class="panel"><h2>Historique du radar</h2><p class="sub">Propositions enregistrées avant la pause. « Ouverte » ne signifie pas que le vendeur a été contacté.</p>${table(['Article','Statut local','Prix','Proposition','Limite',''],sources.map((r,i)=>`<tr><td><b>${esc(r.modele)}</b><small>${jour(r.le)} · ${esc(r.type)}</small></td><td>${esc(r.statut)}</td><td>${money(r.achat)}</td><td>${money(r.offre)}</td><td>${money(r.plafond)}</td><td>${actionSource(r.id,i)}</td></tr>`),'Aucun échange enregistré.')}</div>`
}
function colis(){view.innerHTML=`<div class="panel"><h2>Livraisons et retours</h2>${table(['Article','Colis','Suivi','SAV','Remboursé'],db.fiches.filter(r=>r.livraison||r.suivi_colis||r.statut==='Commandé'||r.sav||r.remboursement).map(r=>`<tr data-id="${r.id}"><td>${esc(r.modele)}</td><td>${esc(r.livraison||'En attente')}<small>${r.date_envoi?'envoyé le '+quand(r.date_envoi):''}</small></td><td>${esc(r.suivi_colis)}</td><td>${esc(r.sav)}</td><td>${money(r.remboursement)}</td></tr>`),'Renseigne le suivi du colis dans la fiche article.')}</div>`}
function corbeille(){
 if(!db.corbeille?.length)return'';
 return `<div class="panel"><h2>Corbeille</h2><p class="sub">Fiches et achats supprimés, ici ou sur Discord. Ils restent 30 jours.</p>${table(['Supprimé le','Article','Achat','Vente',''],db.corbeille.map(c=>`<tr><td>${jour(c.le)}</td><td><b>${esc(c.nom)}</b></td><td>${money(c.achat)}</td><td>${money(c.vente)}</td><td><button data-restaurer="${c.id}">Restaurer</button></td></tr>`),'')}</div>`
}
function journal(){view.innerHTML=corbeille()+`<div class="panel"><h2>Journal de l’atelier</h2><p class="sub">Les 300 dernières modifications du CRM.</p>${table(['Date','Article','Modification'],db.journal.map(r=>`<tr ${r.ref.startsWith('depense')?'':`data-id="${esc(r.ref)}"`}><td>${esc(new Date(r.le*1000).toLocaleString('fr-FR'))}</td><td><b>${esc(r.action)}</b></td><td class="piece">${esc(r.detail)}</td></tr>`),'Les modifications apparaîtront ici.')}</div><div class="panel"><h2>Tentatives AUTOCOP</h2><p class="sub">Un ordre enregistré ne confirme pas le paiement.</p>${table(['Jour','Article','Montant'],db.ordres.map(r=>`<tr><td>${jour(r.le)}</td><td>${esc(r.id)}</td><td>${money(r.montant)}</td></tr>`),'Aucun ordre enregistré.')}</div>`}
document.addEventListener('click',e=>{
 const b=e.target.closest('button');if(!b)return;const d=b.dataset;
 if('page' in d)archives(+d.page);
 if('draft' in d)rediger(+d.draft);
 if('restaurer' in d){b.disabled=true;envoyer('/restaurer',{id:+d.restaurer}).then(()=>charger(),x=>{b.disabled=false;alert(x.message)})}
 if('lier' in d){const a=db.brouillons[d.lier];ouvrir({modele:a.titre,brouillon:'brouillon'+a.id,cible:Number((a.prix||'').replace(',','.')),publication:'Brouillon',statut:'Piste'})}
 if('import' in d){const a=sources[d.import],m=modele(a.modele),etape=({envoyee:'Offre envoyée',contre:'Contre-offre',dernier:'Contre-offre',accord:'Accord'})[a.statut];ouvrir({modele:a.modele||a.titre,stockage:a.stockage||m.stockage,cible:a.incertain?'':a.cote_actuelle??m.cible,source:m.source,batterie:a.batterie,pieces_inconnues:a.incertain?'partiel':'',pieces:a.pieces,ecran_inclus:a.ecran_inclus,negociation:etape,offre_emise:etape?a.offre:'',achat:a.prix??a.achat,origine:'article'+a.id,reference:a.id,vendeur:a.vendeur,protection:a.total&&a.prix!=null?Math.max(0,Math.round((a.total-a.prix)*100)/100):0,note:a.details||a.message||(a.offre?'Proposition du radar · '+money(a.offre):''),panne:(a.incertain?'Réparation à chiffrer avant estimation · ':'')+(a.diagnostic||a.etat||''),statut:'Piste'});
  // Réparation inconnue : la cote reste affichée à côté, sans afficher une marge trompeuse.
  if(a.incertain)cibleLibre=true;chercherCote()}
});
// Annonce collée : le serveur local la lit, puis la fiche s'ouvre déjà remplie. Rien n'est enregistré avant « Enregistrer ».
const collage=$('#collageform');
function ouvrirCollage(texte=''){collage.reset();collage.elements.texte.value=texte;$('#collageerr').textContent='';$('#collage').showModal();collage.elements.texte.focus()}
$('#coller').onclick=()=>ouvrirCollage();
collage.elements.texte.onkeydown=e=>{if(e.key==='Enter'&&(e.ctrlKey||e.metaKey)){e.preventDefault();collage.requestSubmit()}};
collage.onsubmit=async e=>{
 e.preventDefault();const b=collage.querySelector('.primary');b.disabled=true;$('#collageerr').textContent='';
 try{
  const l=await envoyer('/lire',{texte:collage.elements.texte.value}),f=l.fiche,deja=f.origine&&db.liens[f.origine],connue=deja&&db.fiches.find(x=>x.id===deja);
  $('#collage').close();
  if(connue){ouvrir(connue);montrerLecture('Déjà dans ton CRM',['Cette annonce est reliée à cette fiche. Le texte collé n’a rien changé.']);return}
  ouvrir(f);if(!f.cible)cibleLibre=true;
  if(!f.cible&&f.cible_indicative)$('#cote').textContent='Revente indicative '+money(f.cible_indicative)+' · '+f.source;
  montrerLecture(l.avis==='Chiffré'?'Annonce lue':'Annonce lue · '+l.avis,l.alertes)
 }catch(x){$('#collageerr').textContent=x.message}
 b.disabled=false
};
function montrerLecture(titre,lignes){
 $('#lu').innerHTML=`<b>${esc(titre)}</b>${lignes.length?`<ul>${lignes.map(x=>`<li>${esc(x)}</li>`).join('')}</ul>`:'<p class="sub">Rien d’inquiétant dans le texte. Pose quand même les questions.</p>'}`;
 $('#lu').hidden=false
}
// Ctrl+V n'importe où dans la page, hors d'un champ : la lecture démarre directement.
document.addEventListener('paste',e=>{
 if(!db||document.querySelector('dialog[open]')||/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName))return;
 const texte=e.clipboardData.getData('text');if(texte.trim().length<15)return;
 e.preventDefault();ouvrirCollage(texte.slice(0,20000));collage.requestSubmit()
});
initFlux();
// Une offre envoyée se relance deux jours après, sauf si une date est déjà choisie.
el('negociation').addEventListener('change',e=>{
 if(e.target.value==='Offre envoyée'&&!el('relance').value)el('relance').value=new Date(Date.now()+2*864e5).toLocaleDateString('sv-SE')
});
