# Livraison locale — 26 décembre 2026

Base `1857260` (PR 113). Conserver le fonctionnement manuel Leboncoin et le CRM local.
1. Reproduire les défauts sur fixtures dans des worktrees propres.
2. Relire les changements ciblés, rejouer les tests, intégrer les seuls commits acceptés sur `livraison/integration`.
3. Vérifier import → analyse → flux HTTP, inventaire après redémarrage, rendu du tableau et régressions.
4. Livrer le démarrage documenté et les preuves Git si les parcours essentiels passent sans défaut bloquant.

Exclus : déploiement, accès marchand, transaction, changement des réglages locaux, refonte et nouvelles fonctions.
