# Contrôles de fiche et récapitulatif du projet initial.
CHECKOUT_PRET = r"""() => location.origin==='https://www.vinted.fr' && /^\/checkout(?:\/|$)/.test(location.pathname)"""
SESSION = r"""() => {
 if ((document.body?.innerText || "").trim().slice(0,250).includes("Ta session a été bloquée")) return "bloque";
 if (location.origin !== "https://www.vinted.fr") return "autre";
 const visible=e=>e.getClientRects().length>0 && e.checkVisibility({visibilityProperty:true,opacityProperty:true});
 const existe=q=>[...document.querySelectorAll(q)].some(visible);
 if (existe('iframe[src*="captcha-delivery"],iframe[src*="captcha/"],[data-testid="captcha"]')) return "verification";
 if (existe('[data-testid="header--login-button"],header a[href*="/member/signup"],header a[href*="/member/login"],input[type="password"]')) return "deconnecte";
 const entete=[...document.querySelectorAll('header,[role=banner]')].filter(visible);
 for(const h of entete){
  if([...h.querySelectorAll('a,button')].some(e=>visible(e)&&/^(s.inscrire|se connecter|connexion|log in|sign up)/i.test(e.innerText.trim())))return "deconnecte";
  if([...h.querySelectorAll('a[href]')].some(e=>visible(e)&&e.origin===location.origin&&/^\/(inbox|member\/\d+|settings|wallet|notifications)(?:[/-]|$)/.test(e.pathname)))return "connecte";
  if([...h.querySelectorAll('[data-testid]')].some(e=>visible(e)&&/^(?:header[-_]+)?(?:user-menu|profile|profile-menu|user-avatar|avatar|inbox|messages|notifications|account-menu)(?:[-_]+(?:button|icon|link|dropdown|toggle|id))*$/i.test(e.dataset.testid)))return "connecte";
 }
 return "inconnu";
}"""

FICHE = r"""id => {
 const titre=document.querySelector('h1')?.innerText.trim();
 const bruts=[...document.querySelectorAll('script[type="application/ld+json"]')]
   .map(e=>{try{return JSON.parse(e.textContent)}catch{return null}}).filter(x=>x?.['@type']==='Product');
 // Correspondance exacte h1 <-> nom produit ; sinon tolérer la traduction automatique
 // de Vinted (h1 traduit, LD+JSON gardant le titre d'origine) SI un seul produit existe.
 let produits=bruts.filter(x=>String(x.name).trim()===titre);
 if(!produits.length&&bruts.length===1)produits=bruts;
 if(!produits.length||!titre) return null;
 const x=produits[0], offre=Array.isArray(x.offers)&&x.offers.length===1?x.offers[0]:x.offers;
 if(offre?.priceCurrency!=='EUR'||!/(^|\/)InStock$/.test(offre.availability)) return null;
 const etat = document.querySelector('[data-testid="item-status"],[data-testid="item-attributes-status"]')?.innerText
    || document.querySelector('[itemprop="itemCondition"]')?.innerText || "";
 const etats = etat.split('\n').map(s=>s.trim())
   .filter(s=>/^(?:Bon état|Très bon état|Satisfaisant|Neuf avec étiquette|Neuf sans étiquette)$/i.test(s));
 const montants=document.querySelector('[data-testid="item-sidebar-price-container"]')?.innerText?.split('\n').map(l=>l.trim()).filter(Boolean) || [];
 const prix=montants[0]?.match(/^(\d+(?:[,.]\d{1,2})?)\s*€$/);
 const protege=montants[1]?.match(/^(\d+(?:[,.]\d{1,2})?)\s*€$/);
 const connecte=(__SESSION__)()==="connecte";
 return {titre:x.name,description:x.description,prix:offre.price,protege:protege?.[1].replace(",","."),affiche:prix?.[1].replace(',','.'),
         etat:etats.length===1?etats[0]:etat.trim(),connecte};
}""".replace("__SESSION__", SESSION)

CONTROLE = r"""({id,prix,max,attendu,payer,titre,simulation})=>{
 if(location.origin!=="https://www.vinted.fr" || !/^\/checkout(?:\/|$)/.test(location.pathname))return null;
 const visible=e=>e&&e.getClientRects().length&&e.checkVisibility({opacityProperty:true,visibilityProperty:true});
 const unique=sel=>{const es=[...document.querySelectorAll(sel)].filter(visible);return es.length===1?es[0]:null};
 const zone=unique('[data-testid="checkout-summary"],[data-testid="order-summary"],[data-testid="checkout-order-summary"]')
  ||[...document.querySelectorAll('div')].filter(e=>visible(e)&&e.children.length&&/^Prix/.test(e.innerText||'')&&/Total à payer/.test(e.innerText||'')&&e.innerText.length<600)[0]||null;
 if(!zone||document.querySelector('[aria-busy="true"],[role="alertdialog"],iframe[src*="challenge"]'))return null;
 const somme=s=>{
  const m=s.trim().match(/^(\d{1,4})(?:[,.](\d{2}))?\s*€$/);
  return m?Number(m[1])*100+Number(m[2]||0):null
 };
 const lignes=zone.innerText.split('\n').map(s=>s.trim()).filter(Boolean);
 const LABELS=/^(?:Prix|Commande|Article|Prix de l.article|Sous-total|Frais Vinted|Frais de protection acheteurs?|Protection acheteurs?|Livraison|Frais de port|Frais d.envoi|Frais de livraison|Total(?: à payer| de la commande)?)\s*:?\s*/i;
 function lire(label){
   let valeurs=[];
   for(let i=0;i<lignes.length;i++){
     const m=lignes[i].match(label);
     if(!m)continue;
     const direct=somme(lignes[i].slice(m[0].length).trim());
     if(direct!==null){valeurs.push(direct);continue;}
     // Bornage par rubrique : le montant se cherche entre ce label et le PROCHAIN label.
     // Un montant ne peut jamais déborder sur la rubrique suivante (sinon «protection» lirait le total).
     let borne=lignes.length;
     for(let j=i+1;j<lignes.length;j++){if(LABELS.test(lignes[j])){borne=j;break}}
     const proches=[];
     for(let j=i+1;j<borne;j++){const v=somme(lignes[j]);if(v!==null)proches.push(v)}
     if(proches.length===1)valeurs.push(proches[0]);
   }
   return valeurs.length===1?valeurs[0]:null;
 }
 const total=lire(/^Total(?: à payer| de la commande)?\s*:?\s*(?=\d|$)/i);
 const article=lire(/^(?:Article|Prix de l.article|Sous-total|Commande)\s*:?\s*(?=\d|$)/i) ?? (()=>{
   const i=lignes.indexOf('Commande');
   if(i>=0&&i+1<lignes.length)return somme(lignes[i+1]);
   const j=lignes.indexOf('Prix');
   if(j>=0&&j+2<lignes.length)return somme(lignes[j+2]);
   return null;
 })();
 const port=lire(/^(?:Livraison|Frais de port|Frais d.envoi|Frais de livraison)\s*:?\s*(?=\d|$)/i);
 const protection=lire(/^(?:Frais de protection acheteurs?|Protection acheteurs?|Frais Vinted)\s*:?\s*(?=\d|$)/i);
 // max = plafond du TOTAL LIVRÉ (article + port + protection), pas le prix article seul.
 if(article===null||article!==prix||port===null||protection===null||!total||total>max||total!==article+port+protection)return null;
 // Identité de l'article.
 //  - PAIEMENT : exige UN lien visible unique vers /items/<id> correspondant. Le titre
 //    seul est INSUFFISANT (deux articles peuvent partager le même titre/prix).
 //  - LECTURE (simulation explicite) : liens ambigus ou différents = refus ; en l'absence
 //    totale de liens, le titre attendu autorise une lecture seule, jamais un paiement.
 const liens=[...new Set([...document.querySelectorAll('a[href*="/items/"]')]
  .filter(visible).map(a=>{try{const u=new URL(a.href,location.origin);
    return u.origin===location.origin?(u.pathname.match(/^\/items\/(\d+)/)||[])[1]||null:null}catch{return null}}).filter(Boolean))];
 if(payer){
   if(!(liens.length===1&&liens[0]===String(id)))return null;
 } else {
   if(liens.length>1||(liens.length===1&&liens[0]!==String(id)))return null;
   if(liens.length===0){
     // Lecture sans identifiant : réservée à une simulation EXPLICITE isolée.
     if(simulation!==true)return null;
   }
 }
 const b=unique('button[data-testid="checkout-submit-button"],button[data-testid="checkout-pay-button"],button[data-testid="payment-submit-button"],button[data-testid="pay-button"],button[data-testid="single-checkout-order-summary-purchase-button"]');
 if(!b||b.matches(':disabled,[aria-disabled="true"]')||b.closest('[inert]'))return null;
 const m=b.innerText.trim().match(/^(?:Payer(?: maintenant)?|Acheter(?: maintenant)?|Confirmer et payer|Valider et payer)(?:\s+(\d{1,4}(?:[.,]\d{2})?\s*€))?$/i);
 if(!m||(m[1]&&somme(m[1])!==total))return null;
 if(payer){
   if(attendu!==total||window.__resellEnvoye)return null;
   // Identité au paiement :
   //  - soit UN lien /items/ visible unique = id attendu,
   //  - soit (checkout sans lien visible) le marqueur __autobuyIdentity posé par le
   //    moteur après vérification de la fiche dans CE même onglet, plus le titre attendu
   //    présent dans la page. Le titre seul ne suffit jamais sans ce marqueur.
   let identiteOk=liens.length===1&&liens[0]===String(id);
   if(!identiteOk&&liens.length===0){
     try{
       const emp=sessionStorage.getItem('__autobuyIdentity');
       identiteOk=emp===String(id);
     }catch{identiteOk=false}
   }
   if(!identiteOk)return null;
   window.__resellEnvoye=true;
   b.click();
 }
 return total;
}"""
