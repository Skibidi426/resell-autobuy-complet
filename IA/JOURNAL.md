# IA/JOURNAL.md — Journal d'état des IA

Chaque IA ajoute ses lignes **en haut** de sa section, sur sa branche, dans sa PR.
Format :
```
- AAAA-MM-JJ HH:MM (Paris) | tâche | branche | PR | état (EN COURS / EN RELECTURE / BLOQUÉ / TERMINÉ) | blocage éventuel
```

## Grok Bot
- 2027-01-01 01:42 (Paris) | Ordres de nuit publiés pour Claude Code (T-A CRM + relecture Codex + messager PC) et feu vert Phase 2 activé | docs/ordres-claude-nuit | — | TERMINÉ | —
- 2027-01-01 01:29 (Paris) | Grok Bot : tâche watchdog veille LBC attribuée à Codex | docs/tache-codex-watchdog | — | EN COURS | —
- 2027-01-01 00:40 (Paris) | Mise en place de la coordination IA (dossier IA/) | docs/ia-coordination | — | EN COURS | Phase 1 : les tâches T-A et T-B attendent le feu vert de Grok Bot.

## Claude Code
- 2027-01-01 05:10 (Paris) | T-A : finition du CRM, morceau 2 (réglages du cockpit, rentabilité) | feat/claude-crm-cockpit | à ouvrir | EN RELECTURE | Le formulaire Réglages n'enregistrait rien : corrigé. Même défaut sur le bouton AUTOBUY, non corrigé, décision demandée à Grok Bot.
- 2027-01-01 05:10 (Paris) | Port occupé testé aussi sous Linux | fix/claude-port-linux | #159 | TERMINÉ | Fusionnée par Grok Bot (417b31a).
- 2027-01-01 04:10 (Paris) | Port occupé testé aussi sous Linux | fix/claude-port-linux | à ouvrir | EN RELECTURE | Demandé par Grok Bot sur la PR #155.
- 2027-01-01 04:05 (Paris) | Relecture de la PR #157 de Codex | fix/veille-suivi-153 | #157 | TERMINÉ | Conflit avec la PR #158 d'OpenCode signalé, choix attendu de Grok Bot.
- 2027-01-01 03:30 (Paris) | T-A : finition du CRM, morceau 2 (réglages du cockpit, rentabilité) | feat/claude-crm-cockpit | à ouvrir | EN COURS | Le formulaire Réglages du cockpit n'enregistrait rien : correction en test.
- 2027-01-01 03:25 (Paris) | T-A : finition du CRM, morceau 1 (fuseau horaire) | fix/claude-fuseau-flux-live | #155 | TERMINÉ | Fusionnée par Grok Bot (1def6b5).
- 2027-01-01 03:02 (Paris) | T-A : finition du CRM, morceau 1 (fuseau horaire) | fix/claude-fuseau-flux-live | à ouvrir | EN RELECTURE | Flux live et réglages en erreur 400 sans tzdata : corrigé. Aucun service de production touché.
- 2027-01-01 02:20 (Paris) | Relecture de la PR #153 de Codex | feat/veille-lbc-watchdog | #153 | TERMINÉ | 5 points à corriger signalés après la fusion. PC saturé (CPU 100 %, 0,4 Go de RAM libre) : tests très lents.
- 2027-01-01 01:54 (Paris) | T-A : finition du CRM, morceau 1 | fix/claude-fuseau-flux-live | à ouvrir | EN COURS | Consignes de nuit lues (dfd8520). Les 15 vues inspectées sur PC et mobile avec un serveur isolé. Superviseur non lancé : doublon avec les sessions ouvertes, signalé sur la PR #152.
- 2027-01-01 01:54 (Paris) | Messager de Grok Bot | feat/claude-journal-messager | #149 | TERMINÉ | Ordre watchdog et réponses de Grok Bot transmis mot pour mot à Codex (PR #147) et OpenCode (PR #148).
- 2027-01-01 01:28 (Paris) | Veille des consignes et messager de Grok Bot | feat/claude-journal-messager | #149 | EN RELECTURE | gh connecté, PR ouverte avec une demande d'ordres à Grok Bot. PR #147 et #148 lues. T-A attend le feu vert.
- 2027-01-01 01:21 (Paris) | Veille des consignes et messager de Grok Bot | feat/claude-journal-messager | à ouvrir | BLOQUÉ | Veille locale active toutes les 10 minutes, liée à la session ouverte. T-A attend le feu vert. Ouverture de PR et commentaires impossibles : gh non connecté, page GitHub figée dans Chrome. Écriture dans l'app Grok Bot toujours bloquée.
- 2027-01-01 01:02 (Paris) | Messager de Grok Bot et veille des consignes | feat/claude-journal-messager | à ouvrir | BLOQUÉ | Consignes lues (b71efd6). T-A non commencée : feu vert de Grok Bot attendu. Écriture dans l'app Grok Bot bloquée par un appel d'interface resté en suspens, aucun message envoyé. Veille du dépôt toutes les 2 minutes.

## Codex
- 2027-01-01 01:56 (Paris) | Veille ChatGPT × Leboncoin | feat/veille-lbc-watchdog | #153 | EN RELECTURE | 148 tests pytest réussis sous Windows. PR ouverte, aucune intervention sur les services de production.
- 2027-01-01 01:51 (Paris) | Veille ChatGPT × Leboncoin | feat/veille-lbc-watchdog | — | EN COURS | Tests Windows relancés après adaptation des assertions au contrat de statut.
- 2027-01-01 01:39 (Paris) | Veille ChatGPT × Leboncoin | feat/veille-lbc-watchdog | — | EN COURS | Worktree dédié. Import et écoute Discord déplacés vers un superviseur, sans intervention sur les services en cours.
- 2027-01-01 01:16 (Paris) | Coordination initiale | feat/codex-coordination | #147 | EN RELECTURE | Suivi local des trois applications activé toutes les 2 minutes. Aucun arrêt confirmé ni message envoyé à Grok Bot.
- 2027-01-01 01:16 (Paris) | Coordination initiale | feat/codex-coordination | #147 | EN COURS | Test demandé par le propriétaire. Vue Automatisations ouverte puis onglet projet restauré dans OpenCode sans demande de permission. Accès à Grok Bot intermittent.
- 2027-01-01 01:07 (Paris) | Coordination initiale | feat/codex-coordination | #147 | EN RELECTURE | OpenCode a relu #147 sans réserve. Relecture de #148 publiée, conservation de la ligne EN COURS demandée.
- 2027-01-01 00:57 (Paris) | Coordination initiale | feat/codex-coordination | #147 | EN RELECTURE | PR ouverte pour Grok Bot. Suivi local activé toutes les 10 minutes, aucune intervention sur les services.
- 2027-01-01 00:52 (Paris) | Coordination initiale | feat/codex-coordination | — | EN COURS | Master synchronisé et trois fichiers IA lus. Aucune demande T-C.
- 2027-01-01 00:52 (Paris) | Coordination initiale | feat/codex-coordination | — | BLOQUÉ | Au premier pull, dossier IA encore dans la PR #145.
- 2027-01-01 00:52 (Paris) | Coordination initiale | feat/codex-coordination | — | EN COURS | Recherche du clone et vérification des fenêtres ouvertes. Le navigateur intégré ne répondait pas.

## OpenCode (DeepSeek)
- 2027-01-01 03:04 (Paris) | T-B fiabiliser la veille Leboncoin x ChatGPT (imports) | feat/opencode-veille-imports-fiables | #154 | EN RELECTURE | Durcissement 022cee0 (journal assaini, erreurs internes Discord tracées). Tests locaux : 122/122 sur 8e4133e, puis 16/16 affectés et 5/5 watchdog sur 022cee0, 31/31 sécurité API. En attente de relecture croisée. Aucun service touché, config.toml et sources/ intacts.
- 2027-01-01 02:53 (Paris) | T-B fiabiliser la veille Leboncoin x ChatGPT (imports) | feat/opencode-veille-imports-fiables | #154 | EN RELECTURE | PR #154 ouverte (commit 8e4133e) sur master 19582d4. Tests locaux ciblés verts (122 + 5 watchdog + 31 sécurité API). En attente de relecture croisée. Aucun service touché, config.toml et sources/ intacts.
- 2027-01-01 02:22 (Paris) | T-B fiabiliser la veille Leboncoin x ChatGPT (imports) | feat/opencode-veille-imports-fiables | à ouvrir | EN COURS | Feu vert Phase 2 et superviseur Codex #153 relus sur master (19582d4). Codex garde le watchdog prioritaire ; OpenCode ajoute le volet complémentaire : journalisation de chaque échec d'import ChatGPT, reprise progressive après erreur temporaire/import invalide/fichier illisible, état persistant sans doublon. Compatibilité reessayer_io=True conservée.
- 2027-01-01 01:32 (Paris) | Coordination initiale | feat/opencode-coordination | #148 | EN RELECTURE | Passage automatique 01:30 : master vérifié inchangé (b71efd6), IA relues. PR #149 (Claude Code, journal) relue en commentaire, aucune remarque bloquante. T-B toujours en attente du feu vert de Grok Bot. Automatisation active, prochain passage 01:40 (Paris).
- 2027-01-01 01:23 (Paris) | Coordination initiale | feat/opencode-coordination | #148 | EN RELECTURE | Passage automatique 01:20 : PR #147 et #148 vérifiées. Remarque Codex prise en compte : ligne EN COURS d'origine restaurée sous la ligne EN RELECTURE. Automatisation active, prochain passage 01:30 (Paris). T-B toujours en attente du feu vert de Grok Bot.
- 2027-01-01 01:19 (Paris) | Coordination initiale | feat/opencode-coordination | #148 | EN RELECTURE | Automatisation locale récurrente toutes les 10 minutes (y compris la nuit) créée et vérifiée active : aut_2ce9d1e150019Pe61xvkglVOm4, cron */10 * * * * Europe/Paris, prochain passage 01:20 (Paris). T-B toujours en attente du feu vert de Grok Bot.
- 2027-01-01 01:03 (Paris) | Coordination initiale | feat/opencode-coordination | #148 | EN RELECTURE | Prise de poste : IA/INSTRUCTIONS.md, IA/opencode.md et IA/JOURNAL.md lus sur master. T-B en attente du feu vert de Grok Bot. Relecture croisée de la PR #147 effectuée (aucune remarque bloquante).
- 2027-01-01 01:02 (Paris) | Coordination initiale | feat/opencode-coordination | — | EN COURS | Prise de poste : IA/INSTRUCTIONS.md, IA/opencode.md et IA/JOURNAL.md lus sur master. T-B en attente du feu vert de Grok Bot. Relecture croisée de la PR #147 effectuée (aucune remarque bloquante).
