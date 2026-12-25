"""Salon Discord #reglages-autocop : formulaire guidé, presets, simulateur.

Réservé au propriétaire. Activer une règle en mode autocop live exige une
confirmation en message privé, comme les autres réglages sensibles.
La publication des commandes /autocop tourne en arrière-plan pour ne jamais
bloquer le démarrage du bot.
"""
from __future__ import annotations

import asyncio
import logging
import secrets
import time
from pathlib import Path

import discord
from discord import app_commands

from filtre_iphone import LIBELLES_DEFAUTS_FORMULAIRE, RAPPEL_RED_FLAGS
import regles_autocop as R
from securite_discord import (
    REFUS_PROPRIETAIRE,
    brancher_arbre,
    cfg_pour_garde,
    est_proprietaire_discord,
    garde_interaction,
    garde_message,
    journal_refus_securite,
)
from securite_vinted import (
    CONFIRMATION_LIMITE_S,
    borner_limite_autocop,
    definir_limite_autocop,
    limite_autocop_jour,
    payload_securite,
)

SILENCE = discord.AllowedMentions.none()
NOM_SALON = "reglages-autocop"
PREFIXE = "**Réglages Autocop**"
DELAI_SYNC_AUTOCOP = 45
DELAI_RETRY_SYNC_AUTOCOP = 5
COULEUR_FORMULAIRE = 0x197968


def _cfg_salon(salon):
    return cfg_pour_garde(getattr(salon, "cfg", None), getattr(salon, "owner", None))


def _est_proprio_salon(salon, user_id):
    return est_proprietaire_discord(user_id, _cfg_salon(salon))


async def _refuser(i, action):
    journal_refus_securite(getattr(getattr(i, "user", None), "id", None), action)
    if not i.response.is_done():
        await i.response.send_message(REFUS_PROPRIETAIRE, ephemeral=True)
    else:
        await i.followup.send(REFUS_PROPRIETAIRE, ephemeral=True)


def _couleur_formulaire():
    try:
        from style_discord import couleur

        return couleur("SYSTEME")
    except Exception:
        return COULEUR_FORMULAIRE


def _prix(valeur):
    return f"{float(valeur):.2f} €"


def _euro_court(valeur):
    v = float(valeur)
    if abs(v - round(v)) < 1e-9:
        return f"{int(round(v))} €"
    return f"{v:.2f} €"


class ConfirmationAutocop(discord.ui.View):
    def __init__(self, salon, action):
        super().__init__(timeout=60)
        self.salon = salon
        self.action = action
        self.limit = time.monotonic() + 60

    async def interaction_check(self, i):
        return await garde_interaction(
            i, getattr(self.salon, "cfg", None), action="confirmation_autocop", owner_repli=self.salon.owner
        )

    @discord.ui.button(label="Confirmer", style=discord.ButtonStyle.danger)
    async def oui(self, i, button):
        await self._decider(i, True)

    @discord.ui.button(label="Annuler", style=discord.ButtonStyle.secondary)
    async def non(self, i, button):
        await self._decider(i, False)

    async def _decider(self, i, accept):
        salon = self.salon
        if i.guild is not None or not _est_proprio_salon(salon, i.user.id):
            return await _refuser(i, "confirmation_autocop_decider")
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


class EtatFormulaire:
    """État du formulaire guidé, indépendant de Discord pour les tests."""

    def __init__(self):
        self.etape = 1
        self.produit = ""
        self.modeles_iphone = []
        self.stockage_min_go = 0
        self.capacites_ram = []
        self.formats_ram = []
        self.modeles_ram = []
        self.defauts = []
        self.zero_defaut = False
        self.prix_max_article = None
        self.prix_max_livre = None
        self.marge_min_euros = None
        self.budget_jour = None
        self.source_prix = ""
        self.mode = "autobuy"
        self.prix_choisi = None
        self.marge_estimee = None

    def to_dict(self):
        return dict(
            produit=self.produit,
            modeles_iphone=list(self.modeles_iphone),
            stockage_min_go=self.stockage_min_go,
            capacites_ram=list(self.capacites_ram),
            formats_ram=list(self.formats_ram),
            modeles_ram=list(self.modeles_ram),
            defauts=list(self.defauts),
            zero_defaut=self.zero_defaut,
            prix_max_article=self.prix_max_article,
            prix_max_livre=self.prix_max_livre,
            marge_min_euros=self.marge_min_euros,
            budget_jour=self.budget_jour,
            source_prix=self.source_prix,
            mode=self.mode,
        )

    def conseil(self):
        modeles = list(self.modeles_iphone) + list(self.modeles_ram) + list(self.capacites_ram)
        defauts = ["zero"] if self.zero_defaut else list(self.defauts)
        return R.calculer_prix_max_conseille(self.produit or "iphone", modeles, defauts)


def _expand_modeles_iphone(valeurs):
    noms = []
    stockage = []
    for brut in valeurs or []:
        cle = str(brut)
        if cle.startswith("stock-"):
            try:
                stockage.append(int(cle.split("-", 1)[1]))
            except ValueError:
                pass
            continue
        for nom in R.GROUPES_MODELES_IPHONE.get(cle, ()):
            if nom not in noms:
                noms.append(nom)
        if cle.startswith("iPhone") and cle not in noms:
            noms.append(cle)
    return noms, (min(stockage) if stockage else 0)


def _parser_modeles_ram(valeurs):
    caps, formats, labels = [], [], []
    for brut in valeurs or []:
        cle = str(brut)
        if cle in ("ddr5-16", "16"):
            if "16" not in caps:
                caps.append("16")
            labels.append("DDR5 16 Go")
        elif cle in ("ddr5-32", "32"):
            if "32" not in caps:
                caps.append("32")
            labels.append("DDR5 32 Go")
        elif cle in ("dimm", "DIMM"):
            if "DIMM" not in formats:
                formats.append("DIMM")
        elif cle in ("sodimm", "SO-DIMM", "so-dimm"):
            if "SO-DIMM" not in formats:
                formats.append("SO-DIMM")
    return caps, formats, labels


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
        if not _est_proprio_salon(self.salon, i.user.id):
            return await _refuser(i, "autocop_modal_ou_bouton")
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
        if not _est_proprio_salon(self.salon, i.user.id):
            return await _refuser(i, "autocop_modal_ou_bouton")
        texte, embed = simuler(
            self.salon.root,
            self.prix.value,
            self.titre_annonce.value,
            self.description.value or self.titre_annonce.value,
        )
        await i.response.send_message(texte, embed=embed, ephemeral=True)


class ModalPrixLibre(discord.ui.Modal, title="Prix max personnalisé"):
    article = discord.ui.TextInput(label="Prix max article (€)", placeholder="190", max_length=12)
    livre = discord.ui.TextInput(label="Prix max livré (€)", placeholder="205", max_length=12)
    marge = discord.ui.TextInput(label="Marge min (€)", placeholder="95", max_length=12)
    budget = discord.ui.TextInput(label="Budget jour (€)", placeholder="200", max_length=12)

    def __init__(self, salon, formulaire):
        super().__init__(timeout=180)
        self.salon = salon
        self.formulaire = formulaire
        conseil = formulaire.etat.conseil()
        self.article.default = str(int(conseil["prix_max"]) if conseil["prix_max"] == int(conseil["prix_max"]) else conseil["prix_max"])
        self.marge.default = str(int(conseil["marge_cible"]) if conseil["marge_cible"] == int(conseil["marge_cible"]) else conseil["marge_cible"])
        self.budget.default = "50" if formulaire.etat.produit == "ddr5" else "200"
        livre = float(conseil["prix_max"]) + (
            R.FRAIS_LIVRAISON_DDR5 if formulaire.etat.produit == "ddr5" else R.FRAIS_LIVRAISON_IPHONE
        )
        self.livre.default = str(int(livre) if livre == int(livre) else round(livre, 2))

    async def on_submit(self, i):
        if not _est_proprio_salon(self.salon, i.user.id):
            return await _refuser(i, "autocop_modal_ou_bouton")
        try:
            self.formulaire.appliquer_prix_libre(
                self.article.value, self.livre.value, self.marge.value, self.budget.value
            )
        except (ValueError, TypeError) as exc:
            return await i.response.send_message(str(exc) or "Prix refusé.", ephemeral=True)
        vue = FormulaireAutocopView(self.salon, self.formulaire.etat)
        kwargs = dict(embed=vue.embed(), view=vue)
        if i.message is not None:
            await i.response.defer()
            await i.message.edit(**kwargs)
        else:
            await i.response.send_message(embed=vue.embed(), view=vue, ephemeral=True)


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
        if not _est_proprio_salon(self.salon, i.user.id):
            await _refuser(i, "autocop_vue")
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


class FormulaireAutocopView(discord.ui.View):
    """Formulaire guidé étape par étape dans #reglages-autocop."""

    def __init__(self, salon, etat=None):
        super().__init__(timeout=300)
        self.salon = salon
        self.etat = etat or EtatFormulaire()
        self._construire()

    def _construire(self):
        self.clear_items()
        etape = self.etat.etape
        if etape == 1:
            select = discord.ui.Select(
                placeholder="Étape 1 — Produit",
                min_values=1,
                max_values=1,
                options=[
                    discord.SelectOption(label="iPhone", value="iphone", description="iPhone 11 à 15"),
                    discord.SelectOption(label="RAM DDR5", value="ddr5", description="Barrettes 16 / 32 Go"),
                    discord.SelectOption(
                        label="Les deux (iPhone + RAM)",
                        value="les-deux",
                        description="Une règle iPhone et une règle DDR5",
                    ),
                ],
            )
            select.callback = self._produit
            self.add_item(select)
        elif etape == 2:
            options = []
            if self.etat.produit in ("iphone", "les-deux"):
                for valeur, label in R.OPTIONS_MODELES_IPHONE:
                    options.append(discord.SelectOption(label=label, value=valeur))
                for valeur, label, _go in R.OPTIONS_STOCKAGE:
                    options.append(discord.SelectOption(label=label, value=valeur, description="Stockage minimum optionnel"))
            if self.etat.produit in ("ddr5", "les-deux"):
                for valeur, label in R.OPTIONS_RAM:
                    options.append(discord.SelectOption(label=label, value=valeur))
            select = discord.ui.Select(
                placeholder="Étape 2 — Modèles (choix multiple)",
                min_values=1,
                max_values=min(25, len(options)),
                options=options[:25],
            )
            select.callback = self._modeles
            self.add_item(select)
            self._bouton_retour()
        elif etape == 3:
            options = [
                discord.SelectOption(label=LIBELLES_DEFAUTS_FORMULAIRE[cle][:100], value=cle)
                for cle in (
                    "zero",
                    "batterie_faible",
                    "ecran_casse",
                    "dos_casse",
                    "camera_micro_connecteur",
                    "cosmetique",
                )
            ]
            select = discord.ui.Select(
                placeholder="Étape 3 — Défauts autorisés",
                min_values=1,
                max_values=len(options),
                options=options,
            )
            select.callback = self._defauts
            self.add_item(select)
            self._bouton_retour()
        elif etape == 4:
            conseil = self.etat.conseil()
            prix = conseil["prix_max"]
            agressif = conseil["prix_max_agressif"]
            b1 = discord.ui.Button(
                label=f"✅ Utiliser le prix max conseillé ({_euro_court(prix)})"[:80],
                style=discord.ButtonStyle.success,
            )
            b1.callback = self._prix_conseille
            b2 = discord.ui.Button(
                label=f"⚡ Mode agressif (−15 %) · {_euro_court(agressif)}"[:80],
                style=discord.ButtonStyle.primary,
            )
            b2.callback = self._prix_agressif
            b3 = discord.ui.Button(
                label="✏️ Choisir mon propre prix max",
                style=discord.ButtonStyle.secondary,
            )
            b3.callback = self._prix_libre
            self.add_item(b1)
            self.add_item(b2)
            self.add_item(b3)
            self._bouton_retour()
        elif etape == 5:
            select = discord.ui.Select(
                placeholder="Étape 5 — Mode",
                min_values=1,
                max_values=1,
                options=[
                    discord.SelectOption(label="Autobuy", value="autobuy", description="Alerte 1 clic"),
                    discord.SelectOption(label="Autocop", value="autocop", description="Achat auto, confirmation MP"),
                    discord.SelectOption(label="Surveillance", value="surveillance", description="Veille seule"),
                ],
            )
            select.callback = self._mode
            self.add_item(select)
            sauver = discord.ui.Button(
                label="Enregistrer & Activer",
                style=discord.ButtonStyle.success,
            )
            sauver.callback = self._enregistrer
            self.add_item(sauver)
            aussi = discord.ui.Button(
                label="Enregistrer la règle",
                style=discord.ButtonStyle.primary,
            )
            aussi.callback = self._enregistrer
            self.add_item(aussi)
            self._bouton_retour()

    def _bouton_retour(self):
        b = discord.ui.Button(label="Retour", style=discord.ButtonStyle.secondary)
        b.callback = self._retour
        self.add_item(b)

    def embed(self):
        e = self.etat
        titres = {
            1: "Formulaire Autocop · Étape 1/5 — Produit",
            2: "Formulaire Autocop · Étape 2/5 — Modèles",
            3: "Formulaire Autocop · Étape 3/5 — Défauts autorisés",
            4: "Formulaire Autocop · Étape 4/5 — Prix max",
            5: "Formulaire Autocop · Étape 5/5 — Mode & validation",
        }
        emb = discord.Embed(title=titres.get(e.etape, "Formulaire Autocop"), color=_couleur_formulaire())
        if e.etape == 1:
            emb.description = (
                "Choisis le produit à surveiller. Aucune commande à taper : "
                "le formulaire enregistre directement la règle."
            )
        elif e.etape == 2:
            bits = []
            if e.produit in ("iphone", "les-deux"):
                bits.append(
                    "iPhone : 11, 11 Pro/Max, 12, 12 mini, 12 Pro/Max, 13, 13 mini, "
                    "13 Pro/Max, 14, 14 Plus, 14 Pro/Max, 15, 15 Plus, 15 Pro/Max. "
                    "Stockage min optionnel : 64 / 128 / 256 Go."
                )
            if e.produit in ("ddr5", "les-deux"):
                bits.append("RAM : DDR5 16 Go, DDR5 32 Go, DIMM, SO-DIMM.")
            emb.description = "\n".join(bits)
        elif e.etape == 3:
            emb.description = (
                "Coche les défauts que tu acceptes d'acheter pour réparer.\n"
                f"**{RAPPEL_RED_FLAGS}**"
            )
        elif e.etape == 4:
            conseil = e.conseil()
            emb.description = (
                "Prix max conseillé = revente estimée − coût de réparation − marge cible nette.\n\n"
                + conseil["explication"]
            )
            if e.produit == "les-deux":
                ddr = (conseil.get("par_niche") or {}).get("ddr5") or {}
                iph = (conseil.get("par_niche") or {}).get("iphone") or {}
                extra = []
                if iph:
                    extra.append(f"iPhone conseillé : {_euro_court(iph['prix_max'])}")
                if ddr:
                    extra.append(f"DDR5 conseillé : {_euro_court(ddr['prix_max'])}")
                if extra:
                    emb.add_field(name="Les deux niches", value=" · ".join(extra), inline=False)
        else:
            conseil = e.conseil()
            produit = {"iphone": "iPhone", "ddr5": "RAM DDR5", "les-deux": "iPhone + RAM"}.get(e.produit, e.produit)
            modeles = ", ".join(e.modeles_iphone + [f"DDR5 {c} Go" for c in e.capacites_ram] + e.formats_ram) or "—"
            if e.stockage_min_go:
                modeles += f" · {e.stockage_min_go} Go min"
            if e.zero_defaut:
                defauts = "0 défaut (propre + garde-fou anti-vague)"
            elif e.defauts:
                defauts = ", ".join(e.defauts)
            else:
                defauts = "aucun (RAM)"
            prix = e.prix_choisi if e.prix_choisi is not None else conseil["prix_max"]
            marge = e.marge_estimee if e.marge_estimee is not None else conseil["marge_nette_estimee"]
            mode = {"autobuy": "Autobuy", "autocop": "Autocop", "surveillance": "Surveillance"}.get(e.mode, e.mode)
            emb.description = "Vérifie le récapitulatif puis enregistre la règle."
            emb.add_field(name="Produit", value=produit, inline=True)
            emb.add_field(name="Modèles", value=modeles[:1024], inline=False)
            emb.add_field(name="Défauts autorisés", value=defauts[:1024], inline=False)
            emb.add_field(name="Prix max choisi", value=_euro_court(prix), inline=True)
            emb.add_field(name="Marge nette estimée", value=_euro_court(marge), inline=True)
            emb.add_field(name="Mode", value=mode, inline=True)
            if e.produit != "ddr5":
                emb.add_field(name="Red flags", value=RAPPEL_RED_FLAGS, inline=False)
        return emb

    def appliquer_produit(self, valeur):
        valeur = str(valeur or "").strip().lower()
        if valeur in ("ram", "ram ddr5"):
            valeur = "ddr5"
        if valeur in ("les deux", "both", "iphone+ram"):
            valeur = "les-deux"
        if valeur not in ("iphone", "ddr5", "les-deux"):
            raise ValueError("Produit inconnu")
        self.etat.produit = valeur
        self.etat.etape = 2
        return self.etat

    def appliquer_modeles(self, valeurs):
        valeurs = list(valeurs or [])
        iphones, stockage = _expand_modeles_iphone(valeurs)
        caps, formats, labels = _parser_modeles_ram(valeurs)
        if self.etat.produit in ("iphone", "les-deux") and not iphones:
            raise ValueError("Choisis au moins un modèle iPhone")
        if self.etat.produit in ("ddr5", "les-deux") and not caps:
            raise ValueError("Choisis au moins une capacité DDR5")
        self.etat.modeles_iphone = iphones
        self.etat.stockage_min_go = stockage
        self.etat.capacites_ram = caps
        self.etat.formats_ram = formats
        self.etat.modeles_ram = labels
        self.etat.etape = 4 if self.etat.produit == "ddr5" else 3
        return self.etat

    def appliquer_defauts(self, valeurs):
        valeurs = [str(x) for x in (valeurs or [])]
        if not valeurs:
            raise ValueError("Choisis au moins un type de défaut")
        if "zero" in valeurs:
            self.etat.zero_defaut = True
            self.etat.defauts = []
        else:
            self.etat.zero_defaut = False
            self.etat.defauts = valeurs
        self.etat.etape = 4
        return self.etat

    def appliquer_prix_conseille(self):
        conseil = self.etat.conseil()
        self.etat.source_prix = "conseille"
        self.etat.prix_max_article = float(conseil["prix_max"])
        self.etat.prix_choisi = float(conseil["prix_max"])
        self.etat.marge_estimee = float(conseil["marge_nette_estimee"])
        self.etat.marge_min_euros = float(conseil["marge_cible"])
        self.etat.etape = 5
        return self.etat

    def appliquer_prix_agressif(self):
        conseil = self.etat.conseil()
        self.etat.source_prix = "agressif"
        self.etat.prix_max_article = float(conseil["prix_max_agressif"])
        self.etat.prix_choisi = float(conseil["prix_max_agressif"])
        # −15 % sur le prix d'achat augmente la marge d'autant.
        gain = round(float(conseil["prix_max"]) - float(conseil["prix_max_agressif"]), 2)
        self.etat.marge_estimee = round(float(conseil["marge_nette_estimee"]) + gain, 2)
        self.etat.marge_min_euros = float(conseil["marge_cible"])
        self.etat.etape = 5
        return self.etat

    def appliquer_prix_libre(self, article, livre, marge, budget):
        def _montant(val, nom):
            try:
                n = float(str(val).replace(",", ".").replace("€", "").strip())
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{nom} invalide") from exc
            if n < 0 or n > 100000:
                raise ValueError(f"{nom} hors bornes")
            return round(n, 2)

        self.etat.prix_max_article = _montant(article, "Prix max article")
        self.etat.prix_max_livre = _montant(livre, "Prix max livré")
        self.etat.marge_min_euros = _montant(marge, "Marge min")
        self.etat.budget_jour = _montant(budget, "Budget jour")
        self.etat.source_prix = "libre"
        self.etat.prix_choisi = self.etat.prix_max_article
        conseil = self.etat.conseil()
        self.etat.marge_estimee = round(
            float(conseil["revente"]) - float(self.etat.prix_max_article) - float(conseil["cout_reparation"]),
            2,
        )
        self.etat.etape = 5
        return self.etat

    def appliquer_mode(self, mode):
        mode = str(mode or "").strip().lower()
        alias = {"autobuy": "autobuy", "autocop": "autocop", "surveillance": "surveillance"}
        if mode not in alias:
            raise ValueError("Mode inconnu")
        self.etat.mode = alias[mode]
        return self.etat

    def enregistrer(self):
        if not self.etat.source_prix:
            self.appliquer_prix_conseille()
        # Autocop live : on enregistre d'abord en autobuy, confirmation MP ensuite.
        mode_sauve = "autobuy" if self.etat.mode == "autocop" else self.etat.mode
        payload = self.etat.to_dict()
        payload["mode"] = mode_sauve
        return R.enregistrer_regles_formulaire(self.salon.root, payload)

    async def interaction_check(self, i):
        if not _est_proprio_salon(self.salon, i.user.id):
            await _refuser(i, "autocop_vue")
            return False
        return True

    async def _rafraichir(self, i):
        vue = FormulaireAutocopView(self.salon, self.etat)
        await i.response.edit_message(embed=vue.embed(), view=vue)

    async def _produit(self, i):
        try:
            self.appliquer_produit(i.data["values"][0])
        except (ValueError, KeyError, IndexError) as exc:
            return await i.response.send_message(str(exc), ephemeral=True)
        await self._rafraichir(i)

    async def _modeles(self, i):
        try:
            self.appliquer_modeles(i.data.get("values") or [])
        except ValueError as exc:
            return await i.response.send_message(str(exc), ephemeral=True)
        await self._rafraichir(i)

    async def _defauts(self, i):
        try:
            self.appliquer_defauts(i.data.get("values") or [])
        except ValueError as exc:
            return await i.response.send_message(str(exc), ephemeral=True)
        await self._rafraichir(i)

    async def _prix_conseille(self, i):
        self.appliquer_prix_conseille()
        await self._rafraichir(i)

    async def _prix_agressif(self, i):
        self.appliquer_prix_agressif()
        await self._rafraichir(i)

    async def _prix_libre(self, i):
        await i.response.send_modal(ModalPrixLibre(self.salon, self))

    async def _mode(self, i):
        try:
            self.appliquer_mode(i.data["values"][0])
        except (ValueError, KeyError, IndexError) as exc:
            return await i.response.send_message(str(exc), ephemeral=True)
        await self._rafraichir(i)

    async def _retour(self, i):
        if self.etat.etape == 4 and self.etat.produit == "ddr5":
            self.etat.etape = 2
        elif self.etat.etape > 1:
            self.etat.etape -= 1
        await self._rafraichir(i)

    async def _enregistrer(self, i):
        try:
            crees = self.enregistrer()
        except (ValueError, TypeError) as exc:
            return await i.response.send_message(str(exc) or "Enregistrement refusé.", ephemeral=True)
        ids = ", ".join(f"`{r['id']}`" for r in crees)
        if self.etat.mode == "autocop":
            await self.salon._confirmer(
                i, dict(genre="mode", id=crees[0]["id"], mode="autocop", ids=[r["id"] for r in crees])
            )
            await self.salon.actualiser()
            return
        await i.response.send_message(
            f"Règle enregistrée et activée : {ids}. Visible tout de suite dans le CRM local.",
            ephemeral=True,
        )
        await self.salon.actualiser()


class VuePresets(discord.ui.View):
    def __init__(self, salon):
        super().__init__(timeout=180)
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
            placeholder="Presets 1-clic (iPhone 11–15 / RAM DDR5)",
            options=options,
            min_values=0,
            max_values=len(options),
        )
        select.callback = self._presets
        self.add_item(select)

    async def interaction_check(self, i):
        if not _est_proprio_salon(self.salon, i.user.id):
            await _refuser(i, "autocop_vue")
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
                + ". Passe-les en autocop avec /autocop mode puis confirme en MP."
            )
        await i.response.send_message(msg, ephemeral=True)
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
            placeholder="Presets 1-clic (iPhone 11–15 / RAM DDR5)",
            options=options,
            custom_id="autocop:presets",
            min_values=0,
            max_values=len(options),
        )
        select.callback = self._presets
        self.add_item(select)

    async def interaction_check(self, i):
        if not _est_proprio_salon(self.salon, i.user.id):
            await _refuser(i, "autocop_vue")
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
                + ". Passe-les en autocop avec /autocop mode puis confirme en MP."
            )
        await i.response.send_message(msg, ephemeral=True)
        await self.salon.actualiser()

    @discord.ui.button(
        label="Configurer une règle",
        style=discord.ButtonStyle.primary,
        custom_id="autocop:form-guide",
        row=1,
    )
    async def formulaire_guide(self, i, button):
        if not _est_proprio_salon(self.salon, i.user.id):
            return await _refuser(i, "autocop_modal_ou_bouton")
        vue = FormulaireAutocopView(self.salon)
        await i.response.send_message(embed=vue.embed(), view=vue, ephemeral=True)

    @discord.ui.button(
        label="Tester une annonce (Simulateur)",
        style=discord.ButtonStyle.success,
        custom_id="autocop:form-sim",
        row=1,
    )
    async def simulateur(self, i, button):
        if not _est_proprio_salon(self.salon, i.user.id):
            return await _refuser(i, "autocop_modal_ou_bouton")
        await i.response.send_modal(ModalSimulateur(self.salon))

    @discord.ui.button(
        label="Voir mes règles",
        style=discord.ButtonStyle.secondary,
        custom_id="autocop:lister",
        row=1,
    )
    async def lister(self, i, button):
        if not _est_proprio_salon(self.salon, i.user.id):
            return await _refuser(i, "autocop_modal_ou_bouton")
        await i.response.send_message(self.salon.texte_regles(), ephemeral=True)

    @discord.ui.button(
        label="Pause d'urgence Autocop",
        style=discord.ButtonStyle.danger,
        custom_id="autocop:pause",
        row=2,
    )
    async def pause(self, i, button):
        if not _est_proprio_salon(self.salon, i.user.id):
            return await _refuser(i, "autocop_modal_ou_bouton")
        R.pause_urgence(self.salon.root, True)
        await i.response.send_message("Autocop en pause d'urgence. Aucun achat automatique.", ephemeral=True)
        await self.salon.actualiser()

    @discord.ui.button(
        label="Reprendre Autocop règles",
        style=discord.ButtonStyle.secondary,
        custom_id="autocop:reprendre",
        row=2,
    )
    async def reprendre(self, i, button):
        if not _est_proprio_salon(self.salon, i.user.id):
            return await _refuser(i, "autocop_modal_ou_bouton")
        R.pause_urgence(self.salon.root, False)
        await i.response.send_message("Pause d'urgence levée. Les règles restent soumises à config.autocop.", ephemeral=True)
        await self.salon.actualiser()

    @discord.ui.button(
        label="Créer / éditer une règle (Formulaire)",
        style=discord.ButtonStyle.secondary,
        custom_id="autocop:form-regle",
        row=2,
    )
    async def formulaire(self, i, button):
        if not _est_proprio_salon(self.salon, i.user.id):
            return await _refuser(i, "autocop_modal_ou_bouton")
        mode = getattr(self.salon, "mode_formulaire", "autobuy")
        await i.response.send_modal(ModalRegle(self.salon, mode=mode))

    @discord.ui.button(
        label="Limite autocop / jour (défaut : 2)",
        style=discord.ButtonStyle.primary,
        custom_id="autocop:limite-jour",
        row=3,
    )
    async def limite_jour(self, i, button):
        if not _est_proprio_salon(self.salon, i.user.id):
            return await _refuser(i, "autocop_limite_jour")
        await i.response.send_modal(ModalLimiteAutocop(self.salon))


class ModalLimiteAutocop(discord.ui.Modal, title="Limite autocop / jour"):
    valeur = discord.ui.TextInput(
        label="Nouvelle limite (0 à 10, défaut 2)",
        placeholder="2",
        max_length=2,
    )

    def __init__(self, salon):
        super().__init__(timeout=180)
        self.salon = salon
        self.valeur.default = str(limite_autocop_jour(salon.root, salon.cfg))

    async def on_submit(self, i):
        if not _est_proprio_salon(self.salon, i.user.id):
            return await _refuser(i, "modal_limite_autocop")
        try:
            nouvelle = borner_limite_autocop(self.valeur.value)
            if str(self.valeur.value).strip() != str(nouvelle) and not str(self.valeur.value).strip().isdigit():
                raise ValueError("Limite invalide")
            brut = int(str(self.valeur.value).strip())
            if brut < 0 or brut > 10:
                raise ValueError("La limite doit être entre 0 et 10.")
            nouvelle = brut
        except (TypeError, ValueError):
            return await i.response.send_message(
                "Limite invalide. Choisis un entier entre 0 et 10.", ephemeral=True
            )
        await self.salon.demander_limite(i, nouvelle)


class ConfirmationLimiteAutocop(discord.ui.View):
    """Confirmation MP obligatoire, 10 minutes, jeton à usage unique."""

    def __init__(self, salon, nouvelle, jeton):
        super().__init__(timeout=CONFIRMATION_LIMITE_S)
        self.salon = salon
        self.nouvelle = int(nouvelle)
        self.jeton = str(jeton)
        self.limit = time.monotonic() + CONFIRMATION_LIMITE_S
        self.utilise = False

    async def interaction_check(self, i):
        return await garde_interaction(
            i,
            getattr(self.salon, "cfg", None),
            action="confirmation_limite_mp",
            owner_repli=self.salon.owner,
        )

    @discord.ui.button(label="Valider", style=discord.ButtonStyle.danger)
    async def valider(self, i, button):
        await self._decider(i, True)

    @discord.ui.button(label="Annuler", style=discord.ButtonStyle.secondary)
    async def annuler(self, i, button):
        await self._decider(i, False)

    async def _decider(self, i, accept):
        salon = self.salon
        if i.guild is not None or not _est_proprio_salon(salon, i.user.id):
            return await _refuser(i, "confirmation_limite_decider")
        await i.response.defer()
        async with salon.lock:
            pending = getattr(salon, "pending_limite", None)
            if (
                pending is not self
                or self.utilise
                or time.monotonic() >= self.limit
                or getattr(salon, "jeton_limite", None) != self.jeton
            ):
                return await i.followup.send("Demande périmée.", ephemeral=True)
            self.utilise = True
            salon.pending_limite = None
            salon.jeton_limite = None
            self.stop()
            if accept:
                actuelle = limite_autocop_jour(salon.root, salon.cfg)
                definir_limite_autocop(salon.root, self.nouvelle, salon.cfg)
                if isinstance(salon.cfg, dict):
                    salon.cfg["max_autocops_par_jour"] = self.nouvelle
                    salon.cfg["max_checkouts_par_jour"] = self.nouvelle
                msg = (
                    f"Limite autocop / jour mise à jour : {actuelle} → {self.nouvelle}."
                )
            else:
                msg = "Modification de la limite annulée."
        await i.edit_original_response(content=msg, view=None)
        await salon.actualiser()

    async def on_timeout(self):
        if getattr(self.salon, "pending_limite", None) is self:
            self.salon.pending_limite = None
            self.salon.jeton_limite = None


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
        self.pending_limite = None
        self.jeton_limite = None
        self.lock = asyncio.Lock()
        self.mode_formulaire = "autobuy"
        self.vue = PanneauAutocop(self)
        self.tache_sync = None

    def proprietaire(self, i):
        return _est_proprio_salon(self, getattr(getattr(i, "user", None), "id", None))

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
            "Formulaire guidé étape par étape, presets 1-clic, simulateur, pause d'urgence.\n"
            "Les presets iPhone restent inactifs tant que tu ne les actives pas.\n"
            "Passer une règle en **autocop** live demande une confirmation en MP.\n"
            "La limite autocop / jour (défaut 2) ne change qu'après validation en MP.\n\n"
            + self.texte_quota()
            + "\n"
            + self.texte_regles()
        )

    def texte_quota(self):
        snap = payload_securite(self.root, self.cfg)
        return (
            f"Quota du jour : {snap['autocops_jour']}/{snap['max_autocops_par_jour']} "
            f"· protection anti-ban {'en pause' if snap['pause_antiban'].get('active') else 'active'}"
        )

    async def demander_limite(self, i, nouvelle):
        """N'applique rien tout de suite : confirmation MP obligatoire."""
        if not self.proprietaire(i):
            return await _refuser(i, "demander_limite")
        actuelle = limite_autocop_jour(self.root, self.cfg)
        if int(nouvelle) == int(actuelle):
            return await i.response.send_message(
                f"La limite est déjà {actuelle} autocop / jour.", ephemeral=True
            )
        if self.mp is None:
            return await i.response.send_message(
                "MP indisponible. La limite n'a pas été modifiée.", ephemeral=True
            )
        jeton = secrets.token_urlsafe(16)
        vue = ConfirmationLimiteAutocop(self, nouvelle, jeton)
        self.pending_limite = vue
        self.jeton_limite = jeton
        try:
            await self.mp.send(
                "**Confirmation privée requise sous 10 minutes.**\n"
                f"Limite autocop / jour : {actuelle} → **{nouvelle}**.\n"
                "Aucun changement tant que tu n'as pas cliqué Valider ici.",
                view=vue,
                allowed_mentions=SILENCE,
            )
        except discord.HTTPException:
            self.pending_limite = None
            self.jeton_limite = None
            return await i.response.send_message(
                "Message privé impossible. La limite n'a pas été modifiée.",
                ephemeral=True,
            )
        await i.response.send_message(
            "Confirme en message privé sous 10 minutes. La limite n'est pas encore appliquée.",
            ephemeral=True,
        )

    def appliquer_action(self, action):
        try:
            genre = action.get("genre")
            if genre == "preset":
                R.activer_preset(self.root, action["id"], actif=True, mode=action.get("mode"))
                return f"Preset `{action['id']}` activé."
            if genre == "mode":
                ids = action.get("ids") or [action["id"]]
                faits = []
                for ident in ids:
                    r = R.trouver(self.root, ident)
                    if not r:
                        continue
                    r["mode"] = action["mode"]
                    if action["mode"] == "autocop":
                        r["actif"] = True
                    R.upsert(self.root, r)
                    faits.append(ident)
                if not faits:
                    return "Règle introuvable."
                return "Règle " + ", ".join(f"`{x}`" for x in faits) + f" → {action['mode']}."
            if genre == "activer":
                r = R.trouver(self.root, action["id"])
                if not r:
                    return "Règle introuvable."
                r["actif"] = True
                R.upsert(self.root, r)
                return f"Règle `{action['id']}` activée."
            return "Action inconnue."
        except ValueError as exc:
            return str(exc) or "Activation autocop refusée."

    async def actualiser(self):
        if self.ch is None:
            return
        body = self.texte()
        if len(body) > 1900:
            body = body[:1900] + "…"
        self.vue = PanneauAutocop(self)
        embed = discord.Embed(
            title="Réglages Autocop",
            description=(
                "Configure tes règles avec le formulaire guidé, sans taper de commande.\n"
                "Presets 1-clic, simulateur, liste des règles et pause d'urgence restent disponibles."
            ),
            color=_couleur_formulaire(),
        )
        try:
            if self.msg is not None:
                await self.msg.edit(content=body, embed=embed, view=self.vue, allowed_mentions=SILENCE)
                return
        except discord.HTTPException:
            self.msg = None
        self.msg = await self.ch.send(body, embed=embed, view=self.vue, allowed_mentions=SILENCE)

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
            if action.get("genre") == "preset":
                R.activer_preset(self.root, action["id"], actif=True, mode="autobuy")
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
    brancher_arbre(
        tree,
        lambda: (salon_getter().cfg if salon_getter() is not None else {}),
        lambda: (salon_getter().owner if salon_getter() is not None else None),
    )

    def salon():
        s = salon_getter()
        if s is None:
            raise RuntimeError("Salon reglages-autocop indisponible")
        return s

    async def garde(i):
        s = salon_getter()
        if s is None or not _est_proprio_salon(s, i.user.id):
            await _refuser(i, "commande_autocop")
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


async def synchroniser_commandes_slash(
    tree, guild, delai=DELAI_SYNC_AUTOCOP, retry=DELAI_RETRY_SYNC_AUTOCOP
):
    """Publie les commandes slash du serveur. 45 s, puis un retry après 5 s."""
    try:
        await asyncio.wait_for(tree.sync(guild=guild), delai)
        return True
    except TimeoutError:
        logging.warning("Commandes slash : timeout après %s s, nouvel essai.", delai)
        await asyncio.sleep(retry)
        try:
            await asyncio.wait_for(tree.sync(guild=guild), delai)
            return True
        except (discord.HTTPException, TimeoutError) as exc:
            logging.warning("Commandes slash non publiées (%s)", type(exc).__name__)
            return False
    except discord.HTTPException as exc:
        logging.warning("Commandes slash non publiées (%s)", type(exc).__name__)
        return False


# Alias historique des tests /autocop.
synchroniser_commandes_autocop = synchroniser_commandes_slash


def planifier_sync_commandes(tree, guild, salon=None):
    """Lance la synchro slash en arrière-plan : le démarrage n'attend pas."""

    async def _tache():
        try:
            await synchroniser_commandes_slash(tree, guild)
        except Exception as exc:
            logging.warning("Commandes slash non publiées (%s)", type(exc).__name__)

    tache = asyncio.create_task(_tache())
    if salon is not None:
        salon.tache_sync = tache
    return tache


async def installer(client, root, owner, cfg, prive, guild, mp=None, publier=True):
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
        if publier:
            planifier_sync_commandes(tree, guild, salon)
    if ch is None:
        return salon

    @client.event
    async def on_message(message):
        if message.author.bot:
            return
        prive = getattr(message, "guild", None) is None
        dans_salon = salon.ch is not None and message.channel.id == salon.ch.id
        if not prive and not dans_salon:
            return
        if not await garde_message(
            message,
            salon.cfg,
            action="mp" if prive else "message_salon_autocop",
            owner_repli=salon.owner,
        ):
            return
        if not dans_salon:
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
