# 📱 Chasseur d'iPhone : bot Discord

Le bot surveille les nouvelles annonces d'iPhone 11, 12, 13, 14, 14 Plus et 14 Pro sur Vinted (pour en ajouter : une section dans `config.toml`). Il lit chaque annonce intéressante, repère les pannes et les arnaques, calcule ta marge et t'envoie les bonnes affaires :
- **dans un salon** à partir de 40 € de marge ;
- **en MP, avec une mention du rôle**, pour les **pépites** à partir de 70 € de marge.

Le **14 Pro** n'est signalé que s'il est **vraiment** pas cher : il faut au moins 90 € de marge (`marge_min` dans sa section de `config.toml`), parce qu'il coûte cher à l'achat et que son écran est cher.

**Chaque jour à 10 h**, dans le salon **#📈・prix-et-pièces** :
- **un graphique des prix Vinted** : une courbe par modèle, avec le prix médian demandé pour un téléphone en bon état sur les 7 derniers jours. L'historique gagne un point par jour ;
- **les prix des pièces neuves** pour chaque modèle (écran, batterie, dos, vitre caméra, caméra, connecteur, haut-parleur, nappe boutons), relevés sur la boutique française d'iFixit, avec ce qui a baissé ou monté depuis la veille.

Il tourne en arrière-plan sur ton PC, sans fenêtre, et ne touche ni à la souris ni au clavier.

---

## Installation (une seule fois, environ 10 minutes)

### 1. Installer ce qu'il faut
Double-clique sur **`installer.bat`**. Il installe discord.py.

### 2. Créer le bot sur Discord
1. Va sur https://discord.com/developers/applications et clique sur **New Application**. Nomme-la « Chasseur d'iPhone ».
2. Onglet **Bot** : clique sur **Reset Token**, puis **Copy**.
3. Colle le token dans `config.toml`, sur la ligne `token_discord = ""`, entre les guillemets.

> ⚠️ Le token, c'est le mot de passe du bot. Ne le montre à personne, ne l'envoie à personne. S'il fuite, refais **Reset Token** et remplace-le.

Pas besoin d'activer d'intents spéciaux : le bot n'en utilise pas.

### 3. Inviter le bot sur ton serveur
1. Toujours sur le site, onglet **OAuth2 → URL Generator**.
2. Coche **bot** et **applications.commands**.
3. Dans les permissions, coche : *View Channels, Send Messages, Embed Links, Attach Files, Read Message History*.
4. Copie l'URL en bas, ouvre-la, puis choisis ton serveur.

(Le lien d'invitation est aussi écrit dans `bot.log` à chaque démarrage.)

### 4. Lancer le bot
Double-clique sur **`lancer.bat`**. Le bot se connecte et t'envoie un MP de bienvenue.

### 5. Le régler depuis Discord
- Dans le salon où tu veux les alertes : **`/reglage salon`**
- Pour recevoir les pépites en MP : **`/mp activer`**
- Pour mentionner un rôle quand il y a une pépite (optionnel) : **`/reglage role @TonRole`**

La première fois, les commandes peuvent mettre quelques minutes à apparaître. Fais **Ctrl+R** dans Discord pour recharger.

Pour arrêter le bot : **`arreter.bat`**. Il s'arrête aussi quand tu éteins le PC : relance `lancer.bat` au prochain démarrage.

---

## Une alerte

Le titre résume tout : **🔧 iPhone 13 128 Go · Écran + batterie à changer · 95 €**. En haut du message :
- **❌ Ce qui ne va pas** : écran, batterie (avec le %), dos, connecteur, caméra, vitre de caméra, haut-parleur, micro, boutons ;
- **🔧 Réparation estimée** : le total des pièces, avec le détail ;
- **💰 Marge potentielle**, et le calcul en dessous (revente − achat − port − pièces).

Les téléphones **sans panne mais vendus trop bas** sont marqués **💎 Bon état, prix bas**, avec l'écart par rapport au prix du marché (« 90 € sous le prix du marché, −31 % »).

En dessous : la photo, le vendeur (note, avis, publié il y a combien de temps) et les **⚠️ points d'attention**.

**Anti-pollution** : une annonce qui parle de **virement, PayPal, Lydia, WhatsApp, Telegram, numéro de téléphone, e-mail** ou de paiement « hors Vinted » n'est **jamais** envoyée. C'est l'arnaque classique. « Pas de PayPal, paiement via Vinted uniquement » ne compte pas : c'est un vendeur prudent.

**Vitesse** : un tour toutes les 30 secondes, avec une seule recherche « iphone » qui couvre tous les modèles (environ 2 secondes par tour). Chaque bonne affaire part **dès qu'elle est analysée**, la meilleure d'abord, et **en MP avant le salon**.

Les boutons en dessous :

| Bouton | Effet |
|---|---|
| 🛒 Voir sur Vinted | ouvre l'annonce |
| ✅ Acheté | l'ajoute à ton suivi, avec le prix et les pièces déjà remplis |
| 🔄 Encore dispo ? | revérifie l'annonce : dispo, réservée, vendue, prix changé |
| 🧮 Calcul | le détail de la marge et le prix max à payer |
| 🙈 Pas intéressé | grise l'alerte |

Les annonces à risque (iCloud bloqué, Face ID HS, ne s'allume plus, eau, carte mère, vendu pour pièces, bloqué opérateur, IMEI blacklisté) sont **cachées par défaut**. `/reglage risques montrer:True` les affiche en rouge.

---

## Toutes les commandes

| Commande | Ce qu'elle fait |
|---|---|
| `/aide` | la liste des commandes |
| `/verifier lien` | analyse **n'importe quelle** annonce Vinted : pannes, risques, vendeur, marge |
| `/calcul` | calcule ta marge (modèle, prix, pannes) et le prix max à payer |
| `/prix [modele]` | prix de revente appris, fourchette du marché, prix max pour un écran cassé |
| `/graphique [public]` | la courbe des prix Vinted, quand tu veux |
| `/pieces [modele] [public]` | prix des pièces neuves du dernier relevé ; avec un modèle, toutes les variantes (LCD, OLED, kit...) et leurs liens |
| `/dernieres` | les dernières alertes |
| `/stats` | état du bot, annonces vues, alertes sur 24 h et 7 jours |
| `/mp activer [marge_min]` / `/mp desactiver` | MP pour les affaires au-dessus de TA marge |
| `/recherche ajouter / liste / supprimer / activer` | les recherches Vinted surveillées |
| `/filtre mot_ajouter / mot_retirer` | ignorer les annonces contenant un mot |
| `/filtre vendeur_bloquer / vendeur_debloquer / liste` | blacklister un vendeur |
| `/suivi achat / vente / liste / bilan / supprimer` | ton stock, tes ventes, ton bénéfice |
| `/reglage voir` | tous les réglages |
| `/reglage salon / role / marge / pepite` | où et à partir de quelle marge alerter *(admins)* |
| `/reglage intervalle secondes` | temps entre deux tours, de 30 à 3600 s *(admins)* |
| `/reglage risques / port / avis_min` | filtres *(admins)* |
| `/reglage piece / ecran` | tes vrais prix de pièces *(admins)* |
| `/reglage revente modele prix` | forcer un prix de revente (0 = automatique) *(admins)* |
| `/reglage budget euros_max` | plus d'alerte au-dessus de ce prix, protection et port compris (0 = pas de limite) *(admins)* |
| `/reglage salon_infos / heure_infos` | salon et heure du graphique + pièces (-1 = jamais) *(admins)* |
| `/reglage pieces_auto actif` | calculer les marges avec les prix iFixit du jour *(admins)* |
| `/scan` · `/pause` · `/reprendre` | tour immédiat, pause *(admins)* |
| `/rapport` | poste tout de suite le graphique et relance la vérif des pièces (~10 min) *(admins)* |

**Les admins**, c'est toi (le créateur du bot), les personnes qui peuvent gérer le serveur et celles listées dans `admins` de `config.toml`. Tout le monde sur le serveur peut utiliser `/verifier`, `/calcul`, `/prix`, `/graphique`, `/pieces`, `/mp` et son propre `/suivi`.

---

## Comment la marge est calculée

**Marge** = prix de revente − (prix + protection Vinted + port) − pièces

- **Le prix de revente apprend tout seul.** Le bot garde toutes les annonces qu'il voit. Dès qu'il en a assez en bon état pour un modèle, il prend leur prix médian × 0,9. Le « × 0,9 » est là parce qu'un prix demandé est plus haut qu'un prix vendu, et qu'il y aura le message « pièce inconnue ». Sinon, il prend la valeur de `config.toml`. Tu peux aussi forcer un prix avec `/reglage revente`.
- **Les pièces** : mets tes vrais prix fournisseur avec `/reglage piece` et `/reglage ecran`. Sinon, le bot prend ceux de `config.toml`. Avec `/reglage pieces_auto actif:True`, il prend la pièce seule la moins chère en stock chez iFixit au dernier relevé (tes prix `/reglage` restent prioritaires). C'est désactivé par défaut : iFixit est une boutique grand public, souvent plus chère que les fournisseurs pro ou AliExpress, donc ça rendrait les marges un peu pessimistes.
- **Le résumé de 21 h** : chaque soir, les meilleures affaires du jour et les prix du marché.

---

## Pour tester sans Discord

| Commande (dans un terminal ouvert dans ce dossier) | Effet |
|---|---|
| `python bot.py --test-scan` | un tour sur Vinted, alertes affichées dans le terminal |
| `python bot.py --prix` | les prix de revente appris |
| `python tests_analyse.py` | vérifie le tri des annonces |

Tout ce que fait le bot est écrit dans `bot.log`.

---

## Téléphones bloqués

Un iPhone bloqué iCloud, avec un code ou un mot de passe oublié, ou géré par une entreprise (MDM) est **toujours écarté**, même si tu actives `/reglage risques`. Le bot le repère en français, anglais, allemand, espagnol, italien et néerlandais. Avec `/verifier`, il te dit pourquoi. Il ne lit que le texte : si le vendeur ne le dit pas, le bot ne peut pas le savoir, donc demande toujours une capture qui montre que le compte iCloud est déconnecté.

---

## PC portables et PC fixes

Le bot surveille aussi **toute la catégorie « Ordinateurs portables »** de Vinted, et celle des **PC fixes** un tour sur trois, à tous les prix dès 20 €, une page par minute, dans **#💻・pc-portables**. Il voit donc aussi les annonces titrées juste « Ordinateur ».

- **Fiche technique** : modèle, processeur et génération, RAM, disque (SSD, HDD, eMMC), taille d'écran, carte graphique, compatibilité Windows 11. Si le processeur n'est pas écrit, il est déduit du modèle (ThinkPad T480 = 8e génération).
- **Valeur** : par type de processeur, à partir des prix demandés sur Vinted (moins 20 %), puis ajustée selon la RAM, le disque, l'état et le clavier étranger. Elle s'affine toute seule avec les annonces.
- **PC gamer** : la valeur dépend de la carte graphique (GTX 950M à RTX 5090), d'après les prix vus sur Vinted.
- **⭐ Références recherchées** (ASUS TUF et ROG, Legion, LOQ, Omen, Victus, Nitro, Predator, Katana, Alienware, toutes les RTX, XPS, X1 Carbon, MacBook M1 et plus...) : alerte dès 25 € de marge, et Claude est toujours prévenu. Si le nom vient seulement du champ « modèle » de Vinted, souvent faux, seul Claude le reçoit, pour vérifier les photos.
- **Autres PC** : au moins 40 € de marge, et au moins 10 % du prix payé.
- **Réparations comptées** : écran, écran de MacBook, batterie, clavier, charnière, chargeur manquant, disque ou RAM à remettre, pavé tactile, ventilateur.
- **Écartés** : mot de passe BIOS, iCloud ou MDM, ne s'allume pas, dégât des eaux, carte mère, plantages, retrait sur place seulement, arnaques, Chromebook, pièces et accessoires seuls, lots, PC de collection, et les PC impossibles à identifier.

| Commande | Ce qu'elle fait |
|---|---|
| `/pc verifier lien` | analyse n'importe quel PC portable Vinted |
| `/pc marche` | prix demandés par type de processeur |
| `/pc voir` | tous les réglages |
| `/pc marge / prix / filtres / piece / salon / actif` | marge minimale, prix surveillés, RAM min, taille max, Windows 11, MacBook, Chromebook, coût des réparations *(admins)* |

---

## Barrettes de RAM

Le bot lit la catégorie RAM de Vinted toutes les 25 secondes, et elle passe devant les iPhone (1 min) et les PC (3 min). Vinted garde environ 2 minutes une copie de chaque recherche, donc le bot alterne 8 filtres équivalents pour lire des résultats à jour (`vinted.a_jour`). Si Vinted freine le bot, il fait une pause puis tourne deux fois moins vite pendant 6 h (`moteur_ram.py`, lecture dans `ram.py`) et envoie les bonnes affaires dans le salon RAM.

- **Ce qu'il lit** : DDR3, DDR4 ou DDR5, PC portable (SO-DIMM) ou PC fixe (DIMM), capacité, nombre de barrettes, fréquence, RGB, et les références des fabricants (M471A..., CT8G4SFS...).
- **Le prix de revente** vient des annonces du même type, du même format et de la même capacité, moins 20 %.
- **Alerte** dès 15 € de marge et 25 % du prix payé. **MP** dès 20 €. Port compté : 3,50 €.
- **Écartées** : barrettes HS ou pas testées, RAM de serveur, DDR2 et avant, fausses barrettes décoratives, adaptateurs, lots avec d'autres composants.
- **Pièges gérés** : « prix à l'unité » sur un lot, « 2 barrettes 8 Go » (8 en tout ou chacune ?), plusieurs capacités dans la même annonce.
- Si le type ou la capacité n'est pas écrit, l'annonce ne va pas sur Discord : elle passe par la veille, pour lire l'étiquette en photo.

Commandes : `/ram voir | marche | verifier`, et pour les admins `/ram salon | marge | types | actif`.

`/ram etiquette M471A1K43DB1-CWE` décode ce qui est écrit sur une barrette (Samsung, SK Hynix, Micron, Crucial, Kingston) et dit jusqu'où payer. Le bot s'en sert aussi tout seul quand une annonce ne donne que la référence. Code : `references.py`.

## SSD

`moteur_ssd.py` surveille la catégorie « stockage interne » toutes les 3 minutes. La lecture est dans `ssd.py` : NVMe ou SATA, capacité, modèle et gamme, santé et heures quand le vendeur les donne.

- **Pas d'alerte sur une référence avant 12 annonces vues** : sans prix du marché, une « bonne affaire » ne veut rien dire.
- **Écartés** : faux SSD (« 16 To » à 20 €), disques durs, boîtiers, adaptateurs, SSD Apple, disques pas testés, verrouillés ou à moins de 60 % de vie.
- **Avant d'acheter**, demande toujours une capture CrystalDiskInfo : le bouton 💬 Question donne le message prêt à copier.

Commandes : `/ssd voir | marche | verifier`, et pour les admins `/ssd salon | reglages`.

## Le tracker : ce qui se vend vraiment

Un prix demandé ne prouve rien, une annonce trop chère reste en ligne pour toujours. `ventes.py` relit donc des annonces déjà vues à J+1, J+3 et J+7 : vendue, encore là ou supprimée ? Une page toutes les 100 secondes, en commençant par les alertes du bot et par les références qu'il connaît le moins.

- **Conseil de prix** à partir de 5 ventes vues (🟡), fiable à partir de 15 (✅). À 15 ventes, ce prix remplace l'estimation du bot dans les alertes.
- **Sa limite** : Vinted montre le prix affiché, pas celui négocié. Le bot retire 8 %.

`/ventes conseil objet` à combien revendre · `/ventes annonce objet` écrit le titre, la description, le prix et la liste des photos · `/ventes tableau`. Le tableau du salon 📈 se met à jour toutes les heures.

## AUTOBUY et AUTOCOP dans Chrome

**Paiement réel possible dès la connexion à Vinted.** Le bot ouvre une fenêtre Google Chrome réduite, dans une session séparée du navigateur personnel. Retrouve-la avec Alt+Tab, connecte-toi à Vinted et laisse cette fenêtre ouverte. Le bot ne récupère pas ta session Chrome habituelle. Après un redémarrage, reconnecte-toi dans cette fenêtre. Si tu la fermes, utilise `/autocop connexion`.

Seul le propriétaire Discord du bot peut utiliser les deux boutons. AUTOBUY clique sur « Acheter » et s'arrête avant le paiement. Ce premier clic peut réserver l'article. AUTOCOP manuel peut ensuite payer sans autre question si le total est au plus de 100 €, frais compris. Le bouton rouge apparaît sur les nouvelles alertes, y compris les alertes éclair. Les anciens boutons AUTOBUY suivent désormais la nouvelle logique.

Si Google refuse ce navigateur, choisis la connexion Vinted par e-mail. Avec la même adresse que ton compte Google, « Mot de passe oublié ? » permet de créer un mot de passe Vinted. Utilise ensuite `/autocop etat` pour vérifier la connexion.

### Règle sans clic

Quand la règle est active et la session connectée, les nouvelles alertes RAM analysées peuvent entraîner un achat sans confirmation. Le bot recherche la DDR5 pour PC fixe ou portable, en barrette ou kit de 16 ou 32 Go au total. Il accepte bon état, très bon état ou neuf. Il écarte les mentions de panne détectées, les références incertaines, la RAM serveur et ECC, ainsi que les prix par unité ambigus. L'analyse de texte n'offre aucune garantie sur la marchandise. Les alertes habituelles restent actives.

Le total automatique doit être strictement inférieur à 50 €, protection et port inclus. Maximum un ordre de paiement automatique par jour civil du PC, y compris si son résultat est incertain. Le plafond de 100 € des boutons manuels est distinct. Une même annonce ne peut recevoir qu'un ordre de paiement du bot. Les tentatives sont conservées dans la table `autocop_ordres`. En cas de doute, vérifie tes achats Vinted. Le bot ne confirme pas à lui seul que le paiement a abouti.

### Commandes du propriétaire

- `/autocop pause` coupe les achats automatiques, même après redémarrage. Les boutons manuels restent actifs.
- `/autocop reprendre` réactive la règle dans une session Chrome ouverte.
- `/autocop etat` indique si la fenêtre est ouverte et si la règle est activée.
- `/autocop connexion` rouvre Chrome si la fenêtre a été fermée.
- `/autobuy tester` reste un essai hors ligne sur page fictive. L'ancienne extension ntfy est désactivée.

Le bot ne sélectionne ni adresse, ni transporteur, ni carte. Si Vinted ne propose pas une commande complète, si le site change ou si la banque demande une validation, vérifie Chrome. La vérification finale exige un article identifiable, un prix cohérent et un total en euros correspondant à l'article, au port et à la protection. Une incohérence arrête le paiement. Une réservation reste possible avant l'affichage du montant définitif. Un clic sur le bouton de paiement a uniquement été testé sur une page fictive hors ligne.

Utilise Python 3.11 ou supérieur et Google Chrome. Installe les dépendances avec `python -m pip install -r requirements.txt`. Essais isolés avec `python -X utf8 -m unittest tests_autocop tests_lecture tests_simulation`.

## Le site

`/site` t'envoie une page à ouvrir sur ton PC ou ton téléphone : ton argent, le plan de revente de ton stock, un calculateur « est-ce que ça vaut le coup », tous les prix et les dernières alertes. Un seul fichier, qui marche sans internet. Code : `tableau.py` et `tableau_modele.html`.

## Radar « à négocier »

Les autocops ne négocient pas. Toutes les 3 heures, de 9 h à 23 h, `nego.py` reprend les annonces en ligne depuis au moins 3 heures (RAM d'abord, puis iPhone et PC déjà lus), vérifie qu'elles sont encore en vente et propose dans le salon : l'offre à faire, le prix à ne pas dépasser et un message prêt à copier dans la langue du vendeur. Le bot n'écrit jamais aux vendeurs. Un lot est compté à l'unité quand ça vaut plus. Les annonces vendues sont retirées du salon. Commandes : `/nego voir | chercher | budget | actif`.

**RAM mystère** : une annonce sans type ni capacité (« Barrette de memoire »), jusqu'à 60 €, est lue en entier. Si le vendeur ne dit rien, elle va dans `mysteres.jsonl` et la veille regroupe les photos pour que Claude lise les étiquettes.

## Alerte éclair ⚡

Quand le titre seul annonce une excellente affaire (70 € de marge pour un iPhone ou un PC, 20 € pour la RAM), le bot envoie tout de suite **le prix, le titre, le lien** et le bouton ⚡ AUTOBUY, rien d'autre. Il lit l'annonce juste après et complète le même message, ou le remplace par « ⛔ Retirée » avec la raison. Code : `eclair.py`.

## L'alarme du téléphone

Quand Claude a vérifié une annonce et qu'elle vaut le coup, il fait sonner ton téléphone 5 fois avec `alarme.py`, et un MP Discord part en même temps. Ça passe par **ntfy**, une appli gratuite et sans compte : `/alarme installer` donne les étapes et le nom secret à entrer. Seuls le nom de l'objet, le prix, l'avis et les liens Vinted passent par ntfy.

`/alarme tester` fait sonner tout de suite · `/alarme silence 0 8` : pas de sonnerie entre 0 h et 8 h (réglage de départ) · `/alarme active` coupe ou remet l'alarme.

---

## La veille avec Claude

`veille.py` attend la prochaine alerte à 55 € de marge ou plus, prépare une planche avec les photos et réveille Claude dans la conversation. Claude lit le texte, regarde les photos et donne son avis ; c'est toi qui achètes. Elle marche tant que la conversation est ouverte dans l'appli sur le PC. Les alertes Discord, elles, continuent sans Claude. Pour changer le seuil : `python veille.py --marge 70`.

---

## Ce que le bot ne fait pas (exprès)

- **AUTOCOP peut payer automatiquement.** AUTOBUY s’arrête avant le paiement, et le bouton 💬 Question te donne le texte : c'est toi qui paies et toi qui écris.
- **Pas de Leboncoin**, même seulement les annonces avec livraison : le site répond « 403 interdit » aux scripts, et son fichier robots.txt interdit noir sur blanc les robots et méthodes automatiques. Le bot ne contourne pas ces protections.
- **Prix des pièces** : une seule boutique (iFixit), parce que son fichier robots.txt autorise ces pages. Le bot lit une page toutes les 4 secondes, une fois par jour. Les prix sont ceux d'une boutique grand public : compare avec ton fournisseur.
- **Pas d'alerte à la seconde près** : les gros bots qui sortent une annonce en 2 secondes interrogent Vinted sans arrêt, avec des dizaines d'adresses IP pour passer ses blocages. Celui-ci ne contourne rien : 2 pages par minute, au moins 3 secondes entre deux pages, sans compte. Si Vinted le bloque, il fait une pause de 30 minutes à 4 heures et te prévient, sans jamais forcer. Les conditions de Vinted n'autorisent pas la collecte automatique : garde une seule recherche « iphone » à 30 secondes, ou monte l'intervalle si tu en ajoutes (chaque recherche = une page de plus par tour).

## À savoir avant d'acheter

- Le bot lit du texte : **c'est une aide, pas une garantie**. Un vendeur peut cacher une panne.
- Avant chaque achat, demande :
  - une capture de *Réglages → [nom] → Localiser*, désactivé ;
  - une confirmation que le Face ID marche ;
  - l'IMEI, qui doit être le même que sur la boîte.
- Vinted montre aussi des annonces d'autres pays : le port est plus cher et la livraison plus longue.
- Si tu achètes pour revendre régulièrement, c'est une activité commerciale : il faut une micro-entreprise et un registre des objets d'occasion achetés. **Si tu es mineur et pas émancipé, tu ne peux pas en ouvrir une** ([fiche officielle](https://www.justice.fr/fiche/partir-age-on-creer-entreprise)) : vois avec tes parents. Vinted déclare aux impôts à partir de 30 ventes ou 2 000 € par an.

## Brouillons de vente sur le PC

Dans le dossier Brouillons à côté de chasseur-iphone, double-clique sur **Creer une annonce.bat**. Choisis Oui et sélectionne les photos d’un seul produit. Précise si possible la référence, le fonctionnement, les accessoires inclus, les défauts et ton prix. Valider transmet les notes et des copies JPEG réduites sans EXIF à Codex. Vérifie que les photos ne montrent aucune information privée. Une session Codex connectée et Internet sont nécessaires à la rédaction. Ce lanceur fonctionne indépendamment du bot et du navigateur.

Les originaux sont conservés dans photos. Chaque dossier numéroté contient aussi brouillon.json et annonce.txt. Vérifie la catégorie et les informations à confirmer avant de copier le texte. Les corrections manuelles du fichier texte restent locales et ne changent pas le JSON. En cas de panne, rouvre le lanceur, choisis Non et sélectionne le brouillon.json en attente. Un brouillon terminé est simplement rouvert.

### Depuis Discord après remise en service

Le propriétaire lance /brouillon salon une fois sur son serveur. Le bot doit pouvoir gérer les salons. Les administrateurs du serveur peuvent voir les salons privés. Le salon associé est unique. Pour chaque produit, envoie un seul message avec 1 à 10 photos JPG, PNG ou WebP, 12 Mo par photo et 48 Mo au total, dans les limites de Discord. Mentionne le bot ou utilise Applications → Créer un brouillon sur ton message. Pour traiter automatiquement les photos sans mention, active au préalable Message Content Intent dans le portail développeur Discord et définis RESELL_MESSAGE_CONTENT=1 dans l’environnement du processus.

Utilise /brouillon liste puis /brouillon reprendre avec le numéro pour consulter ou reprendre un brouillon. Une nouvelle annonce nécessite un nouveau message. Aucune publication ni synchronisation Vinted. Le démarrage habituel du bot relance ses autres services, utilise le lanceur local pour les laisser arrêtés.

### Formulaire et couverture IA

Dans le salon privé, clique sur **Créer une annonce**. Si le bouton a disparu, relance /brouillon salon dans ce salon. Le lanceur PC propose aussi le formulaire après le choix des photos.

• Mets en premier une photo d’ensemble. Elle sert de référence pour une seule couverture IA au format vertical, sur fond clair. Les originaux ne sont pas modifiés.
• Indique le prix en euros et la taille si pertinente. Un titre vide laisse la rédaction à Codex. Ton titre et ton prix ont priorité.
• Le boost est une préférence locale. Aucun paiement ne sera déclenché.
• La rédaction analyse les copies réduites de toutes les photos pour décrire les défauts visibles. Relis le texte et compare couverture.png aux originaux avant utilisation. Une IA peut manquer un défaut ou modifier l’apparence de l’article.
• Si Codex ne fournit pas la couverture, reprends le numéro du brouillon pour réessayer sans réécrire le texte. Les anciens envois hors formulaire restent disponibles pour un brouillon texte simple, sans prix ni couverture.


### Style de couverture

Les deux PNG dans style_vente sont des références de composition, jointes après la photo réelle. Format vertical 3:4, porte crème à moulures, cintre en bois, monstera à gauche, meuble clair à droite et lumière douce. Un ensemble utilise deux cintres si les deux pièces sont visibles sur la première photo. Les exemples ne déterminent ni la marque ni les articles à vendre.

## Négociation automatique x2

Le bot doit être en service, Chrome dédié connecté et la session autorisée. Le propriétaire active les messages par /nego x2 actif:True. /nego suivi montre les dix derniers états. /nego x2 actif:False coupe les envois et rétablit le radar classique. /nego actif actif:False met les deux en pause. Le réglage x2 persiste après redémarrage. Vérifie les réglages indépendants des autres fonctions, notamment AUTOCOP, avant de relancer le bot.

Le mode x2 remplace les passages classiques par un contrôle à intervalle aléatoire de 17 à 39 minutes, entre 9 h et 19 h selon le PC. Premier contrôle de la journée après 9 h. Au plus un message par passage. Les réponses aux discussions existantes sont examinées en priorité. Une absence de réponse ne provoque pas de nouvelle offre dans le même fil.

Kits DDR4 et DDR5 de toutes capacités identifiables, au moins deux barrettes. Le filtre de risque existant exclut notamment les lots douteux, les offres à l’unité et la mémoire serveur. Le prix de revente estimé doit couvrir deux fois le prix proposé augmenté de la protection estimée et du port configuré. Le plafond de carte et le budget de négociation s’appliquent aussi. Remise maximale de 35 %, comme dans le radar existant. Les frais réels et la revente doivent être vérifiés avant tout achat.

Codex reçoit le titre, un extrait de description, les montants et jusqu’à dix messages récents de la conversation pour formuler une offre écrite dans la langue du vendeur. Le programme contrôle le montant et utilise le bouton Envoyer dans la messagerie. Aucune offre officielle ni commande payante. Après trois offres maximum, un refus clair ou un accord, les envois cessent. Un accord est une interprétation du fil à vérifier manuellement. Un état envoi indique un clic potentiellement effectué sans confirmation, à contrôler dans le fil. Aucune répétition automatique après un clic incertain. Un fil non reconnu ou une session bloquée interrompent le traitement. Les contrôles hors ligne utilisent une page fictive et des décisions simulées.
