"""Fraîcheur et import des tarifs, messages SAV à copier, prévu contre réel après la vente."""
import json
import re
import sqlite3
import sys
import time
import unittest
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for dossier in (ROOT, ROOT / "tests"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

import assistant_nego as N
import atelier_crm as A
import bilan_prevu_reel as B
import crm
import fournisseurs_pieces as F
import rapport_nuit
import recap_reparation as RR
import reparation_crm as R
import test_colis_prix_reels as cp

pg, qc, il_y_a, JOUR = cp.pg, cp.qc, cp.il_y_a, cp.JOUR
IMPORTER = "/fournisseurs/importer"
PREVU = "/atelier/prevu-reel"
IMEI = "490154203237518"
LIGNE = "iPhone 12 ; écran OLED ; compatible ; 54,90 ; 3"


class Base(cp.Base):
    def dater(self, jours, **filtre):
        """Vieillit les tarifs enregistrés ; ``jours`` None : date inconnue."""
        quand = None if jours is None else time.time() - jours * JOUR - 60
        ou = " AND ".join(f"{c}=?" for c in filtre) or "1=1"
        self.sql(f"UPDATE tarifs_pieces SET updated_at=? WHERE {ou}", (quand, *filtre.values()))

    def tarifs(self):
        return F.payload_fournisseurs(self.root)["tarifs"]

    def apercu(self, texte=LIGNE, nom="Mobilax", **champs):
        return F.importer(self.root, dict(fournisseur=nom, texte=texte, previsualiser=True, **champs))

    def appliquer(self, texte=LIGNE, nom="Mobilax", empreinte=None, maintenant=None, **champs):
        empreinte = empreinte or self.apercu(texte, nom, **champs)["empreinte"]
        corps = dict(fournisseur=nom, texte=texte, appliquer=True, empreinte=empreinte, **champs)
        return F.importer(self.root, corps, maintenant=maintenant)

    def vendu(self, titre="iPhone 12 128 Go écran cassé", vente=20000, pieces=((5000, "ecran"),), **champs):
        """Un téléphone vendu, avec les pièces (coût, type) de son carnet."""
        ident = self.deal(titre=titre, statut="vendu", prix_revente_reel_cts=vente, **champs)
        for cout, type_ in pieces:
            self.achat(ident, cout, type_=type_)
        return ident

    def bilan(self):
        return B.payload_prevu_reel(self.root)


# ------------------------------------------------------------------ 1. Fraîcheur


class Fraicheur(Base):
    def test_soixante_jours_pile_puis_soixante_et_un(self):
        self.tarif()
        for jours, ancien in ((0, False), (60, False), (61, True)):
            with self.subTest(jours=jours):
                self.dater(jours)
                t, = self.tarifs()
                self.assertEqual((t["age_jours"], t["ancien"]), (jours, ancien))
                self.assertRegex(t["maj_le"], r"^\d{4}-\d\d-\d\d$")

    def test_date_inconnue_ou_future(self):
        self.tarif()
        self.dater(None)
        t, = self.tarifs()
        self.assertEqual((t["maj_le"], t["age_jours"], t["ancien"]), (None, None, True))
        self.dater(-5)
        t, = self.tarifs()
        self.assertEqual((t["age_jours"], t["ancien"]), (0, False))

    def test_reenregistrer_rafraichit(self):
        self.tarif()
        self.dater(90)
        t, = self.tarifs()
        m = self.tarif(**{c: t[c] for c in ("id", "version", "empreinte")})
        self.assertEqual((m["ancien"], m["age_jours"]), (False, 0))

    def test_aucune_colonne_ajoutee(self):
        self.tarif()
        self.assertEqual([c[1] for c in self.sql("PRAGMA table_info(tarifs_pieces)")],
                         ["id", "modele", "type", "qualite", "fournisseur", "prix_cts", "delai_jours",
                          "created_at", "updated_at", "version"])

    def test_source_du_prix_et_montants_inchanges(self):
        self.tarif(prix_cts=5490), self.tarif(type="batterie", fournisseur="Autre", prix_cts=2000)

        def fiche():
            return R.calculer_fiche(modele="iPhone 12", pannes=["ecran_casse", "batterie_faible"], prix_achat=80,
                                    couts_reels=F.couts_reels(self.root))

        frais = fiche()
        self.assertEqual(frais["source_pieces_libelle"], "Tarif fournisseur réel (Mobilax, Autre)")
        self.dater(61, fournisseur="Mobilax")
        vieux = fiche()
        self.assertEqual(vieux["source_pieces_libelle"],
                         "Tarif fournisseur réel (Autre) + Tarif fournisseur réel — à rafraîchir (Mobilax)")
        self.assertEqual({d["fournisseur"]: d["ancien"] for d in vieux["detail_cout_pieces"]}, {"Mobilax": True, "Autre": False})
        for cle in ("cout_pieces_eur", "prix_max_a_payer_eur", "source_pieces"):
            self.assertEqual(vieux[cle], frais[cle])

    def test_visible_dans_la_negociation(self):
        self.tarif(prix_cts=5490)
        self.dater(61)
        plan = N.calculer_plan_nego("iPhone 12 128 Go écran cassé", prix_annonce_centimes=20000, taux_urssaf=0, root=self.root)
        self.assertIn("à rafraîchir", plan["source_pieces_libelle"])
        self.assertIn("à rafraîchir", N.embed_nego(plan).fields[0].value)
        self.assertNotIn("rafraîchir", json.dumps(plan["messages"], ensure_ascii=False))


# ------------------------------------------------------------------ 1. Import


class LectureListe(unittest.TestCase):
    def lire(self, *lignes, fin="\n"):
        return F.lire_liste(fin.join(lignes))

    def valide(self, ligne):
        valides, rejets = self.lire(ligne)
        self.assertEqual((len(valides), rejets), (1, []), ligne)
        l = valides[0]
        return l["modele"], l["type"], l["qualite"], l["prix_cts"], l["delai_jours"]

    def raison(self, ligne):
        valides, rejets = self.lire(ligne)
        self.assertEqual((valides, len(rejets)), ([], 1), ligne)
        self.assertEqual(rejets[0]["statut"], "invalide")
        return rejets[0]["raison"]

    def test_trois_separateurs(self):
        attendu = ("iPhone 12", "ecran_oled", "neuve_compatible", 5490, 3)
        for ligne in (LIGNE, "iPhone 12\técran OLED\tcompatible\t54,90 €\t3 j", "iPhone 12,ecran_oled,neuve_compatible,54.90,3",
                      '"iPhone 12","Écran OLED","neuve compatible","54,90",3', "12;OLED;Compatible;54.9;3 jours;;",
                      "  IPHONE   12 ;\tÉCRAN-OLED ; compatible ; 54,90 EUR ; 3"):
            with self.subTest(ligne=ligne):
                self.assertEqual(self.valide(ligne), attendu)

    def test_vocabulaire(self):
        for mot, type_ in (("incell", "ecran_incell"), ("LCD", "ecran_incell"), ("Batterie", "batterie"), ("dos", "vitre_arriere"),
                           ("Châssis", "chassis"), ("connecteur de charge", "connecteur_charge"), ("CAMERA", "camera")):
            with self.subTest(mot=mot):
                self.assertEqual(self.valide(f"iPhone 13 Pro Max;{mot};neuve d'origine;10"),
                                 ("iPhone 13 Pro Max", type_, "neuve_origine", 1000, None))

    def test_virgule_ambigue_refusee(self):
        for ligne in ("iPhone 12,oled,compatible,54,90", "iPhone 12,oled,compatible,54,90,3", "iPhone 12,oled,compatible,54,3"):
            with self.subTest(ligne=ligne):
                self.assertIn("ambigu", self.raison(ligne))
        self.assertEqual(self.valide("iPhone 12,oled,compatible,54")[3:], (5400, None))
        self.assertEqual(self.valide('iPhone 12,oled,compatible,"54,90"')[3:], (5490, None))

    def test_centimes_exacts(self):
        for texte, cts in (("0,01", 1), ("0.29", 29), ("1,1", 110), ("19,99", 1999), ("1005,07", 100507), ("10000", 1_000_000)):
            with self.subTest(texte=texte):
                prix = self.valide(f"iPhone 12;oled;compatible;{texte}")[3]
                self.assertEqual((prix, type(prix)), (cts, int))

    def test_prix_et_delais_refuses(self):
        for prix in ("0", "0,00", "-5", "54,901", "1 234,50", "1e3", "NaN", "10000,01", "99999", "€54", "", "٥٤"):
            with self.subTest(prix=prix):
                self.assertIn("rix", self.raison(f"iPhone 12;oled;compatible;{prix};3"))
        for delai in ("-1", "366", "1,5", "demain", "3 semaines"):
            with self.subTest(delai=delai):
                self.assertIn("Délai", self.raison(f"iPhone 12;oled;compatible;54;{delai}"))

    def test_lignes_incomprises(self):
        for ligne, mot in (("iPhone 12;écran;compatible;54", "OLED ou"), ("iPhone 99;oled;compatible;54", "Modèle inconnu"),
                           ("iPhone 12;coque;compatible;54", "Pièce inconnue"), ("iPhone 12;oled;occasion;54", "Qualité inconnue"),
                           ("iPhone 12;oled;54", "colonnes"), ("bonjour", "colonnes"), ("iPhone 12;oled;compatible;54;3;extra", "Trop"),
                           (";;;54", "Modèle inconnu : vide")):
            with self.subTest(ligne=ligne):
                self.assertIn(mot, self.raison(ligne))

    def test_caracteres_de_controle(self):
        for sale in ("\x00", "\x07", "\x0b", "\x0c", "\x1b", "\x85", "\u200b", "\u202e", "\u2028", "\ud800"):
            with self.subTest(sale=repr(sale)):
                valides, rejets = self.lire(LIGNE.replace("écran", "écran" + sale), LIGNE.replace("12", "13"))
                self.assertEqual([l["ligne"] for l in valides], [2], "la ligne sale ne décale pas les autres")
                self.assertEqual([(r["ligne"], r["statut"]) for r in rejets], [(1, "invalide")])
                self.assertIn("contrôle", rejets[0]["raison"])

    def test_fins_de_ligne_entete_vides_et_commentaires(self):
        lignes = ("\ufeffModèle;Type_piece;Qualité;Prix_eur", "", "# promo", "// note", LIGNE, "   ", LIGNE.replace("12", "13"))
        for fin in ("\n", "\r\n", "\r", "\r\r\n"):
            with self.subTest(fin=repr(fin)):
                valides, rejets = self.lire(*lignes, fin=fin)
                self.assertEqual([l["ligne"] for l in valides], [5, 7])
                self.assertEqual([(r["ligne"], r["statut"], r["raison"]) for r in rejets],
                                 [(1, "ignoree", "En-tête"), (3, "ignoree", "Commentaire"), (4, "ignoree", "Commentaire")])
        self.assertIn("colonnes", self.lire(LIGNE, "modele")[1][0]["raison"], "un en-tête n'est accepté qu'au début")

    def test_guillemet_jamais_ferme(self):
        valides, rejets = self.lire('iPhone 12;oled;compatible;"54,90;3', LIGNE)
        self.assertEqual(([l["ligne"] for l in valides], [r["ligne"] for r in rejets]), ([2], [1]))

    def test_doublons(self):
        valides, rejets = self.lire(LIGNE, LIGNE, "12;oled;compatible;54.90;3")
        self.assertEqual(([l["ligne"] for l in valides], [(r["ligne"], r["statut"]) for r in rejets]),
                         ([1], [(2, "ignoree"), (3, "ignoree")]))
        valides, rejets = self.lire(LIGNE, "iPhone 12;batterie;compatible;20", LIGNE.replace("54,90", "49,90"))
        self.assertEqual(([l["ligne"] for l in valides], [(r["ligne"], r["statut"]) for r in rejets]),
                         ([2], [(1, "invalide"), (3, "invalide")]))
        self.assertIn("lignes 1, 3", rejets[0]["raison"])

    def test_borne_de_200_lignes_sans_rien_couper(self):
        valides, rejets = self.lire(*[LIGNE] * 200, *[""] * 50)
        self.assertEqual(len(valides) + len(rejets), 200)
        with self.assertRaisesRegex(ValueError, "201 lignes"):
            self.lire(*[LIGNE] * 201)
        with self.assertRaisesRegex(ValueError, "trop longue"):
            F.lire_liste("x" * (F.IMPORT_TEXTE_MAX + 1))
        for vide in ("", " \r\n\t", "\ufeff", None, 12, ["x"]):
            with self.subTest(vide=vide), self.assertRaises(ValueError):
                F.lire_liste(vide)


class Import(Base):
    def test_apercu_puis_application(self):
        ancien = self.tarif(prix_cts=5000, delai_jours=7)
        self.tarif(type="batterie", prix_cts=2000, delai_jours=2)
        self.dater(90)
        texte = "\n".join(("modele;type;qualite;prix", "iPhone 12;oled;compatible;54,90", "iPhone 12;batterie;compatible;20",
                           "iPhone 13;oled;compatible;70;4", "iPhone 13;oled;origine;zéro"))
        avant = self.contenu()
        r = self.apercu(texte, " mobilax ")
        self.assertEqual(self.contenu(), avant, "un aperçu n'écrit rien")
        self.assertEqual((r["fournisseur"], r["applique"], r["deja"]), ("Mobilax", False, False))
        self.assertEqual([(l["ligne"], l["action"], l["ancien_prix_cts"], l["prix_cts"], l["ecart_cts"], l["delai_jours"]) for l in r["lignes"]],
                         [(2, "maj", 5000, 5490, 490, 7), (3, "confirme", 2000, 2000, 0, 2), (4, "creation", None, 7000, None, 4)])
        self.assertEqual([r[c] for c in ("nb_creations", "nb_maj", "nb_confirmes", "nb_invalides", "nb_ignorees")], [1] * 5)
        a = self.appliquer(texte, " mobilax ", r["empreinte"])
        self.assertEqual((a["applique"], a["deja"], a["lignes"]), (True, False, r["lignes"]))
        lus = {(t["modele"], t["type"]): t for t in self.tarifs()}
        self.assertEqual({c: (t["prix_cts"], t["delai_jours"], t["version"], t["ancien"], t["fournisseur"]) for c, t in lus.items()},
                         {("iPhone 12", "ecran_oled"): (5490, 7, 1, False, "Mobilax"), ("iPhone 12", "batterie"): (2000, 2, 1, False, "Mobilax"),
                          ("iPhone 13", "ecran_oled"): (7000, 4, 0, False, "Mobilax")})
        self.assertEqual(lus["iPhone 12", "ecran_oled"]["id"], ancien["id"])
        self.assertEqual({type(x[0]) for x in self.sql("SELECT prix_cts FROM tarifs_pieces")}, {int})
        self.assertEqual({x[0] for x in self.sql("SELECT typeof(prix_cts) FROM tarifs_pieces")}, {"integer"})

    def test_delai_absent(self):
        texte = "iPhone 12;oled;compatible;54,90"
        r = self.apercu(texte)
        self.assertEqual((r["lignes"], r["nb_invalides"]), ([], 1))
        self.assertIn("sans délai", r["rejets"][0]["raison"])
        self.assertEqual(self.apercu(texte, delai_jours=0)["lignes"][0]["delai_jours"], 0)
        self.assertEqual(self.apercu(LIGNE, delai_jours=9)["lignes"][0]["delai_jours"], 3)
        self.tarif(delai_jours=5)
        self.assertEqual(self.apercu(texte, delai_jours=9)["lignes"][0]["delai_jours"], 5)

    def test_modes_et_champs_stricts(self):
        bon = dict(fournisseur="Mobilax", texte=LIGNE)
        self.tarif()
        for faux in ({}, dict(previsualiser=False), dict(previsualiser=False, appliquer=False), dict(previsualiser=True, appliquer=True, empreinte="x"),
                     dict(previsualiser=1), dict(previsualiser="true"), dict(appliquer=1, empreinte="x"), dict(previsualiser=True, appliquer=0),
                     dict(appliquer=True), dict(appliquer=True, empreinte=""), dict(appliquer=True, empreinte=3),
                     dict(previsualiser=True, fournisseur=""), dict(previsualiser=True, fournisseur="a\x00b"), dict(previsualiser=True, texte=None),
                     dict(previsualiser=True, delai_jours=True), dict(previsualiser=True, delai_jours="3"), dict(previsualiser=True, delai_jours=366),
                     dict(previsualiser=True, texte="\n".join([LIGNE] * 201)), dict(appliquer=True, empreinte="x", texte="rien de bon")):
            with self.subTest(faux=str(faux)[:80]):
                self.refus(400, F.importer, self.root, {**bon, **faux})

    def test_409_si_quelque_chose_a_change(self):
        t = self.tarif(prix_cts=5000)
        vue = self.apercu()["empreinte"]
        self.refus(409, self.appliquer, LIGNE.replace("54,90", "44,90"), empreinte=vue)
        self.refus(409, self.appliquer, LIGNE, "Autre", empreinte=vue)
        self.refus(409, self.appliquer, empreinte="0" * 64)
        self.tarif(prix_cts=5100, **{c: t[c] for c in ("id", "version", "empreinte")})
        self.refus(409, self.appliquer, empreinte=vue)
        self.assertEqual(self.appliquer()["nb_maj"], 1)

    def test_double_envoi_et_simultanes(self):
        vue = self.apercu()["empreinte"]
        self.assertEqual(pg.simultanes(lambda: self.appliquer(empreinte=vue)), [200] * 6)
        self.assertEqual(self.sql("SELECT count(*),max(version) FROM tarifs_pieces"), [(1, 0)])
        avant = self.contenu()
        self.assertTrue(self.appliquer(empreinte=vue)["deja"])
        self.assertEqual(self.contenu(), avant)

    def test_erreur_au_milieu_annule_tout(self):
        self.tarif(prix_cts=5000)
        texte = LIGNE + "\niPhone 13;oled;compatible;70;4\niPhone 14;oled;compatible;80;4"
        vue, avant, inserer = self.apercu(texte)["empreinte"], self.contenu(), F._inserer
        appels = []

        def casse(*args):
            appels.append(1)
            if len(appels) == 2:
                raise sqlite3.IntegrityError("simulée")
            return inserer(*args)

        with mock.patch.object(F, "_inserer", casse), self.assertRaises(ValueError) as ctx:
            self.appliquer(texte, empreinte=vue)
        self.assertEqual((ctx.exception.code_http, len(appels)), (409, 2))
        self.assertEqual(self.contenu(), avant)

    def test_le_nom_connu_est_garde(self):
        self.fiche("Éco Pièces")
        self.appliquer(nom="éco  pièces")
        self.assertEqual(self.sql("SELECT fournisseur FROM tarifs_pieces"), [("Éco Pièces",)])

    def test_deux_tarifs_pour_la_meme_piece(self):
        self.tarif(fournisseur="Éco"), self.tarif(fournisseur="éco")
        r = self.apercu(nom="ÉCO")
        self.assertEqual(r["lignes"], [])
        self.assertIn("Deux tarifs", r["rejets"][0]["raison"])

    def test_un_import_ne_change_aucun_cout_deja_note(self):
        ident = self.deal()
        self.achat(ident)
        avant = self.tel(ident)
        self.appliquer()
        self.assertEqual(self.tel(ident), avant)


# ------------------------------------------------------------------ 2. Messages SAV


class MessageSav(Base):
    PRIVES = ("secret", "resell", "marge", "imei", IMEI, "€", "euro", "vendeur", "revente", "note ", "deal", "#")

    def en_panne(self, etat="defectueuse", motif="ecran_noir", deal=None, **champs):
        ident = self.deal(**(deal or {}))
        self.sav(ident, self.achat(ident, **champs), etat, panne_motif=motif)
        return ident

    def messages(self):
        return [l["message_sav"] for l in A.payload_atelier(self.root)["sav"]]

    def test_texte_complet(self):
        ident = self.deal()
        p = self.achat(ident, garantie_jours=90)
        self.recue(ident, p, date=il_y_a(18))
        self.sav(ident, p, "defectueuse", panne_motif="tactile_hs", panne_le=il_y_a(2))

        def fr(jours):
            return (date.today() - timedelta(days=jours)).strftime("%d/%m/%Y")

        self.assertEqual(self.messages(), ["\n".join((
            "Bonjour Mobilax,", "", "Une pièce commandée chez vous est défectueuse :",
            "- Pièce : Écran pour iPhone 12 (pièce neuve compatible)",
            f"- Commandée le {fr(20)}", f"- Reçue le {fr(18)}",
            f"- Défaut constaté le {fr(2)} : Tactile en panne", f"- Sous garantie jusqu'au {fr(18 - 90)}", "",
            "Pouvez-vous m'indiquer comment vous la retourner, pour un échange ou un avoir au titre de la garantie ?", "",
            "Merci d'avance,", "Cordialement"))])

    def test_garantie_jamais_affirmee_sans_preuve(self):
        for jours in (None, 5):  # inconnue, puis finie depuis 15 jours
            with self.subTest(jours=jours):
                self.en_panne(garantie_jours=jours)
                texte = self.messages()[-1]
                self.assertNotIn("garantie", texte)
                self.assertIn("échange ou un avoir", texte)

    def test_renvoyee_et_manquante(self):
        self.en_panne("rma_envoye", deal=dict(statut="en_vente"), garantie_jours=90)
        texte, = self.messages()
        self.assertIn("Je vous ai renvoyé", texte)
        self.assertIn("confirmer sa réception", texte)
        self.commande_de(1)
        colis = self.reception(anomalies=[dict(piece_id=self.colis()[0]["pieces"][0]["id"], motif=cp.MANQUANTE)])
        self.recevoir(colis)
        texte = next(m for m in self.messages() if "manquait" in m)
        self.assertIn("- Absente du colis constaté le", texte.replace(",", ""))
        for absent in ("Reçue le", "retourner", "garantie", colis["cle"]):
            self.assertNotIn(absent, texte)

    def test_seules_les_pieces_en_sav_ouvert(self):
        ident = self.deal()
        self.achat(ident)
        self.sav(ident, self.achat(ident), "remboursee", panne_motif="ecran_noir")
        self.assertEqual(self.messages(), [])

    def test_anti_fuite(self):
        """Titre piège, notes, IMEI, prix, marge, « resell » : rien de privé, quels que soient l'état et le motif."""
        ident = self.deal(titre="iPhone 12 128 Go RESELL SECRET-TITRE marge 77,77 € IMEI " + IMEI, vendeur="SECRET-VENDEUR",
                          notes=f"SECRET-NOTE resell, revente 333,33 €, marge 111,11 €, IMEI {IMEI}",
                          prix_achat_cts=8123, prix_revente_estime_cts=33333)
        self.sql("UPDATE inventaire SET imei=?, plateforme_vente='vinted' WHERE id=?", (IMEI, ident))
        p = self.achat(ident, 6789, note="SECRET-PIECE resell marge", garantie_jours=25)
        self.sql("UPDATE pieces_posees SET port_cts=567, commande='SECRETCOMMANDE'")
        vus = set()
        for etat in A.SAV_OUVERTS:
            for motif in A.MOTIFS_PANNE:
                with self.subTest(etat=etat, motif=motif):
                    self.sav(ident, p, etat, panne_motif=motif)
                    texte, = self.messages()
                    vus.add(texte)
                    self.assertIn("iPhone 12", texte)
                    self.assertIn("Mobilax", texte)
                    plat = texte.casefold()
                    for prive in self.PRIVES + ("128 go", "vinted", "67,89", "6789", "5,67", "81,23", "8123", "333", "77,77", "111,11"):
                        self.assertNotIn(prive, plat)
                    self.assertLess(len(texte), 700)
        self.assertGreater(len(vus), len(A.MOTIFS_PANNE))

    def test_champs_prives_meme_pas_lus(self):
        """La fonction reçoit une pièce sans aucun champ privé : elle n'en a donc pas besoin."""
        lus = dict(type="ecran", etat="neuve_origine", fournisseur="Mobilax", date="2026-01-02", recue_le="2026-01-05", panne_le="2026-01-09",
                   panne_motif="ecran_noir", etat_sav="defectueuse", garantie_jours=30, garantie_restante=3)
        texte = A.message_sav(lus, "iPhone 12")
        self.assertIn("04/02/2026", texte)
        self.assertEqual(A.message_sav({**lus, "note": "SECRET", "cout_cts": 1, "imei": IMEI}, "iPhone 12"), texte)

    def test_valeurs_hors_liste_et_fournisseur_vide(self):
        brut = dict(type="SECRET", etat="SECRET", fournisseur="  ", date="SECRET", recue_le=None, panne_le="SECRET", panne_motif="SECRET",
                    etat_sav="defectueuse", garantie_jours=None, garantie_restante=None)
        texte = A.message_sav(brut, "iPhone SECRET")
        self.assertNotIn("SECRET", texte)
        self.assertTrue(texte.startswith("Bonjour,\n"))
        self.assertIn("Autre défaut", texte)


class DiscordSav(Base):
    NOM = "✉️ Message SAV à copier"

    def urgente(self, reste, **champs):
        ident = self.deal(notes="SECRET-NOTE", vendeur="SECRET-VENDEUR")
        self.sav(ident, self.achat(ident, garantie_jours=20 + reste, **champs), "defectueuse", panne_motif="ecran_noir")

    def cartes(self):
        atelier = RR.resume_atelier(self.root)
        return RR.embed_point_matin(atelier), RR.embed_reparation(dict(pepites_reparation=[], atelier=atelier))

    def test_seulement_pres_de_la_fin_de_garantie(self):
        self.urgente(8), self.urgente(-1)
        self.assertEqual(RR.resume_atelier(self.root)["messages_sav"], [])
        for carte in self.cartes():
            self.assertNotIn(self.NOM, [c.name for c in carte.fields])

    def test_la_plus_pressee_en_bloc_a_copier(self):
        self.urgente(7), self.urgente(1, fournisseur="Pressé"), self.urgente(4)
        self.assertEqual([m["garantie_restante"] for m in RR.resume_atelier(self.root)["messages_sav"]], [1, 4, 7])
        for carte in self.cartes():
            texte = next(c.value for c in carte.fields if c.name == self.NOM)
            self.assertTrue(texte.startswith("```\nBonjour Pressé,"))
            self.assertIn("\n```\n+ 2 autre(s)", texte)
            self.assertLessEqual(len(texte), RR.CHAMP_DISCORD_MAX)
            self.assertLessEqual(len(carte), 6000)
            self.assertNotIn("SECRET", json.dumps(carte.to_dict(), ensure_ascii=False))

    def test_nom_piege_ne_ferme_pas_le_bloc(self):
        self.urgente(2, fournisseur="```@everyone``` " + "x" * 60)
        for carte in self.cartes():
            texte = next(c.value for c in carte.fields if c.name == self.NOM)
            self.assertEqual(texte.count("```"), 2)
            self.assertTrue(texte.endswith("\n```"))

    def test_message_demesure_borne(self):
        carte = mock.Mock()
        RR.ajouter_message_sav(carte, dict(messages_sav=[dict(message="é" * 5000)] * 12))
        texte = carte.add_field.call_args.kwargs["value"]
        self.assertLessEqual(len(texte), RR.CHAMP_DISCORD_MAX)
        self.assertEqual(texte.count("```"), 2)

    def test_ni_dans_les_alertes_ni_dans_le_rapport_de_nuit(self):
        self.urgente(2)
        self.assertNotIn(A.MOTIFS_PANNE["ecran_noir"], json.dumps(self.alertes(), ensure_ascii=False))
        bilan = rapport_nuit.generer_bilan(heures=12, root=self.root, cfg={"dry_run": True})
        self.assertNotIn("Bonjour", json.dumps(rapport_nuit.formater_bilan_discord(bilan).to_dict(), ensure_ascii=False))


# ------------------------------------------------------------------ 3. Prévu contre réel


class PrevuReel(Base):
    def ligne(self, liste, cle):
        return next(l for l in self.bilan()[liste] if l["cle"] == cle)

    def test_bases_absentes_vides_anciennes_ou_abimees(self):
        chemin = self.root / "crm.sqlite"

        def vide(disponible):
            r = self.bilan()
            self.assertEqual((r["ok"], r["disponible"], r["nb_vendus"], r["par_modele"], r["par_panne"], r["appareils"]), (True, disponible, 0, [], [], []))
            self.assertEqual(r["total"], dict(prevu_cts=0, reel_cts=0, ecart_cts=0, marge_nette_cts=0))

        vide(True)
        self.assertEqual(list(self.root.iterdir()), [], "aucune base créée")
        for contenu, disponible in ((b"", True), (b"ceci n'est pas une base" * 100, False)):
            chemin.write_bytes(contenu)
            vide(disponible)
            self.assertEqual(chemin.read_bytes(), contenu)
        chemin.unlink()
        with closing(sqlite3.connect(chemin)) as db, db:
            db.execute(qc.socle.ANCIEN_INVENTAIRE)
            db.execute("INSERT INTO inventaire(id,niche,titre,prix_achat_cts,statut,prix_revente_reel_cts,notes,created_at,updated_at)"
                       " VALUES(7,'iphone','iPhone 12 écran cassé',8000,'vendu',20000,'',5,6)")
        vide(True)
        with closing(sqlite3.connect(chemin)) as db, db:
            db.execute(qc.ANCIEN_CARNET)
            db.execute("INSERT INTO pieces_posees VALUES(3,7,'ecran','occasion','Mobilax',5000,'n','2026-01-02',9)")
        octets = chemin.read_bytes()
        r = self.bilan()
        self.assertEqual((r["nb_compares"], r["total"]["prevu_cts"], r["total"]["reel_cts"]), (1, 6400, 5000))
        self.assertEqual(chemin.read_bytes(), octets, "aucune migration")

    def test_sans_vente_atelier(self):
        self.achat(self.deal(statut="en_vente"))
        self.deal(statut="vendu", prix_revente_reel_cts=20000)  # vendu sans carnet
        self.assertEqual((self.bilan()["disponible"], self.bilan()["nb_vendus"]), (True, 0))

    def test_ecart_et_marge_d_une_vente(self):
        ident = self.vendu(pieces=((7000, "ecran"),))
        r = self.bilan()
        a, = r["appareils"]
        t = self.tel(ident)
        self.assertEqual((a["prevu_cts"], a["reel_cts"], a["ecart_cts"], a["source_prevu"]), (6400, 7000, 600, "annonce"))
        self.assertEqual(a["marge_nette_cts"], t["marge_nette_cts"], "même marge que la fiche de l'atelier")
        l = self.ligne("par_modele", "iPhone 12")
        self.assertEqual((l["nb"], l["ecart_cts"], l["ecart_pct"], l["verdict"], l["indicatif"]), (1, 600, 9.4, "plus_cher", True))
        self.assertEqual([(x["famille"], x["cle"]) for x in r["pieges"]], [("modele", "iPhone 12"), ("panne", "ecran")])
        self.assertEqual(r["meilleures"], [])

    def test_remboursement_deduit_et_sav_ouvert(self):
        ident = self.deal(titre="iPhone 12 128 Go écran cassé", statut="vendu", prix_revente_reel_cts=20000)
        p = self.achat(ident, 5000)
        self.achat(ident, 5500)
        self.sav(ident, p, "rma_envoye", panne_motif="ecran_noir")
        a, = self.bilan()["appareils"]
        self.assertEqual((a["reel_cts"], a["sav_ouvert"]), (10500, True))
        self.sav(ident, p, "remboursee", rembourse_cts=4800)
        a, = self.bilan()["appareils"]
        self.assertEqual((a["reel_cts"], a["prevu_cts"], a["sav_ouvert"]), (5700, 6400, False))

    def test_panne_imprevue_et_somme_exacte(self):
        self.vendu(pieces=((6000, "ecran"), (2500, "batterie"), (300, "autre")))
        self.vendu("iPhone 13 Pro batterie HS", pieces=((3333, "batterie"),))
        r = self.bilan()
        batterie = self.ligne("par_panne", "batterie")
        self.assertEqual((batterie["nb"], batterie["prevu_cts"], batterie["reel_cts"]), (2, 3600, 5833))
        self.assertIsNone(self.ligne("par_panne", "autre")["ecart_pct"])
        for liste in ("par_modele", "par_panne"):
            for cle in ("prevu_cts", "reel_cts", "ecart_cts"):
                self.assertEqual(sum(l[cle] for l in r[liste]), r["total"][cle])

    def test_titre_sans_panne_la_grille_suit_les_pieces(self):
        self.vendu("iPhone 12 128 Go", pieces=((5000, "ecran"), (5000, "ecran"), (4000, "chassis")))
        a, = self.bilan()["appareils"]
        self.assertEqual((a["source_prevu"], a["prevu_cts"], a["reel_cts"]), ("pieces_posees", 6400 + 3800, 14000))

    def test_carnet_incomplet_ou_sans_modele_hors_totaux(self):
        self.vendu("iPhone 12 écran cassé batterie HS", pieces=((5000, "ecran"),))
        self.vendu("iPhone SE", pieces=((3000, "ecran"),))
        r = self.bilan()
        self.assertEqual([r[c] for c in ("nb_vendus", "nb_compares", "nb_carnets_incomplets", "nb_sans_modele")], [2, 0, 1, 1])
        self.assertEqual((r["total"]["reel_cts"], r["meilleures"], r["par_modele"], r["par_panne"]), (0, [], [], []))
        vus = {a["titre"]: a for a in r["appareils"]}
        self.assertEqual(vus["iPhone 12 écran cassé batterie HS"]["pannes_sans_piece"], ["Batterie"])
        self.assertEqual((vus["iPhone SE"]["prevu_cts"], vus["iPhone SE"]["ecart_cts"]), (None, None))

    def test_meilleures_exigent_une_marge_positive(self):
        self.vendu(vente=20000)
        self.vendu("iPhone 13 écran cassé", vente=9000)  # moins cher que prévu, mais à perte
        r = self.bilan()
        self.assertEqual({l["cle"]: l["verdict"] for l in r["par_modele"]}, {"iPhone 12": "moins_cher", "iPhone 13": "moins_cher"})
        self.assertLess(self.ligne("par_modele", "iPhone 13")["marge_moyenne_cts"], 0)
        self.assertNotIn("iPhone 13", [l["cle"] for l in r["meilleures"]])
        self.assertIn("iPhone 12", [l["cle"] for l in r["meilleures"]])

    def test_vente_sans_prix(self):
        ident = self.vendu()
        self.sql("UPDATE inventaire SET prix_revente_reel_cts=NULL WHERE id=?", (ident,))
        r = self.bilan()
        self.assertEqual((r["nb_compares"], r["nb_sans_prix"], r["appareils"][0]["marge_nette_cts"]), (1, 1, None))
        self.assertIsNone(r["par_modele"][0]["marge_moyenne_cts"])

    def test_seuils_et_tendance(self):
        for _ in range(3):
            self.vendu(pieces=((6500, "ecran"),))
        l = self.ligne("par_modele", "iPhone 12")
        self.assertEqual((l["nb"], l["indicatif"], l["ecart_cts"], l["verdict"]), (3, False, 300, "proche"))

    def test_grille_fixe_jamais_le_tarif_fournisseur(self):
        self.tarif(prix_cts=100)
        self.vendu()
        self.assertEqual(self.bilan()["total"]["prevu_cts"], 6400)

    def test_montants_entiers_et_rien_d_ecrit(self):
        for i in range(3):
            self.vendu(vente=20001 + i, pieces=((5001 + i, "ecran"),))
        octets = (self.root / "crm.sqlite").read_bytes()

        def verifier(x):
            if isinstance(x, dict):
                for cle, v in x.items():
                    if cle.endswith("_cts") and v is not None:
                        self.assertIs(type(v), int, cle)
                    verifier(v)
            elif isinstance(x, list):
                [verifier(v) for v in x]

        verifier(self.bilan())
        self.assertEqual(B._moyenne([-1, -2]), -1)
        self.assertEqual((self.root / "crm.sqlite").read_bytes(), octets)

    def test_annule_exclu(self):
        ident = self.vendu()
        self.sql("UPDATE inventaire SET statut='annule' WHERE id=?", (ident,))
        self.assertEqual(self.bilan()["nb_vendus"], 0)


# ------------------------------------------------------------------ API et interface


class Api(qc.Requetes, Base):
    def test_importer_tous_les_codes(self):
        self.tarif(prix_cts=5000)
        corps = dict(fournisseur="Mobilax", texte=LIGNE)
        avant = self.contenu()
        self.interdit(IMPORTER, dict(corps, previsualiser=True))
        code, r = self.req("POST", IMPORTER, dict(corps, previsualiser=True))
        self.assertEqual((code, r["lignes"][0]["action"], r["lignes"][0]["ancien_prix_cts"]), (200, "maj", 5000))
        for attendu, faux in ((400, "[]"), (400, corps), (400, dict(corps, previsualiser=True, appliquer=True)),
                              (400, dict(corps, previsualiser=True, texte="\n".join([LIGNE] * 201))),
                              (409, dict(corps, appliquer=True, empreinte="x"))):
            with self.subTest(attendu=attendu):
                self.assertEqual(self.req("POST", IMPORTER, faux)[0], attendu)
        self.assertEqual(self.req("GET", IMPORTER)[0], 404)
        self.assertEqual(self.contenu(), avant, "ni refus ni aperçu n'écrit")
        envoi = dict(corps, appliquer=True, empreinte=r["empreinte"])
        reponses = [self.req("POST", IMPORTER, envoi) for _ in range(2)]
        self.assertEqual([(code, r["deja"]) for code, r in reponses], [(200, False), (200, True)])

    def test_prevu_reel(self):
        self.assertEqual(self.req("GET", PREVU)[1]["nb_vendus"], 0)
        self.vendu()
        code, r = self.req("GET", PREVU)
        self.assertEqual((code, r["ok"], r["nb_compares"]), (200, True, 1))
        self.assertIn("script-src 'self';", self.csp)
        self.assertEqual(self.req("GET", PREVU, Host="ailleurs.example")[0], 403)
        self.assertEqual(self.req("POST", PREVU, {"a": 1})[0], 404)

    def test_message_sav_dans_l_atelier(self):
        ident = self.deal()
        self.sav(ident, self.achat(ident), "defectueuse", panne_motif="ecran_noir")
        self.assertIn("Bonjour Mobilax", self.req("GET", "/atelier")[1]["sav"][0]["message_sav"])


class Interface(cp.cp.Interface):
    FONCTIONS = ("boutonMessageSav", "renderSav", "badgeAncien", "chargerTarifs", "oublierImport", "dessinerImport", "appliquerImport",
                 "tableauPrevu", "appareilPrevu", "dessinerPrevuReel", "chargerPrevuReel")

    def test_rien_d_injecte(self):
        for nom in self.FONCTIONS:
            for interdit in ("innerHTML", "outerHTML", "insertAdjacentHTML", "setAttribute('on", "eval("):
                with self.subTest(nom=nom, interdit=interdit):
                    self.assertNotIn(interdit, self.fonction(nom))
        self.assertEqual(re.findall(r"<[^>]*\son[a-z]+\s*=", self.html), [])
        self.assertEqual(re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", self.html), [])

    def test_identifiants_presents_une_fois(self):
        for i in ("at-imp-form", "at-imp-voir", "at-imp-appliquer", "at-imp-apercu", "at-prevu-reel", "at-pr-contenu"):
            with self.subTest(i=i):
                self.assertEqual(self.html.count(f'id="{i}"'), 1)
                self.assertIn(f"$('{i}')", self.js)

    def test_routes_et_cles_reprises_du_serveur(self):
        self.assertIn("api/reparations" + IMPORTER, self.js)
        self.assertIn("api/reparations" + PREVU, self.js)
        self.assertIn("chargerPrevuReel()", self.fonction("loadReparation"))
        tons = re.search(r"const TON_PREVU = \{(.*?)\};", self.js).group(1)
        self.assertEqual(re.findall(r"(\w+):", tons), list(B.VERDICTS))
        actions = re.search(r"const ACTIONS_IMPORT = \{(.*?)\};", self.js).group(1)
        self.assertEqual(re.findall(r"(\w+): \[", actions), ["creation", "maj", "confirme"])
        for texte in ("'Copier message SAV'", "'Copié'", "'Tarif >60 j'"):
            self.assertIn(texte, self.js)

    def test_apercu_perime_des_la_premiere_frappe(self):
        self.assertIn("$('at-imp-form').oninput = () => { IMP.saisie++; oublierImport(); };", self.js)
        self.assertIn("if (IMP.envoi || !IMP.demande) return;", self.fonction("appliquerImport"))
        self.assertNotIn("maxlength", re.search(r'<textarea name="texte"[^>]*>', self.html).group(0))


if __name__ == "__main__":
    unittest.main()
