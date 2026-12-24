"""Les défauts et les phrases saines, avec les fautes d'orthographe courantes et dans les langues des vendeurs qu'on voit sur Vinted France. Phrases inventées."""
import time
import unittest

import analyse
import crm_lecture
import pc
import ram
import ssd

PORTABLE = pc.lire_specs("Dell Latitude 5400 i5-8265U", "", "")


def tel(texte):
    d = analyse.diagnostiquer(texte)
    return d.risques + d.bloque + d.arnaques + [cle for cle, _ in d.reparations]


def ordi(texte):
    d = pc.diagnostiquer_pc(texte, PORTABLE)
    return d.risques + d.arnaques + [cle for cle, _ in d.reparations]


def mem(texte):
    d = ram.diagnostiquer_ram(texte)
    return d.risques + d.arnaques


def dsk(texte):
    return ssd.diagnostiquer_ssd(texte).risques


LECTEURS = {"tel": tel, "ordi": ordi, "mem": mem, "dsk": dsk}


def phrases(blocs):
    return [(famille, ligne.strip()) for famille, bloc in blocs.items() for ligne in bloc.strip().splitlines()]


class Langues(unittest.TestCase):
    MAUVAIS = {
        "tel": """
            iCloud ancora collegato, venduto così
            account Apple non rimosso
            bloccato con iCloud
            telefono bloccato operatore TIM
            caduto in acqua
            non si accende
            scheda madre guasta
            Face ID non funziona
            cuenta de iCloud activa, no se puede quitar
            bloqueado por iCloud
            se mojó y no enciende
            placa base dañada
            no reconoce la SIM
            reportado como robado
            iCloud gesperrt
            iCloud-Sperre noch aktiv
            Apple-ID nicht entfernt
            Wasserschaden
            geht nicht mehr an
            Mainboard defekt
            Face ID funktioniert nicht
            IMEI gesperrt
            SIM wird nicht erkannt
            iCloud vergrendeld
            iCloud account zit er nog op
            waterschade
            gaat niet meer aan
            moederbord defect
            Face ID werkt niet
            bloqueado no iCloud
            conta iCloud ainda associada
            caiu à água
            não liga
            placa mãe avariada
            Face ID não funciona
            iCloud locked
            activation lock on
            water damaged
            won't turn on
            motherboard fault
            blacklisted IMEI
            Face ID not working
            no SIM detected
            MDM locked
            still linked to owner's Apple ID
            blokada iCloud
            zablokowany iCloud
            nie włącza się
            zalany
            acheté en mai et tombé dans l'eau
            acheté en mai tombé dans l'eau
            tombé dans l'eau en mai
            nunca reparado, iCloud activo
            mai riparato, scheda madre guasta
            nie repariert, Mainboard defekt
            iCloud noch aktiv
            iCloud ainda ativa
            iCloud attivo del vecchio proprietario
            iCloud todavía vinculado
            Apple ID is still linked
            iPhone lié à mon compte iCloud
            iCloud nog actief
            konto iCloud aktiv, kann nicht entfernen
            telefono segnalato come rubato
            reported as stolen
            reconnaît pas la SIM, carte SIM non détectée
        """,
        "ordi": """
            password BIOS sconosciuta
            non si accende
            si spegne da solo
            schermo rotto
            contraseña de BIOS
            no enciende
            se apaga solo
            BIOS-Passwort vergessen
            geht aus nach 5 Minuten
            startet nicht
            BIOS wachtwoord onbekend
            start niet op
            não liga
            password da BIOS
            BIOS password locked
            shuts down randomly
            does not boot
            motherboard dead
            Akku aufgebläht
            batteria gonfia
            batería hinchada
            mot de passe BIOS inconnu
            mot de passe oublié
            se apaga a los 5 minutos
            schaltet sich nach kurzer Zeit ab
            turns off randomly
            valt steeds uit
            ha una password BIOS
            tiene contraseña en el BIOS
        """,
        "mem": """
            non funzionante
            una delle due non funziona
            no funciona
            una de las dos falla
            defekt
            ein Riegel defekt
            ungetestet
            werkt niet
            niet getest
            não funciona
            não testada
            faulty
            untested
            gives errors in memtest
            non testata
            sin probar
            errori al memtest
            provoca schermate blu
            causes blue screens
            verursacht Bluescreens
            una rotta
            kaputt
            kapot
            nie działa
            geht nicht
        """,
        "dsk": """
            non funzionante
            werkt niet
            não funciona
            defekt
            faulty
            guasto
            kaputt
            no funciona
        """,
    }
    SAINS = {
        "tel": """
            iCloud rimosso, tutto funziona
            nessun danno da acqua
            mai caduto in acqua
            Face ID funziona perfettamente
            cuenta de iCloud eliminada
            nunca se ha mojado
            Face ID funciona
            iCloud entfernt
            kein Wasserschaden
            nicht gesperrt, für alle Netze
            Face ID funktioniert einwandfrei
            iCloud verwijderd
            geen waterschade
            Face ID werkt goed
            conta iCloud removida
            nunca caiu à água
            iCloud removed
            no water damage
            never been wet
            not blacklisted, clean IMEI
            Face ID works perfectly
            unlocked, no iCloud
            iPhone 13 attivo dal 2022, account iCloud rimosso
            iCloud rimosso, ancora in garanzia
            iCloud rimosso ancora in garanzia Apple
            iCloud disattivato
            cuenta iCloud desactivada
            conta iCloud desligada
            conta iCloud não associada
            not linked to any iCloud account
            iCloud nicht aktiv
            iCloud is niet actief
            iCloud niet gekoppeld
            iCloud eliminado y desvinculado
            iCloud abgemeldet und Gerät zurückgesetzt
            sans compte iCloud, activé en 2022
            compte iCloud retiré, téléphone actif
            acheté en mai, jamais tombé dans l'eau
            Compte iCloud déconnecté, encore sous garantie
            brak blokady iCloud
            bez blokady iCloud
            mai bagnato, mai aperto
            non è mai stato riparato
            nunca reparado, nunca abierto
            nie geöffnet, nie gestürzt
            nooit gevallen
            sim dual, funziona
            SIM wird erkannt
            legge la sim correttamente
            libre de operador, no robado
            nicht als gestohlen gemeldet
            not reported stolen
            se apaga la pantalla automáticamente
            iCloud libre, activación limpia
            Connecté au wifi, iCloud supprimé
            vendu avec coque, compte Apple supprimé, prêt à être activé
            iPhone lié à aucun compte iCloud
            iCloud verwijderd en klaar om te activeren
            venduto attivo e funzionante, iCloud libero
        """,
        "ordi": """
            nessuna password BIOS
            si accende e funziona
            sin contraseña de BIOS
            enciende perfectamente
            kein BIOS-Passwort
            startet einwandfrei
            geen BIOS wachtwoord
            sem password na BIOS
            no BIOS password
            boots fine
            mot de passe BIOS retiré
            BIOS password removed
            BIOS mot de passe supprimé
            si spegne e si accende bene
            no se apaga solo
            schaltet sich nicht ab
            shuts down normally
            password BIOS rimossa
            sin contraseña
            geht nicht aus, läuft stabil
            valt niet uit
            mot de passe retiré, BIOS à jour
            BIOS à jour, batterie neuve
        """,
        "mem": """
            funzionante, testata
            funciona perfectamente
            funktioniert einwandfrei, getestet
            werkt perfect
            funciona bem, testada
            tested and working
            nessun errore al memtest
            ohne Fehler getestet
            keine Bluescreens
            nessun guasto
            non è rotta
            sin averías
            ni rota ni dañada
            nicht kaputt
            niet kapot, werkt goed
            funziona, mai avuto schermate blu
            no falla
            sans falla
            2x8 Go fonctionnelles
            keine Fehler, geht einwandfrei
        """,
        "dsk": """
            funziona perfettamente
            nessun guasto
            no está roto
            nicht kaputt
            santé 98 %, aucun défaut
            werkt prima
        """,
    }

    def test_defaut_vu(self):
        for famille, texte in phrases(self.MAUVAIS):
            with self.subTest(famille=famille, texte=texte):
                self.assertTrue(LECTEURS[famille](texte))

    def test_annonce_saine_gardee(self):
        for famille, texte in phrases(self.SAINS):
            with self.subTest(famille=famille, texte=texte):
                self.assertEqual(LECTEURS[famille](texte), [])


class Fautes(unittest.TestCase):
    """« bloké icloud », « sallume pu », « code oublier » : les fautes des vendeurs ne cachent plus une panne."""
    MAUVAIS = {
        "tel": """
            je n'arrive pas à enlever le compte
            le compte est toujours connecté
            session apple pas fermée
            icloud non déco
            pas déco d'icloud
            compte apple pas déconnecté
            verrouillage activation activé
            je peux pas le réinitialiser
            impossible de le réinitialiser
            réinitialisation impossible
            le code a été changé par mon fils
            mon fils a mis un code
            appartient à une entreprise
            bloqué réseau étranger
            carte sim refusée
            sim non valide
            aucun service
            reste en recherche
            pas de signal
            appels impossibles
            ne passe plus d'appels
            sorti de l'eau
            mis dans le riz
            a pris la pluie
            buée dans la caméra
            condensation sous l'écran
            tombé dans la piscine
            s'est éteint et ne se rallume plus
            éteint depuis des mois je sais pas s'il marche
            batterie à plat je peux pas tester
            pas de chargeur pour tester
            je n'ai pas pu vérifier
            sans vérification
            vendu tel quel
            aucun retour accepté, à vos risques
            figé
            fige souvent
            bug beaucoup
            beug sans arret
            lag énorme
            chauffe
            devient brûlant
            se décharge en veille en 1h
            réparateur dit que c'est la carte
            carte mère à refaire
            microsoudure à prévoir
            nappe arrachée
            connecteur arraché de la carte
            composant grillé
            écran jauni
            écran brûlé
            marquage écran
            image fantôme
            écran sombre
            rétroéclairage hs
            luminosité faible
            bris de glace
            impact en haut à gauche de l'écran
            petite fêlure
            petit éclat dans le coin
            vitre fendillée
            verre cassé
            glace cassée
            dos en miettes
            dos abimé
            cache arrière cassé
            bouton home hs
            touch id hs
            empreinte marche plus
            prise jack hs
            haut parleur du bas hs
            on m'entend pas
            micro coupé
            batterie gonflée
            batterie non reconnue
            batterie 68
            santé batterie 71
            ne tient pas la journée
            faut le débloquer
            à débloquer
            il faut un code pour l'ouvrir
            code pin inconnu
            sim bloqué orange
            bloqué orange
            bloqué chez sfr
            compte google dessus
            compte apple a supprimer
            icloud de mon frère
            je n'ai plus accès au compte
            j'ai pas les identifiants
            sans les codes
            vendu bloqué
            tel bloqué donc vendu pas cher
            activation lock
            écran d'activation
            demande l'ancien compte
            il est resté dans l'eau
            tombé dans les toilettes
            passé à la machine
            trempé
            humidité
            oxydation
            court circuit
            s'allume mais écran de démarrage en boucle
            redémarre sans cesse
            s'éteint après 5 minutes
            il s'éteint quand il veut
            plus de réseau
            imei blacklisté
            bloqué par l'opérateur
            volé
            faux iphone
            copie chinoise
            contrefaçon
            clone
            sans carte mère
            pour récupération de pièces
            pour récup
            hors d'usage
            hors service
            ne démarre plus
            n'a jamais redémarré depuis
            il ne fonctionne plus après une réparation
            réparation ratée
            ouvert par un réparateur sans succès
            problème de carte mère
            soucis carte mere
            puce audio hs
            touch ic
            erreur 4013
            erreur itunes
            ne se restaure pas
            mode dfu
            ecran a refaire
            écran abîmé
            coin de l'écran cassé
            fissure sur l'écran
            écran étoilé
            rayure profonde écran
            bande noire en bas de l'écran
            lignes roses
            pixels morts
            tactile capricieux
            tactile bug
            ghost touch
            l'écran bouge tout seul
            ne détecte plus le doigt
            vitre arrière étoilée
            dos explosé
            arrière fissuré
            coque fissuré
            batterie en entretien
            batterie 74%
            batterie à remplacer
            batterie se vide vite
            batterie dure 2h
            charge uniquement en sans fil
            faux contact à la charge
            connecteur à nettoyer ou changer
            caméra avant hs
            objectif fissuré
            son qui grésille
            n'entend rien en appel
            bouton volume cassé
            bouton silencieux bloqué
            face id non fonctionnel
            ecran fendu
            ecran hs
            lcd hs
            vitre pété
            vitre explosé
            ecran qui clignote
            écran décollé
            dalle hs
            dalle cassé
            ecran avec des traits
            moitié de l'ecran marche plus
            batterie qui tien pas
            batterie morte
            la batterie tient plus
            charge plus
            port de charge hs
            connecteur de charge abimé
            camera arriere cassé
            micro marche plus
            haut parleur grésille
            bouton power cassé
            vitre arriere eclaté
            chassis tordu
            lancien proprio a pas enlevé son compte
            compte de lancien propriétaire dessus
            il demande un compte
            demande identifiant apple
            bloqué sur hello
            il est bloque
            iphone bloque
            telephone verouiller
            jai perdu le mdp
            je me rapelle plus du mot de passe
            code inconnue
            impossible a déverrouiller
            il veut pas s'allumer
            veut plus s'allumer
            il ne sallume pas du tout
            refuse de s'allumer
            plus rien ne se passe
            mort
            il est mort
            ne reagit plus
            plus aucune réaction
            il a pris leau
            tombé ds l'eau
            il a prit l'eau
            a eu un contact avec l'eau
            prend plus le réseau
            reste bloquer sur le logo apple
            s'éteind tout seul
            se rallume tout seul
            il redemarre tout seul
            pas eu le temp de le tester
            jamais testé
            carte mère morte
            vendu pr piece
            pour les pieces
            pour réparateur
            à réparé
            telephone trouvé
            mdm dessus
            blacklister
            imei bloquer
            face id hs
            face id marche plus
            faceid marche pas
            pas de face id
            bloqué icloude
            bloké icloud
            blocké icloud
            bloquer icloud
            téléphone bloquer
            il est bloquer sur icloud
            icloud bloquer
            icloud pas suprimé
            icloud pas suprimer
            icloud pas enlever
            icloud encore desu
            je c plus le code
            jai oublier le code
            j'ai oublié mon mots de passe
            code oublier
            mot de passe oublier
            mdp oublié
            je me souviens plus du code
            j'ai plus le code
            jai plus le code
            on a plus le code
            je connais pas le code
            verouillé
            verrouiller par un code
            il est vérouillé
            s'allume plus
            sallume plus
            s'alume plus
            ne s'alume pas
            ne sallume pas
            il s'allume pu
            marche plus
            marche pu
            fonctionne plus
            ne fonctionne plu
            il fonctionne pas
            ne marche pas
            pour piece
            pour pièce
            pr pièces
            pour pieces
            a réparer ou pour pièces
            tomber dans l'eau
            il est tomber dans leau
            a pris l'eau
            oxidé
            oxydé
            non tester
            pas tester
            pas testé
            carte mere hs
            carte mère h.s
            ne charge plus
            ne charge pas
            redémarre tout seul
            redemare en boucle
            bloqué sur la pomme
            bloquer sur la pomme
            reste sur la pomme
            icloud activer
            compte icloud toujours actif
            téléphone voler
            trouver dans la rue
            ne capte plus
            capte pas
            pas de réseau
            lit pas la sim
            écran casser
            ecran casse
            écran cassée
            ecran fissurer
            ecran fisuré
            écrant cassé
            vitre casser
            vitre brisé
            vitre fissure
            écran peter
            écran pété
            écran éclaté
            écran niquer
            ecran h.s
            écran mort
            écran a changer
            écran à changé
            ecran noir
            tactile marche plus
            tactile fonctionne pas
            traits sur l'écran
            ligne verte sur l'écran
            tache noir sur l'écran
            vitre arriere casser
            dos casser
            face arrière brisé
            batterie a changer
            batterie fatiguer
            batterie hs
            camera casser
            appareil photo flou
            il ne marche plus du tout
            marche plus depuis hier
        """,
        "ordi": """
            la batterie ne charge plus
            refuse de démarrer
            plus aucun signe de vie
            s'allume mais ecran noir
            ventilo tourne mais rien a l'ecran
            ça bipe au démarrage
            dalle cassée
            ecran fissuré
            trait sur l'écran
            lignes sur l'écran
            tache sur la dalle
            charnière cassée
            charniere abimé
            clavier hs
            touche manquante
            il manque des touches
            quelques touches marchent pas
            clavier marche plus
            pave tactile hs
            batterie tient pas
            marche que sur secteur
            fonctionne uniquement branché
            sans batterie
            sans chargeur
            chargeur non fourni
            sans disque dur
            pas de ram
            sans ssd
            port usb hs
            wifi hs
            son hs
            webcam hs
            ventilateur bruyant
            verrouillé bios
            mdp bios inconnu
            compte microsoft bloqué
            pc d'entreprise verrouillé
            écran bleu
            freeze
            carte graphique morte
            artefacts à l'écran
            pris l'eau
            verre d'eau renversé
            pour pièces
            a réparer
            non testé
            port de charge cassé
            prise d'alimentation à ressouder
            batterie qui tient pas longtemps
            batterie tient plus qu'une heure
            ecran casse et il s'allume plus
            il demare pas
            demarre pas
            bloqué sur le logo
            se coupe tout seul
            s'eteint au bout de 10 min
            renversé du café dessus
            tombé dans l'eau
            mdp bios
            ne sallume plus
            ne s'alume plus
            sallume pas
            s'allume plus
            demarre plus
            démarre pu
            marche plus
            fonctionne plus
            pour piece
            pas tester
            non tester
            mot de passe bios inconnue
            s'éteint tout seule
            s'eteind tout seul
            ecran bleu
            carte mere hs
            surchaufe
            chauffe bcp
        """,
        "mem": """
            il en manque une
            ne marche que une sur deux
            erreurs memtest
            erreur au test
            pc ne démarre pas avec
            broche tordue
            pins abimés
            barette griller
            cassé
            fissuré
            hors usage
            pour bricoleur
            1 barrette sur 2 marche
            une barrette morte
            une ne marche pas
            fait planter le pc
            ecran bleu avec
            hs
            a tester
            pas sur quelle marche
            marche plus
            marche pas
            fonctionne plus
            ne marche pu
            pas tester
            non tester
            pour piece
            une barette hs
            une des deux marche pas
            marche plus depuis hier
        """,
        "dsk": """
            plus détecté
            non détecté par le bios
            secteurs réalloués
            erreurs smart
            lent et plante
            bloqué en lecture
            chiffré bitlocker
            connecteur sata cassé
            tombé par terre
            clique
            pas reconnu
            illisible
            fait du bruit
            plein d'erreurs
            secteur defectueux
            marche plus
            marche pas
            pas tester
            non tester
            pour piece
            secteurs defectueu
            disque hs
        """,
    }
    SAINS = {
        "tel": """
            compte déconnecté
            session apple fermée
            déco d'icloud
            réinitialisé d'usine
            bon réseau partout
            tous les appels passent
            jamais pris la pluie
            aucune condensation
            testé et vérifié
            aucun bug
            aucun lag
            jamais figé
            carte mère impeccable
            nappe neuve
            téléphone personnel, pas pro
            retour accepté
            facture fournie, imei lisible
            écran lumineux
            luminosité parfaite
            aucun éclat
            aucune fêlure
            verre intact
            dos comme neuf
            touch id ok
            flash ok
            zoom ok
            batterie reconnue d'origine
            santé batterie 91
            tient la journée
            on m'entend très bien
            facile à débloquer avec face id
            débloqué
            il faut le code postal pour l'envoi
            verre trempé posé
            protection en verre trempé offerte
            avec vitre trempée
            coque et verre trempé
            l'écran s'éteint après 30 secondes
            s'éteint et s'allume normalement
            pas volé, facture à l'appui
            ni volé ni perdu
            jamais volé
            pas une contrefaçon
            authentique, aucune contrefaçon
            wifi et bluetooth ok
            wifi fonctionne
            aucune erreur itunes
            plus de compte dessus
            pas de compte dessus
            sans compte dessus
            mon compte vinted a de bonnes évaluations
            iphone de ma fille, compte supprimé
            téléphone de mon frère
            compte icloud de ma fille supprimé
            réparation faite avec succès
            réparé avec succès
            jamais mal réparé
            vendu débloqué
            restauré, prêt à l'emploi
            réinitialisé sans code
            livré avec câble wifi
            se recharge constamment vite
            récupération en main propre possible
            aucune ligne verte
            aucun pixel mort
            tactile parfait
            écran sans rayure profonde
            coque offerte
            coque de protection neuve
            coque arrière intacte
            batterie dure 8h
            la batterie ne se vide pas vite
            batterie dure toute la journée
            charge uniquement avec câble d'origine recommandé
            port de charge nettoyé
            on entend bien en appel
            caméra arrière nickel
            arrière impeccable
            connecteur propre
            faux contact non
            écran sans trait ni tache
            aucun trait sur l'écran
            écran bien collé
            dalle oled d'origine parfaite
            lcd nickel
            le micro marche
            charge vite
            la batterie tient bien la charge
            camera nette
            chassis droit
            port de charge propre
            vitre intacte
            écran jamais fendu
            il charge pas mal vite
            bouton power ok
            haut parleur fort
            il marche pas de soucis
            marche pas de problème
            fonctionne pas de rayures sur le dos
            je demande un compte vérifié pour la vente
            demande sérieuse uniquement
            jamais eu de contact avec l'eau
            aucun contact avec l'eau
            ne prend pas de place
            il tient plus d'une journée
            la batterie tient plus longtemps
            batterie tient plus de 8 h
            l'ancien écran est fourni
            écran remplacé par l'ancien propriétaire
            le téléphone réagit vite
            il est débloqué
            il est bloqué sur aucun opérateur, tout marche
            facile à déverrouiller avec face id
            s'allume plus vite
            128 Go, écran mort mais tactile OK
            livré dans son étui
            vendu à réparer : écran cassé
            écran cassé à réparer
            ds sa boite d'origine
            le temps d'une semaine
            changement de mdp fait, compte supprimé
            mot de passe retiré
            capte bien partout
            iPhone reconnaît plus d'un visage
            il se recharge plus rapidement
            écran cassé mais marche très bien
            jamais bloqué
            débloquer tout opérateur
            débloqué tout opérateurs
            icloud supprimer
            icloud suprimé
            compte icloud enlever
            compte icloud retirer
            code retirer
            code enlevé
            jamais tomber dans l'eau
            tester et fonctionnel
            testé ok
            aucun compte dessus
            il marche nikel
            s'allume bien
            ne marche pas mal du tout
            plus de code
            il n'y a plus de compte
            réinitialiser
            remis a zero
            rien a signaler
            désimlocké
            dessimlocker
            vérouillage par code désactivé
            envoi rapide pour pas cher
            écran jamais casser
            aucune casse
            écran nickel
            écran changer récemment
            vitre arrière intacte
            écran cassé mais marche plus que bien
            fonctionne pas mal du tout
            il marche plus ou moins bien l'écran étant cassé
            Face ID marche, tout marche
            le téléphone marche très bien, vendu avec sa coque
            écran fissuré, le reste marche nickel
            il capte partout
            capte pas mal
            il n'est pas verrouillé
            je sais pas mentir, il est nickel
            iPhone 12 Pro Max 128 Go marche parfaitement
            64 Go marche super bien
            il ne marche pas avec un chargeur sans fil
            déblocké tout opérateur
            débloké
            dévérouillé
            pas d'oxidation
            sans oxidation
            jamais oxidé
            charge plus vite qu'avant
            il charge plus rapidement que mon ancien
            reconnaît plus de 5 empreintes
            répond plus vite
            sonne plus fort qu'avant
            le téléphone lit plus de formats
            vendu car je m'en sers plus
            fourni avec chargeur éclaté en deux parties
            contour de l'écran nickel
            tactile marche parfaitement
            le tactile fonctionne pas mal
        """,
        "ordi": """
            s'allume et démarre vite
            sans trait à l'écran
            charnières solides
            clavier complet, aucune touche manquante
            batterie tient 6h
            chargeur fourni
            avec ssd et ram
            wifi 6 rapide
            ventilateur silencieux
            ne rame pas
            aucun freeze
            réinitialisé, sans compte microsoft
            jamais pris l'eau
            testé et fonctionnel
            port de charge ok
            compte supprimé, pc débloqué
            pc portable bloqué à 60 hz
            portable solide, jamais bloqué
            pas volé, facture
            port de charge usb-c
            le pc tourne très bien
            dalle ips mate
            dalle 15.6 full hd
            écran lcd 14 pouces
            jamais tombé dans l'eau
            batterie tient plus de 5h
            mdp windows supprimé
            démarre en 10 secondes
            la batterie tient pas mal
            marche pas de soucis
            fonctionne pas de rayures
            il prend pas de place
            pc fait pour planter des arbres
            silencieux, ne fait pas de bruit
            s'allume et fonctionne tres bien
            tester ok
            aucun probleme
            marche nikel
            ne chauffe pas
            marche plus vite qu'avant
            il marche plus vite depuis le SSD
            il fonctionne pas mal du tout
            démarre plus vite avec le ssd
            tourne nickel
            il marche pas mal pour son âge
            charge plus rapidement
        """,
        "mem": """
            aucune erreur memtest
            pins propres
            testé sur mon pc, démarre bien
            jamais cassé
            ne marche que en ddr4
            0 erreur au test memtest
            2 barrettes sur 4 emplacements
            1 barrette sur les 2 vendue
            je vends une barrette sur deux
            ne fait pas planter
            testé sur pc gamer
            kit de 2 marche en dual channel
            tester ok
            marche nikel
            fonctionne tres bien
            marche plus vite que la 2666
            fonctionne plus rapidement en XMP
            fonctionne pas mal en overclock
        """,
        "dsk": """
            bien détecté
            santé 100%
            aucun secteur réalloué
            rapide et silencieux
            formaté, bitlocker désactivé
            0 erreur au test
            ne plante jamais
            jamais tombé par terre
            vendu car mon pc est mort
            ne fait aucun bruit
            silencieux
            aucune erreur
            0 erreur
            pas d'erreurs smart
            fait du bon travail
            disque pas mort du tout
            tester ok
            marche nikel
            marche plus vite qu'un sata
            fonctionne plus vite
        """,
    }

    def test_defaut_vu(self):
        for famille, texte in phrases(self.MAUVAIS):
            with self.subTest(famille=famille, texte=texte):
                self.assertTrue(LECTEURS[famille]("iPhone 12 " * (famille == "tel") + texte))

    def test_annonce_saine_gardee(self):
        for famille, texte in phrases(self.SAINS):
            with self.subTest(famille=famille, texte=texte):
                d = analyse.diagnostiquer("iPhone 12 " + texte) if famille == "tel" else None
                self.assertEqual(d.risques + d.bloque + d.arnaques if d else LECTEURS[famille](texte), [])

    def test_phrase_non_comprise(self):
        """Une phrase inquiétante que le bot ne comprend pas est recopiée, même à côté d'une panne connue."""
        def a_lire(texte):
            return [n for n in analyse.diagnostiquer(texte).notes if n.startswith("À lire toi-même")]
        self.assertEqual(a_lire("iPhone 12 écran cassé. Il fait un truc bizarre quand on appelle"), ["À lire toi-même : « il fait un truc bizarre quand on appelle »"])
        self.assertEqual(len(a_lire("Souci au niveau du zoom. Problème de flash. Anomalie sur le vibreur")), 2)
        self.assertEqual(a_lire("Souci bizarre [ici](https://piege.test/x) @everyone **urgent**"), ["À lire toi-même : « souci bizarre ici »"])  # ni lien ni mention
        for sain in ("iPhone 12 écran cassé, aucun problème sinon", "Écran fissuré. Pas de souci de batterie. Jamais réparé", "Vitre cassée. Tout le reste fonctionne", "Aucun défaut, facture fournie"):
            with self.subTest(sain=sain):
                self.assertEqual(a_lire(sain), [])

    def test_ne_deja_la(self):
        """Le « ne » oublié est remis, jamais doublé."""
        for avant, apres in (("le micro marche plus", "le micro ne marche plus"), ("mon pc ne les reconnaît pas", None), ("ne se charge plus", None), ("n'y marche pas", None), ("marche plus vite", "marche davantage vite")):
            self.assertEqual(analyse.normaliser(avant), apres or avant)

    def test_prix_sans_symbole(self):
        """« 120e » et « prix 150 » sont proposés, jamais tenus pour certains."""
        for texte, prix in (("iPhone 12 128go\n120e", 120), ("iPhone 12 pro prix 150", 150), ("prix : 95\niPhone 12", 95), ("iPhone 12\nport 5e\n80e ferme", 80)):
            with self.subTest(texte=texte):
                self.assertEqual(crm_lecture.lire_prix(texte), (prix, False))
        for texte in ("iPhone SE 2e génération", "iPhone 12 128 Go", "réparation 45e", "iPhone 12 prix 128 Go", "12e main"):
            with self.subTest(texte=texte):
                self.assertEqual(crm_lecture.lire_prix(texte), (None, False))
        self.assertEqual(crm_lecture.lire_prix("iPhone 12 120e\n80 €"), (80, True))

    def test_texte_enorme(self):
        """Les corrections d'orthographe restent rapides sur un texte absurde."""
        debut = time.time()
        for mot in ("écran est ", "bloké ", "marche plu ", "s ' al", "code a été "):
            analyse.normaliser(mot * 5000)
        self.assertLess(time.time() - debut, 3)


if __name__ == "__main__":
    unittest.main()
