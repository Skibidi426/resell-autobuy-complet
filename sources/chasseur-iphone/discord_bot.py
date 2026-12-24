"""
Partie Discord du Chasseur d'iPhone : alertes dans un salon, MP pour les pépites,
boutons sous chaque alerte et commandes slash.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import io
import json
import logging
import time
from datetime import datetime, timezone

import aiohttp
import discord
from discord import app_commands

import autobuy
import autocop
import os
import brouillons_discord
import expert_discord
import crm_depenses
import crm_local
from simulation import Simulateur
from lecture_vinted import Lecture
import eclair
import envoi
import nego
import nego_discord
import pc_discord
import ram_discord
import ssd_discord
import tableau
import pieces
import questions
import toutes_discord
import ventes_discord
import vinted
from moteur import (PIECES, Base, DejaAchete, Evaluation, Scanner, calculer, euros, journaliser_alerte, moins_cotisations, nombre, prix_max_achat,
                    verifier_lien)

from moteur_pc import ScannerPC
from moteur_ram import ScannerRam
from moteur_ssd import ScannerSsd

log = logging.getLogger("chasseur")

VERT, JAUNE, ROUGE, ORANGE, GRIS, BLEU = 0x2ECC71, 0xF1C40F, 0xE74C3C, 0xE67E22, 0x95A5A6, 0x5865F2
PERMISSIONS = 117760  # voir les salons, envoyer des messages, liens intégrés, fichiers, historique
FOOTER = "Vérifie avant d'acheter : Localiser désactivé · Face ID · IMEI. Marge = estimation."


def il_y_a(ts: float | None) -> str:
    if not ts:
        return "jamais"
    s = int(time.time() - ts)
    if s < 60:
        return f"il y a {s} s"
    if s < 3600:
        return f"il y a {s // 60} min"
    if s < 86400:
        return f"il y a {s // 3600} h"
    return f"il y a {s // 86400} j"


def texte_duree(secondes: int) -> str:
    return f"{secondes} s" if secondes < 120 else f"{secondes // 60} min"


# ---------------------------------------------------------------------------
# Affichage d'une annonce
# ---------------------------------------------------------------------------

COURT = {"ecran": "écran", "batterie": "batterie", "dos": "dos", "connecteur_charge": "connecteur",
         "camera": "caméra", "vitre_camera": "vitre caméra", "haut_parleur": "haut-parleur", "micro": "micro",
         "boutons": "boutons"}


def resume_probleme(ev: Evaluation) -> list[str]:
    """Les lignes du haut de l'alerte : ce qui ne va pas, la réparation, la marge."""
    lignes = []
    if ev.diag.arnaques:
        lignes.append("🚫 **Arnaque probable :** " + " · ".join(ev.diag.arnaques))
    if ev.diag.risques:
        lignes.append("⛔ **Risque :** " + " · ".join(ev.diag.risques))
    batterie = f" ({ev.diag.batterie_pourcent} %)" if ev.diag.batterie_pourcent else ""
    if ev.reparations:
        pannes = [l + (batterie if cle == "batterie" else "")
                  for (cle, _), (l, _) in zip(ev.diag.reparations, ev.reparations)]
        lignes.append("❌ **Ce qui ne va pas :** " + " · ".join(pannes))
        detail = " + ".join(f"{COURT.get(cle, l.lower())} {euros(c)}"
                            for (cle, _), (l, c) in zip(ev.diag.reparations, ev.reparations))
        lignes.append(f"🔧 **Réparation estimée : ~{euros(ev.cout_pieces)}**"
                      + (f" ({detail})" if len(ev.reparations) > 1 else ""))
    elif ev.trop_beau:
        lignes.append("🔍 **Prix beaucoup trop bas : panne cachée possible.** Lis la description et demande une vidéo du téléphone allumé.")
    else:
        etat = f" · {ev.etat}" if ev.etat else ""
        lignes.append(f"✅ **Rien à réparer d'annoncé**{etat}{' · 🔋 ' + batterie.strip(' ()') if batterie else ''}")
    if ev.sous_marche is not None and ev.sous_marche >= 10 and not ev.reparations:
        pct = ev.sous_marche / ev.marche["mediane"] * 100
        lignes.append(f"📉 **{euros(ev.sous_marche)} sous le prix du marché** (-{pct:.0f} %, médiane "
                      f"{euros(ev.marche['mediane'])} sur {ev.marche['n']} annonces)")
    lignes.append(f"💰 **Marge potentielle : ~{euros(ev.marge)}**")
    calcul = f"revente ~{euros(ev.revente)} − achat {euros(ev.total)} − port {euros(ev.frais_port)}{moins_cotisations(ev)}"
    if ev.reparations:
        calcul += f" − pièces {euros(ev.cout_pieces)}"
    lignes.append(f"*{calcul}*")
    return lignes


def embed_evaluation(ev: Evaluation, pepite: bool) -> discord.Embed:
    cat = ev.categorie
    if cat == "risque" or ev.exclue:
        couleur, tete = ROUGE, "⛔"
    elif ev.trop_beau:  # on n'affirme pas « bon état » à la place du vendeur
        couleur, tete = JAUNE, "🔍"
    elif pepite:
        couleur, tete = VERT, "🔥 PÉPITE ·"
    elif cat == "reparer":
        couleur, tete = JAUNE, "🔧"
    elif cat == "bon_plan":
        couleur, tete = BLEU, "💎"
    else:
        couleur, tete = JAUNE, "💸"
    if ev.reparations:
        quoi = " + ".join(COURT.get(cle, cle) for cle, _ in ev.diag.reparations)
        quoi = quoi[0].upper() + quoi[1:] + " à changer"
    else:
        if ev.trop_beau:
            quoi = "État à vérifier"
        elif cat == "bon_plan":
            quoi = "Bon état, prix bas"
        elif ev.etat.lower().startswith("satisfaisant"):
            quoi = "État satisfaisant"
        else:
            quoi = "Rien à réparer"
    titre = f"{tete} {ev.modele}{f' {ev.stockage} Go' if ev.stockage else ''} · {quoi} · {euros(ev.prix)}"

    lignes = resume_probleme(ev)
    if ev.fiche and ev.fiche.description.strip():
        d = ev.fiche.description.strip().replace("\n", " ")
        lignes.append("\n> " + (d[:280].rsplit(" ", 1)[0] + "…" if len(d) > 280 else d))

    e = discord.Embed(title=titre[:256], url=ev.url or None, description="\n".join(lignes)[:4000], color=couleur,
                      timestamp=datetime.now(timezone.utc))
    e.add_field(name="🏷️ Prix", value=f"{euros(ev.prix)}\n{euros(ev.total)} avec la protection")
    e.add_field(name="📈 Revente", value=f"~{euros(ev.revente)}\n*{ev.source_revente}*")
    if ev.fiche and ev.fiche.vendeur:
        note = f"⭐ {ev.fiche.note}" if ev.fiche.note is not None and ev.fiche.avis else "pas de note"
        vendeur = f"{ev.fiche.vendeur}\n{note} · {ev.fiche.avis} avis"
        if ev.fiche.ajoute:
            vendeur += f"\n🕐 {ev.fiche.ajoute}"
        e.add_field(name="👤 Vendeur", value=vendeur)
    a_savoir = ev.infos_vendeur + ev.diag.notes
    if ev.exclue:
        a_savoir.insert(0, f"Pas d'alerte automatique : {ev.exclue}")
    if a_savoir:
        e.add_field(name="⚠️ À savoir", value="\n".join(a_savoir)[:1024], inline=False)
    if ev.image:
        e.set_image(url=ev.image)
    e.set_footer(text=FOOTER)
    return e


ACTIONS = {
    "achete": ("Acheté", "✅", discord.ButtonStyle.success),
    "dispo": ("Encore dispo ?", "🔄", discord.ButtonStyle.secondary),
    "calcul": ("Calcul", "🧮", discord.ButtonStyle.secondary),
    "question": ("Question", "💬", discord.ButtonStyle.secondary),
    "ignore": ("Pas intéressé", "🙈", discord.ButtonStyle.secondary),
}


class BoutonAnnonce(discord.ui.DynamicItem[discord.ui.Button],
                    template=r"ci:(?P<action>achete|dispo|calcul|question|ignore):(?P<id>\d+)"):
    """Boutons sous une alerte. Ils marchent même après un redémarrage du bot."""

    def __init__(self, action: str, annonce_id: int):
        label, emoji, style = ACTIONS[action]
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=style, row=1,
                                           custom_id=f"ci:{action}:{annonce_id}"))
        self.action = action
        self.annonce_id = annonce_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["action"], int(match["id"]))

    async def callback(self, interaction: discord.Interaction):
        base: Base = interaction.client.base
        row = base.annonce(self.annonce_id)
        if row is None:
            await interaction.response.send_message("Annonce inconnue (base effacée ?).", ephemeral=True)
            return

        if self.action == "achete":
            await interaction.response.send_modal(ModalAchat(row))

        elif self.action == "calcul":
            await interaction.response.send_message(embed=embed_calcul_ligne(base, row), ephemeral=True)

        elif self.action == "question":
            await interaction.response.send_message(questions.question(base, self.annonce_id), ephemeral=True)

        elif self.action == "ignore" and not est_admin(interaction):
            await interaction.response.send_message("🔒 Seul le propriétaire peut retirer une annonce.", ephemeral=True)

        elif self.action == "ignore":
            base.marquer(self.annonce_id, "rejete")
            embeds = interaction.message.embeds if interaction.message else []
            if embeds:
                e = embeds[0]
                e.color = GRIS
                e.title = f"🙈 {e.title}"[:256]
                await interaction.response.edit_message(embed=e, view=None)
            else:
                await interaction.response.send_message("Ok, ignorée.", ephemeral=True)

        elif self.action == "dispo":
            await interaction.response.defer(ephemeral=True, thinking=True)
            try:
                fiche = await asyncio.to_thread(lambda: vinted.lire_fiche(vinted.telecharger(row["url"])))
            except vinted.AnnonceIntrouvable:
                await interaction.followup.send("❌ L'annonce a été supprimée.", ephemeral=True)
                return
            except vinted.BlocageVinted:
                await interaction.followup.send("⏸️ Vinted me bloque en ce moment, réessaie plus tard.", ephemeral=True)
                return
            except (vinted.PageEnErreur, OSError):
                await interaction.followup.send("🤷 La page de Vinted n'a pas répondu correctement, réessaie dans une minute.", ephemeral=True)
                return
            if fiche is None:
                msg = "Impossible de lire l'annonce."
            elif not fiche.disponible:
                msg = "❌ Vendue ou plus disponible."
            elif fiche.reserve:
                msg = "🟠 Réservée pour quelqu'un d'autre."
            else:
                msg = f"✅ Toujours dispo à {euros(fiche.prix or row['prix'])}"
                if fiche.prix and abs(fiche.prix - row["prix"]) > 0.5:
                    msg += f" (avant : {euros(row['prix'])})"
            await interaction.followup.send(msg, ephemeral=True)


def vue_annonce(annonce_id: int, url: str) -> discord.ui.View:
    vue = discord.ui.View(timeout=None)
    if annonce_id:
        # s'ouvre dans le navigateur du PC, jusqu'à la page de paiement : il ne reste qu'à cliquer « Payer »
        vue.add_item(autobuy.BoutonAutobuy(annonce_id))
        vue.add_item(autocop.BoutonAutocop(annonce_id))
        vue.add_item(nego_discord.BoutonNegocier(annonce_id))
    if url:
        vue.add_item(discord.ui.Button(label="Voir sur Vinted", emoji="🛒", url=url, row=0))
    for action in ACTIONS:
        vue.add_item(BoutonAnnonce(action, annonce_id))
    return vue


def embed_calcul_ligne(base: Base, row) -> discord.Embed:
    e = discord.Embed(title=f"🧮 {row['titre']}"[:256], url=row["url"], color=BLEU)
    try:
        c = json.loads(row["calcul"] or "{}")
    except json.JSONDecodeError:
        c = {}
    if not c:
        e.description = "Pas de calcul enregistré pour cette annonce."
        return e
    lignes = [f"Revente estimée : **{euros(c['revente'])}** ({c['source']})",
              f"− Prix + protection Vinted : {euros(c['total'])}",
              f"− Port : {euros(c['port'])}"]
    lignes += [f"− {l} : {euros(v)}" for l, v in c["reparations"]]
    if c.get("cotisations"):
        lignes.append(f"− Cotisations : {euros(c['cotisations'])}")
    lignes.append(f"= **Marge ~{euros(c['marge'])}**")
    seuils = {"ram": "ram_marge", "ssd": "ssd_marge", "pc": "pc_marge"}
    marge_min = base.get(seuils.get(questions.categorie(base, row["id"])[0], "marge_min"))  # une barrette n'a pas à rapporter autant qu'un iPhone
    max_achat = (c["marge"] - marge_min + c["total"])
    lignes.append(f"\nPour garder {euros(marge_min)} de marge, paie au maximum ~{euros(max(0, (max_achat - 0.70) / 1.05))} "
                  "(prix affiché).")
    e.description = "\n".join(lignes)
    return e


class ModalAchat(discord.ui.Modal, title="Ajouter à mon suivi"):
    def __init__(self, row):
        super().__init__()
        self.row = row
        try:
            calcul = json.loads(row["calcul"] or "{}")
            pieces, port = sum(v for _, v in calcul.get("reparations", [])), float(calcul.get("port") or 0)
        except (json.JSONDecodeError, TypeError, ValueError):
            pieces, port = 0, 0.0
        self.prix = discord.ui.TextInput(label="Prix payé, frais ET port compris (€)", default=f"{row['total'] + port:.2f}", max_length=10)
        self.pieces = discord.ui.TextInput(label="Pièces prévues (€)", default=f"{pieces:.0f}", max_length=10)
        self.note = discord.ui.TextInput(label="Note (optionnel)", required=False, max_length=200,
                                         style=discord.TextStyle.paragraph)
        for champ in (self.prix, self.pieces, self.note):
            self.add_item(champ)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            prix, pieces = nombre(self.prix.value), nombre(self.pieces.value)
        except ValueError:
            await interaction.response.send_message("❌ Prix invalide.", ephemeral=True)
            return
        base: Base = interaction.client.base
        try:
            id_ = base.ajouter_achat(interaction.user.id, self.row["modele"], prix, pieces, self.row["stockage"],
                                     self.row["id"], self.note.value or "", commun=est_admin(interaction))
        except DejaAchete as e:
            await interaction.response.send_message(f"👀 Déjà dans ton suivi (n°**{e.id}**) : je n'ai rien ajouté.", ephemeral=True)
            return
        await interaction.response.send_message(
            f"✅ Ajouté à ton suivi (n°**{id_}**). Quand tu le revends : `/suivi vente id:{id_} prix:...`",
            ephemeral=True)


# ---------------------------------------------------------------------------
# Le bot
# ---------------------------------------------------------------------------

class ChasseurBot(discord.Client):
    def __init__(self, base: Base):
        intents = discord.Intents.none()
        intents.guilds = True
        intents.guild_messages = True
        intents.message_content = os.getenv("RESELL_MESSAGE_CONTENT") == "1"
        super().__init__(intents=intents)
        self.base = base
        self.simulateur = Simulateur()
        self.lecture = Lecture()
        self.achat = autocop.Achat()
        self.scanner = Scanner(base)
        self.scanner_pc = ScannerPC(base)
        self.scanner_ram = ScannerRam(base)
        self.scanner_ssd = ScannerSsd(base)
        nego.preparer(base)
        self.tree = app_commands.CommandTree(self)
        self.reveil = asyncio.Event()
        self.proprietaire_id: int | None = None
        self.bloque_jusqua = float(base.interne("pause_vinted") or 0)  # gardé après un redémarrage
        self.eclairs = eclair.Eclairs(self)
        self.dernier_tour: tuple[float, int, int] | None = None  # (heure, nouvelles, alertes)
        self.tour_en_cours = False
        self.rapport_en_cours = False
        self._tache_scan: asyncio.Task | None = None
        self._tache_infos: asyncio.Task | None = None
        self._tache_rapport: asyncio.Task | None = None

    async def close(self):
        try:
            await super().close()
        finally:
            if getattr(self,"crm_runner",None):
                await self.crm_runner.cleanup()
            await self.achat.fermer()
            await self.lecture.fermer()
            await self.simulateur.fermer()

    async def on_message(self, message):
        await brouillons_discord.message(self, message)

    async def setup_hook(self):
        if os.getenv("RESELL_SCAN_PUBLIC") == "1":
            log.info("Scanner public sans préchargement sur le compte")
            self._controle_plafond = False
            if self.base.interne("autocop_pause") == "0" or os.getenv("RESELL_EDGE_MANUEL") == "1":
                self._chauffe = asyncio.create_task(self.achat.demarrer(self))
        elif autobuy.SIMULATION:
            self._chauffe = asyncio.create_task(self.achat.demarrer(self))
        self.add_dynamic_items(BoutonAnnonce, autobuy.BoutonAutobuy, autocop.BoutonAutocop, nego_discord.BoutonNego, nego_discord.BoutonNegocier)
        enregistrer_commandes(self)
        toutes_discord.preparer(self.base)
        info = await self.application_info()
        self.proprietaire_id = info.team.owner_id if info.team else info.owner.id
        try:
            await crm_local.demarrer(self)
        except OSError:
            log.exception("Port CRM indisponible")
        synchro = await self.tree.sync()
        log.info("%d commandes slash synchronisées", len(synchro))
        self._tache_scan = asyncio.create_task(self.increvable("iPhone", lambda: self.boucle_scan()))
        self._tache_infos = asyncio.create_task(self.increvable("infos", lambda: self.boucle_infos()))
        self._tache_pc = asyncio.create_task(self.increvable("PC", lambda: pc_discord.boucle_pc(self, vue_annonce)))
        self._tache_ram = asyncio.create_task(self.increvable("RAM", lambda: ram_discord.boucle_ram(self, vue_annonce)))
        self._tache_ssd = asyncio.create_task(self.increvable("SSD", lambda: ssd_discord.boucle_ssd(self, vue_annonce)))
        self._tache_nego = asyncio.create_task(self.increvable("à négocier", lambda: nego_discord.boucle_nego(self)))
        self._tache_ventes = asyncio.create_task(self.increvable("tracker", lambda: ventes_discord.boucle_ventes(self)))
        self._tache_toutes = asyncio.create_task(self.increvable("toutes les offres", lambda: toutes_discord.boucle_toutes(self, vue_annonce)))

    async def increvable(self, nom: str, lancer, repos: float = 60):
        """Relance une boucle qui plante. Avant, une coupure de Discord au mauvais moment arrêtait la surveillance pour toujours, sans rien dire."""
        while not self.is_closed():
            try:
                await lancer()
                return
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Boucle « %s » plantée, je la relance dans %d s", nom, repos)
                await asyncio.sleep(repos)

    async def on_ready(self):
        lien = discord.utils.oauth_url(self.user.id, permissions=discord.Permissions(PERMISSIONS),
                                       scopes=("bot", "applications.commands"))
        log.info("Connecté en tant que %s sur %d serveur(s)", self.user, len(self.guilds))
        log.info("Lien d'invitation : %s", lien)
        if not self.guilds:
            log.warning("Le bot n'est sur aucun serveur : ouvre le lien d'invitation ci-dessus.")
        if self.guilds:
            await self.accueil()

    async def on_guild_join(self, guild: discord.Guild):
        log.info("Ajouté sur le serveur %s", guild.name)
        await self.accueil()

    async def accueil(self):
        """MP de bienvenue au propriétaire, une seule fois (possible seulement avec un serveur en commun)."""
        if self.base.interne("accueil"):
            return
        ok = await self.mp_proprietaire(
            "👋 **Chasseur d'iPhone connecté !**\n"
            "1. Dans le salon des alertes, tape `/reglage salon`\n"
            "2. Pour recevoir les pépites en MP : `/mp activer`\n"
            "3. Toutes les commandes : `/aide`")
        if ok:
            self.base.interne("accueil", 1)

    async def mp_proprietaire(self, texte: str) -> bool:
        if not self.proprietaire_id:
            return False
        try:
            user = self.get_user(self.proprietaire_id) or await self.fetch_user(self.proprietaire_id)
            await user.send(texte)
            return True
        except discord.HTTPException as e:
            log.warning("MP au propriétaire impossible : %s", e)
            return False

    async def message_salon(self, texte: str, couleur: int = BLEU) -> bool:
        salon = await self.salon_alertes()
        if salon is None:
            return False
        try:
            await salon.send(embed=discord.Embed(description=texte, color=couleur))
            return True
        except (discord.HTTPException, aiohttp.ClientError, OSError, asyncio.TimeoutError) as e:
            log.warning("Message impossible dans le salon : %s", e)
            return False

    async def salon_alertes(self):
        salon_id = self.base.get("salon")
        if not salon_id:
            return None
        salon = self.get_channel(salon_id)
        if salon is None:
            try:
                salon = await self.fetch_channel(salon_id)
            except discord.HTTPException:
                log.warning("Salon des alertes introuvable (%s) : refais /reglage salon", salon_id)
                return None
        return salon

    async def salon_infos(self):
        """Salon du graphique et des pièces (sinon celui des alertes)."""
        salon_id = self.base.get("salon_infos")
        if salon_id:
            salon = self.get_channel(salon_id)
            if salon is None:
                try:
                    salon = await self.fetch_channel(salon_id)
                except discord.HTTPException:
                    log.warning("Salon infos introuvable (%s) : refais /reglage salon_infos", salon_id)
                    salon = None
            if salon is not None:
                return salon
        return await self.salon_alertes()

    # -- graphique + prix des pièces, une fois par jour ----------------------
    async def boucle_infos(self):
        await self.wait_until_ready()
        try:
            await asyncio.to_thread(self.base.remplir_historique)
        except Exception:
            log.exception("Historique des prix")
        while not self.is_closed():
            heure = self.base.get("heure_pieces")
            jour = dt.date.today().isoformat()
            try:
                if heure >= 0 and datetime.now().hour >= heure and self.base.interne("dernier_rapport") != jour:
                    await self.rapport()
                if vinted.recherches_vides() >= vinted.VIDES_MAX and self.base.interne("aveugle") != jour:
                    self.base.interne("aveugle", jour)
                    await self.message_salon(f"👀 {vinted.recherches_vides()} recherches de suite sans aucune annonce : Vinted a peut-être changé sa page. Préviens Claude.", ORANGE)
            except Exception:
                log.exception("Boucle des infos")
            await asyncio.sleep(300)

    async def rapport(self, pieces_aussi: bool = True) -> bool:
        """Poste le graphique des prix puis vérifie les pièces. False si un rapport tourne déjà."""
        if self.rapport_en_cours:
            return False
        self.rapport_en_cours = True
        self.base.interne("dernier_rapport", dt.date.today().isoformat())  # avant : pas de doublon si ça plante
        try:
            salon = await self.salon_infos()
            try:
                fichier, e = await graphique_discord(self.base)
                if salon is not None and fichier:
                    await salon.send(embed=e, file=fichier)
            except Exception:
                log.exception("Graphique des prix")
            if pieces_aussi:
                await self.verifier_pieces(salon)
        finally:
            self.rapport_en_cours = False
        return True

    async def verifier_pieces(self, salon):
        base = self.base
        modeles = pieces.ordre_modeles(m.nom for m in base.cfg.modeles.values())
        log.info("Vérification des prix des pièces (%d modèles)...", len(modeles))
        debut = time.time()
        liste, erreur = await asyncio.to_thread(pieces.releve, modeles)
        jour = dt.date.today().isoformat()
        if liste:
            ancien_jour, ancien = base.releves_pieces(0)
            if ancien_jour == jour:
                ancien_jour, ancien = base.releves_pieces(1)
            await asyncio.to_thread(base.enregistrer_pieces, liste, jour)
            for m in modeles:  # prix utilisables pour les marges (/reglage pieces_auto)
                du_modele = [p for p in liste if p.modele == m]
                for cle in pieces.NOMS:
                    mc = pieces.moins_cher(du_modele, cle)
                    if mc:
                        base.interne(f"auto:{cle}:{m}", mc.prix)
            log.info("Pièces : %d prix relevés en %d s", len(liste), time.time() - debut)
            if salon is not None:
                for e in embeds_pieces(base, liste, ancien, ancien_jour):
                    try:
                        await salon.send(embed=e)
                    except discord.HTTPException as ex:
                        log.warning("Envoi des prix des pièces impossible : %s", ex)
                        break
        if erreur:
            log.warning("Vérification des pièces interrompue : %s", erreur)
            if salon is not None:
                await salon.send(embed=discord.Embed(
                    description=f"⏸️ iFixit ne répond pas ({erreur}). Je n'insiste pas, nouvel essai demain.",
                    color=ORANGE))

    # -- surveillance ------------------------------------------------------
    async def attendre(self, secondes: float):
        try:
            await asyncio.wait_for(self.reveil.wait(), timeout=max(1, secondes))
        except asyncio.TimeoutError:
            pass
        self.reveil.clear()

    def rythme(self, cle: str) -> float:
        """Secondes entre deux tours. Deux fois plus lent pendant 6 h après un freinage de Vinted, cinq fois en mode calme."""
        lent = 2 if time.time() < float(self.base.interne("ralenti") or 0) else 1
        return self.base.get(cle) * max(lent, 5 if self.base.calme_jusqua() else 1)

    async def boucle_scan(self):
        await self.wait_until_ready()
        pause_blocage = 0
        if (reste := self.bloque_jusqua - time.time()) > 0:
            log.warning("Vinted m'avait demandé de ralentir : reprise dans %d min", reste // 60 + 1)
            await self.attendre(reste)
        while not self.is_closed():
            if self.base.get("pause"):
                await self.attendre(60)
                continue
            if (reste := self.bloque_jusqua - time.time()) > 0:
                await self.attendre(reste)  # /reprendre ou /reglage nous a réveillés : la pause demandée par Vinted continue
                continue
            debut = time.time()
            self.tour_en_cours = True
            try:
                boucle = asyncio.get_running_loop()

                def tout_de_suite(ev, boucle=boucle):  # appelé depuis le thread du scan
                    envoi.lancer(boucle, self.diffuser(ev), "Alerte iPhone")

                res = await asyncio.to_thread(self.scanner.tour, tout_de_suite, *self.eclairs.rappels("salon"))
                self.dernier_tour = (time.time(), res.nouvelles, len(res.alertes))
                if getattr(self, "_controle_plafond", False) and not self.achat.ouvert:
                    with self.base.cnx() as db:
                        ligne = db.execute("SELECT id FROM annonces WHERE prix > ? AND vu_le >= ? ORDER BY vu_le DESC LIMIT 1", (autocop.MAX_MANUEL / 100, debut)).fetchone()
                    if ligne:
                        self._controle_plafond = False
                        resultat = await self.achat.lancer(self, ligne[0], True, controle_seul=True)
                        log.info("Contrôle AUTOCOP sur nouvelle annonce %s : %s", ligne[0], resultat)
                if pause_blocage:
                    await self.message_salon("▶️ Vinted répond de nouveau, je reprends la surveillance.", VERT)
                pause_blocage = 0
                self.bloque_jusqua = 0
            except vinted.BlocageVinted as e:
                premiere = pause_blocage == 0
                pause_blocage = min(max(pause_blocage * 2, 1800), 4 * 3600)
                self.bloque_jusqua = time.time() + pause_blocage
                self.base.interne("pause_vinted", self.bloque_jusqua)
                self.base.interne("ralenti", self.bloque_jusqua + 6 * 3600)
                log.warning("Vinted me bloque (%s) : pause de %d min", e, pause_blocage // 60)
                if premiere:
                    await self.message_salon(f"⏸️ Vinted me bloque ({e}). Je n'insiste pas : "
                                             f"nouvel essai dans {pause_blocage // 60} min.", ORANGE)
                self.tour_en_cours = False
                try:
                    await self.maj_statut()
                except Exception:  # Discord coupé au même moment : ce n'est qu'un statut
                    log.warning("Statut Discord pas mis à jour")
                continue
            except Exception:
                log.exception("Erreur pendant le tour")
            self.tour_en_cours = False
            try:
                await self.resume_quotidien()
                await self.maj_statut()
            except Exception:
                log.exception("Erreur après le tour")
            await self.attendre(self.rythme("intervalle") - (time.time() - debut))

    async def diffuser(self, ev: Evaluation):
        try:
            await self._diffuser(ev)
        except Exception:
            log.exception("Diffusion de l'alerte %s impossible", ev.annonce_id)

    async def _diffuser(self, ev: Evaluation):
        base = self.base
        pepite = ev.marge >= base.get("marge_mp")
        log.info("Alerte : %s %s à %s, marge ~%s", ev.modele, ev.stockage or "", euros(ev.prix), euros(ev.marge))
        autobuy.lancer_auto(self, ev)
        complete = await self.eclairs.completer(ev.annonce_id, embed_evaluation(ev, pepite), vue_annonce(ev.annonce_id, ev.url))
        try:
            journaliser_alerte(ev)
        except OSError:
            log.exception("Journal des alertes")
        # Pas de MP sous le seuil de l'abonné, ni pour lui répéter l'éclair qui vient d'être complété.
        abonnes = [a["user_id"] for a in base.abonnes() if ev.marge >= a["seuil"] and not self.eclairs.a_eu_un_mp(ev.annonce_id, a["user_id"])]
        role = base.get("role")
        await envoi.alerter(self, abonnes, base.get("salon") if ev.marge >= base.get("marge_min") and not complete else None,
                            lambda: {"embed": embed_evaluation(ev, pepite), "view": vue_annonce(ev.annonce_id, ev.url)},
                            {"content": f"<@&{role}> 🔥 Pépite !" if pepite and role else None, "allowed_mentions": discord.AllowedMentions(roles=True)})

    async def maj_statut(self):
        if self.bloque_jusqua > time.time():
            texte = "⏸️ en pause (Vinted)"
        elif self.base.get("pause"):
            texte = "⏸️ en pause"
        else:
            texte = f"{len(self.base.recherches(True))} recherches · {self.base.stats()['vues']} annonces/24h"
        await self.change_presence(activity=discord.Activity(type=discord.ActivityType.watching, name=texte))

    async def resume_quotidien(self):
        heure = self.base.get("heure_resume")
        if heure < 0:
            return
        maintenant = datetime.now()
        jour = maintenant.date().isoformat()
        if maintenant.hour < heure or self.base.interne("dernier_resume") == jour:
            return
        e = embed_resume(self.base)
        salon = await self.salon_alertes()
        try:
            if salon is not None:
                await salon.send(embed=e)
            elif self.proprietaire_id:
                user = self.get_user(self.proprietaire_id) or await self.fetch_user(self.proprietaire_id)
                await user.send(embed=e)
        except discord.HTTPException as ex:
            log.warning("Résumé impossible à envoyer : %s", ex)
        self.base.interne("dernier_resume", jour)


def embed_resume(base: Base) -> discord.Embed:
    s = base.stats(24)
    e = discord.Embed(title="📊 Résumé des dernières 24 h", color=BLEU, timestamp=datetime.now(timezone.utc))
    e.description = (f"**{s['vues']}** annonces vues · **{s['telephones']}** iPhone · "
                     f"**{s['analysees']}** analysées · **{s['alertes']}** alertes")
    with base.cnx() as db:
        top = db.execute("SELECT titre, url, marge FROM annonces WHERE statut IN ('alerte','achete','rejete')"
                         " AND vu_le>? ORDER BY marge DESC LIMIT 3", (time.time() - 86400,)).fetchall()
    if top:
        e.add_field(name="🏆 Meilleures affaires", inline=False,
                    value="\n".join(f"[{r['titre'][:45]}]({r['url']}) : ~{euros(r['marge'])}" for r in top))
    e.add_field(name="📈 Prix de revente", inline=False, value=texte_prix_modeles(base)[:1024])
    return e


def texte_prix_modeles(base: Base) -> str:
    lignes = []
    for m in base.cfg.modeles.values():
        revente, source = base.estimer_revente(m, None)
        lignes.append(f"**{m.nom}** : {euros(revente)} *({source})*")
    return "\n".join(lignes)


FLECHE = {True: "🔺", False: "🔻"}


def ecart(nouveau: float, ancien: float | None) -> str:
    if ancien is None or abs(nouveau - ancien) < 0.5:
        return ""
    return f" {FLECHE[nouveau > ancien]} {'+' if nouveau > ancien else '−'}{euros(abs(nouveau - ancien))}"


async def graphique_discord(base: Base, jours: int = 60) -> tuple[discord.File | None, discord.Embed | None]:
    """Met à jour le prix du jour et dessine le graphique (dans un thread : matplotlib est lent)."""
    def faire():
        import graphique
        hier = (dt.date.today() - dt.timedelta(days=1)).isoformat()
        base.photo_prix(hier)
        base.photo_prix()
        h = base.historique_prix(jours)
        return graphique.dessiner(h, pieces.ordre_modeles(m.nom for m in base.cfg.modeles.values())), h
    png, h = await asyncio.to_thread(faire)
    if not png:
        return None, None
    lignes = []
    for m in pieces.ordre_modeles(h):
        pts = h[m]
        jour, prix, n = pts[-1]
        avant = [p for j, p, _ in pts if j <= (dt.date.fromisoformat(jour) - dt.timedelta(days=7)).isoformat()]
        lignes.append(f"**{m}** : {euros(prix)}" + (ecart(prix, avant[-1]) + " sur 7 j" if avant and ecart(prix, avant[-1]) else ""))
    e = discord.Embed(title="📈 Prix des iPhone sur Vinted", color=BLEU, timestamp=datetime.now(timezone.utc),
                      description="Prix médian demandé pour un téléphone **en bon état** (7 derniers jours).\n"
                                  "C'est un prix demandé, pas vendu : compte environ 10 % de moins à la revente.\n\n"
                                  + "\n".join(lignes))
    e.set_image(url="attachment://prix.png")
    e.set_footer(text="Mis à jour chaque jour · /graphique pour le voir quand tu veux")
    return discord.File(io.BytesIO(png), filename="prix.png"), e


ORDRE_PIECES = ("ecran", "batterie", "dos", "vitre_camera", "camera", "connecteur_charge", "haut_parleur",
                "micro", "boutons")
COURT_PIECES = {"ecran": "Écran", "batterie": "Batterie", "dos": "Dos", "vitre_camera": "Vitre cam.",
                "camera": "Caméra", "connecteur_charge": "Connecteur", "haut_parleur": "HP",
                "micro": "Micro", "boutons": "Boutons"}


def embeds_pieces(base: Base, liste, ancien, ancien_jour) -> list[discord.Embed]:
    """Un résumé par modèle : la pièce seule la moins chère en stock pour chaque réparation, et ce qui a bougé."""
    anciens: dict[tuple[str, str], float] = {}
    for r in ancien or []:
        if r["stock"] > 0:
            cle = (r["modele"], r["cle"])
            if r["piece_seule"] and (cle not in anciens or r["prix"] < anciens[cle]):
                anciens[cle] = r["prix"]
    champs, changements = [], []
    for m in pieces.ordre_modeles({p.modele for p in liste}):
        du_modele = [p for p in liste if p.modele == m]
        lignes = []
        for cle in ORDRE_PIECES:
            mc = pieces.moins_cher(du_modele, cle)
            if not mc:
                if any(p.cle == cle for p in du_modele):
                    lignes.append(f"{COURT_PIECES[cle]} ❌ rupture")
                continue
            detail = mc.nom.split(" · ", 1)[1] if " · " in mc.nom else ""
            detail = detail.replace("pièce seule", "").strip(" ·")
            delta = ecart(mc.prix, anciens.get((m, cle))) if mc.piece_seule else ""
            lignes.append(f"{COURT_PIECES[cle]} **{euros(mc.prix)}**" + (f" *{detail}*" if detail else "") + delta)
            if delta:
                changements.append(f"{m} · {pieces.NOMS[cle]} :{delta} ({euros(mc.prix)})")
        if lignes:
            champs.append((m, "\n".join(lignes)[:1024]))
    embeds, courant, taille = [], None, 0
    for nom, valeur in champs:
        if courant is None or taille + len(nom) + len(valeur) > 4500 or len(courant.fields) >= 12:
            courant = discord.Embed(color=0x16A085)
            embeds.append(courant)
            taille = 0
        courant.add_field(name=nom, value=valeur, inline=True)
        taille += len(nom) + len(valeur)
    if not embeds:
        return []
    tete = embeds[0]
    tete.title = "🔧 Prix des pièces neuves du jour"
    tete.description = ("La pièce seule la moins chère **en stock** chez iFixit (neuve, boutique française). "
                        "Détail de chaque modèle avec les liens : `/pieces`.\n"
                        + (f"**Depuis le {dt.date.fromisoformat(ancien_jour).strftime('%d/%m')} :** "
                           + (" · ".join(changements[:12]) if changements else "aucun prix n'a bougé.")
                           if ancien_jour else "Premier relevé : les variations s'afficheront dès demain."))[:4000]
    embeds[-1].set_footer(text=("Marges du bot : " + ("calculées avec ces prix" if base.get("pieces_auto")
                                                     else "tes prix à toi (/reglage pieces_auto pour utiliser ceux-ci)")
                                + " · /pieces pour le détail"))
    embeds[-1].timestamp = datetime.now(timezone.utc)
    return embeds


def embed_pieces_modele(base: Base, modele: str) -> discord.Embed:
    jour, lignes = base.releves_pieces(0)
    e = discord.Embed(title=f"🔧 Pièces neuves · {modele}", color=0x16A085)
    du_modele = [r for r in lignes if r["modele"] == modele]
    if not du_modele:
        e.description = "Pas encore de relevé pour ce modèle (il se fait chaque jour, ou `/rapport`)."
        return e
    for cle in ORDRE_PIECES:
        rangs = sorted((r for r in du_modele if r["cle"] == cle), key=lambda r: (not r["piece_seule"], r["prix"]))
        if not rangs:
            continue
        texte = "\n".join(f"[{r['nom'].split(' · ', 1)[-1] if ' · ' in r['nom'] else r['nom']}]({r['url']}) : "
                          f"**{euros(r['prix'])}**" + ("" if r["stock"] > 0 else " ❌ rupture") for r in rangs[:6])
        e.add_field(name=pieces.NOMS[cle], value=texte[:1024], inline=False)
    m = base.cfg.modele(modele)
    if m:
        e.add_field(name="Ce que le bot compte pour ses marges", inline=False, value=" · ".join(
            f"{pieces.NOMS[c]} {euros(base.cout_reparation(m, c))}" for c in ("ecran", "batterie", "dos", "camera")))
    e.set_footer(text=f"Relevé du {dt.date.fromisoformat(jour).strftime('%d/%m/%Y')} sur iFixit · prix neufs")
    return e


# ---------------------------------------------------------------------------
# Commandes
# ---------------------------------------------------------------------------

def est_admin(interaction: discord.Interaction) -> bool:
    bot: ChasseurBot = interaction.client
    if interaction.user.id in bot.base.cfg.admins or interaction.user.id == bot.proprietaire_id:
        return True
    # « Gérer le serveur » ne compte que sur TON serveur (celui du salon des alertes) : n'importe qui peut inviter le bot ailleurs
    salon = bot.get_channel(bot.base.get("salon") or 0)
    if salon is None or interaction.guild_id != salon.guild.id:
        return False
    perms = getattr(interaction.user, "guild_permissions", None)
    return bool(perms and perms.manage_guild)


admin = app_commands.check(est_admin)


async def auto_modele(interaction: discord.Interaction, courant: str):
    noms = [m.nom for m in interaction.client.base.cfg.modeles.values()]
    return [app_commands.Choice(name=n, value=n) for n in noms if courant.lower() in n.lower()][:25]


async def auto_recherche(interaction: discord.Interaction, courant: str):
    return [app_commands.Choice(name=f"#{r['id']} {r['texte']}"[:100], value=r["id"])
            for r in interaction.client.base.recherches() if courant.lower() in f"{r['id']} {r['texte']}".lower()][:25]


async def auto_suivi(interaction: discord.Interaction, courant: str):
    lignes = interaction.client.base.suivi(interaction.user.id)
    return [app_commands.Choice(name=f"n°{r['id']} {r['modele']} acheté {euros(r['prix_achat'])}"
                                     + (" (vendu)" if r["prix_vente"] is not None else ""), value=r["id"])
            for r in lignes if courant in str(r["id"]) or courant.lower() in (r["modele"] or "").lower()][:25]


CHOIX_PIECES = [app_commands.Choice(name=v, value=k) for k, v in PIECES.items()]


def enregistrer_commandes(bot: ChasseurBot):
    tree = bot.tree
    base = bot.base

    @tree.error
    async def erreur(interaction: discord.Interaction, error: app_commands.AppCommandError):
        if isinstance(error, app_commands.CheckFailure):
            msg = "⛔ Réservé aux admins du bot (ou à ceux qui peuvent gérer le serveur)."
        else:
            log.error("Erreur dans une commande", exc_info=error)
            msg = "❌ Une erreur est arrivée, regarde bot.log."
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)

    # -- général -----------------------------------------------------------
    @tree.command(name="aide", description="Toutes les commandes du Chasseur d'iPhone")
    async def aide(interaction: discord.Interaction):
        e = discord.Embed(title="📱 Chasseur d'iPhone : commandes", color=BLEU)
        e.add_field(name="🔎 Analyse", inline=False, value=(
            "`/verifier lien` analyse n'importe quelle annonce Vinted\n"
            "`/calcul` calcule ta marge et le prix max à payer\n"
            "`/prix` prix de revente appris sur Vinted\n"
            "`/graphique` courbe des prix Vinted · `/pieces` prix des pièces neuves\n"
            "`/dernieres` dernières alertes · `/stats` état du bot · `/site` tout sur une page"))
        e.add_field(name="🔔 Alertes", inline=False, value=(
            "`/mp activer` recevoir les pépites en MP · `/mp desactiver`\n"
            "`/recherche ajouter | liste | supprimer | activer`\n"
            "`/filtre mot_ajouter | vendeur_bloquer | liste ...`"))
        e.add_field(name="💻 PC portables", inline=False, value=(
            "`/pc verifier lien` analyse un PC · `/pc marche` prix par processeur · `/pc voir`\n"
            "`/pc salon | marge | prix | filtres | piece | actif` *(admins)*\n"
            "🚨 `/alarme installer | tester | silence | active` fait sonner ton téléphone *(admins)*"))
        e.add_field(name="🧠 RAM", inline=False, value=(
            "`/ram verifier lien` analyse une barrette · `/ram etiquette` décode une référence · `/ram marche` prix par type et capacité · `/ram voir`\n"
            "`/ram salon | marge | types | actif` *(admins)*"))
        e.add_field(name="💾 SSD", inline=False, value="`/ssd verifier lien` · `/ssd marche | voir` · `/ssd salon | reglages` *(admins)*")
        e.add_field(name="🏷️ Revendre", inline=False, value="`/ventes conseil objet` à combien revendre · `/ventes annonce objet` écrit l'annonce pour toi · `/ventes tableau` ce qui se vend vraiment")
        e.add_field(name="⚡ AUTOBUY", inline=False, value="Un clic AUTOBUY ou AUTOCOP déclenche le paiement jusqu’à 100 € tout compris dans Edge. Connexion avec `/autocop connexion`. Test hors ligne avec `/autobuy tester`.")
        e.add_field(name="🤝 À négocier", inline=False, value="`/nego voir` · `/nego chercher | budget | actif` *(admins)*")
        e.add_field(name="💼 Suivi", inline=False, value=(
            "`/suivi achat | vente | liste | bilan | supprimer`\n"
            "Ou clique ✅ **Acheté** sous une alerte."))
        e.add_field(name="⚙️ Réglages (admins)", inline=False, value=(
            "`/reglage voir | salon | role | marge | pepite | intervalle`\n"
            "`/reglage risques | port | avis_min | piece | ecran | revente`\n"
            "`/reglage budget | salon_infos | heure_infos | pieces_auto`\n"
            "`/scan` tour immédiat · `/rapport` graphique + pièces maintenant · `/pause` · `/reprendre`"))
        await interaction.response.send_message(embed=e, ephemeral=True)

    @tree.command(name="site", description="Ton site : ton argent, le calculateur, les prix et ce qui se vend (un fichier à ouvrir)")
    @app_commands.check(autobuy.est_proprietaire)
    async def site(interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        fichier = await asyncio.to_thread(tableau.fabriquer, base)
        await interaction.followup.send("🗂️ Télécharge le fichier et ouvre-le : il marche même sans internet. Refais `/site` pour le mettre à jour.",
                                        file=discord.File(fichier, "resell-bot.html"), ephemeral=True)

    @tree.command(name="stats", description="État du bot et chiffres des dernières 24 h")
    async def stats(interaction: discord.Interaction):
        s, s7 = base.stats(24), base.stats(24 * 7)
        if bot.bloque_jusqua > time.time():
            etat = f"⏸️ Bloqué par Vinted, reprise {discord.utils.format_dt(datetime.fromtimestamp(bot.bloque_jusqua), 'R')}"
        elif base.get("pause"):
            etat = "⏸️ En pause (`/reprendre`)"
        else:
            etat = "🔄 Tour en cours" if bot.tour_en_cours else "🟢 Actif"
        dernier = base.interne("dernier_tour")
        e = discord.Embed(title="📊 Stats", color=BLEU)
        e.add_field(name="État", value=etat)
        e.add_field(name="Dernier tour", value=il_y_a(float(dernier)) if dernier else "pas encore")
        e.add_field(name="Intervalle", value=texte_duree(int(bot.rythme('intervalle'))))
        e.add_field(name="24 h", value=f"{s['vues']} annonces\n{s['analysees']} analysées\n{s['alertes']} alertes")
        e.add_field(name="7 jours", value=f"{s7['vues']} annonces\n{s7['analysees']} analysées\n{s7['alertes']} alertes")
        e.add_field(name="Base", value=f"{s['total']} annonces\n{len(base.recherches(True))} recherches actives\n"
                                       f"{len(base.abonnes())} abonnés MP")
        salon = base.get("salon")
        e.set_footer(text="Salon des alertes : " + ("ok" if salon else "pas réglé (/reglage salon)"))
        await interaction.response.send_message(embed=e, ephemeral=True)

    @tree.command(name="scan", description="Lance un tour de surveillance tout de suite (admins)")
    @admin
    async def scan(interaction: discord.Interaction):
        if bot.bloque_jusqua > time.time():
            await interaction.response.send_message("⏸️ Vinted me bloque : j'attends la fin de la pause.", ephemeral=True)
        elif bot.tour_en_cours:
            await interaction.response.send_message("🔄 Un tour est déjà en cours.", ephemeral=True)
        else:
            bot.reveil.set()
            await interaction.response.send_message("🔄 Tour lancé.", ephemeral=True)

    @tree.command(name="pause", description="Met la surveillance en pause (admins)")
    @admin
    async def pause(interaction: discord.Interaction):
        base.set("pause", True)
        await bot.maj_statut()
        await interaction.response.send_message("⏸️ Surveillance en pause. `/reprendre` pour relancer.", ephemeral=True)

    @tree.command(name="reprendre", description="Relance la surveillance (admins)")
    @admin
    async def reprendre(interaction: discord.Interaction):
        base.set("pause", False)
        bot.reveil.set()
        await interaction.response.send_message("▶️ Surveillance relancée.", ephemeral=True)

    @tree.command(name="verifier", description="Analyse une annonce Vinted : pannes, risques, marge")
    @app_commands.describe(lien="Lien de l'annonce Vinted", public="Montrer le résultat à tout le salon")
    async def verifier(interaction: discord.Interaction, lien: str, public: bool = False):
        await interaction.response.defer(ephemeral=not public, thinking=True)
        try:
            ev = await asyncio.to_thread(verifier_lien, base, lien)
        except vinted.BlocageVinted:
            await interaction.followup.send("⏸️ Vinted me bloque en ce moment, réessaie plus tard.")
            return
        if isinstance(ev, str):
            await interaction.followup.send(f"❌ {ev}")
            return
        await interaction.followup.send(embed=embed_evaluation(ev, ev.marge >= base.get("marge_mp")),
                                        view=vue_annonce(ev.annonce_id, ev.url))

    @tree.command(name="calcul", description="Calcule ta marge et le prix maximum à payer")
    @app_commands.describe(modele="Modèle", prix="Prix affiché sur l'annonce (€)", stockage="Capacité en Go",
                           ecran="Écran à changer", batterie="Batterie à changer", dos="Dos à changer",
                           connecteur="Connecteur de charge", camera="Caméra", vitre_camera="Vitre de caméra",
                           haut_parleur="Haut-parleur / écouteur", micro="Micro", boutons="Bouton volume / allumage",
                           frais_vinted="Ajouter protection Vinted + port (non = achat en main propre)")
    @app_commands.autocomplete(modele=auto_modele)
    @app_commands.choices(stockage=[app_commands.Choice(name=f"{g} Go", value=g) for g in (64, 128, 256, 512)])
    async def calcul(interaction: discord.Interaction, modele: str, prix: float, stockage: int | None = None,
                     ecran: bool = False, batterie: bool = False, dos: bool = False, connecteur: bool = False,
                     camera: bool = False, vitre_camera: bool = False, haut_parleur: bool = False,
                     micro: bool = False, boutons: bool = False, frais_vinted: bool = True):
        pannes = [k for k, v in (("ecran", ecran), ("batterie", batterie), ("dos", dos),
                                 ("connecteur_charge", connecteur), ("camera", camera),
                                 ("vitre_camera", vitre_camera), ("haut_parleur", haut_parleur),
                                 ("micro", micro), ("boutons", boutons)) if v]
        ev = calculer(base, modele, prix, stockage, pannes, frais_vinted)
        if isinstance(ev, str):
            await interaction.response.send_message(f"❌ {ev}", ephemeral=True)
            return
        lignes = [f"Revente estimée : **{euros(ev.revente)}** ({ev.source_revente})",
                  f"− Prix{' + protection Vinted' if frais_vinted else ''} : {euros(ev.total)}"]
        if ev.frais_port:
            lignes.append(f"− Port : {euros(ev.frais_port)}")
        lignes += [f"− {l} : {euros(c)}" for l, c in ev.reparations]
        if ev.social:
            lignes.append(f"− Cotisations : {euros(ev.social)}")
        lignes.append(f"= **Marge ~{euros(ev.marge)}**")
        marge_min = base.get("marge_min")
        pmax = prix_max_achat(base, modele, stockage, pannes, marge_min)
        if pmax is not None and frais_vinted:
            lignes.append(f"\nPour garder {euros(marge_min)} : paie au maximum **~{euros(pmax)}** (prix affiché).")
        couleur = VERT if ev.marge >= base.get("marge_mp") else JAUNE if ev.marge >= marge_min else ROUGE
        e = discord.Embed(title=f"🧮 {ev.modele}{f' {stockage} Go' if stockage else ''} à {euros(prix)}",
                          description="\n".join(lignes), color=couleur)
        await interaction.response.send_message(embed=e, ephemeral=True)

    @tree.command(name="prix", description="Prix de revente appris sur Vinted")
    @app_commands.describe(modele="Un modèle précis (sinon : tous)")
    @app_commands.autocomplete(modele=auto_modele)
    async def prix(interaction: discord.Interaction, modele: str | None = None):
        if not modele:
            e = discord.Embed(title="📈 Prix de revente estimés", description=texte_prix_modeles(base), color=BLEU)
            e.set_footer(text="Médiane des annonces en bon état sur 21 jours × coef. /prix modele:... pour le détail")
            await interaction.response.send_message(embed=e, ephemeral=True)
            return
        m = base.cfg.modele(modele)
        if not m:
            await interaction.response.send_message("❌ Modèle inconnu.", ephemeral=True)
            return
        revente, source = base.estimer_revente(m, None)
        e = discord.Embed(title=f"📈 {m.nom}", color=BLEU)
        e.add_field(name="Revente estimée", value=f"**{euros(revente)}**\n*{source}*")
        e.add_field(name="Écran", value=euros(base.cout_ecran(m)))
        marche = base.prix_marche(m.nom)
        if marche:
            e.add_field(name=f"Annonces en bon état ({marche['n']})", inline=False,
                        value=f"Médiane {euros(marche['mediane'])} · la moitié entre {euros(marche['q25'])} "
                              f"et {euros(marche['q75'])}")
            par_stockage = []
            for g in (64, 128, 256, 512):
                s = base.prix_marche(m.nom, g)
                if s and s["n"] >= 3:
                    par_stockage.append(f"{g} Go : {euros(s['mediane'])} ({s['n']})")
            if par_stockage:
                e.add_field(name="Par capacité", value="\n".join(par_stockage), inline=False)
        marge_min = base.get("marge_min")
        pmax_ecran = prix_max_achat(base, m.nom, None, ["ecran"], marge_min)
        pmax_rien = prix_max_achat(base, m.nom, None, [], marge_min)
        e.add_field(name=f"Prix max à payer pour {euros(marge_min)} de marge", inline=False,
                    value=f"Écran cassé : **{euros(pmax_ecran or 0)}**\nRien à réparer : **{euros(pmax_rien or 0)}**")
        await interaction.response.send_message(embed=e, ephemeral=True)

    @tree.command(name="dernieres", description="Les dernières alertes envoyées")
    @app_commands.describe(nombre="Combien (max 20)")
    async def dernieres(interaction: discord.Interaction, nombre: app_commands.Range[int, 1, 20] = 10):
        lignes = [f"{'✅' if r['statut'] == 'achete' else '•'} [{r['titre'][:50]}]({r['url']}) : "
                  f"{euros(r['prix'])} → ~{euros(r['marge'] or 0)} · {il_y_a(r['vu_le'])}"
                  for r in base.dernieres_alertes(nombre)]
        e = discord.Embed(title="🔔 Dernières alertes", description="\n".join(lignes) or "Aucune pour l'instant.",
                          color=BLEU)
        await interaction.response.send_message(embed=e, ephemeral=True)

    # -- recherches --------------------------------------------------------
    recherche = app_commands.Group(name="recherche", description="Recherches Vinted surveillées")

    @recherche.command(name="ajouter", description="Ajoute une recherche Vinted (admins)")
    @app_commands.describe(texte="Ce que tu taperais dans Vinted, ex : iphone 13 pro",
                           prix_max="Ignorer les annonces plus chères (€)")
    @admin
    async def recherche_ajouter(interaction: discord.Interaction, texte: app_commands.Range[str, 2, 80],
                                prix_max: app_commands.Range[int, 1, 5000] | None = None):
        id_ = base.ajouter_recherche(texte, prix_max)
        await interaction.response.send_message(
            f"✅ Recherche #{id_} ajoutée : « {texte} »" + (f", max {prix_max} €" if prix_max else "")
            + "\n-# Chaque recherche = une page Vinted de plus par tour : n'en mets pas trop.", ephemeral=True)

    @recherche.command(name="liste", description="Liste des recherches surveillées")
    async def recherche_liste(interaction: discord.Interaction):
        lignes = [f"{'🟢' if r['active'] else '⏸️'} **#{r['id']}** « {r['texte']} »"
                  + (f" · max {euros(r['prix_max'])}" if r["prix_max"] else "") for r in base.recherches()]
        await interaction.response.send_message(
            embed=discord.Embed(title="🔎 Recherches", description="\n".join(lignes) or "Aucune.", color=BLEU),
            ephemeral=True)

    @recherche.command(name="supprimer", description="Supprime une recherche (admins)")
    @app_commands.autocomplete(id=auto_recherche)
    @admin
    async def recherche_supprimer(interaction: discord.Interaction, id: int):
        ok = base.supprimer_recherche(id)
        await interaction.response.send_message("🗑️ Supprimée." if ok else "❌ Recherche introuvable.", ephemeral=True)

    @recherche.command(name="activer", description="Active ou met en pause une recherche (admins)")
    @app_commands.autocomplete(id=auto_recherche)
    @admin
    async def recherche_activer(interaction: discord.Interaction, id: int, active: bool):
        ok = base.activer_recherche(id, active)
        await interaction.response.send_message(
            ("🟢 Activée." if active else "⏸️ En pause.") if ok else "❌ Recherche introuvable.", ephemeral=True)

    tree.add_command(recherche)

    # -- réglages ----------------------------------------------------------
    reglage = app_commands.Group(name="reglage", description="Réglages du bot")

    @reglage.command(name="voir", description="Affiche tous les réglages")
    async def reglage_voir(interaction: discord.Interaction):
        salon, role = base.get("salon"), base.get("role")
        e = discord.Embed(title="⚙️ Réglages", color=BLEU)
        e.add_field(name="Alertes salon", value=f"<#{salon}> dès {euros(base.get('marge_min'))}" if salon
                    else f"pas de salon · dès {euros(base.get('marge_min'))}")
        e.add_field(name="Pépites", value=f"dès {euros(base.get('marge_mp'))}" + (f"\nping <@&{role}>" if role else ""))
        e.add_field(name="Intervalle", value=texte_duree(base.get('intervalle')))
        e.add_field(name="Annonces à risque", value="cachées" if base.get("ignorer_risques") else "montrées (rouge)")
        e.add_field(name="Port", value=euros(base.get("frais_port")))
        e.add_field(name="Avis vendeur min", value=str(base.get("avis_min") or "aucun filtre"))
        budget = base.get("budget_max")
        e.add_field(name="Budget max", value=f"{budget} € port compris" if budget else "aucun")
        infos, heure = base.get("salon_infos"), base.get("heure_pieces")
        e.add_field(name="Graphique + pièces", value=(f"<#{infos}>" if infos else "salon des alertes")
                    + (f" à {heure} h" if heure >= 0 else " · désactivé"))
        e.add_field(name="Prix des pièces pour les marges",
                    value="relevés iFixit" if base.get("pieces_auto") else "les tiens (config + /reglage)")
        e.add_field(name="Pièces", inline=False,
                    value=" · ".join(f"{v} {euros(base.cout_piece(k))}" for k, v in PIECES.items()))
        e.add_field(name="Écrans", inline=False,
                    value=" · ".join(f"{m.nom.replace('iPhone ', '')} {euros(base.cout_ecran(m))}"
                                     for m in base.cfg.modeles.values()))
        await interaction.response.send_message(embed=e, ephemeral=True)

    @reglage.command(name="salon", description="Choisit le salon des alertes (par défaut : celui-ci) (admins)")
    @admin
    async def reglage_salon(interaction: discord.Interaction,
                            salon: discord.TextChannel | None = None):
        cible = salon or interaction.channel
        if cible is None or isinstance(cible, discord.DMChannel):
            await interaction.response.send_message("❌ Utilise cette commande dans un salon de serveur.", ephemeral=True)
            return
        base.set("salon", cible.id)
        await interaction.response.send_message(f"✅ Les alertes arriveront dans {cible.mention}.", ephemeral=True)

    @reglage.command(name="role", description="Rôle mentionné pour les pépites (vide = aucun) (admins)")
    @admin
    async def reglage_role(interaction: discord.Interaction, role: discord.Role | None = None):
        base.set("role", role.id if role else 0)
        await interaction.response.send_message(
            f"✅ {role.mention} sera mentionné pour les pépites." if role else "✅ Plus de mention.", ephemeral=True)

    @reglage.command(name="marge", description="Marge minimale pour une alerte dans le salon (admins)")
    @admin
    async def reglage_marge(interaction: discord.Interaction, euros_min: app_commands.Range[int, 0, 1000]):
        base.set("marge_min", euros_min)
        await interaction.response.send_message(f"✅ Alerte salon dès {euros_min} € de marge.", ephemeral=True)

    @reglage.command(name="pepite", description="Marge à partir de laquelle c'est une pépite (MP + ping) (admins)")
    @admin
    async def reglage_pepite(interaction: discord.Interaction, euros_min: app_commands.Range[int, 0, 2000]):
        base.set("marge_mp", euros_min)
        await interaction.response.send_message(f"✅ Pépite dès {euros_min} € de marge.", ephemeral=True)

    @reglage.command(name="intervalle", description="Secondes entre deux tours (30 à 3600) (admins)")
    @app_commands.describe(secondes="30 = deux fois par minute. Plus bas = plus de risque que Vinted bloque le bot")
    @admin
    async def reglage_intervalle(interaction: discord.Interaction, secondes: app_commands.Range[int, 30, 3600]):
        base.set("intervalle", secondes)
        bot.reveil.set()
        await interaction.response.send_message(f"✅ Un tour toutes les {texte_duree(secondes)}.", ephemeral=True)

    @reglage.command(name="risques", description="Montrer aussi les annonces à risque, en rouge (admins)")
    @admin
    async def reglage_risques(interaction: discord.Interaction, montrer: bool):
        base.set("ignorer_risques", not montrer)
        await interaction.response.send_message(
            "✅ Les annonces à risque seront montrées en rouge." if montrer else "✅ Les annonces à risque sont cachées.",
            ephemeral=True)

    @reglage.command(name="port", description="Frais de port que tu payes en plus (admins)")
    @admin
    async def reglage_port(interaction: discord.Interaction, euros_port: app_commands.Range[float, 0, 50]):
        base.set("frais_port", euros_port)
        await interaction.response.send_message(f"✅ Port : {euros(euros_port)}.", ephemeral=True)

    @reglage.command(name="avis_min", description="Ignorer les vendeurs avec moins d'avis (0 = pas de filtre) (admins)")
    @admin
    async def reglage_avis(interaction: discord.Interaction, nombre: app_commands.Range[int, 0, 500]):
        base.set("avis_min", nombre)
        await interaction.response.send_message(
            f"✅ Vendeurs avec moins de {nombre} avis ignorés." if nombre else "✅ Plus de filtre sur les avis.",
            ephemeral=True)

    @reglage.command(name="piece", description="Prix d'une pièce (admins)")
    @app_commands.choices(piece=CHOIX_PIECES)
    @admin
    async def reglage_piece(interaction: discord.Interaction, piece: app_commands.Choice[str],
                            prix: app_commands.Range[float, 0, 500]):
        base.interne(f"piece:{piece.value}", prix)
        await interaction.response.send_message(f"✅ {piece.name} : {euros(prix)}.", ephemeral=True)

    @reglage.command(name="ecran", description="Prix de l'écran d'un modèle (admins)")
    @app_commands.autocomplete(modele=auto_modele)
    @admin
    async def reglage_ecran(interaction: discord.Interaction, modele: str, prix: app_commands.Range[float, 0, 500]):
        m = base.cfg.modele(modele)
        if not m:
            await interaction.response.send_message("❌ Modèle inconnu.", ephemeral=True)
            return
        base.interne(f"ecran:{m.nom}", prix)
        await interaction.response.send_message(f"✅ Écran {m.nom} : {euros(prix)}.", ephemeral=True)

    @reglage.command(name="revente", description="Fixe le prix de revente d'un modèle (0 = appris automatiquement) (admins)")
    @app_commands.autocomplete(modele=auto_modele)
    @admin
    async def reglage_revente(interaction: discord.Interaction, modele: str, prix: app_commands.Range[float, 0, 3000]):
        m = base.cfg.modele(modele)
        if not m:
            await interaction.response.send_message("❌ Modèle inconnu.", ephemeral=True)
            return
        if prix > 0:
            base.interne(f"revente:{m.nom}", prix)
            msg = f"✅ Revente {m.nom} fixée à {euros(prix)}."
        else:
            base.effacer_interne(f"revente:{m.nom}")
            msg = f"✅ Revente {m.nom} : de nouveau apprise automatiquement."
        await interaction.response.send_message(msg, ephemeral=True)

    @reglage.command(name="budget", description="Prix max par téléphone, protection et port compris (0 = pas de limite) (admins)")
    @admin
    async def reglage_budget(interaction: discord.Interaction, euros_max: app_commands.Range[int, 0, 3000]):
        base.set("budget_max", euros_max)
        await interaction.response.send_message(
            f"✅ Plus d'alerte au-dessus de {euros_max} € tout compris." if euros_max else "✅ Plus de limite de budget.",
            ephemeral=True)

    @reglage.command(name="salon_infos", description="Salon du graphique des prix et des pièces (par défaut : celui-ci) (admins)")
    @admin
    async def reglage_salon_infos(interaction: discord.Interaction, salon: discord.TextChannel | None = None):
        cible = salon or interaction.channel
        if cible is None or isinstance(cible, discord.DMChannel):
            await interaction.response.send_message("❌ Utilise cette commande dans un salon de serveur.", ephemeral=True)
            return
        base.set("salon_infos", cible.id)
        await interaction.response.send_message(f"✅ Graphique et prix des pièces dans {cible.mention}.", ephemeral=True)

    @reglage.command(name="heure_infos", description="Heure du graphique + vérif des pièces (-1 = jamais) (admins)")
    @admin
    async def reglage_heure_infos(interaction: discord.Interaction, heure: app_commands.Range[int, -1, 23]):
        base.set("heure_pieces", heure)
        await interaction.response.send_message(
            f"✅ Chaque jour à partir de {heure} h." if heure >= 0 else "✅ Plus de rapport quotidien.", ephemeral=True)

    @reglage.command(name="pieces_auto", description="Calculer les marges avec les prix iFixit relevés chaque jour (admins)")
    @admin
    async def reglage_pieces_auto(interaction: discord.Interaction, actif: bool):
        base.set("pieces_auto", actif)
        await interaction.response.send_message(
            "✅ Les marges utilisent maintenant les prix iFixit du dernier relevé (tes prix `/reglage piece|ecran` "
            "restent prioritaires)." if actif else "✅ Les marges utilisent de nouveau tes prix à toi.", ephemeral=True)

    tree.add_command(reglage)
    pc_discord.enregistrer_commandes_pc(bot, admin, vue_annonce)
    autobuy.enregistrer_commandes_autobuy(bot)
    autocop.commandes(bot)
    brouillons_discord.commandes(bot)
    expert_discord.commandes(bot)
    toutes_discord.enregistrer_commande_toutes(bot, admin)
    ventes_discord.enregistrer_commandes_ventes(bot, admin)
    ram_discord.enregistrer_commandes_ram(bot, admin, vue_annonce)
    ssd_discord.enregistrer_commandes_ssd(bot, admin)
    nego_discord.enregistrer_commandes_nego(bot, admin)

    @tree.command(name="graphique", description="Courbe des prix des iPhone sur Vinted, mise à jour chaque jour")
    async def graphique_cmd(interaction: discord.Interaction, public: bool = False):
        await interaction.response.defer(ephemeral=not public, thinking=True)
        try:
            fichier, e = await graphique_discord(base)
        except ImportError:
            await interaction.followup.send("❌ Il manque matplotlib : relance `installer.bat`.", ephemeral=True)
            return
        if not fichier:
            await interaction.followup.send("Pas encore assez d'annonces pour un graphique.", ephemeral=True)
            return
        await interaction.followup.send(embed=e, file=fichier, ephemeral=not public)

    @tree.command(name="pieces", description="Prix des pièces neuves (relevés chaque jour sur iFixit)")
    @app_commands.autocomplete(modele=auto_modele)
    async def pieces_cmd(interaction: discord.Interaction, modele: str | None = None, public: bool = False):
        if modele:
            m = base.cfg.modele(modele)
            if not m:
                await interaction.response.send_message("❌ Modèle inconnu.", ephemeral=True)
                return
            await interaction.response.send_message(embed=embed_pieces_modele(base, m.nom), ephemeral=not public)
            return
        jour, lignes = base.releves_pieces(0)
        if not lignes:
            await interaction.response.send_message(
                "Pas encore de relevé : il se fait chaque jour (ou `/rapport` pour le lancer).", ephemeral=True)
            return
        precedent_jour, precedent = base.releves_pieces(1)
        liste = [pieces.PrixPiece(r["modele"], r["cle"], "", r["nom"], r["prix"], r["stock"], r["url"],
                                  bool(r["piece_seule"])) for r in lignes]
        embeds = embeds_pieces(base, liste, precedent, precedent_jour)
        await interaction.response.send_message(embeds=embeds[:1], ephemeral=not public)
        for e in embeds[1:]:
            await interaction.followup.send(embed=e, ephemeral=not public)

    @tree.command(name="rapport", description="Poste maintenant le graphique et vérifie les pièces (admins)")
    @admin
    async def rapport_cmd(interaction: discord.Interaction, pieces_aussi: bool = True):
        if bot.rapport_en_cours:
            await interaction.response.send_message("🔄 Un rapport est déjà en cours.", ephemeral=True)
            return
        salon = await bot.salon_infos()
        await interaction.response.send_message(
            f"🔄 C'est parti : le graphique arrive dans {salon.mention if salon else 'le salon'}"
            + (", les pièces dans ~10 min (une page iFixit toutes les 4 s)." if pieces_aussi else "."), ephemeral=True)
        bot._tache_rapport = asyncio.create_task(bot.rapport(pieces_aussi))  # garder la référence

    # -- MP ----------------------------------------------------------------
    mp = app_commands.Group(name="mp", description="Recevoir les meilleures affaires en message privé")

    @mp.command(name="activer", description="Recevoir en MP les affaires au-dessus d'une marge")
    @app_commands.describe(marge_min="Marge minimale (par défaut : le seuil des pépites)")
    async def mp_activer(interaction: discord.Interaction, marge_min: app_commands.Range[int, 0, 2000] | None = None):
        seuil = float(marge_min) if marge_min is not None else base.get("marge_mp")
        try:
            await interaction.user.send(f"🔔 C'est bon : tu recevras ici les affaires avec plus de **{euros(seuil)}** "
                                        "de marge estimée. `/mp desactiver` pour arrêter.")
        except discord.HTTPException:
            await interaction.response.send_message(
                "❌ Je ne peux pas t'écrire en MP. Autorise les messages privés des membres du serveur "
                "(Paramètres du serveur → Confidentialité), puis réessaie.", ephemeral=True)
            return
        base.abonner(interaction.user.id, seuil)
        await interaction.response.send_message(f"✅ MP activés dès {euros(seuil)} de marge. Je viens de t'écrire.",
                                                ephemeral=True)

    @mp.command(name="desactiver", description="Ne plus recevoir de MP")
    async def mp_desactiver(interaction: discord.Interaction):
        ok = base.desabonner(interaction.user.id)
        await interaction.response.send_message("🔕 MP désactivés." if ok else "Tu n'étais pas abonné.", ephemeral=True)

    tree.add_command(mp)

    # -- filtres -----------------------------------------------------------
    filtre = app_commands.Group(name="filtre", description="Mots et vendeurs à ignorer")

    @filtre.command(name="mot_ajouter", description="Ignorer les annonces contenant ce mot (admins)")
    @admin
    async def filtre_mot_ajouter(interaction: discord.Interaction, mot: app_commands.Range[str, 2, 40]):
        base.ajouter_filtre("mot", mot)
        await interaction.response.send_message(f"✅ Les annonces avec « {mot} » seront ignorées.", ephemeral=True)

    @filtre.command(name="mot_retirer", description="Retire un mot filtré (admins)")
    @admin
    async def filtre_mot_retirer(interaction: discord.Interaction, mot: str):
        ok = base.retirer_filtre("mot", mot)
        await interaction.response.send_message("✅ Retiré." if ok else "❌ Ce mot n'était pas filtré.", ephemeral=True)

    @filtre.command(name="vendeur_bloquer", description="Ignorer toutes les annonces d'un vendeur (admins)")
    @admin
    async def filtre_vendeur_bloquer(interaction: discord.Interaction, pseudo: app_commands.Range[str, 2, 60]):
        base.ajouter_filtre("vendeur", pseudo)
        await interaction.response.send_message(f"✅ Vendeur « {pseudo} » bloqué.", ephemeral=True)

    @filtre.command(name="vendeur_debloquer", description="Débloque un vendeur (admins)")
    @admin
    async def filtre_vendeur_debloquer(interaction: discord.Interaction, pseudo: str):
        ok = base.retirer_filtre("vendeur", pseudo)
        await interaction.response.send_message("✅ Débloqué." if ok else "❌ Ce vendeur n'était pas bloqué.",
                                                ephemeral=True)

    @filtre.command(name="liste", description="Mots et vendeurs filtrés")
    async def filtre_liste(interaction: discord.Interaction):
        e = discord.Embed(title="🚫 Filtres", color=BLEU)
        e.add_field(name="Mots", value=", ".join(base.filtres("mot")) or "aucun", inline=False)
        e.add_field(name="Vendeurs bloqués", value=", ".join(base.filtres("vendeur")) or "aucun", inline=False)
        await interaction.response.send_message(embed=e, ephemeral=True)

    tree.add_command(filtre)

    # -- suivi achats / ventes --------------------------------------------
    suivi = app_commands.Group(name="suivi", description="Tes achats, tes ventes et ton bénéfice")

    @suivi.command(name="achat", description="Ajoute un achat à ton suivi")
    @app_commands.describe(prix="Prix payé, frais et port compris", pieces="Coût des pièces (€)", quantite="Pour un lot : combien d'objets dedans")
    @app_commands.autocomplete(modele=auto_modele)
    async def suivi_achat(interaction: discord.Interaction, modele: str, prix: app_commands.Range[float, 0, 5000],
                          pieces: app_commands.Range[float, 0, 1000] = 0.0, stockage: int | None = None,
                          note: str | None = None, quantite: app_commands.Range[int, 1, 100] | None = None):
        id_ = base.ajouter_achat(interaction.user.id, modele, prix, pieces, stockage, None, note or "", quantite)
        await interaction.response.send_message(f"✅ Achat n°**{id_}** ajouté.", ephemeral=True)

    @suivi.command(name="vente", description="Indique une vente (un lot peut se vendre en plusieurs fois)")
    @app_commands.describe(id="Numéro de l'achat", prix="Prix de vente", frais="Frais de vente (port, commission...)", quantite="Pour un lot : combien tu viens d'en vendre (tout par défaut)")
    @app_commands.autocomplete(id=auto_suivi)
    async def suivi_vente(interaction: discord.Interaction, id: int, prix: app_commands.Range[float, 0, 5000],
                          frais: app_commands.Range[float, 0, 500] = 0.0, quantite: app_commands.Range[int, 1, 100] | None = None):
        lot = next((r for r in base.suivi(interaction.user.id) if r["id"] == id and r["prix_vente"] is None), None)
        if quantite is None and lot and (lot["quantite"] or 1) > 1:  # sans ça, vendre 2 barrettes sortirait les 5 du stock
            n = lot["quantite"]
            await interaction.response.send_message(f"📦 Ce lot contient encore {n} objets. Refais la commande en ajoutant `quantite` : combien viens-tu d'en vendre ? ({n} pour tout)", ephemeral=True)
            return
        benef = base.vendre(interaction.user.id, id, prix, frais, quantite, operation=getattr(interaction, "id", None))
        if benef is None:
            await interaction.response.send_message("❌ Achat introuvable dans ton suivi.", ephemeral=True)
            return
        reste = next((r for r in base.suivi(interaction.user.id) if r["id"] == id and r["prix_vente"] is None), None)
        await interaction.response.send_message(f"💰 Vendu ! Bénéfice sur cette vente : **{euros(benef)}**"
                                                + (f"\n📦 Il t'en reste {reste['quantite']}, payés {euros(reste['prix_achat'])}." if reste else ""), ephemeral=True)

    @suivi.command(name="liste", description="Ce que tu as en stock et tes ventes")
    async def suivi_liste(interaction: discord.Interaction):
        lignes = base.suivi(interaction.user.id)
        stock = [f"**n°{r['id']}** {r['modele']}{f' · il en reste {r['quantite']}' if (r['quantite'] or 1) > 1 else ''} · acheté {euros(r['prix_achat'])} + pièces {euros(r['pieces'])}"
                 f" · {il_y_a(r['achete_le'])}" for r in lignes if r["prix_vente"] is None]
        vendus = [f"**n°{r['id']}** {r['modele']} · "
                  f"{euros(r['prix_vente'] - r['frais_vente'] - r['prix_achat'] - r['pieces'])} de bénéfice"
                  for r in lignes if r["prix_vente"] is not None][:10]
        e = discord.Embed(title="💼 Ton suivi", color=BLEU)
        e.add_field(name=f"📦 En stock ({len(stock)})", value="\n".join(stock)[:1024] or "rien", inline=False)
        e.add_field(name="✅ Derniers vendus", value="\n".join(vendus)[:1024] or "rien", inline=False)
        await interaction.response.send_message(embed=e, ephemeral=True)

    @suivi.command(name="bilan", description="Ton bénéfice total")
    async def suivi_bilan(interaction: discord.Interaction):
        b = base.bilan(interaction.user.id)
        e = discord.Embed(title="📒 Ton bilan", color=VERT if b["benefice"] >= 0 else ROUGE)
        e.add_field(name="Bénéfice", value=f"**{euros(b['benefice'])}**")
        e.add_field(name="Chiffre d'affaires", value=euros(b["chiffre"]))
        e.add_field(name="Vendus", value=f"{b['vendus']} / {b['achats']}")
        e.add_field(name="Marge moyenne", value=euros(b["marge_moyenne"]))
        e.add_field(name="Meilleure vente", value=euros(b["meilleure"]))
        e.add_field(name="Temps de vente moyen",
                    value=f"{b['jours_moyens']:.1f} j" if b["jours_moyens"] is not None else "?")
        e.add_field(name="En stock", value=f"{b['en_stock']} achat(s), {euros(b['investi_stock'])} investis",
                    inline=False)
        if depenses := crm_depenses.total(base, interaction.user.id):
            e.add_field(name="Dépenses générales", value=f"{euros(depenses)} · bénéfice net **{euros(b['benefice'] - depenses)}**", inline=False)
        await interaction.response.send_message(embed=e, ephemeral=True)

    @suivi.command(name="supprimer", description="Supprime une ligne de ton suivi")
    @app_commands.autocomplete(id=auto_suivi)
    async def suivi_supprimer(interaction: discord.Interaction, id: int):
        ok = base.supprimer_suivi(interaction.user.id, id)
        await interaction.response.send_message({"supprime": "🗑️ Supprimé.", "annulee": "↩️ Vente annulée : ces objets sont de nouveau en stock."}.get(ok, "❌ Introuvable."), ephemeral=True)

    tree.add_command(suivi)


def lancer(base: Base, token: str):
    bot = ChasseurBot(base)
    try:
        bot.run(token, log_handler=None)
    except discord.LoginFailure:
        log.error("Token Discord invalide : vérifie token_discord dans config.toml.")
        raise SystemExit(1)
