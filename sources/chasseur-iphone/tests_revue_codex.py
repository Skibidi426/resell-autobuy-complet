"""Reproductions C1, sans configuration personnelle ni service lancé."""

import base64
import csv
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import make_mocked_request
from PIL import Image

import brouillons
import crm_conseil as conseil
import crm_corbeille
import crm_depenses
import crm_export
import crm_flux
import crm_local
import crm_stock as stock
import expert_discord
import expert_mobile as expert
import moteur
import ventes

MOI = 5
MODELE = "iPhone 13"


class Socle(unittest.TestCase):
    def setUp(self):
        dossier = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(brouillons, "DOSSIER", dossier / "textes"))
        self.enterContext(patch.object(expert, "RACINE", dossier))
        defauts = {k: v for k, (_, v) in moteur.REGLAGES.items()}
        cfg = moteur.Config("", set(), defauts, {}, {}, [], {
            MODELE.lower(): moteur.Modele(MODELE, 200, 60, 128)
        })
        self.base = moteur.Base(cfg, dossier / "essai.db")
        stock.preparer(self.base)
        ventes.preparer(self.base)

    def fiches(self):
        return stock.liste(self.base, MOI)

    def livre(self):
        annee = crm_export.annees(self.fiches())[0]
        texte = crm_export.ventes(self.base, MOI, annee)
        return list(csv.reader(io.StringIO(texte), delimiter=";"))

    def capture(self, **champs):
        d = dict.fromkeys(expert.CHAINE, "")
        d.update(modele=MODELE, stockage="128", prix="60", pieces_estimees="0")
        return expert.evaluer(self.base, d | champs)


class Comptes(Socle):
    def test_trois_parts_discord(self):
        lot = self.base.ajouter_achat(MOI, "Lot", 100, quantite=3)
        for _ in range(3):
            self.base.vendre(MOI, lot, 60, quantite=1)
        crm = sum(expert.montant(f["calcul"]["realise"]) for f in self.fiches())
        total = self.livre()[-1]
        bilan = expert.montant(self.base.bilan(MOI)["benefice"])
        self.assertEqual((crm, expert.montant(total[-1]), expert.montant(total[5])),
                         (bilan, bilan, 10000))

    def test_cotisations_du_livre(self):
        expert.regler(self.base, {"taux": 12.3})
        lot = self.base.ajouter_achat(MOI, "Lot", 80, quantite=2)
        stock.vendre_lot(self.base, MOI, {"id": f"s{lot}", "avant": 2, "n": 1,
                                         "prix": 100, "frais": 2})
        self.assertEqual(self.livre()[1][7:9], ["2,00", "12,30"])

    def test_revente_apres_retour_discord(self):
        expert.regler(self.base, {"taux": 12.3})
        sid = self.base.ajouter_achat(MOI, MODELE, 50)
        self.base.vendre(MOI, sid, 100)
        stock.sauver(self.base, MOI, dict(self.fiches()[0], note="Retour annoncé"))
        stock.sauver(self.base, MOI, dict(self.fiches()[0], statut="À vendre", retour=True))
        stock.sauver(self.base, MOI, dict(self.fiches()[0], statut="Vendu", vente=200))
        self.assertEqual(expert.montant(self.base.bilan(MOI)["benefice"]), 12540)

    def test_seuil_couvre_les_cotisations(self):
        f = dict(achat=100, cible=50, taux=12.3)
        seuil = expert.calcul(f)["seuil"]
        vente = expert.calcul(dict(f, statut="Vendu", vente=seuil))
        self.assertGreaterEqual(expert.montant(seuil), expert.montant(vente["cout"]))

    def test_petits_frais_dans_le_plafond(self):
        expert.regler(self.base, dict(expert.REGLAGES, divers=10, objectif=40))
        f, _ = self.capture(defauts="Écran cassé")
        plafond = expert.montant(expert.calcul(f)["maximum"])
        reste = 20000 - plafond - expert.protection(plafond) - 6000 - 500 - 1500 - 1000
        self.assertGreaterEqual(reste, 4000)

    def test_objectif_nul_explicite(self):
        expert.regler(self.base, dict(expert.REGLAGES, objectif=0))
        f, _ = self.capture()
        self.assertEqual(f["objectif"], expert.catalogue(self.base)[MODELE]["objectif"])

    def test_taux_change_sur_la_meme_base(self):
        mobile = moteur.Base(self.base.cfg, self.base.chemin)
        expert.reglages(mobile)
        expert.regler(self.base, {"taux": 12.3})
        sid = mobile.ajouter_achat(MOI, MODELE, 50)
        mobile.vendre(MOI, sid, 100)
        self.assertEqual(expert.montant(self.base.bilan(MOI)["benefice"]), 3770)


class Conseils(Socle):
    def test_risque_signale_sur_capture(self):
        f, _ = self.capture(risques="Compte propriétaire peut-être encore actif")
        texte = expert_discord.texte_negociation(f, f["a_verifier"])
        self.assertNotIn("Message à copier", texte)

    def test_blocage_conserve_sur_piste(self):
        f, _ = self.capture(defauts="iCloud bloqué")
        stock.sauver(self.base, MOI, f)
        self.assertNotIn("offre", conseil.conseil(self.fiches()[0])["negociation"])

    def test_pieces_inconnues_sur_piste(self):
        f, _ = self.capture(pieces_estimees="")
        stock.sauver(self.base, MOI, f)
        self.assertNotIn("offre", conseil.conseil(self.fiches()[0])["negociation"])

    def test_offre_superieure_au_prix(self):
        n = conseil.negociation(dict(achat=100, cible=250, objectif=40, offre_recue=125))
        self.assertLessEqual(n.get("offre", 0), 100)

    def test_contre_offre_sous_la_limite(self):
        f = dict(plateforme="Vinted", achat=100, cible=85, objectif=40, offre_recue=75)
        n = conseil.negociation(f)
        self.assertFalse("offre" in n and n["offre"] < 60, n)

    def test_stock_avec_piste_a_relancer(self):
        stock.sauver(self.base, MOI, dict(modele=MODELE, negociation="Offre reçue"))
        self.assertIn("Offre reçue", expert_discord.resume_stock(self.fiches()))

    def test_litige_apres_vente(self):
        stock.sauver(self.base, MOI, dict(modele=MODELE, statut="Vendu", vente=100, sav="Litige"))
        self.assertIsNotNone(self.fiches()[0]["afaire"])

    def test_prix_conseille_a_perte(self):
        v = conseil.vente(dict(achat=100, cible=50, taux=12.3))
        self.assertFalse(v["affiche"] and v["affiche"] < v["perte"], v)

    def test_ecran_non_remplace(self):
        f = dict(modele=MODELE, travaux="Nettoyage de l’écran, écran non remplacé")
        self.assertNotIn("écran remplacé", conseil.annonce(f)["titre"])


class Ecritures(Socle):
    def test_rattachement_a_une_autre_annonce(self):
        self.base.ajouter_achat(MOI, MODELE, 50, annonce_id=1)
        achat = self.fiches()[0]
        f = dict(modele=MODELE, statut="Commandé", achat=50, origine="article2",
                 rattacher=achat["id"], empreinte=achat["empreinte"])
        with self.assertRaises(ValueError):
            stock.sauver(self.base, MOI, f)

    def test_note_discord_au_rattachement(self):
        self.base.ajouter_achat(MOI, MODELE, 50, note="Garantie six mois")
        achat = self.fiches()[0]
        f = dict(modele=MODELE, statut="Commandé", achat=50, note="",
                 rattacher=achat["id"], empreinte=achat["empreinte"])
        stock.sauver(self.base, MOI, f)
        self.assertEqual(self.fiches()[0]["note"], "Garantie six mois")

    def test_part_revenue_en_stock_puis_supprimee(self):
        lot = self.base.ajouter_achat(MOI, "Lot", 120, quantite=3)
        self.base.vendre(MOI, lot, 80, quantite=2)
        part = next(r["id"] for r in self.base.suivi(MOI) if r["lot_id"])
        self.base.vendre(MOI, lot, 50)
        self.base.supprimer_suivi(MOI, part)  # annulation, le reste est déjà vendu
        self.base.supprimer_suivi(MOI, part)  # suppression de l'achat revenu en stock
        with self.base.cnx() as db:
            self.assertEqual([x["achat"] for x in crm_corbeille.liste(db, MOI)], [80])

    def test_lot_empreinte_perimee(self):
        lot = self.base.ajouter_achat(MOI, "Lot", 120, quantite=3)
        f = self.fiches()[0]
        with self.base.cnx() as db:
            db.execute("UPDATE suivi SET pieces=90 WHERE id=?", (lot,))
        with self.assertRaises(ValueError):
            stock.vendre_lot(self.base, MOI, dict(id=f["id"], avant=3, n=1, prix=50,
                                                  empreinte=f["empreinte"]))

    def test_depense_rejouee(self):
        d = dict(motif="Colle", montant=10, jour=date.today().isoformat(), nonce="a" * 32)
        for _ in range(2):
            crm_depenses.ajouter(self.base, MOI, d)
        self.assertEqual(crm_depenses.total(self.base, MOI), 10)

    def test_creation_rejouee_avec_correction(self):
        f = dict(modele=MODELE, statut="Commandé", achat=50, nonce="b" * 32)
        stock.sauver(self.base, MOI, f)
        # Après une réponse perdue, l'utilisateur rectifie le prix avant de réessayer.
        with self.assertRaises(ValueError):
            stock.sauver(self.base, MOI, dict(f, achat=80))


class Routes(Socle):
    def setUp(self):
        super().setUp()
        with patch.object(crm_local.secrets, "token_urlsafe", return_value="essai"):
            self.app = crm_local.application(self.base, MOI)
        self.app.freeze()

    def appeler(self, methode, chemin, **entetes):
        h = {"Host": f"127.0.0.1:{crm_local.PORT}"} | entetes
        requete = make_mocked_request(methode, chemin, headers=h, app=self.app)
        # Ces routes répondent immédiatement. Même la boucle asyncio ouvrirait une socket sous Windows.
        with patch("asyncio.get_event_loop"), self.assertRaises(StopIteration) as fin:
            self.app._handle(requete).send(None)
        return fin.exception.value

    def test_host_origine_et_chemins(self):
        with self.assertRaises(web.HTTPForbidden):
            self.appeler("GET", "/historique", Host="exemple.invalid")
        h = {"X-Atelier": "essai", "Content-Type": "application/json"}
        with self.assertRaises(web.HTTPForbidden):
            self.appeler("POST", "/depense", Origin="https://exemple.invalid", **h)
        for ref, nom in [("..", "annonce.txt"), ("12", "../autre.txt")]:
            with self.assertRaises(ValueError):
                crm_flux.chemin(ref, nom)

    def test_revision_du_texte_lu(self):
        rep = brouillons.chemin("12")
        rep.mkdir(parents=True)
        fiche = dict.fromkeys(brouillons.CHAMPS, "")
        fiche.update(titre="Avant", description="Essai", statut="à relire", prix="100")
        brouillons.enregistrer(rep, fiche)
        fichier = rep / "brouillon.json"
        os.utime(fichier, (1_700_000_000, 1_700_000_000))
        lire = Path.read_text

        def lecture_concurrente(p, *args, **kwargs):
            texte = lire(p, *args, **kwargs)
            if p == fichier:
                brouillons.enregistrer(rep, dict(fiche, prix="140"))
            return texte

        with patch.object(Path, "read_text", lecture_concurrente):
            reponse = self.appeler("GET", "/brouillon/12/brouillon.json")
        saisie = json.loads(reponse.text)
        saisie["titre"] = "Titre corrigé"
        try:
            crm_flux.modifier_brouillon("12", saisie)
        except ValueError:
            pass  # Une révision périmée doit pouvoir être refusée.
        self.assertEqual(expert.montant(brouillons.lire("12")["prix"]), 14000)


@unittest.skipUnless(shutil.which("node"), "Node indisponible")
class Interface(Socle):
    @classmethod
    def setUpClass(cls):
        # Les vrais gestionnaires des deux scripts, avec des champs et des réponses locales.
        racine = Path(__file__).parent
        scripts = "\n".join((racine / nom).read_text(encoding="utf-8")
                            for nom in ("atelier.js", "atelier_flux.js"))
        page = """
        globalThis.crypto ??= require('node:crypto');
        const champs = {}, clics = [];
        function champ(nom) {
            return champs[nom] ??= {value:'', parentNode:{style:{}}, files:[],
                elements:{namedItem:champ, texte:{}}, insertAdjacentHTML(){},
                reset(){}, focus(){}, showModal(){}, close(){}, querySelector:champ,
                addEventListener(type, action){if(nom==='#form' && type==='click')clics.push(action)}};
        }
        const document = {querySelector:champ, querySelectorAll:()=>[], addEventListener(){}};
        const window = {addEventListener(){}};
        const FormData = class extends Map {constructor(){super([['modele',champ('modele').value],['statut','Piste']])}};
        let finirPhoto;
        const FileReader = class {
            readAsDataURL(){finirPhoto=()=>{this.result='data:image/png;base64,PHOTO';this.onload()}}
        };
        const fetch = async () => ({ok:true,json:async()=>({cible:300,source:'ancienne cote'})});
        """
        scenarios = """
        (async()=>{
            db={reglages:{...REGLAGES, protection:false},modeles:[],ecrans:[],brouillons:[],
                etapes:['Piste'],liens:{},controles:[]};
            const resultats={html:articles([{modele:'<b>"&</b>',statut:'Piste',calcul:{}}])};
            el('modele').value='iPhone 13';
            const attente=chercherCote();
            const noms=['modele','statut','controles',...Object.keys(couts)];
            form.elements=Object.assign(noms.map(name=>Object.assign(champ(name),{name})),{namedItem:champ});
            demanderConseil=conseiller=historique=()=>{};
            ouvrir({modele:'iPhone 12',cible:120});
            await attente;
            resultats.cote=+el('cible').value;
            const bouton={dataset:{controle:'icloud',etat:'ko'}};
            for(const clic of clics)await clic({target:{closest:s=>s==='[data-controle]'?bouton:null}});
            resultats.controle=[el('controles').value,modifie];
            const m={modele:'iPhone 13',cible:200,ecran:60,objectif:40};
            resultats.plafond=plafond(m,15,15);
            ouvrir({...m,pieces:60,frais:10});
            resultats.simulation=$('#simulation').innerHTML;
            form.reportValidity=()=>true;
            envoyer=async(url,d)=>{resultats.envoi=d};
            charger=async()=>{};
            ouvrir({id:'a',modele:'Alpha',version:1,statut:'Piste'});
            $('#photos').files=[{size:100}];
            const enregistrement=form.onsubmit({preventDefault(){}});
            $('#fiche').close();
            ouvrir({id:'b',modele:'Beta',version:2,statut:'Piste'});
            finirPhoto();
            await enregistrement;
            console.log(JSON.stringify(resultats))
        })()
        """
        photo = io.BytesIO()
        Image.new("RGB", (4, 4)).save(photo, "PNG")
        page = page.replace("PHOTO", base64.b64encode(photo.getvalue()).decode())
        r = subprocess.run(["node", "-"], input=page + scripts + scenarios,
                           text=True, encoding="utf-8", capture_output=True, timeout=15)
        if r.returncode:
            raise RuntimeError(r.stderr)
        cls.resultats = json.loads(r.stdout)

    def test_echappement(self):
        self.assertIn("&lt;b&gt;&quot;&amp;&lt;/b&gt;", self.resultats["html"])

    def test_cote_de_la_fiche_precedente(self):
        self.assertEqual(self.resultats["cote"], 120)

    def test_controle_non_enregistre(self):
        self.assertEqual(self.resultats["controle"], ["icloud:ko", True])

    def test_plafond_sans_protection_avant_saisie(self):
        attendu = self.resultats["plafond"]
        self.assertIn(f"<b>{attendu} €</b>", self.resultats["simulation"])

    def test_changement_de_fiche_pendant_enregistrement(self):
        stock.sauver(self.base, MOI, dict(modele="Alpha"), "a")
        stock.sauver(self.base, MOI, dict(modele="Beta"), "b")
        seconde = next(f for f in self.fiches() if f["id"] == "b")
        stock.sauver(self.base, MOI, dict(seconde, note="À conserver"))
        if envoi := self.resultats.get("envoi"):
            stock.sauver(self.base, MOI, envoi)
        apres = next(f for f in self.fiches() if f["id"] == "b")
        self.assertEqual((apres["modele"], apres["note"], apres["images"]), ("Beta", "À conserver", []))
