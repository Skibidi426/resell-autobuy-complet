# État

AUD01 terminé. `master` à 1857260, seule différence initiale : une ligne locale dans `config.toml`, exclue. Les dernières PR portent sur les volumes Vinted et le diagnostic Discord. Le chercheur possède déjà import fichier, filtres, suivi SQLite et verrou manuel ; le CRM expose inventaire et flux sur le serveur du tableau. Les tests existants couvrent séparément import et HTTP.

LBC01, INT01 et CRM01 validés. GUIDE01 et OFF01 déléguées. FIN01 attend la revue des livrables et les régressions.
Quota Go atteint sur PERF01. Reprise Lead depuis `58484eb` dans `../Resell-validation` : vérifier les éventuels changements de `../Resell-perf`, profiler le test de volume, corriger puis rejouer le module et la suite. Conserver les rapports GUIDE01/OFF01 attendus avant FIN01.
