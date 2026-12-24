"""Reproductions C7 hors ligne, avec base, fichiers et destinataires fictifs."""

import asyncio
import errno
import os
import tempfile
import threading
import time
import unittest
import zipfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord

import analyse
import autocop
import envoi
import expert_mobile
import moteur
import moteur_pc
import moteur_ram
import sauvegarde
import service
import ventes
import vinted


class Socle(unittest.TestCase):
    def setUp(self):
        self.racine = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.ici = self.racine / "chasseur-iphone"
        self.ici.mkdir()
        self.copies = self.ici / "sauvegardes"
        self.brouillons = self.racine / "Brouillons"
        self.enterContext(patch.multiple(sauvegarde, ICI=self.ici, DOSSIER=self.copies,
                                         BROUILLONS=self.brouillons, MARGE=0))
        defauts = {k: v for k, (_, v) in moteur.REGLAGES.items()}
        modeles = {nom.lower(): moteur.Modele(nom, prix, 60, 128)
                   for nom, prix in (("iPhone 13", 200), ("iPhone 13 Pro", 350))}
        cfg = moteur.Config("", set(), defauts, {}, {}, [], modeles)
        self.base = moteur.Base(cfg, self.ici / "donnees.db")

    def evaluer(self, description, titre="iPhone 13", titre_fiche=None, note=4.9, pc=False, prix=80):
        fiche = vinted.Fiche(titre_fiche or titre, description, "", prix, True, False, "alice", 12, note)
        calcul = moteur_pc.evaluer_pc if pc else moteur.evaluer
        return calcul(self.base, annonce_id=42, titre=titre, url="", image="", prix=prix,
                      total=prix + vinted.frais_protection(prix), etat="Bon état", modele_vinted="", fiche=fiche)


class Telephones(Socle):
    def test_eau_apres_negation(self):
        self.assertTrue(self.evaluer("Pas de boîte mais il a pris l'eau").exclue)

    def test_compte_impossible_a_retirer(self):
        self.base.set("ignorer_risques", False)
        self.assertTrue(self.evaluer("Je ne peux plus déconnecter mon compte iCloud.").exclue)

    def test_garantie_encore_valable(self):
        self.assertFalse(self.evaluer("iCloud déconnecté et encore sous garantie.").exclue)

    def test_prix_fictif_suivi_du_vrai_prix(self):
        self.assertTrue(self.evaluer("Ne pas acheter. Le vrai prix est 300 euros.").exclue)

    def test_batterie_sous_la_moitie(self):
        ev = self.evaluer("Santé de la batterie : 47 %")
        self.assertTrue(ev.exclue or ev.cout_pieces >= self.base.cout_piece("batterie"))

    def test_protection_ne_signifie_pas_pro(self):
        self.assertEqual(self.evaluer("RAS", "iPhone 13 protection offerte").modele, "iPhone 13")

    def test_stockage_icloud(self):
        self.assertEqual(analyse.trouver_stockage("iPhone 13 128 Go. iCloud 1 To offert"), 128)

    def test_phrases_voisines(self):
        """Les mêmes règles, dans l'autre sens : une annonce saine ne doit pas être perdue."""
        for texte in ("iCloud supprimé, toujours sous garantie", "Chargé à 45 %", "Pas de rayure mais une coque offerte",
                      "Jamais tombé mais petites rayures"):
            d = analyse.diagnostiquer(texte)
            self.assertEqual((d.bloque, d.risques, d.reparations), ([], [], []), texte)
        for texte in ("On ne peut plus retirer iCloud", "Compte iCloud encore dessus, sous garantie"):
            self.assertTrue(analyse.diagnostiquer(texte).bloque, texte)
        for texte, nom, go in (("iPhone 13 ProMax 1 To", "iPhone 13 Pro Max", 1024), ("iPhone 13pro 128go", "iPhone 13 Pro", 128),
                               ("iPhone 13 protégé, 1 To d’iCloud, 256 Go", "iPhone 13", 256)):
            self.assertEqual((analyse.modele_depuis_texte(texte), analyse.trouver_stockage(texte)), (nom, go))

    def test_blocage_dans_le_titre_actualise(self):
        self.assertTrue(self.evaluer("RAS", titre_fiche="iPhone 13 bloqué iCloud").exclue)

    def test_zero_avec_douze_avis(self):
        self.assertTrue(self.evaluer("En parfait état", note=0).exclue)

    def test_cotisations_avant_initialisation_du_crm(self):
        expert_mobile.regler(self.base, {"taux": 12.3})
        numero = self.base.ajouter_achat(7, "iPhone 13", 50)
        annonce = self.base.vendre(7, numero, 100, 2)
        bilan = self.base.bilan(7)["benefice"]
        self.assertEqual((expert_mobile.montant(annonce), expert_mobile.montant(bilan)), (3570, 3570))


class Ordinateurs(Socle):
    def setUp(self):
        super().setUp()
        moteur_pc.preparer(self.base)
        ventes.preparer(self.base)

    def portable(self, description):
        return self.evaluer(description, "Dell Latitude i5-10210U", pc=True)

    def test_carte_mere_et_chargeur(self):
        self.assertTrue(self.portable("Carte mère en panne, vendu sans chargeur.").exclue)

    def test_bios_protege(self):
        self.assertTrue(self.portable("Le BIOS est protégé par un code que je ne connais pas.").exclue)

    def test_bios_deverrouille(self):
        self.assertFalse(self.portable("BIOS déverrouillé, tous les menus sont accessibles.").exclue)

    def test_refroidissement_liquide(self):
        ev = self.evaluer("Fonctionne parfaitement, refroidissement liquide AIO neuf.", "Tour gamer i5-10400F", pc=True)
        self.assertFalse(ev.exclue)

    def test_batterie_gonflee(self):
        self.assertTrue(self.portable("Batterie gonflée, le pavé tactile se soulève.").exclue)

    def test_phrases_voisines(self):
        for texte in ("Batterie non gonflée, tient 5 h", "BIOS débloqué et à jour", "Vendu sans chargeur, fonctionne très bien",
                      "Watercooling liquide, métal liquide sur le processeur"):
            self.assertFalse(self.portable(texte).exclue, texte)
        for texte in ("En panne, sans chargeur", "J'ai renversé du liquide dessus", "Carte mère ne fonctionne plus"):
            self.assertTrue(self.portable(texte).exclue, texte)

    def test_carte_graphique_absente(self):
        tour = "Tour gamer i5-10400F"
        seule = self.evaluer("", tour, pc=True, prix=180)
        ev = self.evaluer("", tour + " vendue sans RTX 3080", pc=True, prix=180)
        self.assertTrue(ev.exclue or ev.specs.douteuse or ev.marge <= seule.marge, (ev.marge, seule.marge))


class Paiement(Socle):
    def setUp(self):
        super().setUp()
        moteur_ram.preparer(self.base)
        ventes.preparer(self.base)

    def kit(self, description="Fonctionnent parfaitement.", titre_fiche=None):
        titre = "Kit RAM DDR5 32 Go 2x16 Go DIMM"
        fiche = vinted.Fiche(titre_fiche or titre, description, "", 40, True, False, "alice", 12, 4.9)
        return moteur_ram.evaluer_ram(self.base, annonce_id=42, titre=titre, url="", image="", prix=40,
                                      total=42.70, etat="Bon état", fiche=fiche)

    def test_phrases_voisines(self):
        for texte in ("L'une fonctionne", "x4 fonctionne", "Mon PC fonctionne parfaitement", "Achetée neuve en 2024", "Kit de 4, fonctionne"):
            self.assertFalse(autocop.admissible(self.kit(texte)), texte)
        for texte in ("Kit de 2 barrettes, testé, fonctionne", "Neuves, jamais utilisées", "Testées sur mon PC, fonctionnent parfaitement"):
            self.assertTrue(autocop.admissible(self.kit(texte)), texte)

    def test_une_des_deux(self):
        self.assertFalse(autocop.admissible(self.kit("Une des 2 barrettes fonctionne.")))

    def test_capacite_partiellement_utilisable(self):
        self.assertFalse(autocop.admissible(self.kit("16 Go fonctionnels sur les 32 Go")))

    def test_nombre_contradictoire(self):
        self.assertFalse(autocop.admissible(self.kit("Neuves, 4 barrettes de 16 Go")))

    def test_pc_neuf_ne_prouve_rien_sur_la_ram(self):
        self.assertFalse(autocop.admissible(self.kit("Achetées pour un PC neuf")))

    def test_kit_remplace_par_une_autre_ram(self):
        ev = self.kit("Fonctionne parfaitement.", titre_fiche="RAM DDR5 16 Go SO-DIMM")
        self.assertFalse(autocop.admissible(ev))

    def simuler_commande(self, blocage_sur_fiche=False):
        ev = self.kit()
        bot = SimpleNamespace(base=self.base, bloque_jusqua=0)
        blocage = threading.Event()
        clics = []

        async def simuler(script, arguments):
            if script == autocop.FICHE:
                if blocage_sur_fiche:
                    blocage.set()
                return dict(titre=ev.titre, description=ev.fiche.description, etat=ev.etat, connecte=True,
                            prix=40, affiche=40, protege=42.70)
            if script == autocop.ACHETER:
                clics.append("Acheter")
                return True
            if script == autocop.CONTROLE:
                if arguments["payer"]:
                    clics.append(arguments["attendu"])
                elif not blocage_sur_fiche:
                    self.base.interne("calme_jusqua", time.time() + 600)
                return 4620
            raise AssertionError("Script inattendu")

        pret = SimpleNamespace(json_value=AsyncMock(return_value="pret"))
        page = SimpleNamespace(url="about:blank", is_closed=lambda: False, evaluate=simuler,
                               goto=AsyncMock(return_value=SimpleNamespace(status=200)),
                               wait_for_function=AsyncMock(return_value=pret), wait_for_url=AsyncMock())
        with (
            patch.object(vinted, "session_bloquee", blocage),
            patch.object(autocop, "Chrome", return_value=SimpleNamespace(page=page, reduire=AsyncMock())),
            patch.object(autocop, "lien", return_value="about:blank"),
            patch.object(autocop, "session", return_value="connecte"),
        ):
            achat = autocop.Achat()
            achat.auto = True
            asyncio.run(achat.lancer(bot, 42, True, ev))
        with self.base.cnx() as db:
            ordres = db.execute("SELECT montant FROM autocop_ordres").fetchall()
        return [r[0] for r in ordres], clics

    def test_mode_calme_pendant_le_recapitulatif(self):
        self.assertEqual(self.simuler_commande(), ([], ["Acheter"]))

    def test_session_bloquee_pendant_la_lecture(self):
        self.assertEqual(self.simuler_commande(blocage_sur_fiche=True), ([], []))


class Copies(Socle):
    def setUp(self):
        super().setUp()
        self.photo = self.brouillons / "42" / "photo.jpg"
        self.photo.parent.mkdir(parents=True)
        self.photo.write_bytes(b"photo A")
        self.sortie = self.racine / "restaure"

    def test_photo_corrompue_de_meme_taille(self):
        sauvegarde.sauvegarder("un")
        next((self.copies / "photos").glob("*.jpg")).write_bytes(b"photo B")
        try:
            nouvelle = sauvegarde.sauvegarder("deux")
        except sauvegarde.Abimee:
            return
        try:
            sauvegarde.restaurer(nouvelle, self.sortie)
        except sauvegarde.Abimee as erreur:
            self.fail(f"Copie déclarée vérifiée mais inutilisable : {erreur}")
        self.assertEqual((self.sortie / "Brouillons/42/photo.jpg").read_bytes(), self.photo.read_bytes())

    def test_photo_partielle_disque_plein(self):
        bonne = sauvegarde.sauvegarder("bonne")
        self.photo.write_bytes(b"autre photo")
        ecrire = Path.write_bytes

        def panne(p, contenu):
            if p.parent == self.copies / "photos":
                ecrire(p, contenu[:3])
                raise OSError(errno.ENOSPC, "Disque plein")
            return ecrire(p, contenu)

        with patch.object(Path, "write_bytes", panne), self.assertRaises(OSError):
            sauvegarde.sauvegarder("panne")
        sauvegarde.restaurer(bonne, self.sortie)
        self.assertEqual(list(self.copies.rglob("*.partiel")), [])

    def test_dossier_inaccessible_oublie(self):
        parcourir = os.scandir

        def acces(chemin):
            if not isinstance(chemin, int) and Path(chemin) == self.photo.parent:
                raise PermissionError(errno.EACCES, "Accès refusé", str(chemin))
            return parcourir(chemin)

        try:
            with patch.object(os, "scandir", acces):
                archive = sauvegarde.sauvegarder()
        except (OSError, sauvegarde.Abimee):
            return
        manifeste = sauvegarde.verifier(archive)
        self.assertTrue(manifeste["manquants"] or "42/photo.jpg" in manifeste["fichiers"], manifeste)

    def test_restauration_incomplete_sans_avertissement(self):
        lire = Path.read_bytes

        def acces(p):
            if p == self.photo:
                raise PermissionError(p)
            return lire(p)

        with patch.object(Path, "read_bytes", acces), self.assertLogs("sauvegarde", "WARNING"):
            archive = sauvegarde.sauvegarder()
        with self.assertRaises(sauvegarde.Abimee):
            sauvegarde.restaurer(archive, self.sortie)

    def test_base_vide_acceptee(self):
        archive = self.racine / "vide.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("donnees.db", b"")
        with self.assertRaises(sauvegarde.Abimee):
            sauvegarde.restaurer(archive, self.sortie)

    def test_deux_copies_dans_la_meme_seconde(self):
        with patch.object(sauvegarde, "datetime") as horloge:
            horloge.now.return_value = datetime(2026, 12, 24, 10, 0)
            premiere = sauvegarde.sauvegarder("auto")
            self.photo.write_bytes(b"photo B")
            sauvegarde.sauvegarder("auto")
        sauvegarde.restaurer(premiere, self.sortie)
        self.assertEqual((self.sortie / "Brouillons/42/photo.jpg").read_bytes(), b"photo A")

    def test_delai_apres_derniere_reference(self):
        with patch.object(sauvegarde, "GARDER", 1):
            sauvegarde.sauvegarder("a")
            rangee = next((self.copies / "photos").glob("*.jpg"))
            ancien = time.time() - 61 * 86400
            os.utime(rangee, (ancien, ancien))
            self.photo.write_bytes(b"photo B")
            sauvegarde.sauvegarder("b")
        self.assertTrue(rangee.exists())

    def test_archive_etrangere_a_la_rotation(self):
        self.copies.mkdir()
        autre = self.copies / "2024-factures.zip"
        with zipfile.ZipFile(autre, "w") as z:
            z.writestr("facture.txt", "Essai")
        with patch.object(sauvegarde, "GARDER", 1):
            sauvegarde.sauvegarder("manuelle")
        self.assertTrue(autre.exists())


class Alertes(Socle):
    def envoyer(self, envoi_fictif):
        salon = SimpleNamespace(send=envoi_fictif)
        bot = SimpleNamespace(get_channel=lambda numero: salon)
        with patch.object(envoi, "ATTENTES", (0,)), patch.object(envoi.log, "warning"):
            return asyncio.run(envoi.alerter(bot, [], 7, lambda: {"content": "Annonce 42"}))

    def test_accuse_de_reception_perdu(self):
        messages = {}

        async def recevoir(content, nonce=None):
            # Sans nonce fourni, discord.py en génère un différent à chaque appel.
            cle = nonce if nonce is not None else object()
            if cle in messages:
                return messages[cle]
            messages[cle] = content
            if len(messages) == 1:
                raise TimeoutError("Réponse perdue après livraison")
            return content

        self.envoyer(recevoir)
        self.assertEqual(list(messages.values()), ["Annonce 42"])

    def test_limitation_temporaire(self):
        reponse = SimpleNamespace(status=429, reason="Too Many Requests", headers={"Retry-After": "0"})
        limite = discord.HTTPException(reponse, "Réessayer")
        recevoir = AsyncMock(side_effect=[limite, "reçu"])
        self.assertEqual(self.envoyer(recevoir), ["reçu"])


class Arret(Socle):
    def verifier_absence_arret(self, commande):
        (self.ici / "bot.pid").write_text("4242", encoding="utf-8")
        with patch.object(service, "programme", side_effect=[commande, ""]), patch.object(service, "subprocess") as processus:
            try:
                service.arreter_ancien(self.ici)
            except RuntimeError:
                pass  # un refus explicite protège aussi le programme
        processus.run.assert_not_called()

    def test_script_cite_en_argument(self):
        self.verifier_absence_arret(f'python.exe comparer.py "{self.ici / service.NOM}"')

    def test_autre_installation(self):
        self.verifier_absence_arret(f'pythonw.exe -X utf8 "{self.racine / "autre" / service.NOM}"')

    def test_editeur_dans_un_dossier_python(self):
        self.verifier_absence_arret(f'"{self.racine / "Python" / "editeur.exe"}" "{self.ici / service.NOM}"')


if __name__ == "__main__":
    unittest.main()
