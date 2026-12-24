"""Salon Discord #reglages-autocop : presets 1-clic, pause d'urgence, simulateur.

Réservé au propriétaire. Activer une règle en mode autocop live exige une
confirmation en message privé, comme les autres réglages sensibles.
"""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

import discord
from discord import app_commands

import regles_autocop as R

SILENCE = discord.AllowedMentions.none()
NOM_SALON = "reglages-autocop"
PREFIXE = "**Réglages Autocop**"


def _prix(valeur):
    return f"{float(valeur):.2f} €"


class ConfirmationAutocop(discord.ui.View):
    def __init__(self, salon, action):
        super().__init__(timeout=60)
        self.salon = salon
        self.action = action
        self.limit = time.monotonic() + 60

    async def interaction_check(self, i):
        if i.user.id != self.salon.owner:
            await i.response.send_message("Accès refusé.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Confirmer", style=discord.ButtonStyle.danger)
    async def oui(self, i, button):
        await self._decider(i, True)

    @discord.ui.button(label="Annuler", style=discord.ButtonStyle.secondary)
    async def non(self, i, button):
        await self._decider(i, False)

    async def _decider(self, i, accept):
        salon = self.salon
        if i.guild is not None:
            return await i.response.send_message("Accès refusé.", ephemeral=True)
        await i.response.defer()
        async with salon.lock:
            if salon.pending is not self or time.monotonic() >= self.limit:
                return await i.followup.send("Demande périmée.", ephemeral=True)
            salon.pending = None
            self.stop()
            msg = salon.appliquer_action(self.action) if accept else "Modification annulée."
        await i.edit_original_response(content=msg, view=None)
        await salon.actualiser()


def appliquer_selection_presets(root, choisis):
    """Active les presets cochés et désactive ceux du catalogue décochés."""
    choisis = [str(x) for x in (choisis or []) if str(x) in R.PRESETS_AUTOCOP]
    attente_autocop = []
    for ident, preset in R.PRESETS_AUTOCOP.items():
        if ident in choisis:
            if preset.get("mode") == "autocop":
                R.activer_preset(root, ident, actif=True, mode="autobuy")
                attente_autocop.append(ident)
            else:
                R.activer_preset(root, ident, actif=True)
        else:
            existante = R.trouver(root, ident)
            if existante and existante.get("actif"):
                existante["actif"] = False
                R.upsert(root, existante)
    return dict(actifs=choisis, attente_autocop=attente_autocop)


def parser_prix_paire(texte):
    brut = str(texte or "").replace("€", " ").replace(",", ".")
    parts = [p for p in brut.replace("/", " ").split() if p]
    if not parts:
        raise ValueError("Prix max requis")
    article = float(parts[0])
    livre = float(parts[1]) if len(parts) > 1 else article
    if article < 0 or livre < 0:
        raise ValueError("Prix invalide")
    return round(article, 2), round(livre, 2)


def enregistrer_formulaire_regle(root, nom, modeles, prix, defauts, marge, mode="autobuy"):
    nom = str(nom or "").strip()
    if not nom:
        raise ValueError("Nom de règle requis")
    existante = R.trouver(root, nom)
    if existante is None:
        for r in R.lister_regles(root):
            if r.get("nom") == nom:
                existante = r
                break
    article, livre = parser_prix_paire(prix)
    liste_modeles = [x.strip() for x in str(modeles or "").split(",") if x.strip()]
    liste_defauts = [x.strip() for x in str(defauts or "").split(",") if x.strip()]
    try:
        marge_min = float(str(marge or "0").replace(",", ".").replace("€", "").strip() or 0)
    except ValueError as exc:
        raise ValueError("Marge min invalide") from exc
    niche = "custom"
    if any("iphone" in m.lower() for m in liste_modeles):
        niche = "iphone"
    elif any(m.strip() in ("16", "32") or "ddr5" in m.lower() for m in liste_modeles):
        niche = "ddr5"
    mode = mode if mode in R.MODES else "autobuy"
    data = dict(
        id=(existante or {}).get("id") or nom.lower().replace(" ", "-")[:40],
        nom=(existante or {}).get("nom") or nom,
        actif=True,
        niche=(existante or {}).get("niche") or niche,
        mode=mode,
        modeles=liste_modeles or (existante or {}).get("modeles") or [],
        prix_max_article=article,
        prix_max_livre=livre,
        defauts_autorises=liste_defauts,
        marge_min_euros=marge_min,
        garde_fou_description_vague=True,
    )
    if existante:
        fusion = dict(existante)
        fusion.update(data)
        return R.upsert(root, fusion)
    return R.upsert(root, data)


class ModalRegle(discord.ui.Modal, title="Créer / éditer une règle"):
    identite = discord.ui.TextInput(
        label="Nom ou identifiant",
        placeholder="iPhone 13 écran  ou  iphone13-ecran",
        max_length=80,
    )
    modeles = discord.ui.TextInput(
        label="Modèles (virgules)",
        placeholder="iPhone 13, iPhone 13 mini",
        required=False,
        max_length=200,
    )
    prix = discord.ui.TextInput(
        label="Prix max article / livré",
        placeholder="90 / 105",
        max_length=30,
    )
    defauts = discord.ui.TextInput(
        label="Défauts autorisés",
        placeholder="ecran_casse, cosmetique",
        required=False,
        max_length=200,
    )
    marge = discord.ui.TextInput(
        label="Marge min (€)",
        placeholder="20",
        max_length=12,
    )

    def __init__(self, salon, mode="autobuy"):
        super().__init__(timeout=180)
        self.salon = salon
        self.mode = mode if mode in R.MODES else "autobuy"

    async def on_submit(self, i):
        if i.user.id != self.salon.owner:
            return await i.response.send_message("Accès refusé.", ephemeral=True)
        try:
            cree = enregistrer_formulaire_regle(
                self.salon.root,
                self.identite.value,
                self.modeles.value,
                self.prix.value,
                self.defauts.value,
                self.marge.value,
                mode=self.mode,
            )
        except (ValueError, TypeError) as exc:
            return await i.response.send_message(str(exc) or "Formulaire refusé.", ephemeral=True)
        vue = VueModeRegle(self.salon, cree["id"])
        await i.response.send_message(
            f"Règle `{cree['id']}` enregistrée. Choisis le mode :",
            view=vue,
            ephemeral=True,
        )
        await self.salon.actualiser()


class ModalSimulateur(discord.ui.Modal, title="Tester une annonce"):
    titre_annonce = discord.ui.TextInput(label="Titre", max_length=250)
    description = discord.ui.TextInput(
        label="Description",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=1000,
    )
    prix = discord.ui.TextInput(label="Prix (€)", placeholder="90", max_length=12)

    def __init__(self, salon):
        super().__init__(timeout=180)
        self.salon = salon

    async def on_submit(self, i):
        if i.user.id != self.salon.owner:
            return await i.response.send_message("Accès refusé.", ephemeral=True)
        texte, embed = simuler(
            self.salon.root,
            self.prix.value,
            self.titre_annonce.value,
            self.description.value or self.titre_annonce.value,
        )
        await i.response.send_message(texte, embed=embed, ephemeral=True)


class VueModeRegle(discord.ui.View):
    def __init__(self, salon, ident):
        super().__init__(timeout=120)
        self.salon = salon
        self.ident = ident
        select = discord.ui.Select(
            placeholder="Mode : autocop / autobuy / surveillance",
            custom_id="autocop:mode-form",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(label="autobuy", value="autobuy", description="Alerte 1 clic"),
                discord.SelectOption(label="surveillance", value="surveillance", description="Veille seule"),
                discord.SelectOption(label="autocop", value="autocop", description="Achat auto, confirmation MP"),
            ],
        )
        select.callback = self._choisir
        self.add_item(select)

    async def interaction_check(self, i):
        if i.user.id != self.salon.owner:
            await i.response.send_message("Accès refusé.", ephemeral=True)
            return False
        return True

    async def _choisir(self, i):
        mode = i.data["values"][0]
        if mode == "autocop":
            await self.salon._confirmer(i, dict(genre="mode", id=self.ident, mode="autocop"))
            return
        texte, _ = traiter_commande(self.salon.root, f"mode {self.ident} {mode}")
        await i.response.send_message(texte, ephemeral=True)
        await self.salon.actualiser()


class PanneauAutocop(discord.ui.View):
    def __init__(self, salon):
        super().__init__(timeout=None)
        self.salon = salon
        actifs = {r["id"] for r in R.lister_regles(salon.root) if r.get("actif")}
        options = []
        for ident, preset in list(R.PRESETS_AUTOCOP.items())[:25]:
            options.append(
                discord.SelectOption(
                    label=preset["nom"][:100],
                    value=ident,
                    description=f"{preset['niche']} · {preset['mode']}"[:100],
                    default=ident in actifs,
                )
            )
        select = discord.ui.Select(
            placeholder="Choisir des presets (iPhone 11–15 / RAM DDR5)",
            options=options,
            custom_id="autocop:presets",
            min_values=0,
            max_values=len(options),
        )
        select.callback = self._presets
        self.add_item(select)

        mode = discord.ui.Select(
            placeholder="Sélecteur de mode (autocop / autobuy / surveillance)",
            custom_id="autocop:mode-panneau",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(label="autobuy", value="autobuy"),
                discord.SelectOption(label="surveillance", value="surveillance"),
                discord.SelectOption(label="autocop", value="autocop"),
            ],
        )
        mode.callback = self._mode
        self.add_item(mode)

    async def interaction_check(self, i):
        if i.user.id != self.salon.owner:
            await i.response.send_message("Accès refusé.", ephemeral=True)
            return False
        return True

    async def _presets(self, i):
        choisis = list(i.data.get("values") or [])
        resultat = appliquer_selection_presets(self.salon.root, choisis)
        msg = "Presets mis à jour : " + (", ".join(resultat["actifs"]) or "aucun")
        if resultat["attente_autocop"]:
            msg += (
                ". Presets autocop activés en autobuy par sécurité : "
                + ", ".join(resultat["attente_autocop"])
                + ". Passe-les en autocop avec le sélecteur de mode puis confirme en MP."
            )
        await i.response.send_message(msg, ephemeral=True)
        await self.salon.actualiser()

    async def _mode(self, i):
        self.salon.mode_formulaire = i.data["values"][0]
        await i.response.send_message(
            f"Mode du prochain formulaire : **{self.salon.mode_formulaire}**.",
            ephemeral=True,
        )

    @discord.ui.button(
        label="Créer / éditer une règle (Formulaire)",
        style=discord.ButtonStyle.primary,
        custom_id="autocop:form-regle",
    )
    async def formulaire(self, i, button):
        if i.user.id != self.salon.owner:
            return await i.response.send_message("Accès refusé.", ephemeral=True)
        mode = getattr(self.salon, "mode_formulaire", "autobuy")
        await i.response.send_modal(ModalRegle(self.salon, mode=mode))

    @discord.ui.button(
        label="Tester une annonce (Simulateur)",
        style=discord.ButtonStyle.success,
        custom_id="autocop:form-sim",
    )
    async def simulateur(self, i, button):
        if i.user.id != self.salon.owner:
            return await i.response.send_message("Accès refusé.", ephemeral=True)
        await i.response.send_modal(ModalSimulateur(self.salon))

    @discord.ui.button(label="Pause d'urgence Autocop", style=discord.ButtonStyle.danger, custom_id="autocop:pause")
    async def pause(self, i, button):
        if i.user.id != self.salon.owner:
            return await i.response.send_message("Accès refusé.", ephemeral=True)
        R.pause_urgence(self.salon.root, True)
        await i.response.send_message("Autocop en pause d'urgence. Aucun achat automatique.", ephemeral=True)
        await self.salon.actualiser()

    @discord.ui.button(label="Reprendre Autocop règles", style=discord.ButtonStyle.secondary, custom_id="autocop:reprendre")
    async def reprendre(self, i, button):
        if i.user.id != self.salon.owner:
            return await i.response.send_message("Accès refusé.", ephemeral=True)
        R.pause_urgence(self.salon.root, False)
        await i.response.send_message("Pause d'urgence levée. Les règles restent soumises à config.autocop.", ephemeral=True)
        await self.salon.actualiser()

    @discord.ui.button(label="Lister les règles", style=discord.ButtonStyle.secondary, custom_id="autocop:lister")
    async def lister(self, i, button):
        if i.user.id != self.salon.owner:
            return await i.response.send_message("Accès refusé.", ephemeral=True)
        await i.response.send_message(self.salon.texte_regles(), ephemeral=True)


class SalonAutocop:
    def __init__(self, root, owner, cfg, channel, prive, mp=None):
        self.root = Path(root)
        self.owner = int(owner)
        self.cfg = cfg
        self.ch = channel
        self.prive = prive
        self.mp = mp
        self.msg = None
        self.pending = None
        self.lock = asyncio.Lock()
        self.mode_formulaire = "autobuy"
        self.vue = PanneauAutocop(self)

    def proprietaire(self, i):
        return i.user.id == self.owner

    def texte_regles(self):
        etat = R.charger(self.root)
        lignes = []
        if etat.get("pause_urgence"):
            lignes.append("⏸️ Pause d'urgence active.")
        for r in etat.get("regles") or []:
            etat_r = "active" if r.get("actif") else "inactive"
            lignes.append(
                f"• `{r['id']}` · {r['nom']} · {r['mode']} · {etat_r} · "
                f"max {_prix(r.get('prix_max_article') or 0)}"
            )
        return "\n".join(lignes) or "Aucune règle."

    def texte(self):
        return (
            PREFIXE + "\n"
            "Menu multi-presets, formulaires Discord, simulateur, pause d'urgence.\n"
            "Les presets iPhone restent inactifs tant que tu ne les actives pas.\n"
            "Passer une règle en **autocop** live demande une confirmation en MP.\n\n"
            + self.texte_regles()
        )

    def appliquer_action(self, action):
        genre = action.get("genre")
        if genre == "preset":
            R.activer_preset(self.root, action["id"], actif=True, mode=action.get("mode"))
            return f"Preset `{action['id']}` activé."
        if genre == "mode":
            r = R.trouver(self.root, action["id"])
            if not r:
                return "Règle introuvable."
            r["mode"] = action["mode"]
            if action["mode"] == "autocop":
                r["actif"] = True
            R.upsert(self.root, r)
            return f"Règle `{action['id']}` → {action['mode']}."
        if genre == "activer":
            r = R.trouver(self.root, action["id"])
            if not r:
                return "Règle introuvable."
            r["actif"] = True
            R.upsert(self.root, r)
            return f"Règle `{action['id']}` activée."
        return "Action inconnue."

    async def actualiser(self):
        if self.ch is None:
            return
        body = self.texte()
        if len(body) > 1900:
            body = body[:1900] + "…"
        self.vue = PanneauAutocop(self)
        try:
            if self.msg is not None:
                await self.msg.edit(content=body, view=self.vue, allowed_mentions=SILENCE)
                return
        except discord.HTTPException:
            self.msg = None
        self.msg = await self.ch.send(body, view=self.vue, allowed_mentions=SILENCE)

    async def demander_preset(self, i, ident):
        preset = R.PRESETS_AUTOCOP.get(ident)
        if not preset:
            return await i.response.send_message("Preset inconnu.", ephemeral=True)
        if preset.get("mode") == "autocop":
            await self._confirmer(i, dict(genre="preset", id=ident, mode="autocop"))
            return
        R.activer_preset(self.root, ident, actif=True)
        await i.response.send_message(f"Preset `{ident}` activé en mode {preset.get('mode')}.", ephemeral=True)
        await self.actualiser()

    async def _confirmer(self, i, action):
        if self.mp is None:
            R.activer_preset(self.root, action["id"], actif=True, mode="autobuy") if action.get("genre") == "preset" else None
            return await i.response.send_message(
                "MP indisponible : le preset est activé en autobuy par sécurité.",
                ephemeral=True,
            )
        vue = ConfirmationAutocop(self, action)
        self.pending = vue
        await self.mp.send(
            "Confirme l'activation Autocop live (achat autonome si le pilote est armé).",
            view=vue,
            allowed_mentions=SILENCE,
        )
        await i.response.send_message("Confirme en message privé pour activer le mode autocop.", ephemeral=True)

    async def traiter_texte(self, contenu):
        return traiter_commande(self.root, contenu)


def traiter_commande(root, contenu):
    """Commandes texte / slash équivalentes. Retourne (texte, embed|None)."""
    brut = " ".join(str(contenu or "").split())
    if brut.startswith("/"):
        brut = brut[1:]
    if brut.lower().startswith("autocop"):
        brut = brut[7:].strip()
    if not brut:
        return "Usage : autocop lister | preset | prix | mode | activer | desactiver | supprimer | ajouter | simuler", None
    parts = brut.split()
    cmd = parts[0].lower()
    args = parts[1:]
    try:
        if cmd == "lister":
            lignes = []
            for r in R.lister_regles(root):
                lignes.append(
                    f"{r['id']} · {r['nom']} · {r['mode']} · {'on' if r['actif'] else 'off'} · "
                    f"{r.get('prix_max_article')} €"
                )
            return "\n".join(lignes) or "Aucune règle.", None
        if cmd == "preset" and args:
            ident = args[0]
            preset = R.PRESETS_AUTOCOP.get(ident)
            if not preset:
                return "Preset inconnu.", None
            mode = preset.get("mode")
            # En API texte, un preset autocop est ajouté inactif en live : activer
            # réellement le mode autocop passe par la confirmation Discord.
            if mode == "autocop":
                R.activer_preset(root, ident, actif=True, mode="autobuy")
                return (
                    f"Preset `{ident}` ajouté en autobuy. Passe-le en autocop avec "
                    f"`/autocop mode {ident} autocop` puis confirme en MP.",
                    None,
                )
            R.activer_preset(root, ident, actif=True)
            return f"Preset `{ident}` activé.", None
        if cmd == "prix" and len(args) >= 2:
            r = R.trouver(root, args[0])
            if not r:
                return "Règle introuvable.", None
            r["prix_max_article"] = float(str(args[1]).replace(",", ".").replace("€", ""))
            if len(args) >= 3:
                r["prix_max_livre"] = float(str(args[2]).replace(",", ".").replace("€", ""))
            R.upsert(root, r)
            return f"Prix max `{args[0]}` mis à jour.", None
        if cmd == "mode" and len(args) >= 2:
            r = R.trouver(root, args[0])
            if not r:
                if args[0] in R.PRESETS_AUTOCOP:
                    R.activer_preset(root, args[0], actif=False)
                    r = R.trouver(root, args[0])
                else:
                    return "Règle introuvable.", None
            mode = args[1].lower()
            if mode not in R.MODES:
                return "Mode inconnu.", None
            r["mode"] = mode
            R.upsert(root, r)
            extra = " Confirmation MP requise côté Discord pour l'autocop live." if mode == "autocop" else ""
            return f"Mode `{args[0]}` → {mode}.{extra}", None
        if cmd in ("activer", "desactiver", "supprimer") and args:
            ident = args[0]
            if cmd == "supprimer":
                R.supprimer(root, ident)
                return f"Règle `{ident}` supprimée.", None
            r = R.trouver(root, ident)
            if not r:
                if ident in R.PRESETS_AUTOCOP and cmd == "activer":
                    R.activer_preset(root, ident, actif=True)
                    return f"Preset `{ident}` activé.", None
                return "Règle introuvable.", None
            r["actif"] = cmd == "activer"
            R.upsert(root, r)
            return f"Règle `{ident}` {'activée' if r['actif'] else 'désactivée'}.", None
        if cmd == "ajouter":
            nom = " ".join(args) or "Règle custom"
            cree = R.upsert(
                root,
                dict(nom=nom, niche="custom", mode="surveillance", actif=False, mots_requis=args[:3]),
            )
            return f"Règle custom `{cree['id']}` créée (inactive, surveillance).", None
        if cmd == "simuler":
            return _simuler_texte(root, brut[len("simuler") :].strip())
    except (ValueError, TypeError) as exc:
        return str(exc) or "Commande refusée.", None
    return "Commande inconnue. Essaie `autocop lister`.", None


def _simuler_texte(root, reste):
    if not reste:
        return "Usage : autocop simuler <prix> <titre> | <description>", None
    morceaux = reste.split(" ", 1)
    prix = morceaux[0].replace("€", "").replace(",", ".")
    suite = morceaux[1] if len(morceaux) > 1 else ""
    if "|" in suite:
        titre, desc = [x.strip() for x in suite.split("|", 1)]
    else:
        titre, desc = suite, suite
    return simuler(root, prix, titre, desc)


def simuler(root, prix, titre, description="", avis=None, note=None):
    annonce = dict(
        titre=titre or "",
        description=description or titre or "",
        prix=prix,
        avis_vendeur=avis,
        note_vendeur=note,
    )
    dec = R.evaluer_annonce_regles(annonce, R.lister_regles(root), R.charger_compteurs(root))
    embed = embed_decision(dec, titre, prix)
    texte = (
        f"Verdict **{dec.decision}** · score {dec.score_confiance}/100 · "
        f"marge {dec.marge_nette:.2f} € · ROI {dec.roi_pct:.2f} %"
    )
    if dec.raison_downgrade:
        texte += "\n" + dec.raison_downgrade
    return texte, embed


def embed_decision(dec, titre="", prix=""):
    try:
        from style_discord import embed_decision_simu

        return embed_decision_simu(dec, titre, prix)
    except Exception:
        e = discord.Embed(
            title=f"Simulateur · {dec.decision.upper()}",
            description=discord.utils.escape_markdown(str(titre or ""))[:500],
            color=0xC0392B if dec.decision == "rejet" else (0xE0B15A if dec.decision == "autobuy" else 0x197968),
        )
        e.add_field(name="Règle", value=(dec.regle or {}).get("nom") or "aucune", inline=True)
        e.add_field(name="Score anti-arnaque", value=f"{dec.score_confiance}/100", inline=True)
        e.add_field(name="Modèle", value=dec.modele or "—", inline=True)
        e.add_field(name="Défauts", value=", ".join(dec.defauts) or "aucun", inline=False)
        e.add_field(name="Red flags", value=", ".join(dec.red_flags) or "aucun", inline=False)
        e.add_field(name="Coût réparation", value=f"{dec.cout_reparation:.2f} €", inline=True)
        e.add_field(name="Marge nette", value=f"{dec.marge_nette:.2f} €", inline=True)
        e.add_field(name="ROI", value=f"{dec.roi_pct:.2f} %", inline=True)
        if dec.raison_downgrade:
            e.add_field(name="Garde-fou", value=dec.raison_downgrade, inline=False)
        if dec.explications:
            e.add_field(name="Détail", value="\n".join(dec.explications)[:1000], inline=False)
        if prix != "":
            e.set_footer(text=f"Prix testé : {prix}")
        return e


def enregistrer_commandes(client, salon_getter, guild=None):
    portee = {} if guild is None else {"guild": guild}
    tree = getattr(client, "tree", None)
    if tree is None:
        tree = app_commands.CommandTree(client)
        client.tree = tree

    def salon():
        s = salon_getter()
        if s is None:
            raise RuntimeError("Salon reglages-autocop indisponible")
        return s

    async def garde(i):
        s = salon_getter()
        if s is None or i.user.id != s.owner:
            await i.response.send_message("Accès refusé.", ephemeral=True)
            return None
        return s

    existant = tree.get_command("autocop", guild=guild)
    if existant is not None:
        return tree

    groupe = app_commands.Group(
        name="autocop",
        description="Règles Autocop programmables et simulateur",
        default_permissions=discord.Permissions(administrator=True),
    )

    @groupe.command(name="lister", description="Lister les règles Autocop")
    async def lister(interaction: discord.Interaction):
        s = await garde(interaction)
        if s is None:
            return
        texte, _ = traiter_commande(s.root, "lister")
        await interaction.response.send_message(texte, ephemeral=True)

    @groupe.command(name="preset", description="Ajouter ou activer un preset 1-clic")
    async def preset(interaction: discord.Interaction, ident: str):
        s = await garde(interaction)
        if s is None:
            return
        if ident in R.PRESETS_AUTOCOP and R.PRESETS_AUTOCOP[ident].get("mode") == "autocop":
            await s.demander_preset(interaction, ident)
            await s.actualiser()
            return
        texte, _ = traiter_commande(s.root, f"preset {ident}")
        await interaction.response.send_message(texte, ephemeral=True)
        await s.actualiser()

    @groupe.command(name="prix", description="Régler le prix max d'une règle")
    async def prix(interaction: discord.Interaction, ident: str, prix_max: str, prix_livre: str = ""):
        s = await garde(interaction)
        if s is None:
            return
        cmd = f"prix {ident} {prix_max}" + (f" {prix_livre}" if prix_livre else "")
        texte, _ = traiter_commande(s.root, cmd)
        await interaction.response.send_message(texte, ephemeral=True)
        await s.actualiser()

    @groupe.command(name="mode", description="Changer le mode d'une règle")
    @app_commands.choices(
        mode=[
            app_commands.Choice(name="autocop", value="autocop"),
            app_commands.Choice(name="autobuy", value="autobuy"),
            app_commands.Choice(name="surveillance", value="surveillance"),
        ]
    )
    async def mode(interaction: discord.Interaction, ident: str, mode: app_commands.Choice[str]):
        s = await garde(interaction)
        if s is None:
            return
        if mode.value == "autocop":
            await s._confirmer(interaction, dict(genre="mode", id=ident, mode="autocop"))
            return
        texte, _ = traiter_commande(s.root, f"mode {ident} {mode.value}")
        await interaction.response.send_message(texte, ephemeral=True)
        await s.actualiser()

    @groupe.command(name="activer", description="Activer une règle")
    async def activer(interaction: discord.Interaction, ident: str):
        s = await garde(interaction)
        if s is None:
            return
        r = R.trouver(s.root, ident)
        if r and r.get("mode") == "autocop":
            await s._confirmer(interaction, dict(genre="activer", id=ident))
            return
        texte, _ = traiter_commande(s.root, f"activer {ident}")
        await interaction.response.send_message(texte, ephemeral=True)
        await s.actualiser()

    @groupe.command(name="desactiver", description="Désactiver une règle")
    async def desactiver(interaction: discord.Interaction, ident: str):
        s = await garde(interaction)
        if s is None:
            return
        texte, _ = traiter_commande(s.root, f"desactiver {ident}")
        await interaction.response.send_message(texte, ephemeral=True)
        await s.actualiser()

    @groupe.command(name="supprimer", description="Supprimer une règle")
    async def supprimer(interaction: discord.Interaction, ident: str):
        s = await garde(interaction)
        if s is None:
            return
        texte, _ = traiter_commande(s.root, f"supprimer {ident}")
        await interaction.response.send_message(texte, ephemeral=True)
        await s.actualiser()

    @groupe.command(name="ajouter", description="Créer une règle custom")
    async def ajouter(interaction: discord.Interaction, nom: str, niche: str = "custom"):
        s = await garde(interaction)
        if s is None:
            return
        cree = R.upsert(
            s.root,
            dict(nom=nom, niche=niche if niche in R.NICHES else "custom", mode="surveillance", actif=False),
        )
        await interaction.response.send_message(f"Règle `{cree['id']}` créée.", ephemeral=True)
        await s.actualiser()

    @groupe.command(name="simuler", description="Simuler une annonce contre les règles")
    async def simuler_cmd(interaction: discord.Interaction, prix: str, titre: str, description: str = ""):
        s = await garde(interaction)
        if s is None:
            return
        if "|" in titre and not description:
            titre, description = [x.strip() for x in titre.split("|", 1)]
        texte, embed = simuler(s.root, prix, titre, description or titre)
        await interaction.response.send_message(texte, embed=embed, ephemeral=True)

    tree.add_command(groupe, **portee)
    return tree


async def installer(client, root, owner, cfg, prive, guild, mp=None):
    matches = [c for c in guild.text_channels if c.name == NOM_SALON]
    if (
        not matches
        and getattr(guild.me, "guild_permissions", None)
        and guild.me.guild_permissions.manage_channels
    ):
        perms = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            guild.me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True
            ),
        }
        matches = [
            await guild.create_text_channel(
                NOM_SALON, overwrites=perms, reason="Réglages privés Autocop programmable"
            )
        ]
    ch = matches[0] if len(matches) == 1 and prive(matches[0], int(owner)) else None
    salon = SalonAutocop(root, owner, cfg, ch, prive, mp)
    R.charger(root)
    if isinstance(client, discord.Client):
        tree = enregistrer_commandes(client, lambda: salon, guild)
        try:
            await asyncio.wait_for(tree.sync(guild=guild), 15)
        except (discord.HTTPException, TimeoutError) as exc:
            logging.warning("Commandes /autocop non publiées (%s)", type(exc).__name__)
    if ch is None:
        return salon

    @client.event
    async def on_message(message):
        if message.author.bot or salon.ch is None:
            return
        if message.channel.id != salon.ch.id:
            return
        if message.author.id != salon.owner:
            return
        texte = (message.content or "").strip()
        if not texte:
            return
        if not texte.lower().lstrip("/").startswith("autocop"):
            return
        reponse, embed = await salon.traiter_texte(texte)
        kwargs = dict(content=reponse[:1900], allowed_mentions=SILENCE)
        if embed is not None:
            kwargs["embed"] = embed
        await message.channel.send(**kwargs)
        await salon.actualiser()

    if salon.ch.permissions_for(guild.me).read_message_history:
        async for message in salon.ch.history(limit=40):
            if message.author.id == client.user.id and (message.content or "").startswith(PREFIXE):
                salon.msg = message
                break
    await salon.actualiser()
    return salon
