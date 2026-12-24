"use strict";
const $=s=>document.querySelector(s), view=$('#vue'), form=$('#form'), el=k=>form.elements.namedItem(k);
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const money=v=>v==null?'—':Number(v).toLocaleString('fr-FR',{style:'currency',currency:'EUR',minimumFractionDigits:Number.isInteger(+v)?0:2});
const jour=t=>new Date(t*1000).toLocaleDateString('fr-FR',{day:'2-digit',month:'short'});
const quand=iso=>iso?jour(new Date(iso+'T12:00').getTime()/1000):'—';
const cents=v=>Math.round((Number(v)||0)*100);
// Protection acheteur Vinted en centimes, comme expert_mobile.protection : 0,70 € + 5 % du prix.
const protection=achat=>achat?Math.floor((achat*5+50)/100)+70:0;
const today=()=>new Date().toLocaleDateString('sv-SE');
const age=r=>Math.max(0,Math.floor(((r.dateVente||Date.now()/1000)-r.date)/86400));
// Dépenses qui ne concernent aucune fiche : absentes d'un service plus ancien.
const depenses=mois=>somme((db.depenses||[]).filter(d=>!d.supprimee&&(!mois||d.jour.slice(0,7)===mois)),d=>d.montant);
const somme=(rows,fn)=>Math.round(rows.reduce((a,r)=>a+Math.round((fn(r)||0)*100),0))/100;
const prix=(n)=>`<b class="${n<0?'neg':'pos'}">${money(n)}</b>`;
const icons=['M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z','M12 3 2 8l10 5 10-5z M2 8v9l10 5 10-5V8M12 13v9','M4 20V4m0 16h17M8 15l4-5 3 2 6-8','M3 4h18v13H3zM8 21h8m-4-4v4','M5 2h14v20H5z M8 6h8m-8 5h1m3 0h1m3 0h1M8 15h1m3 0h1m3 0h1M8 19h1m3 0h5','M3 20v-2a5 5 0 0 1 5-5h4a5 5 0 0 1 5 5v2M10 3a4 4 0 1 0 .1 0M17 5a4 4 0 0 1 0 7m2 2q3 1 3 6'];
const icon=i=>`<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="${icons[i]}"/></svg>`;
const onglets=['Vue d’ensemble','Stock & pistes','Ventes','Écrans','Calculateur','Contacts'];
const couts={achat:'Prix d’achat',port:'Livraison et port des pièces',protection:'Protection acheteur',pieces:'Pièces et consommables',frais:'Autres frais et main-d’œuvre',reserve:'Réserve de risque',cible:'Revente estimée',objectif:'Bénéfice souhaité',taux:'Cotisations sur la vente',vente:'Vente réelle'};
const dessin=`<svg viewBox="0 0 400 245" fill="none" aria-hidden="true"><defs><pattern id="grid" width="21" height="21" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r="1" fill="#c0f579" opacity=".3"/></pattern><linearGradient id="glass" x2="1" y2="1"><stop stop-color="#96d5aa"/><stop offset="1" stop-color="#305f52"/></linearGradient></defs><rect width="400" height="245" fill="url(#grid)"/><g stroke="#c0f579" opacity=".4"><circle cx="211" cy="122" r="97"/><circle cx="211" cy="122" r="122"/><path d="M25 67h91l28 28M257 162l30 25h92M40 190h98"/></g><g transform="translate(178 125) rotate(-17)"><rect x="-53" y="-93" width="98" height="192" rx="18" fill="#0b3029" stroke="#90c29e"/><rect x="-50" y="-96" width="98" height="192" rx="18" fill="url(#glass)" stroke="#d7fbd2"/><rect x="-43" y="-89" width="48" height="48" rx="13" fill="#5c8c78" stroke="#badec4"/><g stroke="#b1d3c3" stroke-width="2" fill="#122d2b"><circle cx="-31" cy="-77" r="9"/><circle cx="-31" cy="-54" r="9"/><circle cx="-10" cy="-65" r="9"/></g><circle cx="-10" cy="-81" r="4" fill="white"/></g><g transform="translate(251 132) rotate(17)"><rect x="-49" y="-95" width="102" height="194" rx="19" fill="#102c28" stroke="#c6f7a2" stroke-width="2"/><rect x="-43" y="-89" width="90" height="182" rx="14" fill="#154437"/><rect x="-14" y="-84" width="32" height="7" rx="4" fill="#062822"/><g stroke="#c0f579" stroke-width="2"><path d="M-32 19l21-32L4-4 30-45m-16 4 16-4 3 17"/><path d="M-29 53V36m20 17V14m20 39V24m20 29V-1" stroke-width="10" opacity=".65"/></g></g><circle cx="99" cy="165" r="20" fill="#c0f579"/><path d="m90 165 6 6 12-13" stroke="#103d35" stroke-width="4"/></svg>`;
const CONTRAT=3;
const REGLAGES={taux:0,objectif:null,reserve:15,port:5,divers:10,protection:true};
let db,tab=0,tabAffiche=-1,edition={},lot,stock,vendus,pistes;
const card=(i,t,v,h)=>`<div class="card"><div class="row"><span>${t}</span>${icon(i)}</div><strong>${v}</strong><div class="hint">${h}</div></div>`;
const table=(cols,rows,empty)=>`<div class="scroll"><table><thead><tr>${cols.map(c=>c[0]==='-'?'<th class="sec">'+c.slice(1)+'</th>':'<th>'+c+'</th>').join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>${rows.length?'':`<div class="empty">${empty}</div>`}`;
const badge=r=>`<span class="badge b${db.etapes.indexOf(r.statut)}">${esc(r.statut)}</span>`;
function articles(rows){
 return table(['Article','Étape','-Coût','-Revente','Marge','-Durée',''],rows.map(r=>{
 const vendu=r.statut==='Vendu';
 return `<tr data-id="${esc(r.id)}"><td><b>${esc(r.modele)} ${r.stockage?esc(r.stockage)+' Go':''}</b><small>${r.quantite>1?r.quantite+' unités · ':''}${esc(r.lieu||r.panne||jour(r.date)).slice(0,55)}</small></td><td>${badge(r)}</td><td class="sec">${money(r.calcul.cout)}</td><td class="sec">${money(vendu?r.vente:r.cible||null)}</td><td>${vendu?prix(r.calcul.realise):r.cible&&r.chiffrable!==false?prix(r.calcul.marge):'—'}</td><td class="sec">${age(r)} j</td><td><button class="link">${r.lot&&!vendu?'Vendre':'Voir'} →</button></td></tr>`}),"Aucune fiche dans cette sélection.");
}
const actions=()=>db.fiches.filter(r=>r.afaire).sort((a,b)=>a.afaire.rang-b.afaire.rang||(a.depuis||a.date)-(b.depuis||b.date));
const investi=r=>r.achat+r.port+r.protection+r.pieces-(r.recu_vendeur||0);
function accueil(){
 const capital=somme(stock,investi),dort=stock.filter(r=>age(r)>=30),faire=actions();
 const groupes=db.etapes.slice(1,6).map(s=>[s,stock.filter(r=>r.statut===s).length]);
 const total=stock.reduce((a,r)=>a+(r.quantite||1),0),mois=vendus.filter(r=>r.dateVente&&jourMois(r.dateVente)===today().slice(0,7));
 const duMois=depenses(today().slice(0,7)),charges=depenses(),net=(rows,moins)=>money(Math.round((somme(rows,r=>r.calcul.realise)-moins)*100)/100);
 const toutes=accueil.toutes===true,visibles=faire.slice(0,toutes?999:6);
 view.innerHTML=`<div class="hero">${dessin}<div class="label">Capital en stock</div><h2>${money(capital)}</h2><p>${total} unité${total===1?"":"s"} en stock · ${pistes.length} piste${pistes.length===1?"":"s"} à étudier${dort.length?`<br>${money(somme(dort,investi))} immobilisés depuis 30 jours ou plus`:''}</p><button data-tab="4">Simuler une réparation &nbsp; ↗</button></div>
 <div class="cards">${card(2,"Bénéfice du mois",net(mois,duMois),`${duMois?money(duMois)+' de dépenses déduites · ':''}${net(vendus,charges)} depuis le début · ${vendus.length} vente${vendus.length===1?'':'s'}`)+card(4,"Marge prévisionnelle",money(somme(stock.filter(r=>r.cible),r=>r.calcul.marge)),stock.filter(r=>!r.cible).length+" en stock sans prix de revente")+card(5,"À faire",faire.length,faire.filter(r=>r.afaire.rang===0).length+" à traiter en premier")}</div>
 <div class="duo"><div class="panel"><h2>À faire</h2>${visibles.map(r=>`<button class="tache" data-id="${esc(r.id)}"><span class="rang r${r.afaire.rang}"></span><span><b>${esc(r.modele)}${r.stockage?' '+esc(r.stockage)+' Go':''}</b><small>${esc(r.afaire.texte)}</small></span>${badge(r)}</button>`).join('')||'<p class="empty">Rien d’urgent. Ajoute une piste depuis le salon Discord #expert-ia ou avec « Nouvelle fiche ».</p>'}${faire.length>6?`<button class="link" id="toutes">${toutes?'Réduire':`Voir les ${faire.length} actions`} →</button>`:''}</div>
 <div class="panel"><div class="row"><h2>Parcours du stock</h2><button class="link" data-tab="1">Tout voir →</button></div>${groupes.map(([s,n])=>`<div class="line"><span>${s}</span><b>${n}</b></div><div class="progress"><i style="width:${100*n/(stock.length||1)}%"></i></div>`).join('')}<button class="link" data-tab="3">Catalogue des écrans ↗</button></div></div>
 <div class="panel"><div class="row"><h2>Dernières fiches</h2><button class="link" data-tab="1">Stock & pistes →</button></div>${articles(db.fiches.slice(0,5))}</div>`;
 if($('#toutes'))$('#toutes').onclick=()=>{accueil.toutes=!toutes;accueil()}
}
// Ce qui rapporte vraiment : par modèle, bénéfice moyen, délai et rendement des ventes faites.
function rentabilite(){
 const groupes=new Map();
 for(const r of vendus){const nom=r.modele.replace(/ \(\d+ sur \d+\)$/,'');groupes.set(nom,[...(groupes.get(nom)||[]),r])}
 const lignes=[...groupes].map(([nom,v])=>{const gain=somme(v,r=>r.calcul.realise),cout=somme(v,r=>r.calcul.cout);
 return {nom,n:v.length,gain,moyen:gain/v.length,jours:v.reduce((a,r)=>a+age(r),0)/v.length,rendement:cout?100*gain/cout:null}}).sort((a,b)=>b.gain-a.gain);
 return table(['Article','-Ventes','Bénéfice total','-Bénéfice moyen','Délai moyen','-Rendement'],lignes.map(l=>`<tr><td><b>${esc(l.nom)}</b></td><td class="sec">${l.n}</td><td>${prix(l.gain)}</td><td class="sec">${money(Math.round(l.moyen*100)/100)}</td><td>${Math.round(l.jours)} j</td><td class="sec">${l.rendement==null?'—':Math.round(l.rendement)+' %'}</td></tr>`),'Le classement apparaîtra après ta première vente.')
}
function dossiers(){
 const ventes=tab===2,contacts=tab===5;
 let data=ventes?vendus:contacts?db.fiches.filter(r=>r.contact||r.relance||r.vendeur||r.acheteur):db.fiches.filter(r=>r.statut!=='Vendu');
 const mois=Array.from({length:6},(_,i)=>{let t=new Date(); t.setDate(1);t.setMonth(t.getMonth()+i-5);let m=jourMois(t/1000),x=Math.round((somme(vendus.filter(r=>r.dateVente&&jourMois(r.dateVente)===m),r=>r.calcul.realise)-depenses(m))*100)/100;return [t.toLocaleString('fr-FR',{month:'short'}),x]});
 const max=Math.max(1,...mois.map(m=>Math.abs(m[1])));
 view.innerHTML=(ventes?`<div class="cards">${card(2,'Chiffre d’affaires',money(somme(vendus,r=>r.vente)),'Total encaissé')+card(4,'Bénéfice réalisé',money(Math.round((somme(vendus,r=>r.calcul.realise)-depenses())*100)/100),depenses()?money(depenses())+' de dépenses générales déduites':'Hors impôts et dépenses non saisies')+card(1,'Délai moyen',vendus.length?Math.round(vendus.reduce((a,r)=>a+age(r),0)/vendus.length)+' j':'—',vendus.length+' vente'+(vendus.length===1?'':'s'))}</div><div class="panel"><h2>Bénéfice mensuel</h2><div class="bars">${mois.map(([m,v])=>`<div>${money(v)}<i class="${v<0?'perte':''}" style="height:${Math.abs(v)/max*86}px"></i>${m}</div>`).join('')}</div></div><div class="panel"><h2>Ce qui rapporte</h2>${rentabilite()}</div>${panneauDepenses()}${panneauLivre()}`:'')+`<div class="panel"><div class="row"><h2 id="combien" aria-live="polite"></h2><button class="link" id="csv">Exporter CSV ↓</button></div><div class="filters"><input id="q" type="search" aria-label="Rechercher une fiche" placeholder="Modèle, contact, emplacement…"><select id="etat" aria-label="Filtrer par étape"><option value="">Toutes les étapes</option>${db.etapes.map(s=>`<option>${s}</option>`).join('')}</select>${contacts?'':`<select id="tri" aria-label="Trier"><option value="">Plus récentes</option><option value="marge">Meilleure marge</option><option value="cout">Plus chères</option><option value="age">Plus anciennes</option></select>`}</div><div id="rows"></div><button class="link" id="suite"></button></div>`;
 const cles={marge:r=>-(r.calcul.realise??(r.cible&&r.chiffrable!==false?r.calcul.marge:-1e9)),cout:r=>-r.calcul.cout,age:r=>r.date};
 let lignes,plafond=100;
 function filtre(){lignes=data.filter(r=>(!$('#etat').value||r.statut===$('#etat').value)&&[r.modele,r.stockage,r.lieu,r.contact,r.vendeur,r.acheteur,r.note,r.panne,r.numero_interne,r.reference,r.suivi_colis].join(' ').toLowerCase().includes($('#q').value.trim().toLowerCase()));
 const cle=cles[$('#tri')?.value];if(cle)lignes.sort((a,b)=>cle(a)-cle(b));
 if(contacts)lignes.sort((a,b)=>(a.relance||'z').localeCompare(b.relance||'z'));
 plafond=100;afficher()}
 function afficher(){const vues=lignes.slice(0,plafond),reste=lignes.length-vues.length;
 $('#combien').textContent=(lignes.length<data.length?lignes.length+' sur ':'')+data.length+' fiche'+(data.length===1?'':'s');
 $('#suite').hidden=!reste;$('#suite').textContent=`Afficher la suite (${reste} fiche${reste===1?'':'s'})`;
 $('#rows').innerHTML=contacts?table(['Contact','Modèle','Étape','Relance',''],vues.map(r=>`<tr data-id="${r.id}"><td>${esc(r.contact||r.vendeur||r.acheteur||'À compléter')}</td><td>${esc(r.modele)}</td><td>${badge(r)}</td><td>${quand(r.relance)}</td><td><button class="link">Ouvrir →</button></td></tr>`),'Ajoute un contact ou une date de relance dans une fiche.'):articles(vues)}
 $('#q').oninput=$('#etat').onchange=filtre;if($('#tri'))$('#tri').onchange=filtre;filtre();$('#suite').onclick=()=>{plafond+=300;afficher()};$('#csv').onclick=()=>exporter(lignes);if($('#depense'))brancherDepenses();if($('#annee'))brancherLivre();
}
function panneauDepenses(){
 if(!db.depenses)return'';
 const vues=db.depenses.filter(d=>!d.supprimee),jetees=db.depenses.filter(d=>d.supprimee);
 return `<div class="panel"><h2>Dépenses générales</h2><p class="sub">Outils, colle, emballages, abonnements, pièces d’avance. Tout ce qui est déjà dans une fiche ne va pas ici : ce serait compté deux fois.</p>
 <form id="depense" class="grille"><label>Dépense<input name="motif" required maxlength="120" placeholder="Kit de tournevis" autocomplete="off"></label><label>Montant (€)<input name="montant" type="number" min="0.01" max="1000000" step="0.01" required></label><label>Date<input name="jour" type="date" max="${today()}" value="${today()}" required></label><label>&nbsp;<button class="primary">Ajouter la dépense</button></label></form><p id="depenseerr" class="erreur" role="alert"></p>
 ${table(['Date','Dépense','Montant',''],vues.map(d=>`<tr><td>${quand(d.jour)} ${d.jour.slice(0,4)}</td><td><b>${esc(d.motif)}</b></td><td>${money(d.montant)}</td><td><button class="link neg" data-depense="${d.id}">Supprimer</button></td></tr>`),'Aucune dépense enregistrée.')}
 ${jetees.length?`<details class="ecart"><summary>${jetees.length} supprimée${jetees.length===1?'':'s'} depuis moins de 30 jours</summary>${table(['Date','Dépense','Montant',''],jetees.map(d=>`<tr><td>${quand(d.jour)}</td><td>${esc(d.motif)}</td><td>${money(d.montant)}</td><td><button class="link" data-depense="${d.id}" data-garder="1">Remettre</button></td></tr>`),'')}</details>`:''}</div>`
}
function panneauLivre(){
 if(!db.annees?.length)return'';
 return `<div class="panel"><h2>Livre de l’année</h2><p class="sub">Tes ventes et tes achats, un par ligne avec le total, à ouvrir dans Excel. Aucun nom d’acheteur ni de vendeur.</p><div class="filters"><select id="annee" aria-label="Année du livre">${db.annees.map(a=>`<option>${a}</option>`).join('')}</select><a class="link" data-livre="ventes" download>Ventes ↓</a><a class="link" data-livre="achats" download>Achats ↓</a></div></div>`
}
function brancherLivre(){
 const choisir=()=>document.querySelectorAll('[data-livre]').forEach(a=>a.href='/livre?sens='+a.dataset.livre+'&annee='+$('#annee').value);
 $('#annee').onchange=choisir;choisir()
}
function brancherDepenses(){
 const f=$('#depense'),nonce=crypto.randomUUID(),noter=async(b,d)=>{b.disabled=true;$('#depenseerr').textContent='';try{await envoyer('/depense',d);await charger()}catch(e){b.disabled=false;$('#depenseerr').textContent=e.message}};
 f.onsubmit=e=>{e.preventDefault();noter(f.querySelector('button'),{...Object.fromEntries(new FormData(f)),nonce})};
 view.querySelectorAll('[data-depense]').forEach(b=>b.onclick=()=>noter(b,{id:+b.dataset.depense,garder:'garder' in b.dataset}));
}
function jourMois(t){return new Date(t*1000).toLocaleDateString('sv-SE').slice(0,7)}
function exporter(lignes){
 const keys=['modele','stockage','statut','contact','lieu','relance','quantite',...Object.keys(couts),'boost','remboursement','recu_vendeur','vendeur','acheteur','offre_emise','offre_recue','negociation','publication','suivi_colis','sav','realise','note'];
 const chaine=v=>typeof v==='number'?String(v).replace('.',','):'"'+String(v??'').replace(/^([\s]*[=+@-])/,"'$1").replaceAll('"','""')+'"';
 const contenu=[keys.join(';'),...lignes.map(r=>keys.map(k=>chaine(k==='realise'?r.calcul.realise:r[k])).join(';'))].join('\r\n');
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob(['\ufeff'+contenu],{type:'text/csv;charset=utf-8'}));a.download='atelier-'+today()+'.csv';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)
}
const TECHNOS=['LCD','LTPS','OLED hard','OLED soft','Reconditionné'];
function moinsCher(){
 const choix={};
 db.ecrans.forEach((e,i)=>{
  if(e.rupture||!(e.prix_ttc>0)||!TECHNOS.includes(e.qualite))return;
  // Un port inconnu passe après les offres complètes : son total serait trompeur.
  const o={...e,i,total:cents(e.prix_ttc)+cents(e.port||0),rang:e.port==null?1:0},cle=e.modele+'|'+e.qualite,a=choix[cle];
  if(!a||o.rang<a.rang||o.rang===a.rang&&o.total<a.total)choix[cle]=o});
 const technos=TECHNOS.filter(q=>Object.keys(choix).some(k=>k.endsWith('|'+q))),modeles=[...new Set(Object.values(choix).map(o=>o.modele))].sort((a,b)=>a.localeCompare(b,'fr',{numeric:true}));
 return table(['Modèle',...technos],modeles.map(m=>`<tr><td><b>${esc(m)}</b></td>${technos.map(q=>{const o=choix[m+'|'+q];return `<td>${o?`<button class="link" data-part="${o.i}" title="${esc(o.fournisseur+' · relevé du '+o.date)}">${money(o.total/100)}</button><small>${esc(o.fournisseur)}${o.rang?' · hors port':''}</small>`:'—'}</td>`}).join('')}</tr>`),'Aucun relevé de prix disponible.')
}
// Une boutique par ligne : ce que coûteraient tous les écrans attendus, pris ensemble, avec un seul port.
function paniers(qualite){
 const besoin=db.fiches.filter(r=>r.ecran_a_commander),boutiques={};
 for(const e of db.ecrans){
  if(e.rupture||!(e.prix_ttc>0)||e.qualite!==qualite)continue;
  const b=boutiques[e.fournisseur.toLowerCase()]??={nom:e.fournisseur,offres:{}},a=b.offres[e.modele];
  if(!a||e.prix_ttc<a.prix_ttc)b.offres[e.modele]=e}
 const lignes=Object.values(boutiques).map(b=>{
  const trouves=besoin.filter(r=>b.offres[r.modele]),ports=trouves.map(r=>b.offres[r.modele].port).filter(p=>p!=null);
  return {...b,n:trouves.length,pieces:trouves.reduce((s,r)=>s+cents(b.offres[r.modele].prix_ttc)*(r.quantite||1),0),port:ports.length?Math.max(...ports.map(cents)):null}
 }).filter(b=>b.n).sort((a,b)=>b.n-a.n||(a.port==null)-(b.port==null)||a.pieces+a.port-b.pieces-b.port);
 return {besoin,lignes}
}
function aCommander(){
 const qualite=$('#cq').value,{besoin,lignes}=paniers(qualite);
 const offre=r=>{const b=lignes.find(l=>l.offres[r.modele]),e=b?.offres[r.modele];return e?`<a class="link" href="${esc(/^https:\/\//.test(e.url)?e.url:'#')}" rel="noreferrer" target="_blank">${money(e.prix_ttc)} · ${esc(b.nom)} ↗</a>`:'—'};
 $('#commande').innerHTML=table(['Téléphone','Étape','Diagnostic','Écran'],besoin.map(r=>`<tr><td><button class="link" data-id="${esc(r.id)}">${esc(r.modele)}</button></td><td>${badge(r)}</td><td class="piece">${esc(r.panne)}${/^Vérifie/.test(r.afaire?.texte)?'<small class="neg">Vérifie iCloud, IMEI et MDM avant de payer l’écran</small>':''}</td><td>${offre(r)}</td></tr>`),'')
 +table(['Boutique','Écrans trouvés','Prix des écrans','Port','Total'],lignes.map(l=>`<tr><td><b>${esc(l.nom)}</b></td><td>${l.n} sur ${besoin.length}</td><td>${money(l.pieces/100)}</td><td>${l.port==null?'à vérifier':money(l.port/100)}</td><td><b>${money((l.pieces+(l.port||0))/100)}</b></td></tr>`),'Aucune boutique relevée ne vend ces écrans dans cette qualité.')
}
function tarifs(){
 const attendus=db.fiches.filter(r=>r.ecran_a_commander).length;
 const options=k=>[...new Set(db.ecrans.map(e=>e[k]))].sort((a,b)=>a.localeCompare(b,'fr',{numeric:true})).map(v=>`<option>${esc(v)}</option>`).join('');
 view.innerHTML=`${attendus?`<div class="panel ecrans" id="achats"><h2>Écrans à commander · ${attendus}</h2><p class="sub">Une seule commande, un seul port. Prix relevés, à confirmer sur le site. Une fois commandé, choisis « Commandée » dans la fiche, sous « Atelier, livraison et SAV ».</p><div class="filters"><select id="cq" aria-label="Qualité des écrans à commander">${TECHNOS.filter(q=>db.ecrans.some(e=>e.qualite===q)).map(q=>`<option ${q==='OLED hard'?'selected':''}>${q}</option>`).join('')}</select></div><div id="commande"></div></div>`:''}<div class="panel ecrans"><h2>Le moins cher, port compris</h2><p class="sub">Une offre en stock par technologie. Clique un prix pour simuler la réparation.</p>${moinsCher()}</div><div class="panel"><h2>Fournisseurs et technologies</h2><p class="sub">Tarifs TTC relevés, à confirmer avant commande. Port inconnu à ajouter dans la simulation. Les offres sans prix vérifié sont exclues des calculs.</p><div class="filters"><select id="mo" aria-label="Modèle"><option value="">Choisis un modèle</option>${options('modele')}</select><select id="qu" aria-label="Qualité d’écran"><option value="">Toutes les qualités</option>${options('qualite')}</select></div><div id="rows"></div></div>`;
 function filt(){
 // La liste entière fait plusieurs écrans de haut : elle ne s'affiche qu'une fois filtrée.
 if(!$('#mo').value&&!$('#qu').value){$('#rows').innerHTML=`<p class="empty">Choisis un modèle ou une qualité pour voir le détail des ${db.ecrans.length} offres relevées.</p>`;return}
 const lignes=db.ecrans.map((e,i)=>({...e,i})).filter(e=>(!$('#mo').value||e.modele===$('#mo').value)&&(!$('#qu').value||e.qualite===$('#qu').value)).sort((a,b)=>a.modele.localeCompare(b.modele)||a.prix_ttc-b.prix_ttc);
 $('#rows').innerHTML=table(['Modèle','Technologie','Prix TTC','Port','Boutique','Détail',''],lignes.map(e=>`<tr><td><b>${esc(e.modele)}</b></td><td>${esc(e.qualite)}</td><td>${money(e.prix_ttc)}</td><td>${money(e.port)}</td><td><a class="link" href="${esc(/^https:\/\//.test(e.url)?e.url:'#')}" rel="noreferrer" target="_blank">${esc(e.fournisseur)} ↗</a><small>${esc(e.date)}</small></td><td class="piece">${esc(e.notes)}</td><td>${e.rupture?'Rupture':e.prix_ttc>0?`<button data-part="${e.i}">Simuler</button>`:''}</td></tr>`),'Aucune référence pour cette sélection.')}
 $('#mo').onchange=$('#qu').onchange=filt;filt();
 if(attendus){$('#cq').onchange=aCommander;aCommander()}
}
function modele(m){return db.modeles.find(x=>x.modele===m)||{}}
function calculateur(){
 const g=db.reglages;
 view.innerHTML=`<div class="panel"><div class="row"><h2>Quel prix proposer ?</h2><button class="primary" data-nouveau="1">Calcul libre</button></div><p class="sub">Prix d’achat maximum pour un téléphone à l’écran cassé, sans autre panne. ${g.protection?'La protection acheteur Vinted est déjà déduite.':''}</p>
 <div class="grille"><label>Bénéfice souhaité (€)<input id="obj" type="number" min="0" placeholder="Selon le modèle"></label><label>Réserve pour imprévu (€)<input type="number" id="risque" min="0" value="${g.reserve}"></label><label>Port et petits frais (€)<input id="autres" type="number" min="0" value="${g.port+g.divers}"></label></div><div id="rows"></div></div>
 <form class="panel" id="reglages"><h2>Mes réglages</h2><p class="sub">Repris dans chaque nouvelle fiche, le calculateur et l’expert Discord.</p>
 <div class="grille">${[['taux','Cotisations sur la vente (%)','0.1',''],['objectif','Bénéfice souhaité (€)','1','Selon le modèle'],['reserve','Réserve pour imprévu (€)','1',''],['port','Livraison du téléphone (€)','0.01',''],['divers','Petits frais : joint, colis (€)','0.01','']].map(([k,t,pas,vide])=>`<label>${t}<input type="number" name="${k}" min="0" max="${k==='taux'?99:10000}" step="${pas}" placeholder="${vide}" value="${esc(g[k])}"></label>`).join('')}
 <label class="coche"><input type="checkbox" name="protection" ${g.protection?'checked':''}>Ajouter la protection acheteur Vinted (0,70 € + 5 %)</label>
 <label class="coche large"><input type="checkbox" name="appliquer">Appliquer aussi ce taux de cotisations aux fiches non vendues</label></div>
 <p class="sub">En micro-entreprise, la vente de marchandises compte 12,3 % de cotisations en 2026. Laisse 0 si tu n’es pas concerné.</p>
 <footer><span id="rmsg" role="status"></span><button class="primary">Enregistrer les réglages</button></footer></form>`;
 function sim(){const autres=Math.max(0,+$('#autres').value),risque=Math.max(0,+$('#risque').value);
 $('#rows').innerHTML=table(['Modèle','-Revente estimée','-Écran','Offre plafond',''],db.modeles.map((m,i)=>{const max=plafond(m,autres,risque);
 return `<tr><td><b>${esc(m.modele)} · ${m.stockage} Go</b><small>${esc(m.source)}</small></td><td class="sec">${money(m.cible)}</td><td class="sec">${money(m.ecran)}${m.releve?`<small>dès ${money(m.releve.prix)} en ${esc(m.releve.qualite)}</small>`:''}</td><td>${max==null?'À chiffrer':max>0?prix(max):'<span class="neg">À éviter</span>'}</td><td><button class="link" data-sim="${i}">Détailler →</button></td></tr>`}),'')}
 $('#risque').oninput=$('#obj').oninput=$('#autres').oninput=sim;sim();
 $('#reglages').onsubmit=async e=>{e.preventDefault();const f=e.target,d=Object.fromEntries(new FormData(f)),b=f.querySelector('.primary');
 d.protection=f.elements.protection.checked;d.appliquer=f.elements.appliquer.checked;b.disabled=true;
 try{await envoyer('/reglages',d);await charger(true);$('#rmsg').textContent='Réglages enregistrés.'}catch(x){$('#rmsg').textContent=x.message;b.disabled=false}}
}
function plafond(m,autres,risque){
 if(!m.cible||!m.ecran)return null;
 const cible=cents(m.cible),budget=cible-Math.round(cible*cents(db.reglages.taux)/10000)-cents(m.ecran)-cents(autres)-cents(risque)-cents(objectif(m));
 return (db.reglages.protection?Math.floor((budget-70)*100/105):budget)/100
}
let derniereCote="",ecranActuel=0, ouverture=0, nonce, rattache=null, autreExemplaire=false, protectionLibre=false, cibleLibre=false, ticketCote=0, modifie=false;
function objectif(m){return $('#obj').value===''?(m.objectif??40):Math.max(0,+$('#obj').value)}
function selectionPiece(){
 $('#piece').innerHTML='<option value="">Ajouter ou remplacer l’écran dans les pièces</option>'+db.ecrans.map((x,i)=>x.modele===el('modele').value&&x.prix_ttc>0&&!x.rupture?`<option value="${i}">${esc(x.fournisseur)} · ${esc(x.qualite)} · ${money(x.prix_ttc)} · port ${money(x.port)}</option>`:'').join('')
}
function choisirPiece(i){
 const p=db.ecrans[i];el('pieces').value=Math.round((Math.max(0,+el('pieces').value-ecranActuel)+p.prix_ttc+(p.port||0))*100)/100;
 ecranActuel=p.prix_ttc+(p.port||0);
 if(!el('panne').value)el('panne').value='Écran';el('note').value+=(el('note').value?'\n':'')+'Écran · '+p.qualite+' · '+p.fournisseur;
 $('#piece').value=String(i);simule();conseiller()
}
// Plus petit prix de vente qui paie ce coût et ses propres cotisations, comme expert_mobile.seuil.
function seuil(cout,taux){
 let p=Math.floor(cout*10000/(10000-taux));while(p-Math.round(p*taux/10000)<cout)p++;return p
}
function simule(){
 const v=k=>Math.round((Number(el(k).value)||0)*100);
 const cotisation=Math.round(v('taux')*v(el('statut').value==='Vendu'?'vente':'cible')/10000);const cout=cotisation+v('achat')+v('pieces')+v('port')+v('protection')+v('frais')+v('boost')+v('remboursement')-v('recu_vendeur');
 const vendu=el('statut').value==='Vendu',garde=vendu?0:v('reserve'),marge=(vendu?v('vente'):v('cible'))-cout-garde,mini=seuil(cout-cotisation+garde,v('taux'));
 const budget=marge+v('achat')+v('protection')-v('objectif');
 const max=(v('achat')?v('protection')===protection(v('achat')):!protectionLibre&&!v('protection'))?Math.floor((budget-70)*100/105):budget-v('protection');
 el('vente').required=vendu;el('vente').parentNode.hidden=!vendu;el('vente').parentNode.style.display=vendu?'flex':'none';
 // Même règle que la liste : pas de marge affichée tant que la réparation n'est pas chiffrée, ni pour un téléphone bloqué.
 const ko=(el('controles').value||'').split(';').filter(x=>x.endsWith(':ko')).map(x=>x.split(':')[0]);
 if(!vendu&&el('pieces_inconnues').value==='partiel'){$('#simulation').textContent='Réparation à chiffrer · confirme le coût total des pièces en le saisissant, même si le montant proposé est correct.';return}
 if(!vendu&&el('pieces_inconnues').value&&!v('pieces')){$('#simulation').textContent='Coût '+money(cout/100)+' sans la réparation. Note le prix des pièces pour voir la marge et le prix maximum.';return}
 if(['Piste','Écarté'].includes(el('statut').value)&&(db.controles||[]).some(c=>c.bloquant&&ko.includes(c.cle))){$('#simulation').textContent='Téléphone bloqué ou invendable : aucune marge à calculer.';return}
 if(!vendu&&!v('cible')){$('#simulation').textContent='Coût '+money(cout/100)+' · Revente et marge à chiffrer';return}
 const bas=Math.round(v('cible')*90/100),stress=bas-Math.round(bas*v('taux')/10000)-cout+cotisation-garde;
 $('#simulation').innerHTML=`Coût ${money(cout/100)} · Seuil ${money(mini/100)}<br>${vendu?'Bénéfice réalisé':'Marge estimée'} ${prix(marge/100)}${cout?' · '+(100*marge/cout).toLocaleString('fr-FR',{maximumFractionDigits:0})+' %':''}${vendu?'':'<br>Prix d’achat maximum · <b>'+(max>=0?money(max/100):'Objectif impossible')+'</b>'}${$('#piece').value!==''?'<br>Port fournisseur inclus si renseigné. Ajoute les coûts manquants.':''}`
 if(!vendu&&modele(el('modele').value).modele)$('#simulation').insertAdjacentHTML('beforeend','<br>Revente −10 % · marge '+prix(stress/100));
}
function ouvrir(r={}){
 if(r.lot&&!r.dateVente){lot=r;$('#lotnom').textContent=r.modele+' · '+r.quantite+' restant(s)';$('#venteLot').reset();$('#venteLot').elements.n.max=r.quantite;$('#loterr').textContent='';$('#lot').showModal();return}
 derniereCote="";edition=r;ouverture++;ticketCote++;nonce=crypto.randomUUID();ecranActuel=r.ecran_inclus||0;form.reset();rattache=null;autreExemplaire=false;$('#doublon').hidden=$('#lu').hidden=true;
 el('brouillon').innerHTML='<option value="">Aucun</option>'+db.brouillons.filter(b=>!db.liens['brouillon'+b.id]||db.liens['brouillon'+b.id]===r.id).map(b=>'<option value="brouillon'+b.id+'">'+esc(b.titre||b.id)+'</option>').join('');
 $('#trace').innerHTML='';if(r.id)historique(r.id);
 document.querySelectorAll('#extras details').forEach(t=>t.open=false);
 $('#galerie').innerHTML=(r.images||[]).map(id=>'<a href="/photo/'+id+'" target="_blank" rel="noopener"><img src="/photo/'+id+'" width="62" height="62" style="object-fit:cover;border-radius:8px" alt="Photo du stock"></a>').join('');$('#err').textContent='';$('#edit').textContent=r.id?'Fiche · '+r.modele:'Nouvelle fiche';
 const g=db.reglages,base={statut:'Piste',...(r.id?{}:{reserve:g.reserve,port:g.port,frais:g.divers,taux:g.taux}),objectif:g.objectif??modele(r.modele).objectif??40,...r};
 if(r.pieces_inconnues&&!r.pieces)base.pieces='';
 if(!r.id&&!r.protection&&g.protection)base.protection=protection(cents(r.achat))/100||'';
 protectionLibre=!g.protection||cents(base.protection)!==protection(cents(base.achat));cibleLibre=!!r.id;
 el('statut').innerHTML=db.etapes.filter(s=>r.statut==='Vendu'?s==='Vendu':!r.id||['Piste','Écarté'].includes(r.statut)||!['Piste','Écarté'].includes(s)).map(s=>`<option>${s}</option>`).join('');
 for(const c of form.elements)if(c.name)c.value=base[c.name]??'';
 if(r.statut!=='Vendu')el('vente').value='';
 $('#retour').hidden=r.statut!=='Vendu'||!r.version||!!r.lot;
 $('#effacer').hidden=!r.id||!r.version||!!r.lot;
 $('#save').disabled=!!r.lot;
 if(r.lot)$('#err').textContent='Vente partielle consultable en lecture seule.';
 $('#cote').textContent=r.source||(r.id?'':modele(r.modele).source)||'';
 modifie=false;$('#conseil').innerHTML='';
 selectionPiece();simule();afficherControles();$('#fiche').showModal();$('.colonnes').scrollTop=0;el(r.id?'statut':'modele').focus();demanderConseil()
}
async function historique(ref){
 let lignes;try{const r=await fetch('/historique?ref='+encodeURIComponent(ref));if(!r.ok)throw 0;lignes=await r.json()}catch{lignes=db.journal.filter(x=>x.ref===ref)}
 if(edition.id===ref)$('#trace').innerHTML=lignes.length?'<b>Historique</b>'+lignes.map(x=>`<p class="sub">${jour(x.le)} · ${esc(x.detail)}</p>`).join(''):''
}
// La cote dépend du stockage : le serveur la calcule, sans écraser un prix saisi à la main.
async function chercherCote(){
 const nom=el('modele').value,go=el('stockage').value,ticket=++ticketCote;
 if(!cibleLibre&&el('cible').value)derniereCote=el('cible').value;
 const ancien=!cibleLibre&&derniereCote?' · Ancienne cote non utilisée '+money(derniereCote):'';
 if(!cibleLibre){el('cible').value='';edition={...edition,source:''};ticketConseil++;$('#conseil').textContent='';simule();conseiller()}
 $('#cote').textContent=nom?'Vérification en cours'+ancien:'';
 if(!nom)return;
 let c;try{const r=await fetch('/cote?'+new URLSearchParams({modele:nom,stockage:go}));if(!r.ok)throw 0;c=await r.json()}catch{c={cible:null,source:'Cote indisponible'}}
 if(ticket!==ticketCote)return;
 $('#cote').textContent=c.source+(!c.cible?ancien:'')+(cibleLibre&&c.cible&&cents(c.cible)!==cents(el('cible').value)?' · '+money(c.cible):'');
 if(!cibleLibre)edition={...edition,source:c.source};
 if(!cibleLibre)el('cible').value=c.cible||'';simule();conseiller()
}
function proposerRattachement(d){
 if(edition.id&&!['Piste','Écarté'].includes(edition.statut)||['Piste','Écarté'].includes(d.statut)||rattache||autreExemplaire)return false;
 // Un service plus ancien que la page ignorerait le rattachement et créerait un doublon.
 const candidats=db.contrat!==CONTRAT?[]:stock.filter(x=>x.modele===d.modele&&!x.version&&!x.lot&&(!x.annonce||!edition.origine||edition.origine==='article'+x.annonce)&&(!x.stockage||!d.stockage||x.stockage===d.stockage)).slice(0,3);
 if(!candidats.length)return !!stock.some(x=>x.modele===d.modele)&&!confirm("Ce modèle est déjà en stock. Enregistrer un autre exemplaire ?");
 const z=$('#doublon');
 z.innerHTML=`<p><b>Cet achat est peut-être déjà saisi depuis Discord.</b> Le compléter évite de le compter deux fois.</p>${candidats.map((x,i)=>`<button type="button" data-rattacher="${i}">Compléter l’achat du ${jour(x.date)} · ${money(x.calcul.cout)}</button>`).join('')}<button type="button" class="link" data-rattacher="">C’est un autre exemplaire</button>`;
 z.hidden=false;z.scrollIntoView({block:'nearest'});
 z.onclick=e=>{const b=e.target.closest('[data-rattacher]');if(!b)return;const x=candidats[b.dataset.rattacher];
 if(!x){autreExemplaire=true;z.hidden=true;return form.requestSubmit()}
 rattache=x;
 if(cents(x.achat)!==cents(el('achat').value)+cents(el('port').value)+cents(el('protection').value)){el('achat').value=x.achat;el('port').value=el('protection').value='';protectionLibre=true}
 if(x.pieces)el('pieces').value=x.pieces;
 z.innerHTML=`<p>Montants repris de l’achat du ${jour(x.date)}. Vérifie, puis enregistre.</p>`;simule()};
 return true
}
async function envoyer(url,data,encore=true){
 const cle=db.cles,r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json','X-Atelier':cle},body:JSON.stringify(data)});
 // Service relancé pendant que la page était ouverte : on reprend son nouveau code d'accès, la saisie n'est pas perdue.
 if(r.status===403&&encore){const n=await fetch('/donnees').then(x=>x.ok?x.json():{}).catch(()=>({}));
  if(n.contrat&&n.contrat!==CONTRAT)throw Error('Le programme a été mis à jour. Note ta saisie, puis recharge la page.');
  if(n.cles&&n.cles!==cle){db.cles=n.cles;return envoyer(url,data,false)}}
 const d=await r.json().catch(()=>({}));
 if(!r.ok)throw Error(d.erreur||(db.contrat!==CONTRAT?'Redémarre le service pour utiliser cette fonction.':'Actualise la page puis réessaie.'));return d
}
// L'action porte sur la fiche ouverte au moment du clic. Si une autre s'ouvre pendant l'envoi, elle reste telle quelle.
async function terminer(action){
 const numero=ouverture,nom=el('modele').value,bouton=$('#save');bouton.disabled=true;
 try{await action();await charger();if(numero===ouverture)$('#fiche').close()}
 catch(e){
  if(numero!==ouverture||$('#fiche').open===false)return alert(`${nom} n’a pas été enregistré : ${e.message}`);
  $('#err').textContent=e.message;$('#err').scrollIntoView({block:'nearest'})}
 finally{if(numero===ouverture)bouton.disabled=false}
}
$('#save').insertAdjacentHTML('beforebegin','<button id="effacer" type="button" class="link neg" hidden>Supprimer</button>');
$('#save').insertAdjacentHTML('beforebegin','<button id="retour" type="button" class="link" hidden>Retour en stock</button>');
$('#retour').onclick=async()=>{if(!confirm("Article récupéré et acheteur intégralement remboursé ? Cette action annule la vente dans le bilan et remet la fiche en stock. Les frais saisis restent à vérifier. Aucun paiement ne sera envoyé."))return;
await terminer(()=>envoyer('/fiche',{...edition,statut:'À vendre',retour:true}))};
$('#effacer').onclick=async()=>{if(!confirm('Supprimer cette fiche, ses photos et son historique, y compris son éventuel achat ou sa vente du bilan ? '+(db.corbeille?'Tu pourras la restaurer pendant 30 jours depuis l’onglet Journal.':'C’est définitif tant que le service n’est pas redémarré.')))return;
await terminer(()=>envoyer('/supprimer',{id:edition.id,version:edition.version,empreinte:edition.empreinte}))};
form.onsubmit=async e=>{e.preventDefault();const d=Object.fromEntries(new FormData(form));if(!form.reportValidity())return;
if(proposerRattachement(d))return;
 const fiche=edition,lien=rattache,fichiers=[...$('#photos').files],
 envoi={...d,nonce,ecran_inclus:Math.min(ecranActuel,+d.pieces),empreinte:lien?lien.empreinte:fiche.empreinte,rattacher:lien?.id,origine:fiche.origine,id:fiche.id,version:fiche.version,source:fiche.source||modele(d.modele).source};
 await terminer(async()=>{
 if(fichiers.length+(fiche.images||[]).length>8 || fichiers.reduce((n,f)=>n+f.size,0)>18*1024*1024 || fichiers.some(f=>f.size>12*1024*1024))throw Error('Vérifie la taille et le nombre des photos.');
 envoi.ajouts=await Promise.all(fichiers.map(f=>new Promise((resolve,reject)=>{let r=new FileReader();r.onload=()=>resolve(r.result.split(',')[1]);r.onerror=reject;r.readAsDataURL(f)})));
 await envoyer('/fiche',envoi)})};
$('#venteLot').onsubmit=async e=>{e.preventDefault();const d=Object.fromEntries(new FormData(e.target));const b=e.target.querySelector('.primary');b.disabled=true;try{await envoyer('/lot',{...d,id:lot.id,avant:lot.quantite,empreinte:lot.empreinte});await charger();$('#lot').close()}catch(e){$('#loterr').textContent=e.message}finally{b.disabled=false}};
function render(){
 // Actualiser ne doit pas effacer une recherche en cours.
 const champs=tabAffiche===tab?[...view.querySelectorAll('input[id],select[id]')].map(e=>[e.id,e.value]):[];tabAffiche=tab;
 $('#titre').textContent=onglets[tab];document.title=onglets[tab]+' · Reprise';history.replaceState(null,'',tab?'#'+tab:'/');$('#nav').innerHTML=onglets.map((t,i)=>`<button class="${tab===i?'active':''}" ${tab===i?'aria-current="page"':''} data-tab="${i}">${icon(i)}${t}</button>`).join('');
 const actif=$('nav .active');if($('#nav').scrollWidth>$('#nav').clientWidth)$('#nav').scrollLeft=actif.offsetLeft-$('#nav').offsetLeft-20;
 [accueil,dossiers,dossiers,tarifs,calculateur,dossiers,annonces,brouillons,negociations,colis,journal][tab]();
 for(const [id,v] of champs){const e=document.getElementById(id);if(!e||e.value===v)continue;e.value=v;e.dispatchEvent(new Event(e.tagName==='SELECT'?'change':'input'))}
}
async function charger(neuf){
 try{const r=await fetch('/donnees');if(!r.ok)throw Error();db=await r.json();
 db.reglages={...REGLAGES,...db.reglages};if(neuf===true)tabAffiche=-1;
 $('#demo').hidden=!db.demo;
 $('#perime').hidden=db.contrat===CONTRAT&&!db.perime;
 $('#perime').textContent='Le programme a été mis à jour, mais le service tourne encore avec l’ancienne version. Redémarre-le pour profiter des corrections.';
 stock=db.fiches.filter(r=>db.etapes.slice(1,6).includes(r.statut));vendus=db.fiches.filter(r=>r.statut==='Vendu');pistes=db.fiches.filter(r=>r.statut==='Piste');
 $('#liste').innerHTML=db.modeles.map(m=>`<option value="${esc(m.modele)}"></option>`).join('');
 $('#copie').textContent=db.sauvegarde==null?'':db.sauvegarde?'Sauvegardé le '+jour(db.sauvegarde):'Aucune sauvegarde';
 $('#alert').hidden=true;render()
 }catch(e){$('#alert').hidden=false;$('#alert').textContent='Données indisponibles. Vérifie le service local et actualise.';console.error(e)}
}
$('#couts').innerHTML=Object.entries(couts).map(([k,t])=>`<label>${t} (${k==="taux"?"%":"€"})<input type="number" name="${k}" min="0" max="1000000" step="0.01" placeholder="0"></label>`).join('');
el('cible').insertAdjacentHTML('afterend','<small id="cote" class="hint cote" role="status"></small>');
$('#date').textContent=new Date().toLocaleDateString('fr-FR',{weekday:'long',day:'numeric',month:'long',year:'numeric'});
$('#refresh').onclick=()=>charger();$('#new').onclick=()=>{if(db)ouvrir()};
// Un champ refusé dans une partie repliée bloquerait l'enregistrement sans rien montrer.
form.addEventListener('invalid',e=>{const d=e.target.closest('details');if(d)d.open=true},true);
form.oninput=e=>{const k=e.target.name;if(!k)return;modifie=true;
 if(k==='pieces')el('pieces_inconnues').value='';if(k==='protection')protectionLibre=true;if(k==='cible'){cibleLibre=true;edition={...edition,source:'Prix saisi manuellement'}}
 if(k==='achat'&&!protectionLibre)el('protection').value=protection(cents(el('achat').value))/100||'';
 simule();conseiller()};
el('modele').onchange=()=>{const m=modele(el('modele').value);if(!edition.id&&m.modele){el('objectif').value=db.reglages.objectif??m.objectif??40;el('stockage').value=m.stockage}selectionPiece();afficherControles();chercherCote()};
el('stockage').onchange=chercherCote;
const abandonner=()=>!modifie||confirm('Fermer sans enregistrer tes modifications ?');
$('#fiche').oncancel=e=>{if(!abandonner())e.preventDefault()};
$('#piece').onchange=e=>{if(e.target.value!=='')choisirPiece(+e.target.value)};
document.addEventListener('click',e=>{const b=e.target.closest('button[data-tab],[data-id],[data-part],[data-sim],[data-nouveau],.ferme');if(!b)return;
 const d=b.dataset;
 if(b.classList.contains('ferme')){const f=b.closest('dialog');if(f.id!=='fiche'||abandonner())f.close();return}
 if('tab' in d){tab=+d.tab;render();window.scrollTo(0,0)}
 if(d.id){const f=db.fiches.find(r=>r.id===d.id);if(f)ouvrir(f);else alert('Fiche absente ou supprimée')}
 if('nouveau' in d)ouvrir();
 if('part' in d){let p=db.ecrans[d.part],m=modele(p.modele);ouvrir({modele:p.modele,cible:m.cible,stockage:m.stockage});choisirPiece(+d.part)}
 if('sim' in d){const m=db.modeles[d.sim];const autres=Math.max(0,+$('#autres').value),port=Math.min(autres,db.reglages.port);ouvrir({modele:m.modele,stockage:m.stockage,cible:m.cible,source:m.source,pieces:m.ecran,panne:'Écran',ecran_inclus:m.ecran,reserve:Math.max(0,+$('#risque').value),port,frais:Math.round((autres-port)*100)/100,objectif:objectif(m)})}
});
// Recharger la page (F5) revient au même onglet.
window.addEventListener("DOMContentLoaded",()=>{const n=Number(location.hash.slice(1));if(Number.isInteger(n)&&n>0&&n<onglets.length)tab=n;charger()});
