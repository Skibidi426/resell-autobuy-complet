"""Phrases d'annonces inventées : ce qui doit être refusé, et ce qui ne doit surtout pas l'être.

Un refus oublié fait acheter un téléphone invendable, un refus à tort fait rater une affaire."""
import unittest

import analyse
import pc

REFUS = (
    "Factice pour vitrine",
    "C'est une réplique",
    "châssis plié",
    "le téléphone est légèrement tordu",
    "iPhone 13 un peu plié dans la poche",
    "cadre voilé suite à une chute",
    "déclaré perdu à l'assurance",
    "déclaré volé par l'ancien propriétaire",
    "activation impossible",
    "impossible à activer après réinitialisation",
    "carte SIM non reconnue",
    "la SIM n'est pas détectée",
    "the frame is bent",
    "Gehäuse verbogen",
    "iPhone 13 bloqué iCloud",
    "iphone 12 écran cassé, compte iCloud toujours actif",
    "iPhone 12 vendu avec l'identifiant Apple de l'ancien propriétaire, impossible à retirer",
    "Trouvé dans la rue, je n'ai pas le code",
    "iPhone 11 verrouillé par activation, pour pièces",
    "Je ne connais pas le mot de passe iCloud",
    "mot de passe icloud oublié",
    "Le téléphone demande l'identifiant apple d'un autre",
    "iPhone 13 pro blacklisté",
    "IMEI blacklisté chez tous les opérateurs",
    "Localiser est encore activé, je n'arrive pas à le retirer",
    "iPhone 14 icloud lock",
    "bypass icloud fait, fonctionne sans carte sim",
    "iPhone 12 bloccato con iCloud",
    "iPhone 11 bloqueado por iCloud, para piezas",
    "iPhone 13 iCloud gesperrt",
    "iPhone 12 vergrendeld met icloud",
    "iphone 12 mdm entreprise",
    "iPhone en mode perdu",
    "Téléphone volé puis retrouvé, imei bloqué",
    "bloqué sur la page hello avec compte de mon ex",
    "le code de déverrouillage est inconnu",
    "Je n'ai plus accès au compte iCloud",
    "iCloud pas supprimé",
    "iCloud non déconnecté",
    "le compte iCloud n'a pas été retiré",
    "verrouillage d'activation présent",
    "carte mère hs",
    "Ne s'allume plus après une chute dans l'eau",
    "oxydé",
    "tombé dans la piscine, ne marche plus",
    "a pris l'eau",
    "iPhone 12 redémarre en boucle",
    "bloqué sur la pomme",
    "bloqué en mode recovery",
    "écran noir, ne charge plus, plus aucun signe de vie",
    "Panne inconnue, vendu pour pièces",
    "coque vide d'iPhone 13",
    "Boîte iPhone 13 sans téléphone",
    "boite vide iphone 14 pro",
    "réplique iPhone 14 pro",
    "iPhone 15 pro max copie android",
    "écran pour iPhone 12 neuf",
    "factice iPhone 13, téléphone d'exposition",
    "iphone 13 128go probleme icloud",
    "Vends iphone 12 , compte icloud a enlever par vos soins",
    "je l'ai acheté sur leboncoin mais il est lié à un compte que je n'ai pas",
    "iPhone 12 Pro en activation lock",
    "Le vendeur précédent n'a pas supprimé son compte",
    "le tel est verrouillé avec le compte de ma fille et elle a oublié le code",
    "Verrouillé propriétaire",
    "iPhone verrouillé au propriétaire",
    "À débloquer iCloud",
    "il faut débloquer le compte icloud",
    "Bloqué à la mise à jour, reste sur la pomme",
    "S'allume mais reste bloqué sur le logo apple",
    "le téléphone vibre mais écran noir et chauffe beaucoup",
    "chauffe énormément et se vide en une heure",
    "court circuit sur la carte",
    "problème de carte mere",
    "court-circuit",
    "il a fait un tour à la machine à laver",
    "tombé dans les toilettes, séché dans du riz",
    "Traces d'oxydation au niveau de la batterie",
    "Je ne sais pas s'il fonctionne",
    "non testé",
    "vendu dans l'état sans test possible, pas de chargeur",
    "HS, je ne sais pas ce qu'il a",
    "Appareil verrouillé par l'organisation",
    "appartient à mon ancienne entreprise, profil de gestion présent",
    "iPhone 13 no icloud access",
    "iCloud locked for parts",
    "iPhone 12 con blocco attivazione",
    "bloqueado icloud, solo piezas",
    "Je vends uniquement la boite de l'iphone 13",
    "Lot de 3 coques iPhone 13",
    "iPhone 13 Pro Max boîte + accessoires uniquement",
    "écran iphone 12 d'origine démonté",
    "châssis iphone 13 bleu avec nappes",
    "iPhone 13 pour pièce , écran lcd bon",
    "plus de réseau, baseband hs",
    "aucun réseau, imei inconnu",
    "pas de réseau, recherche en cours",
    "ne capte pas la carte sim",
    "le lecteur de carte sim ne fonctionne plus",
)

SAINS = (
    "Ce n'est pas une réplique",
    "châssis non plié",
    "téléphone jamais tordu ni ouvert",
    "livré avec sa housse pliée",
    "la notice est pliée",
    "support pliable offert",
    "carte SIM reconnue sans souci",
    "aucun problème d'activation",
    "activation très simple",
    "il n'a jamais été perdu ni volé",
    "je suis passé à un iPhone 15 Pro",
    "coque factice offerte",
    "coque pliée offerte avec",
    "le châssis n'est ni plié ni tordu",
    "iPhone 13 non bloqué iCloud",
    "iCloud déconnecté, téléphone réinitialisé",
    "iPhone 12 écran cassé, iCloud libre",
    "Pas de compte iCloud, prêt à être utilisé",
    "Aucun blocage iCloud",
    "déverrouillé tout opérateur, iCloud supprimé",
    "téléphone débloqué, compte icloud retiré",
    "iCloud clean, imei clean",
    "Localiser désactivé et compte supprimé",
    "Je l'ai trouvé trop petit, je le vends donc",
    "Le code de déverrouillage vous sera donné, téléphone réinitialisé",
    "Non volé, facture fournie",
    "Vendu avec coque trouvée en magasin",
    "iPhone 13 libre de icloud, pantalla rota",
    "iPhone 12 senza blocco iCloud, schermo rotto",
    "Kein iCloud Lock, Display kaputt",
    "Ni bloqué ni volé",
    "pas blacklisté",
    "IMEI non blacklisté, facture",
    "jamais pris l'eau",
    "N'est jamais tombé dans l'eau",
    "résiste à l'eau",
    "étanche, aucune oxydation",
    "vendu avec sa boite d'origine vide de ses accessoires",
    "Face ID fonctionne",
    "batterie 92 %",
    "écran sans rayure",
    "L'écran n'est pas cassé",
    "écran comme neuf, dos impeccable",
    "changement d'écran fait par Apple il y a 2 mois",
    "vitre arrière intacte",
    "iPhone 13 128 Go, compte iCloud supprimé et téléphone remis à zéro",
    "iPhone 12 vendu sans chargeur ni boîte",
    "iPhone 12 en bon état, vendu car je passe sur un 15",
    "Je passe sous Android donc je vends",
    "Aucun problème de réseau",
    "réseau ok, micro ok, caméra ok",
    "vendu avec sa coque et un verre trempé",
    "Ne chauffe pas, tient la journée",
    "Testé et fonctionnel",
    "Ne pas hésiter à me contacter sur Vinted",
    "Je réponds rapidement, envoi soigné",
    "le code vous sera communiqué, il est déjà enlevé",
    "Pas de blocage, pas de compte, tout est propre",
    "iPhone 13 acheté chez Apple, facture à l'appui",
    "jamais ouvert, jamais réparé",
    "aucune trace d'oxydation",
    "Pas volé, j'ai la facture",
    "Il a été trouvé en boutique reconditionné chez Back Market",
    "iPhone 13 double sim, eSIM ok",
    "débloqué tous opérateurs",
    "téléphone désimlocké",
    "Le compte iCloud est bien déconnecté, vous pouvez vérifier",
    "localiser mon iphone est désactivé",
    "j'ai bien désactivé la localisation et retiré mon compte",
    "boîte d'origine, câble neuf jamais utilisé",
    "a toujours eu une coque et une protection d'écran",
    "Écran d'origine jamais changé",
    "Petites rayures sur les tranches",
    "quelques micro rayures sur l'écran invisibles allumé",
)

ANNONCES_SAINES = (
    ("iPhone 12 64 Go écran cassé",
     "Bonjour, je vends mon iPhone 12 écran cassé suite à une chute. Le tactile fonctionne encore. Aucun blocage, iCloud déconnecté. Batterie 84 %. Vendu sans boîte."),
    ("iPhone 13 vitre arrière fissurée",
     "Vitre arrière fissurée mais tout fonctionne parfaitement : réseau, appareil photo, Face ID, micro. Compte iCloud retiré. Envoi rapide."),
    ("iPhone 11 128 Go",
     "Fonctionne très bien, réinitialisé, débloqué tout opérateur. Quelques rayures. Batterie 79 %, à prévoir."),
    ("iPhone 13 Pro 256 Go écran à changer",
     "Écran à changer, le reste est nickel. Téléphone réinitialisé et prêt à être utilisé. Je n'ai plus la boîte."),
    ("iPhone 14 écran fissuré",
     "iPhone 14 acheté chez Orange, désimlocké. Écran fissuré en bas à droite. iCloud supprimé, vérifiable à la réception. Pas de problème de batterie."),
    ("iPhone 12 mini",
     "Mon fils l'a fait tomber, l'écran est cassé mais il s'allume. Toujours sous coque. Je peux envoyer des photos supplémentaires si besoin."),
    ("iPhone 12 Pro bleu",
     "Le téléphone est entièrement fonctionnel, seul le dos est cassé. Code retiré, localiser désactivé. Vendu avec câble."),
    ("iPhone 13 noir 128",
     "Vends car double emploi avec mon téléphone professionnel. Écran cassé. Tout le reste marche. Pas de compte dessus."),
    ("iPhone 11 rouge",
     "Écran remplacé par un réparateur agréé. Fonctionne sans souci. Sans chargeur."),
    ("iPhone 12",
     "J'ai changé de téléphone pour un neuf. Il est débloqué et le compte a été supprimé. Il a un impact sur l'écran. Livraison possible par Mondial Relay."),
    ("iPhone 13 mini écran noir",
     "L'écran reste noir suite à une chute mais il sonne et vibre. Les données ont été effacées depuis iCloud.com, compte supprimé."),
    ("iPhone 15 128 Go vitre cassée",
     "Vitre avant cassée, Face ID et caméras ok. Facture disponible. Garantie Apple jusqu'en mars. Aucune réparation faite."),
    ("iPhone 14 Pro",
     "Écran HS, dos HS, sinon fonctionne. Je l'ai testé avec un écran de rechange. iCloud ok."),
    ("iPhone 12 schermo rotto",
     "Vendo iPhone 12 con schermo rotto, funziona tutto. iCloud rimosso, batteria 85%. Spedizione veloce."),
    ("iPhone 13 pantalla rota",
     "Vendo iPhone 13 con la pantalla rota, todo lo demás funciona perfecto. iCloud eliminado y restaurado de fábrica."),
    ("iPhone 13 Displayschaden",
     "Verkaufe iPhone 13 mit Displayschaden, sonst funktioniert alles einwandfrei. iCloud ist abgemeldet, kein SIM-Lock."),
    ("iPhone 12 scherm kapot",
     "Scherm kapot, verder werkt alles. iCloud verwijderd. Geen simlock."),
    ("iPhone 13 ecrã partido",
     "Vendo iPhone 13 com ecrã partido, tudo o resto funciona. iCloud removido."),
    ("iPhone 11 Pro Max",
     "Bon état général, écran et dos sans fissure. Batterie remplacée il y a 3 mois, 100 %. Le téléphone n'a jamais été ouvert avant cela. Étanchéité non garantie."),
    ("iPhone 13 ecran casse",
     "tel nickel juste ecran casse. pas bloque pas icloud rien. dispo de suite"),
    ("iPhone 12 128 Go écran cassé",
     "Testé et fonctionnel hormis l'écran. J'accepte les offres raisonnables. Je réponds dans la journée."),
    ("iPhone 14 Plus",
     "L'écran a une ligne verte. Tout fonctionne à part ça. Compte iCloud supprimé devant vous si besoin."),
    ("iPhone 13",
     "Écran cassé. Je vous donne le code. Le compte iCloud sera supprimé avant l'envoi."),
    ("iPhone 12 vert",
     "Fissure à l'arrière. Le téléphone ne chauffe pas et la batterie tient bien. 87 % de capacité."),
    ("iPhone 13 bleu écran fissuré",
     "Téléphone acheté neuf en boutique et utilisé 2 ans, réseau SFR puis Free. Écran fissuré. Débloqué."),
    ("iPhone 11 noir 64",
     "Vendu suite à l'achat d'un nouveau téléphone. L'écran est cassé en haut, tactile ok partout. Le code et la session iCloud ont été retirés."),
)


PC_REFUS = (
    "reste bloqué sur le logo Dell",
    "il chauffe et s'éteint",
    "figé sur l'écran de démarrage",
    "s'éteint quand il chauffe",
    "bloqué au démarrage",
    "ne dépasse pas le logo",
    "mot de passe bios inconnu",
    "verrouillé par le bios",
    "demande un mot de passe au démarrage que je n'ai pas",
    "PC portable d'entreprise encore enrôlé dans l'intune de la société",
    "verrouillage absolute computrace actif",
    "s'éteint au bout de 10 minutes",
    "se coupe sans raison",
    "tombé, ne démarre plus",
    "s'allume mais écran noir, ventilateurs tournent",
    "bip au démarrage puis rien",
    "renversé un verre d'eau dessus",
    "a pris un café sur le clavier",
    "ne détecte plus la ram",
    "un slot ram sur deux hs",
    "port charge hs, ne charge plus du tout et ne s'allume plus",
    "carte mère à changer",
    "carte mère grillée",
    "court circuit",
    "chauffe énormément et s'éteint",
    "non testé, sans chargeur",
    "pas pu tester faute de chargeur",
    "je ne sais pas s'il marche",
    "vendu en l'état sans garantie de fonctionnement",
    "Macbook bloqué icloud",
    "Macbook avec verrouillage d'activation",
    "Macbook avec code efi inconnu",
    "firmware password sur le mac",
    "machine volée non, mais bloquée par mon ancienne entreprise",
    "artefacts à l'écran, carte graphique morte",
    "lignes et artefacts sur l'écran, le gpu est mort",
    "windows ne démarre pas, erreur disque",
    "écran bleu au démarrage",
)

PC_SAINS = (
    "il ne chauffe pas et ne s'éteint jamais",
    "logo Dell brillant sur le capot",
    "s'éteint et s'allume normalement",
    "je suis passé à un PC fixe avec une RTX 4070",
    "PC portable HP i5 8e génération, 8 Go, SSD 256 Go, fonctionne parfaitement, chargeur fourni",
    "Réinitialisé, sans mot de passe, prêt à l'emploi",
    "Pas de mot de passe BIOS",
    "BIOS à jour et non verrouillé",
    "batterie tient 3 heures",
    "Ne chauffe pas, silencieux",
    "Vendu sans chargeur, testé avec le mien",
    "touche E cassée sur le clavier",
    "charnière cassée côté droit, reste ok",
    "pc d'entreprise reconditionné, propre",
    "Windows 11 activé",
    "Il manque deux vis en dessous",
    "disque dur changé pour un ssd neuf",
    "aucun problème, je change pour un fixe",
    "quelques rayures sur la coque",
    "Prix ferme, envoi soigné",
    "Démarre en 10 secondes",
    "Idéal étudiant, bureautique, netflix",
    "Écran 15 pouces full hd sans pixel mort",
    "carte mère remplacée par Dell l'an dernier",
    "Le compte Windows a été supprimé",
    "étanche aux projections, clavier rétroéclairé",
    "Jamais tombé, jamais ouvert",
    "RAM extensible à 32 Go",
    "testé et fonctionnel",
    "acheté pour le télétravail, plus d'utilité",
)


class PC(unittest.TestCase):
    def lire(self, texte):
        return pc.diagnostiquer_pc(texte, pc.lire_specs("Macbook Air 2017" if texte.startswith("Macbook") else "Dell Latitude i5", "", texte))

    def test_a_refuser(self):
        for texte in PC_REFUS:
            with self.subTest(texte):
                self.assertTrue(self.lire(texte).risques)

    def test_a_garder(self):
        for texte in PC_SAINS:
            with self.subTest(texte):
                d = self.lire(texte)
                self.assertEqual((d.risques, d.arnaques), ([], []))


class Phrases(unittest.TestCase):
    def test_a_refuser(self):
        for texte in REFUS:
            with self.subTest(texte):
                d = analyse.diagnostiquer(texte)
                self.assertTrue(d.risques or d.arnaques or analyse.pas_un_telephone(texte))

    def test_a_garder(self):
        for texte in SAINS:
            with self.subTest(texte):
                d = analyse.diagnostiquer(texte)
                self.assertEqual((d.risques, d.arnaques, analyse.pas_un_telephone("iPhone 13", texte)), ([], [], False))
                self.assertFalse([n for n in d.notes if "sans dire clairement" in n])

    def test_annonces_completes(self):
        for titre, texte in ANNONCES_SAINES:
            with self.subTest(titre):
                d = analyse.diagnostiquer(f"{titre}\n{texte}")
                self.assertEqual((d.risques, d.arnaques, analyse.pas_un_telephone(titre, texte)), ([], [], False))

    def test_icloud_non_retire_jamais_rassurant(self):
        """« iCloud pas supprimé » était lu « iCloud est déconnecté »."""
        for texte in ("iCloud pas supprimé", "iCloud non déconnecté", "le compte iCloud n'a pas été retiré", "iCloud impossible à supprimer"):
            with self.subTest(texte):
                d = analyse.diagnostiquer(texte)
                self.assertTrue(d.bloque)
                self.assertFalse([n for n in d.notes if "déconnecté" in n])

    def test_autre_appareil_ignore(self):
        """Ce que le vendeur a acheté à la place n'est pas à vendre."""
        for texte, go in (("Je l'ai remplacé par un iPhone 15 256 Go", None), ("je suis passé au 15 Pro 256 Go", None), ("Je vends car j'ai pris un nouvel iPhone de 512 Go", None),
                          ("Je suis passé au 15 Pro 256 Go. Celui-ci fait 128 Go", 128), ("iPhone 13 256 Go remplacé par un 15 Pro", 256), ("J'ai acheté cet iPhone 128 Go neuf", 128),
                          ("Stockage de 128 Go", 128), ("batterie remplacée par une neuve, 128 Go", 128)):
            with self.subTest(texte):
                self.assertEqual(analyse.trouver_stockage(texte), go)
        for texte, attendu in (("Je suis passé à un PC avec RTX 4070 et 32 Go de RAM", ("", None)), ("remplacé par un MacBook Pro 16 Go. Celui-ci a 8 Go de RAM", ("", 8)),
                               ("J'ai acheté un nouvel ordinateur avec 32 Go de RAM", ("", None)), ("disque dur remplacé par un SSD, 16 Go de RAM", ("", 16)), ("RTX 3060 et 16 Go de RAM, je suis passé sur Mac", ("RTX 3060", 16))):
            with self.subTest(texte):
                s = pc.lire_specs("Dell Latitude i5-10210U", "", texte)
                self.assertEqual((s.gpu, s.ram), attendu)

    def test_batterie_pc_vide(self):
        for texte, panne in (("tient 5 minutes sur batterie", True), ("la batterie dure 10 min", True), ("20 minutes d'autonomie", True), ("tient 6 heures sur batterie", False), ("recharge de la batterie en 45 minutes", False)):
            with self.subTest(texte):
                d = pc.diagnostiquer_pc(texte, pc.lire_specs("Dell Latitude i5-10210U", "", texte))
                self.assertEqual("batterie" in [c for c, _ in d.reparations], panne)

    def test_tournure_inconnue_signalee(self):
        self.assertIn("demande la preuve", " ".join(analyse.diagnostiquer("Voir avec Apple pour iCloud").notes))

    def test_pannes(self):
        for texte, cle in (("bande verte sur l'écran", "ecran"), ("display rotto", "ecran"), ("tâche noire sur l'écran", "ecran"),
                           ("ne charge qu'en sans fil", "connecteur_charge"), ("on n'entend rien pendant les appels", "haut_parleur"),
                           ("on n'entend pas les gens", "haut_parleur"), ("la vitre arrière est brisée", "dos"), ("batterie à 71 %", "batterie")):
            with self.subTest(texte):
                self.assertIn(cle, [c for c, _ in analyse.diagnostiquer(texte).reparations])
        for texte in ("Écran d'origine jamais changé", "protection d'écran offerte", "écran sans bande ni tâche"):
            with self.subTest(texte):
                self.assertEqual(analyse.diagnostiquer(texte).reparations, [])


if __name__ == "__main__":
    unittest.main()
