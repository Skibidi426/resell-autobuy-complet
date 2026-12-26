# État

AUD01 terminé. `master` à 1857260, seule différence initiale : une ligne locale dans `config.toml`, exclue. Les dernières PR portent sur les volumes Vinted et le diagnostic Discord. Le chercheur possède déjà import fichier, filtres, suivi SQLite et verrou manuel ; le CRM expose inventaire et flux sur le serveur du tableau. Les tests existants couvrent séparément import et HTTP.

V1 installée dans `../Resell-V1.0` sur `livraison/v1` depuis c73c31c. Lancer-Resell.bat → http://127.0.0.1:47832. Dossier et paiements en simulation, connexion Discord réelle. Configuration et bases de production préservées. Voir DEMARRAGE-CRM.md dans la V1.
Mode alertes : Vinted réel et Discord connectés, refus HTTP 403 Leboncoin. Parcours réel demandé pour les 3 règles DDR5 existantes, console lancée ; attendre confirmation du propriétaire et connexion Vinted, puis vérifier Statut-Resell.bat. Aucun achat testé.
