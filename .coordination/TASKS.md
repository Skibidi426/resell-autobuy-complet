# Tâches

| ID | Priorité | Responsable | Dépendances | Résultat attendu |
|---|---|---|---|---|
| AUD01 | P0 | Lead | aucune | Base et copie locale identifiées, travaux séparés |
| LBC01 | P0 | Go | AUD01 | Import robuste sur fixtures |
| CRM01 | P0 | Go | AUD01 | Persistance du stock et erreurs de saisie |
| INT01 | P0 | Lead | AUD01 | Parcours HTTP local et interface |
| GUIDE01 | P1 | Kimi | AUD01 | Démarrage Windows en simulation |
| OFF01 | P0 | Kimi | AUD01 | Import vers suivi des offres et contrôle des versions |
| PERF01 | P0 | Kimi Go | AUD01 | Temps de réponse des opportunités de réparation |
| FIN01 | P0 | Lead | LBC01, CRM01, INT01, GUIDE01, OFF01, PERF01 | Revue, intégration, régressions, guide et commit |
| RUN01 | P0 | Lead | FIN01 | V1 Windows isolée, commandes, démarrage et arrêt vérifiés |

Voir REPORTS pour les décisions et STATUS pour la reprise.
