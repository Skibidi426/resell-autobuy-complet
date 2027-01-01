# Calibrage de l'autobuy Vinted

Calibrage des seuils de l'autobuy / autocop Vinted pour les deux niches :
**DDR5 16 Go à moins de 50 €** et **iPhone 11–15 cassés** (mini compris).

Le calibrage n'arme rien : dans le `config.toml` du dépôt, `dry_run = true` et
`autocop = false` restent inchangés. Il ajoute seulement un plafond de prix
d'achat, et récupère une bonne affaire DDR5 que la lecture de description
bloquait à tort.

## Formule

```
prix d'achat max = revente réaliste − coût de réparation − frais d'achat − marge nette cible
```

- **Revente réaliste iPhone** : prix « vendre vite » relevé le 1er janvier 2027
  sur neufouoccasion.fr (annonces Leboncoin entre particuliers), plus bas que le
  prix médian demandé. Bonus stockage : +15 € (128 Go si la base est 64 Go),
  +35 € (256 Go), +60 € (512 Go), +90 € (1 To).
- **Réparation** : grille unique `couts_reparation.py`. Deux pannes ou plus :
  −10 € de prix max par panne supplémentaire (risque de panne cachée).
- **Frais d'achat** : 8 € (protection acheteur ≈ 5 % + 0,70 € et port ≈ 5 €).
- **Marge nette cible** : 40 €, 30 € pour les iPhone 11 / 11 Pro / 11 Pro Max
  (petits montants).
- **DDR5** : revente prudente 150 € pour 16 Go (cote flipdeal.fr janvier 2027 :
  médiane 190 €, « bon prix » sous 155 €) et 290 € pour 32 Go (médiane 386 €).
  Le calcul donne 102 € et 242 €, mais le plafond propriétaire DDR5 < 50 €
  s'applique : **prix max 50 €**. Plancher 10 € (en dessous, annonce suspecte).

## Prix d'achat maximum iPhone (article seul, stockage de base)

La colonne « propre » est donnée pour information : un iPhone sans défaut
réparable reste en achat manuel, l'autobuy calibré ne vise que les défauts
réparables.

| Modèle | Revente rapide | Marge cible | max propre | max batterie | max écran | max écran + batterie | max vitre arrière | max caméra | max connecteur |
|---|---|---|---|---|---|---|---|---|---|
| iPhone 11 | 100 € | 30 € | 62 € | 37 € | 17 € | 0 € | 32 € | 24 € | 34 € |
| iPhone 11 Pro | 130 € | 30 € | 92 € | 62 € | 14 € | 0 € | 54 € | 37 € | 60 € |
| iPhone 11 Pro Max | 150 € | 30 € | 112 € | 80 € | 20 € | 0 € | 70 € | 50 € | 78 € |
| iPhone 12 | 130 € | 40 € | 82 € | 54 € | 18 € | 0 € | 48 € | 34 € | 52 € |
| iPhone 12 mini | 120 € | 40 € | 72 € | 46 € | 14 € | 0 € | 40 € | 27 € | 42 € |
| iPhone 12 Pro | 185 € | 40 € | 137 € | 105 € | 49 € | 7 € | 97 € | 75 € | 103 € |
| iPhone 12 Pro Max | 210 € | 40 € | 162 € | 128 € | 57 € | 13 € | 118 € | 92 € | 126 € |
| iPhone 13 | 200 € | 40 € | 152 € | 122 € | 80 € | 40 € | 116 € | 100 € | 120 € |
| iPhone 13 mini | 180 € | 40 € | 132 € | 104 € | 66 € | 28 € | 98 € | 84 € | 100 € |
| iPhone 13 Pro | 265 € | 40 € | 217 € | 181 € | 107 € | 61 € | 173 € | 145 € | 181 € |
| iPhone 13 Pro Max | 300 € | 40 € | 252 € | 214 € | 124 € | 76 € | 204 € | 172 € | 214 € |
| iPhone 14 | 250 € | 40 € | 202 € | 170 € | 116 € | 74 € | 162 € | 144 € | 168 € |
| iPhone 14 Plus | 280 € | 40 € | 232 € | 198 € | 134 € | 90 € | 188 € | 168 € | 196 € |
| iPhone 14 Pro | 340 € | 40 € | 292 € | 252 € | 154 € | 104 € | 240 € | 207 € | 252 € |
| iPhone 14 Pro Max | 390 € | 40 € | 342 € | 300 € | 184 € | 132 € | 286 € | 247 € | 300 € |
| iPhone 15 | 345 € | 40 € | 297 € | 261 € | 192 € | 146 € | 251 € | 229 € | 259 € |
| iPhone 15 Plus | 380 € | 40 € | 332 € | 294 € | 214 € | 166 € | 282 € | 258 € | 292 € |
| iPhone 15 Pro | 450 € | 40 € | 402 € | 358 € | 234 € | 180 € | 342 € | 307 € | 358 € |
| iPhone 15 Pro Max | 536 € | 40 € | 488 € | 442 € | 293 € | 237 € | 424 € | 380 € | 442 € |

## Coûts de réparation par panne

| Modèle | Écran | Batterie | Vitre arrière | Caméra | Connecteur |
|---|---|---|---|---|---|
| iPhone 11 | 45 € | 25 € | 30 € | 38 € | 28 € |
| iPhone 11 Pro | 78 € | 30 € | 38 € | 55 € | 32 € |
| iPhone 11 Pro Max | 92 € | 32 € | 42 € | 62 € | 34 € |
| iPhone 12 | 64 € | 28 € | 34 € | 48 € | 30 € |
| iPhone 12 mini | 58 € | 26 € | 32 € | 45 € | 30 € |
| iPhone 12 Pro | 88 € | 32 € | 40 € | 62 € | 34 € |
| iPhone 12 Pro Max | 105 € | 34 € | 44 € | 70 € | 36 € |
| iPhone 13 | 72 € | 30 € | 36 € | 52 € | 32 € |
| iPhone 13 mini | 66 € | 28 € | 34 € | 48 € | 32 € |
| iPhone 13 Pro | 110 € | 36 € | 44 € | 72 € | 36 € |
| iPhone 13 Pro Max | 128 € | 38 € | 48 € | 80 € | 38 € |
| iPhone 14 | 86 € | 32 € | 40 € | 58 € | 34 € |
| iPhone 14 Plus | 98 € | 34 € | 44 € | 64 € | 36 € |
| iPhone 14 Pro | 138 € | 40 € | 52 € | 85 € | 40 € |
| iPhone 14 Pro Max | 158 € | 42 € | 56 € | 95 € | 42 € |
| iPhone 15 | 105 € | 36 € | 46 € | 68 € | 38 € |
| iPhone 15 Plus | 118 € | 38 € | 50 € | 74 € | 40 € |
| iPhone 15 Pro | 168 € | 44 € | 60 € | 95 € | 44 € |
| iPhone 15 Pro Max | 195 € | 46 € | 64 € | 108 € | 46 € |

## Règles de sécurité conservées

- Annonce déjà écartée par les filtres (accessoire, iCloud, motif) : refusée.
- Red flags du filtre anti-pièges iPhone, « pour pièces », description vague : refusés.
- Défaut non calibré (Face ID, carte mère…) : refusé.
- Prix iPhone sous 15 € : refusé (accessoire ou arnaque probable).
- DDR5 : boîte seule, mémoire soudée (« onboard »), HS, autre génération : refusés.
- Quota 2 autocops/jour, budget quotidien, armement, simulation : inchangés.
- Verrou « autocop = DDR5 < 50 € » : inchangé. Les iPhone restent en AUTOBUY manuel.

## Où c'est appliqué

- `calibrage_autobuy.json` : table de référence (modifiable sans toucher au code).
- `calibrage_autobuy.py` : calcul du prix max et évaluation d'une annonce.
- Fichier de calibrage absent : valeurs par défaut calibrées. Fichier présent mais
  illisible ou invalide (prix ou seuil non fini, négatif, non numérique) : achat
  automatique refusé. Un prix d'annonce non fini est également refusé.
- `achat.py` (`executer_autocop`) : refuse l'achat automatique si le prix dépasse
  le prix max calibré, ou si le calibrage est indisponible (fail-closed).
- `searcher.py` : une fiche technique DDR5 claire (capacité + fréquence écrites),
  sous le prix max, dont les seuls doutes sont « phrase à vérifier » ou
  « rien ne dit que ça marche », n'est plus bloquée pour l'autocop.

La classification lit le calibrage du même dossier que l'achat. Si ce fichier est
illisible ou invalide, ou si le prix dépasse son plafond, le doute reste en place.

## Backtest sur les annonces enregistrées

Copie en lecture seule de `ram.sqlite` du PC (2 738 annonces uniques :
1 899 iPhone, 839 RAM), rejouées dans l'analyse actuelle avec les règles
`#reglages-autocop` du PC.

| | Avant | Après |
|---|---|---|
| Déclenchements autocop | 0 | 1 |

- **Faux négatif corrigé** : « Memória ram » JUHOR 16 Go DDR5 6000 MHz à 20 €.
  La règle la classait déjà « autocop », mais la lecture bloquait la fiche
  technique en portugais (« phrase à vérifier »). Marge estimée > 100 €.
- **Toujours bloqués, à raison** : « 32GB DDR5 6000Mhz Cl30 Corsair - Scatola »
  à 15 € (boîte seule) et « Ddr5 16 gb onboard ram module ram » à 40 €
  (mémoire soudée).
- **Anciennes décisions « autocop » enregistrées** : 11 fiches, dont des DDR3,
  un processeur, une alimentation. Elles portaient toutes un motif de rejet ;
  l'analyse actuelle ne les classe plus « autocop ».
- **iPhone** : une seule annonce respecte le calibrage, « iPhone 13 128Gb »
  batterie 75 % à 120 € (prix max 122 €). Elle ne déclenche pas : aucune règle
  iPhone n'est active dans `#reglages-autocop` et le verrou autocop DDR5 seul
  reste en place. « iPhone 13, 128 GB, Rot » batterie 74 % à 125 € dépasse le
  max de 3 € : refus correct.
- **Faux positif évité** : « Iphone 14 pro » à 210 € (prix max vitre arrière
  240 €) a aussi une bulle noire sur l'écran ; il reste bloqué par la lecture.
- Les iPhone 11 étaient rejetés « hors périmètre » par le moteur de rentabilité.
  Exemple : iPhone 11 propre à 45 € (prix max propre 62 €), écarté avant le
  calibrage. Le calibrage ne lève pas ce rejet.
