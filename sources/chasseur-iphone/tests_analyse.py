"""Vérifie que le tri des annonces comprend bien les cas courants.  Lancer : python tests_analyse.py"""
import unittest

from analyse import annonce_achat, ecran_non_original, reserve_pour, titre_reserve, diagnostiquer, faux_prix, pas_un_telephone, trouver_modele, trouver_stockage


def cles(texte):
    d = diagnostiquer(texte)
    return {c for c, _ in d.reparations}, set(d.risques)


class TestModele(unittest.TestCase):
    def test_titres(self):
        self.assertEqual(trouver_modele("iPhone 13 128Go bleu", "iPhone 13"), "iPhone 13")
        self.assertEqual(trouver_modele("Iphone13pro 256", ""), "iPhone 13 Pro")
        self.assertEqual(trouver_modele("iphone 13 pro max", "iPhone 13 Pro"), "iPhone 13 Pro Max")
        self.assertEqual(trouver_modele("iphone 13 mini", "iPhone 13"), "iPhone 13 mini")
        self.assertEqual(trouver_modele("iPhone", "iPhone 13 Pro"), "iPhone 13 Pro")
        self.assertEqual(trouver_modele("iPhone 13", "iPhone 13 Pro Max"), "iPhone 13 Pro Max")
        self.assertEqual(trouver_modele("iPhone 30 Pro 128Go", "iPhone 13 Pro"), "iPhone 13 Pro")
        self.assertEqual(trouver_modele("iPhone 15 Plus Noir", "iPhone 13"), "iPhone 15 Plus")

    def test_stockage(self):
        self.assertEqual(trouver_stockage("iPhone 13 128Go"), 128)
        self.assertEqual(trouver_stockage("iphone 12 64 gb"), 64)
        self.assertEqual(trouver_stockage("13 pro 1 To"), 1024)
        self.assertIsNone(trouver_stockage("iPhone 13 bleu"))


class TestPannes(unittest.TestCase):
    def test_ecran(self):
        self.assertIn("ecran", cles("Écran cassé mais tout fonctionne")[0])
        self.assertIn("ecran", cles("petite fissure sur l'écran en bas")[0])
        self.assertIn("ecran", cles("vitre avant fissurée")[0])
        self.assertIn("ecran", cles("display kaputt")[0])

    def test_ecran_nie(self):
        self.assertNotIn("ecran", cles("écran jamais cassé, toujours avec protection")[0])
        self.assertNotIn("ecran", cles("aucune fissure sur l'écran")[0])
        self.assertNotIn("ecran", cles("écran sans fissure ni rayure")[0])
        self.assertNotIn("ecran", cles("écran parfait, coque cassée offerte")[0])

    def test_dos(self):
        r = cles("Dos fissuré, écran nickel")[0]
        self.assertIn("dos", r)
        self.assertNotIn("ecran", r)
        self.assertNotIn("ecran", cles("vitre arrière cassée")[0])

    def test_batterie(self):
        self.assertIn("batterie", cles("Batterie 78%")[0])
        self.assertIn("batterie", cles("état de batterie : 79 %")[0])
        self.assertIn("batterie", cles("iPhone 13 - 80% état de batterie")[0])
        self.assertNotIn("batterie", cles("batterie 91%")[0])
        self.assertIn("batterie", cles("batterie à changer")[0])
        self.assertEqual(diagnostiquer("capacité maximale 76 %").batterie_pourcent, 76)


class TestRisques(unittest.TestCase):
    def test_icloud(self):
        self.assertIn("iCloud / compte bloqué", cles("bloqué icloud, vendu pour pièces")[1])
        self.assertIn("iCloud / compte bloqué", cles("compte apple encore dessus")[1])
        self.assertFalse(cles("iCloud déconnecté, débloqué tout opérateur")[1])
        self.assertFalse(cles("pas de compte icloud connecté")[1])
        self.assertFalse(cles("débloqué icloud")[1])

    def test_face_id(self):
        self.assertIn("Face ID HS", cles("Face ID ne fonctionne pas")[1])
        self.assertIn("Face ID HS", cles("sans face id")[1])
        self.assertFalse(cles("Face ID fonctionne parfaitement, écran cassé")[1])

    def test_autres(self):
        self.assertIn("Ne s'allume pas", cles("il ne s'allume plus")[1])
        self.assertIn("Dégât des eaux", cles("tombé dans l'eau")[1])
        self.assertFalse(cles("jamais tombé dans l'eau, jamais oxydé")[1])
        self.assertIn("Vendu pour pièces", cles("iPhone 13 (Vendu pour pièces ou réparation)")[1])
        self.assertIn("Bloqué opérateur", cles("bloqué orange")[1])
        self.assertFalse(cles("débloqué tout opérateur")[1])

    def test_pas_un_telephone(self):
        self.assertTrue(pas_un_telephone("Scatola confezione iPhone 13 Pro bianco"))
        self.assertTrue(pas_un_telephone("Châssis iphon 13"))
        self.assertTrue(pas_un_telephone("Écran officiel Apple iPhone 13 Pro"))
        self.assertTrue(pas_un_telephone("Coque iPhone 13 cuir"))
        self.assertTrue(pas_un_telephone("iPhone 13 Pro", "Je vends la boîte vide de mon iPhone"))
        self.assertFalse(pas_un_telephone("Écran cassé iPhone 13 128Go"))
        self.assertFalse(pas_un_telephone("iPhone 13 avec boîte et coque"))
        self.assertFalse(pas_un_telephone("iPhone 13", "vendu avec sa boîte d'origine"))

    def test_arnaques(self):
        def arn(t):
            return diagnostiquer(t).arnaques
        self.assertTrue(arn("Paiement par virement ou PayPal"))
        self.assertTrue(arn("Envoi rapide, paiement lydia"))
        self.assertTrue(arn("Contactez-moi sur WhatsApp"))
        self.assertTrue(arn("Mon numéro : 06 12 34 56 78"))
        self.assertTrue(arn("contactez moi par sms"))
        self.assertTrue(arn("Paiement hors Vinted préféré"))
        # le vendeur refuse les paiements hors Vinted : c'est bon signe, pas une arnaque
        self.assertFalse(arn("Pas de PayPal, pas de virement, paiement uniquement via Vinted"))
        self.assertFalse(arn("Écrivez-moi en privé pour plus de photos"))
        self.assertFalse(arn("Installé à neuf, son excellent, remise en main propre possible"))

    def test_autres_pannes(self):
        self.assertEqual(cles("vitre caméra cassée sinon nickel")[0], {"vitre_camera"})
        self.assertEqual(cles("caméra arrière HS")[0], {"camera"})
        self.assertEqual(cles("haut parleur qui grésille")[0], {"haut_parleur"})
        self.assertEqual(cles("micro hs")[0], {"micro"})
        self.assertEqual(cles("bouton volume cassé")[0], {"boutons"})
        self.assertIn("ecran", cles("écran qui clignote")[0])
        self.assertIn("ecran", cles("le tactile ne répond plus")[0])
        self.assertFalse(cles("son excellent, boutons parfaits, micro nickel")[0])

    def test_vraies_annonces_ratees(self):
        # « fonctionne sauf le Face ID », « batterie a réparé », « le derrière le changer », « changer l'écran »
        r, k = cles("iPhone 12\nTéléphone qui fonctionne sauf le Face ID batterie a réparé et le derrière "
                    "le changer l’écran")
        self.assertEqual(r, {"ecran", "dos", "batterie"})
        self.assertIn("Face ID HS", k)
        # annonce espagnole : ne marche pas, pour pièces
        r, k = cles("Iphone 13\niPhone 13 – 128 GB – Para piezas o reparación. El móvil no funciona. "
                    "Estado: no funcional.")
        self.assertIn("Vendu pour pièces", k)
        self.assertIn("Ne fonctionne pas (panne non précisée)", k)

    def test_sauf_et_a_changer(self):
        self.assertEqual(cles("tout fonctionne sauf la caméra arrière")[0], {"camera"})
        self.assertEqual(cles("caméra arrière à changer")[0], {"camera"})
        self.assertEqual(cles("écran à changer, le reste fonctionne parfaitement")[0], {"ecran"})
        self.assertEqual(cles("fonctionne sauf la charge")[0], {"connecteur_charge"})
        self.assertFalse(cles("Pas besoin de changer le dos, il est nickel")[0])
        self.assertFalse(cles("Aucun problème sauf l'écran un peu rayé")[0])
        self.assertFalse(cles("jamais été en panne, batterie changée récemment (100%)")[0])
        # téléphone qui ne marche pas + panne précise : pas un risque, juste une note
        r, k = cles("Téléphone ne fonctionne plus, écran noir")
        self.assertEqual(r, {"ecran"})
        self.assertFalse(k)
        self.assertIn("Ne fonctionne pas (panne non précisée)", cles("iPhone 13 vendu pour réparation")[1])

    def test_batterie_autres_langues(self):
        for t in ("Akkukapazität nur noch bei 35 - muss ausgetauscht werden", "Akku ist schwach", "battery needs to be replaced",
                  "hay que cambiar la batería", "batteria da sostituire", "batterij moet vervangen worden"):
            self.assertIn("batterie", cles(t)[0], t)
        for t in ("Akku wurde ausgetauscht", "Akku 91 %", "battery was replaced last month", "batería cambiada, 100%",
                  "batteria sostituita", "batterij vervangen"):
            self.assertNotIn("batterie", cles(t)[0], t)

    def test_service_de_reparation(self):
        from analyse import pas_un_telephone
        for t, d in (("Leer bien Cambio de cualquier pantalla", "iPhone y Android. Los precios dependerán del tipo de móvil"), ("Réparation d'iPhone toutes marques", ""),
                     ("iPhone 13", "Je répare vos téléphones, prix selon le modèle"), ("Riparazione iPhone", "")):
            self.assertTrue(pas_un_telephone(t, d), t)
        for t, d in (("iPhone 13 à réparer", "écran cassé, prévoir remplacement de l'écran"), ("iPhone 12 écran cassé", "réparation à prévoir"),
                     ("iPhone 14 Pro", "écran remplacé, facture de réparation fournie"), ("iPhone 11 pour réparation", "")):
            self.assertFalse(pas_un_telephone(t, d), t)

    def test_pour_pieces_nuance(self):
        # panne claire et réparable : on garde, avec une note
        for t in ("iPhone 13 vendu pour pièces, écran cassé, tout le reste fonctionne",
                  "iPhone 12 for parts, screen is cracked", "Pour pièces : vitre arrière cassée"):
            d = diagnostiquer(t)
            self.assertFalse(d.risques, t)
            self.assertTrue(any("pour pièces" in n for n in d.notes), t)
        # sans explication, batterie seule, ou autre problème grave : toujours écarté
        for t in ("iPhone 13 vendu pour pièces", "iphone 13 pour piece", "vendu en pièce", "pour pièces, batterie 76 %", "pour pièces, écran cassé, bloqué iCloud",
                  "pour pièces, écran cassé, ne s'allume plus", "pour pièces, écran cassé, tombé dans l'eau"):
            self.assertTrue(diagnostiquer(t).risques, t)

    def test_casse_avant_arriere(self):
        """iPhone 11 à 40 € annoncé à 49 € de marge alors que l'écran et le dos sont explosés."""
        for x in ("Vends iphone 11 cassé à l’avant et à l’arriére. Téléphone réinitialisé", "cassé des deux côtés", "fissuré de partout"):
            self.assertEqual(cles(x)[0], {"ecran", "dos"}, x)
        self.assertEqual(cles("cassé à l'arrière")[0], {"dos"})
        self.assertEqual(cles("fissuré à l'avant")[0], {"ecran"})
        self.assertFalse(cles("jamais cassé, ni à l'avant ni à l'arrière")[0])

    def test_batterie_pourcent_autres_langues(self):
        for t, n in (("Tiene un 77 % de salud de batería y presenta signos de desgaste", 77), ("batteria con 76% di vita", 76),
                     ("88% battery health", 88), ("85 % di batteria", 85), ("Batería al 91%", 91)):
            self.assertEqual(diagnostiquer(t).batterie_pourcent, n, t)

    def test_annonce_italienne_bloquee_operateur(self):
        """iPhone 13 Pro Max à 150 € passé en « PÉPITE » alors qu'il est bloqué opérateur, pour pièces, dos fissuré."""
        r, k = cles("batteria con 76% di vita Blocco gestore dai Stati uniti TIM MOBILE Funziona tutto perfettamente "
                    "Si vende x pezzi o donatore di ricambi Ha anche il vetro posteriore crepato")
        self.assertEqual(r, {"batterie", "dos"})
        self.assertLessEqual({"Bloqué opérateur", "Vendu pour pièces"}, k)
        for t in ("bloqueo de operador", "SIM bloccata", "locked to T-Mobile", "blocage opérateur"):
            self.assertIn("Bloqué opérateur", cles(t)[1], t)
        for t in ("senza blocco gestore", "sin bloqueo de operador", "aucun blocage opérateur", "libero da operatore"):
            self.assertNotIn("Bloqué opérateur", cles(t)[1], t)
        for t in ("tapa trasera rota", "Rückseite gesprungen", "back glass is cracked", "achterkant gebarsten"):
            self.assertIn("dos", cles(t)[0], t)
        for t in ("vetro posteriore perfetto", "Rückseite ohne Risse", "back glass not cracked", "Deutliche Gebrauchsspuren an Rückseite"):
            self.assertNotIn("dos", cles(t)[0], t)

    def test_pieces_manquantes(self):
        for t in ("iPhone 13 senza display e scheda madre vendo tutto intero 50€", "iPhone 12 sans écran", "iPhone 13 sans carte mère", "iPhone ohne Display", "missing screen", "sin placa base"):
            self.assertTrue(any(r.startswith("Pièces manquantes") for r in cles(t)[1]), t)
        for t in ("vendu sans écran de protection", "sans rayure sur l'écran", "écran sans fissure", "ohne Kratzer am Display", "without scratches on screen", "il manque juste la boîte"):
            self.assertFalse(any(r.startswith("Pièces manquantes") for r in cles(t)[1]), t)

    def test_titre_reserve(self):
        for t in ("iPhone 13 leggi descrizione", "iPhone 13 reconditionné (bien lire la description)", "iPhone 12 READ DESCRIPTION", "iPhone 14 Beschreibung lesen", "iPhone 13 voir description"):
            self.assertTrue(titre_reserve(t), t)
        for t in ("iPhone 13 128 Go", "Samsung DDR5 16GB", "iPhone 14 Plus très bon état"):
            self.assertFalse(titre_reserve(t), t)

    def test_neerlandais(self):
        """iPhone 12 Pro à 110 € : « Alleen achterkant is stuk » lu comme « aucune réparation »."""
        self.assertIn("dos", cles("Prima staat. Doet het nog goed. Alleen achterkant is stuk. + hoesje")[0])
        self.assertIn("ecran", cles("iPhone 13, scherm is stuk")[0])
        self.assertFalse(cles("iPhone 13, prima staat, geen krassen op achterkant, scherm niet stuk")[0])

    def test_a_reparer_en_italien(self):
        """iPhone 13 à 65 € : écran et boutons à changer, seule la batterie avait été comprise."""
        self.assertEqual(cles("iPhone 13 da cambiare solo lo schermo e i pulsanti del volume batteria al 79% e 128 gb")[0], {"ecran", "boutons", "batterie"})
        self.assertFalse(cles("iPhone 13 schermo perfetto, pulsanti ok, batteria 90%")[0])

    def test_pour_pieces_en_italien(self):
        self.assertIn("Vendu pour pièces", cles("iPhone 13 por piezas")[1])
        self.assertIn("Vendu pour pièces", cles("Vendo iPhone 13 come parti di ricambio o per chi vuole provare a ripararlo prezzo trattabile")[1])
        self.assertIn("dos", cles("Op een paar barsten na op de achterkant nog in perfecte staat")[0])

    def test_portugais(self):
        """iPhone 13 à 100 € : ligne blanche sur l'écran et micro en panne, pas compris."""
        r, _ = cles("Vendo iPhone 13 de 128GB, em excelente estado a nível estético, sem danos na estrutura. No entanto, o display apresenta uma linha branca visível, "
                    "embora o vidro esteja intacto. O microfone apresenta alguma anomalia, uma vez que a minha voz nem sempre é transmitida")
        self.assertLessEqual({"ecran", "micro"}, r)
        self.assertNotIn("ecran", cles("iPhone 13 em bom estado, sem riscos no ecrã, ecrã sem linhas")[0])
        self.assertTrue(titre_reserve("iPhone 13 128gb (ler descrição)"))
        k = cles("iPhone 13 azul 128gb, marcas de uso aparentes, Face ID não funciona, travando muito")[1]
        self.assertLessEqual({"Face ID HS", "Se bloque ou redémarre tout seul"}, k)
        self.assertFalse(cles("iPhone 13 128 Go, Face ID ok, tout fonctionne, ne se bloque pas")[1])

    def test_annonce_achat(self):
        for t in ("je cherche iphone 14 pro 15 est 16", "Cherche iPhone 13 HS", "Bonjour, je recherche un iPhone 12", "CERCO iPhone 14", "Suche iPhone 13", "Looking for iPhone 13 Pro", "Busco iPhone 12"):
            self.assertTrue(annonce_achat(t), t)
            self.assertTrue(pas_un_telephone(t), t)
        self.assertTrue(annonce_achat("iPhone 14 Pro", "Je cherche iPhone"))
        for t in ("iPhone 14 Pro 128 Go", "Je vends mon iPhone car je cherche un Android", "iPhone 13 acheté neuf en 2022", "Je cherche à vendre mon iPhone 13", "iPhone 12, très recherché"):
            self.assertFalse(annonce_achat(t), t)

    def test_telephone_mort_toutes_langues(self):
        """iPhone 12 mini mort à 40 € : « Deixou de carregar e não ligou mais » annoncé « PÉPITE · Bon état »."""
        d = diagnostiquer("IPhone 12 mini 128gb peças ou reparação\n\nDeixou de carregar e não ligou mais")
        self.assertIn("Ne s'allume pas", d.risques); self.assertIn("Vendu pour pièces", d.risques)
        self.assertIn("connecteur_charge", [r[0] for r in d.reparations])
        for t in ("não liga", "nao liga", "Não carrega nem liga", "deixou de ligar", "já não liga", "sem riscos mas não liga", "no carga y no enciende", "non si carica e non si accende",
                  "lädt nicht und geht nicht an", "laadt niet op en gaat niet aan", "doesn't charge or turn on", "won't power on", "nie włącza się", "nu porneste", "startar inte", "Tænder ikke"):
            self.assertIn("Ne s'allume pas", diagnostiquer(t).risques, t)
        for t in ("peças ou reparação", "para peças", "para reparação", "na części"):
            self.assertIn("Vendu pour pièces", diagnostiquer(t).risques, t)
        for t in ("avariado", "não funciona", "nie działa", "com defeito"):
            self.assertTrue(diagnostiquer(t).risques, t)
        for t, cle in (("não carrega", "connecteur_charge"), ("no carga", "connecteur_charge"), ("lädt nicht", "connecteur_charge"), ("traseira partida", "dos"), ("bateria viciada", "batterie"), ("ecrã partido", "ecran")):
            self.assertIn(cle, [r[0] for r in diagnostiquer(t).reparations], t)
        for t in ("Liga e carrega bem, sem riscos", "peças originais, tudo a funcionar", "sem cargador, no cargador incluido", "não tem problemas, funciona bem", "Não ligar para regatear",
                  "nunca reparado, ecrã sem riscos", "turns on and charges fine", "si accende e si carica bene", "geht an und lädt normal"):
            d = diagnostiquer(t); self.assertFalse(d.risques or d.reparations, (t, d.risques, d.reparations))

    def test_liste_de_choses_a_changer(self):
        """iPhone 14 Pro à 160 €, « Da sostituire batteria e vetro posteriore » : 140 € de marge annoncés sans aucune réparation."""
        for t in ("Da sostituire batteria e vetro posteriore display funzionante solo un po' graffiato", "hay que cambiar la batería y la tapa trasera",
                  "Akku und Rückseite müssen getauscht werden", "needs new battery and back glass", "batterij en achterkant moeten vervangen worden", "à changer : batterie et vitre arrière"):
            self.assertEqual({r[0] for r in diagnostiquer(t).reparations}, {"batterie", "dos"}, t)
        self.assertEqual([r[0] for r in diagnostiquer("da cambiare vetro dietro").reparations], ["dos"])
        for t in ("écran à changer batterie neuve", "display da sostituire, batteria nuova", "écran à changer, dos nickel", "display da sostituire batteria 90%"):
            self.assertEqual([r[0] for r in diagnostiquer(t).reparations], ["ecran"], t)

    def test_devant_et_derriere_casses(self):
        """iPhone 12 à 50 €, « Scherm en achterscherm is defect » : 68 € de marge annoncés sans aucune réparation."""
        for t in ("Iphone 12 defect\nScherm en achterscherm is defect", "screen and back are broken", "schermo e retro rotti", "pantalla y tapa trasera rotas",
                  "scherm en achterkant gebarsten", "Bildschirm und Rückseite defekt", "écran et vitre arrière cassés"):
            self.assertLessEqual({"ecran", "dos"}, {r[0] for r in diagnostiquer(t).reparations}, t)
        self.assertEqual([r[0] for r in diagnostiquer("scherm is defect").reparations], ["ecran"])
        self.assertTrue(diagnostiquer("Iphone 12 defect").risques)
        for t in ("scherm en achterkant niet kapot", "iPhone 12 zonder defect", "Screen and back are perfect", "scherm en achterkant in perfecte staat"):
            d = diagnostiquer(t); self.assertFalse(d.risques or d.reparations, t)

    def test_a_change_mal_ecrit(self):
        """iPhone 12 à 55 € : « la batterie est à changé impérativement » n'était pas comptée."""
        cles = lambda t: [r[0] for r in diagnostiquer(t).reparations]
        self.assertIn("batterie", cles("la batterie est à changé impérativement !"))
        self.assertIn("ecran", cles("écran à remplacé"))
        self.assertNotIn("batterie", cles("La batterie a été changée"))

    def test_negation_ne_deborde_pas(self):
        """iPhone 13 Pro mort à 130 €, dos éclaté : le « pas » de « pas bloqué iCloud » cachait « ne s'allume plus »."""
        self.assertIn("Ne s'allume pas", diagnostiquer("Il ne charge plus et pas bloqué iCloud et ne s’allume plus").risques)
        self.assertIn("Ne s'allume pas", diagnostiquer("not locked and doesn't turn on").risques)
        self.assertEqual(diagnostiquer("jamais tombé dans l'eau, pas de rayure, s'allume bien").risques, [])

    def test_annonce_reservee_a_quelqu_un(self):
        for t in ("Reserver pour Danind Vends barrette", "Réservé à Julie", "RÉSERVÉ iPhone 12", "reserved for Tom", "riservato a Marco", "reservado para Ana", "reserviert für Max"):
            self.assertTrue(reserve_pour(t), t)
        for t in ("Je ne réserve pas", "réservé aux bricoleurs", "réservé à un connaisseur", "Pas de réservation", "All rights reserved", "iPhone 12, je peux réserver"):
            self.assertFalse(reserve_pour(t), t)

    def test_ecran_non_original(self):
        for t in ("Unica pecca display non originale ma perfettamente funzionante", "écran compatible posé récemment", "l'écran n'est pas d'origine", "screen is not original", "non-original screen"):
            self.assertTrue(ecran_non_original(t), t)
        for t in ("écran d'origine, jamais changé", "display originale Apple", "écran nickel, batterie non d'origine", "coque compatible MagSafe, écran parfait"):
            self.assertFalse(ecran_non_original(t), t)

    def test_hors_vinted_autres_langues(self):
        for t in ("PC Gaming nuevo (No Vinted)", "pago fuera de Vinted", "vendo fuori Vinted", "payment outside Vinted", "Zahlung außerhalb von Vinted"):
            self.assertTrue(diagnostiquer(t).arnaques, t)
        for t in ("Vente sur Vinted uniquement", "spedizione con Vinted", "envío por Vinted", "no problem, Vinted shipping"):
            self.assertFalse(diagnostiquer(t).arnaques, t)

    def test_arnaque_a_la_photo(self):
        for t in ("Prix négociable dans la limite du raisonnable. attention je vends des photos", "vendo foto del telefono", "verkaufe nur Bilder", "Armazenamento: SSD NVMe 1 TB Apenas a fotografia do computador para venda Teclado RGB", "Attention, seule la photo est à vendre", "vente de la photo uniquement",
                  "only the picture is for sale", "se vende solo la foto", "nur das Foto wird verkauft", "je vends une photo de l'iphone"):
            self.assertTrue(diagnostiquer(t).arnaques, t)
        for t in ("Vendu comme sur la photo", "La photo est réelle, téléphone en vente", "juste une photo floue désolé, il est en parfait état", "plus de photos sur demande, vente rapide", "I can send only one more picture",
                  "Je vends mon iPhone, photos sur demande", "Vends iPhone 13, photos réelles du téléphone", "vendo iphone, foto reali"):
            self.assertFalse(diagnostiquer(t).arnaques, t)

    def test_faux_prix(self):
        for t in ("PREZZO INDICATIVO NON COMPRARE!!!!!! NO OFFERTE PERDITEMPO", "Prix indicatif, faire offre", "Ne pas acheter directement, faites une offre",
                  "N'achetez pas avant de me parler", "do not buy, price is not real", "no comprar, precio orientativo", "Bitte nicht kaufen",
                  "SE CI ACCORDIAMO SULLA CIFRA CAMBIO ANNUNCIO", "Prix à discuter, je change le prix après"):
            self.assertTrue(faux_prix(t), t)
        for t in ("Je vends car je n'ai pas acheté le bon modèle", "Prix négociable, faire offre", "Prezzo trattabile", "je vends pour en acheter un autre",
                  "Don't buy if you want a new one", "Achetez en confiance", "acheté neuf il y a 2 ans", "nicht gekauft bei Apple", "à ne pas rater",
                  "vendo per cambio telefono", "je change de téléphone"):
            self.assertFalse(faux_prix(t), t)

    def test_ecran_est_a_changer(self):
        for t in ("l'écran est à changer", "écran à remplacer", "aucun visuel mais le téléphone vibre", "plus d'affichage"):
            self.assertIn("ecran", cles(t)[0], t)
        for t in ("écran changé récemment", "l'écran a été remplacé chez Apple", "écran réparé, tout marche", "écran nickel"):
            self.assertNotIn("ecran", cles(t)[0], t)

    def test_fissure_autour_camera(self):
        """iPhone 14 Pro à 200 € : fissure autour de l'objectif, pas comptée."""
        self.assertIn("vitre_camera", cles("Fissure sur le verre autour de l’objectif de la caméra arrière (voir photo). Écran fonctionnel.")[0])
        self.assertNotIn("vitre_camera", cles("Aucune fissure autour de la caméra, téléphone nickel")[0])

    def test_vitre_avant_mal_ecrite(self):
        """iPhone 14 à 150 € : « Vitre A lavant en haut léger casser » lu comme « aucune réparation »."""
        t = ("Bonjour je vend un iPhone 14 128 gegas \nVitre A lavant en haut léger casser \nIl a reçu un bigne en haut au dessus "
             "\nFonctionnement impeccable")
        self.assertIn("ecran", cles(t)[0])
        self.assertEqual(trouver_stockage(t), 128)
        for t in ("Vitre avant légèrement fissurée en haut à gauche", "vitre à l'avant un peu cassée"):
            self.assertIn("ecran", cles(t)[0], t)
        for t in ("Vitre avant jamais cassée", "vitre avant nickel, vitre arrière cassée", "vitre arrière un peu en bas à gauche cassée"):
            self.assertNotIn("ecran", cles(t)[0], t)

    def test_dos_casse_en_allemand(self):
        """iPhone 13 Pro à 130 € : « Hat hinten ein Riss » lu comme « aucune réparation »."""
        for t in ("Hat hinten ein Riss, und sonst alles top hat 89% Akku Kapazität", "hinten gesprungen", "Riss hinten",
                  "Ein kleiner Riss auf der Rückseite", "Glas ist hinten kaputt",
                  "Rückseite weist einen Bruch im Glas auf", "Trotz des Schadens an der Rückseite", "Rückseite ist beschädigt"):
            self.assertIn("dos", cles(t)[0], t)
        for t in ("hinten keine Risse", "hinten ohne Kratzer", "Keine Risse vorne und hinten", "vorne und hinten top",
                  "Display gesprungen, hinten alles gut", "Rückseite unbeschädigt", "Rückseite ohne Schäden",
                  "keine Schäden an der Rückseite"):
            self.assertNotIn("dos", cles(t)[0], t)

    def test_telephones_bloques(self):
        bloques = [
            # l'iPhone 11 à 40 € passé en « Bon état »
            "Works fully  Forgot my password  And i dont use the iCloud anymore  And forgot that to  64gb",
            "iPhone 11 bloqué icloud", "iPhone 11 iCloud bloqué", "iPhone 11 bloqué", "iphone 11 bloquer",
            "Le téléphone est bloqué iCloud (verrouillage d'activation)", "Il ne marche pas car bloqué iCloud",
            "Je ne possède plus le mot de passe du compte iCloud", "j'ai oublié le code de déverrouillage",
            "code oublié", "je connais plus le code", "Je ne me rappelle plus du mot de passe",
            "je n'ai plus accès au compte iCloud", "iPhone verrouillé par un code", "iPhone 12 indisponible, à restaurer".replace("12 ", ""),
            "Mot de passe perdu", "iCloud bypassed so sim doesn't work", "Activation locked", "iPhone 11 is locked",
            "password locked", "I don't remember the passcode", "Passwort vergessen", "iPhone gesperrt",
            "El móvil está bloqueado con iCloud", "he olvidado la contraseña", "no recuerdo el código",
            "ho dimenticato la password", "wachtwoord vergeten", "iPhone d'entreprise avec MDM"]
        for t in bloques:
            self.assertTrue(diagnostiquer(t).bloque, t)
        propres = [
            "iPhone 12 débloqué tout opérateur", "iCloud débloqué", "non bloqué iCloud", "iPhone non bloqué",
            "Aucun blocage iCloud", "pas de compte iCloud", "iCloud déconnecté, réinitialisé",
            "Ohne SIM-Lock, komplett zurückgesetzt, keine iCloud-Sperre", "aus iCloud abgemeldet",
            "no SIM lock. The phone is reset and signed out of iCloud before shipping",
            "SIM-Lock Free / Unlocked", "Fully unlocked (no SIM restrictions)", "no activation lock", "sans code ni iCloud",
            "pas de code", "libre de iCloud, desbloqueado", "iPhone jamais bloqué", "bouton de verrouillage comme neuf",
            "verrouillage d'activation désactivé", "je vous donne le code à la réception", "No MDM", "il n'est pas bloqué",
            "Vendu sans mot de passe", "J'ai oublié de préciser que la boîte est incluse"]
        for t in propres:
            self.assertFalse(diagnostiquer(t).bloque, (t, diagnostiquer(t).bloque))
            self.assertNotIn("Bloqué opérateur", diagnostiquer(t).risques, t)
        for t in ("iPhone 13 bloqué SFR", "SIM locked to O2", "simlocké Orange", "network locked"):
            self.assertIn("Bloqué opérateur", diagnostiquer(t).risques, t)

    def test_annonce_propre(self):
        r, k = cles("iPhone 13 128Go très bon état, batterie 89%, Face ID OK, aucune rayure")
        self.assertFalse(r)
        self.assertFalse(k)



class TestPieces(unittest.TestCase):
    """Lecture des pages iFixit (sans réseau : bouts de page recopiés)."""

    def test_fiches_du_modele(self):
        import pieces
        page = " ".join(f'href="/fr-fr/products/{h}"' for h in (
            "iphone-13-screen", "iphone-13-display-assembly-adhesive", "grip-glass-ultra-iphone-13-screen-protector",
            "iphone-13-battery", "iphone-13-battery-adhesive-strips", "iphone-13-13-mini-rear-camera",
            "iphone-13-13-mini-rear-camera-lens-covers", "iphone-13-front-camera-assembly", "iphone-13-loudspeaker",
            "iphone-11-loudspeaker-adhesive-gasket", "iphone-13-aftermarket-blank-rear-glass-panel"))
        f = pieces.fiches_du_modele(page)
        self.assertEqual(f["ecran"], ["iphone-13-screen"])
        self.assertEqual(f["batterie"], ["iphone-13-battery"])
        self.assertEqual(f["camera"], ["iphone-13-13-mini-rear-camera"])
        self.assertEqual(f["vitre_camera"], ["iphone-13-13-mini-rear-camera-lens-covers"])
        self.assertEqual(f["haut_parleur"], ["iphone-13-loudspeaker"])
        self.assertEqual(f["dos"], ["iphone-13-aftermarket-blank-rear-glass-panel"])

    def test_variantes_et_moins_cher(self):
        import json
        import pieces

        def var(sku, prix, ecran, type_, stock=10, etat="Neuf"):
            return {"id": f"gid://shopify/ProductVariant/{sku[-1]}", "sku": sku, "optionid": sku[-1],
                    "price": {"amount": prix, "currencyCode": "EUR"}, "quantityAvailable": stock,
                    "selectedOptions": [{"name": "État", "value": etat}, {"name": "Panneau d'écran", "value": ecran},
                                        {"name": "Pièce ou kit", "value": type_}]}
        donnees = [var("X-1", 71.95, "LCD In-Cell Aftermarket", "Pièce seule"),
                   var("X-2", 47.95, "Hard OLED Aftermarket", "Kit de réparation"),
                   var("X-3", 37.95, "Hard OLED Aftermarket", "Pièce seule", stock=0),
                   var("X-4", 20.00, "LCD In-Cell Aftermarket", "Pièce seule", etat="Occasion")]
        brut = json.dumps({"variants": donnees}, ensure_ascii=False, separators=(",", ":"))  # compact comme la vraie page
        page = '<script>self.__next_f.push([1,' + json.dumps(brut) + '])</script>'
        vs = pieces.variantes(page)
        self.assertEqual(len(vs), 4)
        noms = [pieces.nom_variante("ecran", v) for v in vs]
        self.assertEqual(noms[0], ("Écran · LCD · pièce seule", True, True))
        self.assertEqual(noms[1], ("Écran · OLED dur · kit", False, True))
        self.assertFalse(noms[3][2])  # occasion : pas neuf
        pp = [pieces.PrixPiece("iPhone 13", "ecran", v["sku"], n, v["price"]["amount"], v["quantityAvailable"], "u", s)
              for v, (n, s, neuf) in zip(vs, noms) if neuf]
        # la moins chère EN STOCK et en pièce seule (l'OLED à 37,95 € est en rupture)
        self.assertEqual(pieces.moins_cher(pp, "ecran").prix, 71.95)

    def test_ordre_modeles(self):
        import pieces
        self.assertEqual(pieces.ordre_modeles(["iPhone 13 Pro", "iPhone 12", "iPhone 12 mini", "iPhone 11",
                                               "iPhone 14 Plus", "iPhone 12 Pro Max"]),
                         ["iPhone 11", "iPhone 12 mini", "iPhone 12", "iPhone 12 Pro Max", "iPhone 13 Pro",
                          "iPhone 14 Plus"])


class ObjetIncomplet(unittest.TestCase):
    def test_vieilles_fausses_pepites(self):
        """Des alertes du 22/12 affichées à ×3 ou plus, alors que l'objet vendu n'était pas un téléphone complet."""
        for titre in ("Chasis IPhone 13 Pro Max Dorado con componentes", "Châssis iPhone 12 noir", "Scocca iPhone 13 originale", "Gehäuse iPhone 12 Pro",
                      "Boite vide iPhone 14", "Leer bien Cambio de cualquier pantalla"):
            self.assertTrue(pas_un_telephone(titre), titre)
        for titre in ("iPhone 13 128 Go vendu avec boîte", "iPhone 12 châssis nickel", "iPhone 13 Pro Max avec coque", "iPhone 11 scocca perfetta"):
            self.assertFalse(pas_un_telephone(titre), titre)


class AlertesDuVingtTrois(unittest.TestCase):
    """Fausses affaires sorties dans la nuit du 23/12."""

    def test_pas_d_envoi(self):
        libelle = "Pas d'envoi (à aller chercher)"
        for t in ("O telefone está a funcionar normalmente. Entro na zona de Lisboa em dinheiro", "Remise en main propre uniquement sur Lyon", "Je n'envoie pas, à venir chercher", "Nur Abholung in Berlin", "Solo ritiro a mano, non spedisco",
                  "Sólo en mano, Madrid", "Pick up only", "Só em mão, não faço envios", "Alleen ophalen"):
            self.assertIn(libelle, diagnostiquer(t).risques, t)
        for t in ("Envoi rapide ou remise en main propre possible", "Je peux envoyer ou main propre à Paris", "Free shipping, no shipping cost", "Spedisco subito, anche consegna a mano", "Envio rápido, aceito entrega em mão", "Versand oder Abholung möglich",
                  "Não faço trocas", "pas d'envoi le dimanche", "je n'envoie pas sans suivi"):
            self.assertNotIn(libelle, diagnostiquer(t).risques, t)

    def test_texte_de_robot(self):
        for t in ("testé sans défaut. veuillez fournir capture crystal disk info avec santé ≥95%", "iPhone 13 [insérer la capacité] en très bon état", "Voici une description optimisée pour Vinted : iPhone 12 en bon état"):
            self.assertIn("texte de robot jamais relu", diagnostiquer(t).arnaques, t)
        for t in ("Je peux fournir une capture CrystalDiskInfo", "Demandez-moi une photo si besoin", "Veuillez me contacter avant achat", "[NEUF] iPhone 13", "Archiviazione: SSD NVMe [capacità da verificare]", "Voici les photos de l'annonce"):
            self.assertNotIn("texte de robot jamais relu", diagnostiquer(t).arnaques, t)

    def test_chassis_mal_ecrit(self):
        self.assertTrue(pas_un_telephone("chasii compler iphone 12", "bonjour vend chassi compler iphone 12 arriere neuf"))
        self.assertTrue(pas_un_telephone("iphone 12", "bonjour vend chassi complet iphone 12 arriere neuf"))
        self.assertFalse(pas_un_telephone("iPhone 12", "Je vends mon iPhone 12, châssis en bon état"))

    def test_dos_voir_les_photos(self):
        self.assertIn("dos", [c for c, _ in diagnostiquer("Gebraucht hinten siehe auf den Fotos").reparations])
        self.assertIn("dos", [c for c, _ in diagnostiquer("Bon état, arrière voir photos").reparations])
        for t in ("Très bon état, voir les photos. Le dos est parfait", "dos intact voir photos", "petite rayure sur le verre de la caméra arrière (voir photo)"):
            self.assertNotIn("dos", [c for c, _ in diagnostiquer(t).reparations], t)


if __name__ == "__main__":
    unittest.main(verbosity=1)
