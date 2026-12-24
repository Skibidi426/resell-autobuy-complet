"""Écrit taches_codex.json. Une tâche = un résultat vérifiable et ses propres fichiers."""
import json
from pathlib import Path

C = "chasseur-iphone/"
TACHES = [
    dict(
        id="C1",
        titre="Relire le CRM écrit cette nuit et prouver les erreurs",
        fichiers=[C + "tests_revue_codex.py", "REVUE_CODEX.md"],
        consigne="""Relis comme un relecteur exigeant ce que Claude a changé cette nuit : crm_conseil.py, crm_stock.py, crm_flux.py, crm_depenses.py,
crm_export.py, crm_corbeille.py, crm_local.py, expert_mobile.py, expert_discord.py, atelier.html, atelier.js, atelier_flux.js et atelier.css.
Cherche d'abord ce qui peut faire perdre de l'argent ou des données : arrondis, cotisations, protection acheteur, plafond d'achat,
écart entre le CRM et base.bilan(), doublon d'achat, vente partielle d'un lot, retour, conflit entre Discord et le CRM, brouillon écrasé.
Puis la sécurité locale (Host, Origin, chemins, HTML injecté) et les blocages de l'interface.
Pour chaque erreur réelle, écris un test qui échoue aujourd'hui dans tests_revue_codex.py et marque-le @unittest.expectedFailure,
pour que la vérification générale reste verte. Résume dans REVUE_CODEX.md : gravité, fichier et ligne, cas exact, résultat attendu,
correction proposée. Ne corrige pas toi-même, Claude travaille dans ces fichiers. N'écris rien que tu n'as pas reproduit.""",
    ),
    dict(
        id="C7",
        titre="Relire ce qui protège l'argent et les données, et prouver les erreurs",
        fichiers=[C + "tests_revue2_codex.py", "REVUE2_CODEX.md"],
        consigne="""Même exercice sur l'autre moitié du travail de Claude : analyse.py et pc.py (annonces dangereuses acceptées, annonces saines refusées ;
invente tes propres phrases, celles de tests_phrases.py sont déjà couvertes), autocop.py et moteur.py (rien ne doit être payé ou réservé dans le doute),
sauvegarde.py (perte, restauration fausse, disque plein), envoi.py (alerte perdue ou envoyée deux fois) et service.py (arrêt du mauvais programme).
Lance toujours les essais sur un dossier et une base jetables, jamais service.py ni sauvegarde.py pour de vrai.
Pour chaque erreur réelle, écris un test qui échoue aujourd'hui dans tests_revue2_codex.py et marque-le @unittest.expectedFailure.
Résume dans REVUE2_CODEX.md : gravité, fichier et ligne, cas exact, résultat attendu, correction proposée. N'écris rien que tu n'as pas reproduit.""",
    ),
    dict(
        id="C6",
        titre="Mode d'emploi du CRM",
        fichiers=["MODE_EMPLOI_CRM.md"],
        consigne="""Lis l'interface (atelier.html, atelier.js, atelier_flux.js) et écris MODE_EMPLOI_CRM.md pour quelqu'un qui ne code pas : une page, phrases courtes,
français simple et accentué. Parcours d'un téléphone du début à la fin : repérer, analyser avec l'expert Discord, garder la piste, négocier,
acheter, contrôler, réparer, préparer l'annonce, vendre, gérer un retour. Puis : sauvegarder, redémarrer, que faire si une page est vide.
Chaque nom de bouton cité doit exister mot pour mot dans l'interface. Précise ce que le CRM ne fait pas : ni achat, ni message, ni publication.""",
    ),
    dict(
        id="C8",
        titre="Relire la RAM, les SSD, la négociation et la lecture des pages",
        fichiers=[C + "tests_revue3_codex.py", "REVUE3_CODEX.md"],
        consigne="""Même exercice sur ce qui n'a pas encore été relu : ram.py, ssd.py, moteur_ram.py, moteur_ssd.py, moteur_pc.py (annonces dangereuses
acceptées, annonces saines refusées, mauvaise quantité ou capacité, valeur trop haute ; invente tes propres phrases), nego.py et nego_envoi.py
(offre au-dessus du plafond, offre envoyée deux fois ou sans accord), ventes.py (prix appris faussé par un lot, une panne ou un prix fictif),
vinted.py (page incomplète, prix illisible, session bloquée mal reconnue) et eclair.py (alerte annulée à tort ou en double).
Aucun accès réseau : pages et réponses inventées, base jetable. Ne relis ni analyse.py, ni pc.py, ni autocop.py, ni sauvegarde.py : déjà fait.
Pour chaque erreur réelle, écris un test qui échoue aujourd'hui dans tests_revue3_codex.py et marque-le @unittest.expectedFailure.
Résume dans REVUE3_CODEX.md : gravité, fichier et ligne, cas exact, résultat attendu, correction proposée. N'écris rien que tu n'as pas reproduit.
Termine en moins de 25 minutes : les 25 erreurs les plus graves suffisent.""",
    ),
    dict(
        id="C9",
        titre="Contrôler les corrections de la nuit, relire Discord, les annonces et le tri",
        fichiers=[C + "tests_revue4_codex.py", "REVUE4_CODEX.md"],
        consigne="""Claude a corrigé tes 88 cas (C1, C7, C8). D'abord, cherche ce que ces corrections ont cassé ou laissé passer : phrases voisines,
annonces saines refusées à tort, erreurs restantes dans autocop.py, sauvegarde.py, service.py, envoi.py, eclair.py, nego.py, nego_envoi.py, nego_ia.py,
ventes.py, ram.py, ssd.py, pc.py, analyse.py, crm_stock.py, crm_conseil.py et atelier.js. Ensuite, relis ce qui ne l'a jamais été :
discord_bot.py et les fichiers *_discord.py (bouton utilisable par un autre membre, montant mal lu, vente notée deux fois, message perdu),
annonce.py, brouillons.py et brouillons_pc.py (description mensongère, défaut oublié, règle Vinted non respectée), tri.py et veille.py.
Aucun accès réseau, aucune fenêtre, base jetable. Pour chaque erreur réelle, écris un test qui échoue aujourd'hui dans tests_revue4_codex.py
et marque-le @unittest.expectedFailure. Résume dans REVUE4_CODEX.md : gravité, fichier et ligne, cas exact, résultat attendu, correction proposée.
N'écris rien que tu n'as pas reproduit. Termine en moins de 25 minutes : les 25 erreurs les plus graves suffisent.""",
    ),
]
if __name__ == "__main__":
    Path(__file__).with_name("taches_codex.json").write_text(
        json.dumps(TACHES, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
