"""Bot Discord uniquement sur clic. Aucun import du bot historique."""

import asyncio
import importlib
from acces_discord import connexion
import json
import logging
import multiprocessing as mp
import sqlite3
import time
from pathlib import Path

import discord
from playwright.async_api import async_playwright

import reglages
from achat import Achat, permitted, reprendre_simulations, simulation_active
from assistant_ram import serve
from journal_arret import cause, noter_arret
from plateformes import est_url_vinted
from searcher import JOURNAL, ROOT, config, database, fresh, plafond_livre_centimes
from salon_reglages import brancher_alertes
from securite_discord import (
    REFUS_PROPRIETAIRE,
    cfg_pour_garde,
    est_proprietaire_discord,
    garde_interaction,
    journal_refus_securite,
)

LOG = logging.getLogger("achat")
DELAI_BASE_VERROUILLEE = 1.0


def base_verrouillee(exc):
    """Vrai pour un verrou passager. Table absente, fichier illisible ou droits : faux."""
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    code = getattr(exc, "sqlite_errorcode", None)
    if code is not None:  # l'octet bas est le code de base, le reste un code étendu
        return (code & 0xFF) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
    texte = str(exc).lower()
    return "locked" in texte or "busy" in texte


class Ping(discord.ui.View):
    def __init__(self, engine, x):
        super().__init__(timeout=90)
        self.engine, self.x = engine, x
        self.message_id = None
        self.used = False
        self.simulation = simulation_active(engine.cfg)
        if self.simulation:
            self.buy.label = "AUTOBUY · simulation"

    async def interaction_check(self, i):
        return await garde_interaction(
            i, self.engine.cfg, action="bouton_autobuy", owner_repli=self.engine.cfg.get("proprietaire_id")
        )

    @discord.ui.button(label="AUTOBUY", style=discord.ButtonStyle.danger)
    async def buy(self, i, button):
        start = time.perf_counter()
        cfg = self.engine.cfg
        if not est_proprietaire_discord(
            i.user.id, cfg_pour_garde(cfg, cfg.get("proprietaire_id"))
        ):
            journal_refus_securite(i.user.id, "bouton_autobuy")
            await i.response.send_message(REFUS_PROPRIETAIRE, ephemeral=True)
            return
        if (
            i.guild_id is not None
            or i.channel_id != cfg["mp_id"]
            or not i.message
            or not self.message_id
            or i.message.id != self.message_id
            or i.message.author.id != i.client.user.id
            or self.used
        ):
            await i.response.send_message(
                "Clic non autorisé ou déjà utilisé.", ephemeral=True
            )
            return
        if self.simulation != simulation_active(cfg):
            # Un bouton affiché « simulation » ne doit jamais payer après un passage en réel.
            await i.response.send_message(
                "Le mode a changé depuis cette alerte. Attends la suivante.", ephemeral=True
            )
            return
        self.used = True
        try:
            await i.response.defer(ephemeral=True, thinking=True)
        except Exception:
            LOG.warning("Accusé Discord impossible. Achat annulé.")
            return
        try:
            result = await self.engine.execute(self.x)
        except Exception as exc:
            LOG.warning("Interruption %s", type(exc).__name__)
            result = "Parcours interrompu. Vérifie Edge avant tout autre achat. Aucun nouvel essai automatique."
        LOG.info(
            "Version %s, clic → résultat %.1f ms",
            self.x["id"],
            (time.perf_counter() - start) * 1000,
        )
        try:
            await i.followup.send(result, ephemeral=True)
        except discord.HTTPException:
            LOG.warning("Résultat non remis. Vérifier Edge.")
        button.disabled = True
        self.stop()
        try:
            await i.message.edit(view=self)
        except discord.HTTPException:
            pass


def _prix_en_baisse(root, x):
    """Vrai si la version précédente de cette annonce était plus chère."""
    if not x.get("id"):
        return False
    with database(root) as db:
        avant = db.execute("SELECT data FROM events WHERE url=? AND id<? ORDER BY id DESC LIMIT 1",
                           (x.get("url"), x["id"])).fetchone()
    return bool(avant) and x["prix"] < json.loads(avant[0]).get("prix", 0)


def _cle_prix_signale(x):
    """Même vendeur, même titre, même prix : une republication de l'annonce déjà signalée."""
    import unicodedata

    titre = unicodedata.normalize("NFKD", str(x.get("titre") or "").casefold())
    titre = "".join(c for c in titre if c.isalnum())
    prix = x.get("prix")
    if not titre or type(prix) is not int:
        return None
    vendeur = str(x.get("vendeur") or "").strip().casefold().replace(":", "")
    return f"prix-signale:{vendeur}:{titre}:{prix}"


def _cle_url_signalee(x):
    url = str(x.get("url") or "").split("?")[0].rstrip("/")
    return "url-signalee:" + url if url else None


def _deja_signale_a_ce_prix(root, x):
    """Vrai si une baisse a déjà été signalée, puis l'annonce est republiée à ce prix."""
    cle = _cle_prix_signale(x)
    url = _cle_url_signalee(x)
    if not cle or not url:
        return False
    cle = "baisse:" + cle
    import sqlite3
    from contextlib import closing

    chemin = Path(root) / "notifications_rentabilite.sqlite"
    if not chemin.exists():
        return False
    with closing(sqlite3.connect(chemin)) as db:
        try:
            meme_prix = db.execute("SELECT 1 FROM notifications WHERE cle=?", (cle,)).fetchone()
            meme_url = db.execute("SELECT 1 FROM notifications WHERE cle=?", (url,)).fetchone()
        except sqlite3.OperationalError:
            return False
        return meme_prix is not None and meme_url is None


def _memoriser_prix_signale(root, x, baisse=False):
    prix = _cle_prix_signale(x)
    cles = [c for c in (_cle_url_signalee(x), ("baisse:" + prix) if baisse and prix else None) if c]
    if not cles:
        return
    import sqlite3
    from contextlib import closing

    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(root / "notifications_rentabilite.sqlite")) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS notifications (cle TEXT PRIMARY KEY)")
        db.executemany("INSERT OR IGNORE INTO notifications VALUES (?)", [(c,) for c in cles])


def _a_verifier(engine, x):
    """RAM à la capacité douteuse : alerte sans bouton, une seule fois sauf baisse de prix."""
    from moteur_rentabilite import deja_notifiee

    if (engine.root / "STOP").exists() or (engine.root / "PAUSE").exists():
        return False
    if x["disponible"] is not True or not 0 <= time.time() - x["ts"] <= 90:
        return False
    return not deja_notifiee(engine.root, x) or _prix_en_baisse(engine.root, x)


async def notify(channel, engine, x):
    a_verifier = bool(x.get("capacite_a_verifier"))
    if not (_a_verifier(engine, x) if a_verifier else engine.valid(x)):
        return
    # Déjà relancée pour une baisse : republication au même prix, pas de nouvelle alerte.
    # L'avis de Claude peut encore partir : le vendeur n'est pas toujours connu.
    if _deja_signale_a_ce_prix(engine.root, x) and not _prix_en_baisse(engine.root, x):
        import avis_claude

        await asyncio.to_thread(avis_claude.proposer, engine.root, x)
        return
    rent = (x or {}).get("rentabilite")
    fonctionne = False
    from moteur_rentabilite import est_iphone, statut_annonce
    if not isinstance(rent, dict) and est_iphone(x or {}):
        rent = statut_annonce(x, engine.root)
    if isinstance(rent, dict):
        from moteur_rentabilite import deja_notifiee, marquer_notifiee
        from notification_rentabilite import formater, memoriser, notifier_si_confirmee

        class _SansLimite:
            def proposer(self, *a, **k):
                return True, ""

        from alerte_fonctionne import a_signaler, libelle

        # Une baisse de prix rappelle une bonne affaire déjà vue.
        baisse = a_signaler(rent) and _prix_en_baisse(engine.root, x)
        if deja_notifiee(engine.root, x) and not baisse:
            return
        if not a_signaler(rent):
            engine._revue_rentabilite = getattr(engine, "_revue_rentabilite", 0) + 1
            _reporter = False
            try:
                import asyncio as _aio
                from verdict_ia import charger as _cfg_ia, est_candidat, evaluer_candidat, action as _action_ia, message as _msg_ia
                _cia = _cfg_ia(engine.root)
                if est_candidat(rent, _cia, x):
                    _v = await _aio.to_thread(evaluer_candidat, engine.root, x, rent)
                    if _v and (_v.get("reporte") or _v.get("erreur") in ("quota", "timeout")):
                        _reporter = True
                    _act = _action_ia(_v, _cia)
                    if _act in ("ping", "achat_et_ping"):
                        try:
                            from embed_alerte_iphone import embed as _embed_iphone
                            await channel.send(_msg_ia(_v, rent, x), embed=_embed_iphone(x, engine.root, verdict=_v))
                        except Exception:
                            await channel.send(_msg_ia(_v, rent, x))
                    if _act == "achat_et_ping":
                        ids = getattr(engine, "_ia_achat_ids", None)
                        if ids is None:
                            ids = set()
                            engine._ia_achat_ids = ids
                        ids.add(str(x.get("id") or x.get("url") or ""))
            except Exception:
                pass
            if not _reporter:
                marquer_notifiee(engine.root, x)
            return
        texte = (formater(rent, x) if baisse
                 else notifier_si_confirmee(engine.root, rent, x, antispam=_SansLimite()))
        if baisse:
            memoriser(engine.root, rent, x)
        marquer_notifiee(engine.root, x)
        if not texte:
            if rent.get("republication") == "incertaine":
                # Vendeur inconnu : pas de second ping, mais l'avis de Claude part quand même.
                import avis_claude

                await asyncio.to_thread(avis_claude.proposer, engine.root, x)
            return
        fonctionne = bool(libelle(rent))  # alerte à achat manuel
        if rent.get("pepite") and engine.cfg.get("proprietaire_id"):
            texte = f"<@{engine.cfg['proprietaire_id']}> 🔥 PÉPITE (marge {rent.get('profit')} €)\n" + texte
        x["_description_vendeur"] = str(x.get("description") or "")
        x["description"] = texte + "\n" + str(x.get("description") or "")
    from antispam_discord import AntiSpam
    lim = getattr(engine, "_antispam", None)
    if lim is None:
        lim = AntiSpam(engine.cfg.get("antispam_max_par_minute", 5))
        engine._antispam = lim
    texte = str((x or {}).get("titre") or "")
    ok, _ = lim.proposer(texte, cle="annonces")
    if not ok:
        engine._antispam_attente = True
        if not getattr(engine, "_antispam_tache", None) or engine._antispam_tache.done():
            async def _flush():
                await asyncio.sleep(60)
                resume = lim.vider_resume()
                engine._antispam_attente = False
                if resume:
                    await channel.send(resume)
            engine._antispam_tache = asyncio.create_task(_flush())
        return
    if getattr(engine, "_antispam_attente", False):
        resume = lim.vider_resume()
        engine._antispam_attente = False
        if resume:
            await channel.send(resume)
    cfg = engine.cfg
    owner = discord.Object(id=cfg["proprietaire_id"])
    # Le moteur ne sait acheter que sur Vinted : ailleurs, aucun bouton.
    manuel = a_verifier or fonctionne or not est_url_vinted(x.get("url"))
    view = None if manuel else Ping(engine, x)
    cap = plafond_livre_centimes(cfg) / 100
    title = discord.utils.escape_markdown(x["titre"])
    desc = discord.utils.escape_markdown(x["description"][:550])
    action = (
        "Achat manuel : le bot n'achète jamais ce type d'annonce."
        if fonctionne
        else "Achat manuel — Leboncoin. Le bot n'achète rien sur ce site."
        if manuel
        else "Simulation sans commande"
        if simulation_active(cfg)
        else f"Ton clic autorise le paiement jusqu’à {cap:.2f} € livré. Frais exacts vérifiés après le clic."
    )
    extra = []
    from achat import eligible_autocop_seuil, seuil_autocop_centimes

    if not manuel and seuil_autocop_centimes(cfg) > 0 and not eligible_autocop_seuil(x, cfg):
        extra.append("PRIORITÉ 1-clic")
    if x.get("prix_par_go") is not None:
        extra.append(f"{x['prix_par_go']:.2f} €/Go")
    if x.get("score_affaire"):
        extra.append(str(x["score_affaire"]))
    if x.get("kit"):
        extra.append(f"kit {x['kit']}")
    if x.get("regle_nom"):
        extra.append(f"règle {x['regle_nom']}")
    if x.get("score_confiance") is not None:
        extra.append(f"confiance {x['score_confiance']}/100")
    if x.get("marge_nette") is not None:
        extra.append(f"marge {x['marge_nette']:.2f} €")
    if x.get("defauts_detectes"):
        extra.append("défauts " + ", ".join(x["defauts_detectes"]))
    if str(x.get("niche") or "").strip().lower() == "iphone":
        try:
            from diagnostic_reparation import attacher_diagnostic_reparation

            if not isinstance(x.get("diagnostic_reparation"), dict):
                attacher_diagnostic_reparation(
                    x,
                    plafond_total_cts=int(cfg.get("budget_reparation_cts", 23000)),
                )
            if x.get("est_pepite_reparation") and "🔥 Pépite réparation" not in extra:
                extra.append("🔥 Pépite réparation")
        except Exception:
            pass
    if x.get("raison_downgrade"):
        extra.append(x["raison_downgrade"])
    latence = ""
    if not manuel and getattr(engine, "derniere_latence", None):
        latence = " · " + engine.texte_latence()
    try:
        from style_discord import embed_achat_manuel, embed_autobuy_alerte

        if est_iphone(x or {}):
            from embed_alerte_iphone import embed as _embed_iphone
            _src = dict(x)
            if "_description_vendeur" in x:
                _src["description"] = x["_description_vendeur"]
            _verdict = None
            try:
                from verdict_ia import lire_cache as _lire_verdict
                _verdict = _lire_verdict(engine.root, x)
            except Exception:
                _verdict = None
            card = _embed_iphone(_src, engine.root, verdict=_verdict)
        elif a_verifier:
            import salon_annonces

            card = salon_annonces.carte(x)
        elif manuel:
            card = embed_achat_manuel(x, action, extra=extra)
        else:
            card = embed_autobuy_alerte(x, cfg, action, extra=extra, latence=latence)
    except Exception:
        suffix = (" · " + " · ".join(extra)) if extra else ""
        card = discord.Embed(
            title=f"DDR5 · {x['go']} Go · {x['format'] or 'format non précisé'} · {x['prix'] / 100:.2f} € hors frais{suffix}",
            description=f"**{title}**\n{desc}\n\n**{action}**",
            color=0x197968,
        )
        if manuel or not cfg["dry_run"]:
            card.url = x["url"]
        card.set_footer(
            text="Achat manuel · aucun paiement par le bot"
            if manuel
            else "Valable 90 secondes après import · Clic unique" + latence
        )
    msg = await channel.send(
        content=f"<@{owner.id}>",
        embed=card,
        **({} if view is None else {"view": view}),
        allowed_mentions=discord.AllowedMentions(
            users=[owner], roles=False, everyone=False, replied_user=False
        ),
    )
    if view is not None:
        view.message_id = msg.id
    try:
        _memoriser_prix_signale(engine.root, x, baisse=_prix_en_baisse(engine.root, x))
        if a_verifier:
            from moteur_rentabilite import marquer_notifiee

            marquer_notifiee(engine.root, x)
    except sqlite3.OperationalError as exc:
        if not base_verrouillee(exc):
            raise
        # L'alerte est partie : surtout ne pas la renvoyer au prochain tour.
        LOG.warning("Alerte %s non mémorisée (%s)", x["id"], exc)
    try:
        import salon_annonces

        await salon_annonces.suivre(engine, channel, msg, x, rent)
    except Exception as exc:
        LOG.warning("Annonce non proposée à la relecture (%s)", type(exc).__name__)
    LOG.info(
        "Version %s, import → ping %.1f ms", x["id"], (time.time() - x["ts"]) * 1000
    )
    reglages.noter_alerte(engine.root, f"RAM · {x['titre']} · {x['prix'] / 100:.2f} €")
    if cfg.get("ia_active"):
        # Après l'alerte, sans l'attendre : ni le ping ni l'achat ne dépendent de l'IA.
        try:
            from second_avis import SecondAvis

            if getattr(engine, "second_avis", None) is None:
                engine.second_avis = SecondAvis()
            engine.second_avis.planifier(cfg, channel, x)
        except Exception as exc:
            LOG.warning("Second avis indisponible (%s)", type(exc).__name__)


async def private_channel(client, cfg, confirm=input):
    info = await client.application_info()
    owner = info.team.owner_id if info.team else info.owner.id
    if cfg.get("proprietaire_id") not in (0, None, owner):
        raise SystemExit("Propriétaire Discord différent de la configuration.")
    user = await client.fetch_user(owner)
    if user.bot or user.id != owner:
        raise SystemExit("Compte propriétaire invalide.")
    print(f"Bot Discord {client.user} · Destinataire unique @{user} ({owner})")
    if (await asyncio.to_thread(
        confirm, "Si c’est ton compte, recopie son nom Discord sans @ : "
    ) or "").strip() != str(user):
        raise SystemExit("Compte non confirmé. Aucun MP envoyé.")
    channel = await user.create_dm()
    if (
        channel.type != discord.ChannelType.private
        or not channel.recipient
        or channel.recipient.id != owner
    ):
        raise SystemExit("Conversation privée non vérifiée.")
    cfg.update(proprietaire_id=owner, mp_id=channel.id)
    return channel


async def watch(client, engine, start, channel, autobuy_queue=None):
    await client.wait_until_ready()
    if (
        channel.type != discord.ChannelType.private
        or channel.recipient.id != engine.cfg["proprietaire_id"]
        or channel.id != engine.cfg["mp_id"]
    ):
        raise SystemExit("Envoi refusé hors du MP du propriétaire.")
    mode = (
        "Simulation, aucun achat."
        if simulation_active(engine.cfg)
        else f"Un clic sur AUTOBUY autorise un paiement jusqu’à {plafond_livre_centimes(engine.cfg) / 100:.2f} € livré."
    )
    await channel.send(
        "Veille DDR5 prête pour les nouvelles fiches importées. " + mode,
        allowed_mentions=discord.AllowedMentions.none(),
    )
    engine.client_discord = client  # pour la copie au salon des annonces
    for nom in ("offre_vinted", "reponses_vinted", "mes_annonces"):
        try:  # un module en panne n'arrête jamais le bot
            importlib.import_module(nom).brancher(client, engine)
        except Exception as exc:
            LOG.warning("Boutons %s indisponibles (%s)", nom, type(exc).__name__)
    for nom in ("messagerie_vinted", "mes_annonces_vinted"):
        try:
            importlib.import_module(nom).brancher()
        except Exception as exc:
            LOG.warning("Module %s indisponible (%s)", nom, type(exc).__name__)
    seen = set()
    print("Discord prêt. Seules les nouvelles fiches seront signalées.")
    while not (engine.root / "STOP").exists():
        try:
            await _veiller(client, engine, start, channel, autobuy_queue, seen)
        except sqlite3.OperationalError as exc:
            if not base_verrouillee(exc):
                raise
            # Base verrouillée sur un PC chargé : on réessaie, la veille ne s'arrête jamais.
            # `seen` est gardé : une annonce déjà traitée n'est ni réalertée ni rachetée.
            LOG.warning("Base indisponible, nouvel essai (%s)", exc)
            await asyncio.sleep(DELAI_BASE_VERROUILLEE)


async def _veiller(client, engine, start, channel, autobuy_queue, seen):
    """Boucle de veille, jusqu'à STOP ou une base verrouillée."""
    derniere_batterie = 0.0
    dernier_relire = 0.0
    dernier_ipc = 0.0
    dernier_sante = 0.0
    dernier_avis = 0.0
    while not (engine.root / "STOP").exists():
        t = time.perf_counter()
        if t - dernier_relire >= 0.25:
            await asyncio.to_thread(reglages.relire, engine.cfg)
            dernier_relire = t
        if (engine.root / "PAUSE").exists():
            await asyncio.sleep(0.2)
            continue
        if t - dernier_avis >= 10:
            dernier_avis = t
            try:
                import avis_claude

                await avis_claude.envoyer(client, engine.root, channel)
            except Exception as exc:
                LOG.warning("Avis de Claude indisponibles (%s)", type(exc).__name__)
            try:
                import messagerie_vinted
                import offre_vinted
                import reponses_vinted

                messagerie_vinted.tourner(engine)
                await reponses_vinted.envoyer_mp(client, engine.root, channel)
                await offre_vinted.envoyer_mp(engine.root, channel)
            except Exception as exc:
                LOG.warning("Réponses Vinted indisponibles (%s)", type(exc).__name__)
            try:
                import mes_annonces
                import mes_annonces_vinted

                mes_annonces_vinted.tourner(engine)
                await mes_annonces.envoyer_mp(client, engine.root, channel)
            except Exception as exc:
                LOG.warning("Rapport des annonces indisponible (%s)", type(exc).__name__)
        if autobuy_queue is not None:
            while True:
                try:
                    demande = autobuy_queue.get_nowait()
                except Exception:
                    break
                if isinstance(demande, dict) and not est_url_vinted(demande.get("url")):
                    LOG.warning("AUTOBUY CRM refusé : annonce hors Vinted")
                    continue
                if isinstance(demande, dict) and not engine.pending:
                    try:
                        res_crm = await engine.execute(demande)
                        if engine.trace:
                            await engine.trace(
                                demande.get("titre", "AUTOBUY CRM"),
                                demande.get("prix", 0),
                                str(res_crm),
                            )
                    except Exception as exc:
                        LOG.warning("AUTOBUY CRM interrompu (%s)", type(exc).__name__)
        batch = await asyncio.to_thread(fresh, engine.root, start)
        seen.intersection_update(x["id"] for x in batch)
        nouveaux = [x for x in batch if x["id"] not in seen]
        if nouveaux:
            # Relire APRÈS l'I/O disque : un autre programme a pu écrire reglages.json
            # pendant le thread. Sinon une fiche neuve serait filtrée avec d'anciens
            # mots_inclus, marquée vue, puis plus jamais réévaluée (course Windows).
            await asyncio.to_thread(reglages.relire, engine.cfg)
            dernier_relire = time.perf_counter()
        for x in nouveaux:
            seen.add(x["id"])
            if engine.panneaux is not None:
                await engine.panneaux.signaler(x)
                await asyncio.to_thread(reglages.relire, engine.cfg)
                dernier_relire = time.perf_counter()
            if not reglages.mots_inclus_ok(x, engine.cfg):
                continue
            if not engine.pending:
                try:
                    await notify(channel, engine, x)
                except discord.HTTPException as exc:
                    # MP refusé ou Discord indisponible : l'alerte est perdue,
                    # la surveillance continue.
                    LOG.warning("Alerte %s non envoyée (%s)", x["id"], type(exc).__name__)
                except sqlite3.OperationalError as exc:
                    if base_verrouillee(exc):
                        seen.discard(x["id"])  # rien n'est encore envoyé : à refaire au prochain tour
                    raise
                # AUTOCOP : achat 100 % automatique si une règle armée correspond.
                if engine.autocop_actif():
                    if (x.get("rentabilite") or {}).get("alerte"):
                        continue  # alerte « sous le prix » : achat manuel uniquement
                    if x.get("auto_eligible"):
                        x = dict(x["auto_eligible"], id=x["id"], ts=x["ts"])
                    if (
                        x.get("motif")
                        or x.get("blocage_autocop")
                        or x.get("confirmation_manuelle_vendeur")
                    ):
                        continue
                    from achat import eligible_autocop_seuil

                    if not eligible_autocop_seuil(x, engine.cfg):
                        # Au-dessus du seuil autocop : l'alerte 1-clic AUTOBUY suffit.
                        continue
                    import pilote as P

                    etat = P.charger(engine.root)
                    if etat.get("arme") and etat.get("confirme"):
                        regle = next(
                            (
                                r
                                for r in etat.get("regles", [])
                                if P.correspond(x, r, P.budget_centimes(etat))
                            ),
                            None,
                        )
                        if regle and engine.panneaux is not None:
                            try:
                                resultat = await engine.executer_autocop(
                                    x, regle=regle, etat=etat,
                                    panneaux=engine.panneaux,
                                )
                            except TimeoutError:
                                LOG.warning("Timeout autocop (pilote) pour %s", x.get("id"))
                                engine.pending = False
                                resultat = (
                                    "Délai du parcours dépassé. Vérifie Edge. "
                                    "Aucun nouvel essai automatique."
                                )
                                try:
                                    await engine.alerter_urgence(resultat)
                                except Exception:
                                    pass
                            if resultat is None:
                                LOG.info(
                                    "Autocop abort silencieux (pilote) annonce %s",
                                    x.get("id"),
                                )
                            elif engine.trace:
                                try:
                                    await engine.trace(x["titre"], x["prix"], str(resultat))
                                except discord.HTTPException as exc:
                                    LOG.warning("Trace non envoyée (%s)", type(exc).__name__)
                    try:
                        from regles_autocop import (
                            charger as charger_regles,
                            charger_compteurs,
                            evaluer_annonce_regles,
                            noter_achat_regle,
                        )

                        etat_regles = charger_regles(engine.root)
                        if not etat_regles.get("pause_urgence") and not etat_regles.get("corrompu"):
                            dec = evaluer_annonce_regles(
                                x, etat_regles.get("regles") or [], charger_compteurs(engine.root)
                            )
                            if dec.raison_downgrade and engine.panneaux is not None:
                                cop = getattr(engine.panneaux, "cop", None)
                                if cop is not None:
                                    try:
                                        await cop.send(
                                            f"{dec.raison_downgrade} · {x.get('titre')}",
                                            allowed_mentions=discord.AllowedMentions.none(),
                                        )
                                    except discord.HTTPException:
                                        LOG.warning("Alerte description vague non envoyée")
                            if (
                                dec.decision == "autocop"
                                and dec.regle
                                and engine.panneaux is not None
                            ):
                                programmable = dict(dec.regle, programmable=True)
                                try:
                                    resultat = await engine.executer_autocop(
                                        x, regle=programmable, etat=etat,
                                        panneaux=engine.panneaux,
                                    )
                                except TimeoutError:
                                    LOG.warning("Timeout autocop (règle) pour %s", x.get("id"))
                                    engine.pending = False
                                    resultat = (
                                        "Délai du parcours dépassé. Vérifie Edge. "
                                        "Aucun nouvel essai automatique."
                                    )
                                    try:
                                        await engine.alerter_urgence(resultat)
                                    except Exception:
                                        pass
                                if resultat is None:
                                    LOG.info(
                                        "Autocop abort silencieux (règle) annonce %s",
                                        x.get("id"),
                                    )
                                elif resultat:
                                    paiement_ok = str(resultat).startswith("Paiement demandé")
                                    if paiement_ok:
                                        try:
                                            noter_achat_regle(
                                                engine.root,
                                                dec.regle.get("id"),
                                                (x.get("prix") or 0) / 100,
                                            )
                                        except Exception:
                                            pass
                                    if engine.trace:
                                        try:
                                            await engine.trace(x["titre"], x["prix"], str(resultat))
                                        except discord.HTTPException as exc:
                                            LOG.warning("Trace non envoyée (%s)", type(exc).__name__)
                    except Exception:
                        LOG.warning("Évaluation des règles programmables impossible")
        maintenant = time.perf_counter()
        if maintenant - dernier_ipc >= 1.0:
            dernier_ipc = maintenant
            try:
                from vinted_searcher import transmettre_alertes_ipc

                await transmettre_alertes_ipc(engine.root, engine.alerter_urgence)
            except Exception:
                LOG.warning("File d'alertes Vinted illisible")
        if maintenant - dernier_sante >= 5.0:
            dernier_sante = maintenant
            try:
                import crm

                await asyncio.to_thread(
                    crm.noter_sante, engine.root, "discord", statut="ok", detail="watch"
                )
            except Exception:
                pass
            if getattr(engine, "edge_ctx", None):
                # Battement régulier : un Edge d'achat fermé passe en ko, sinon il reste ok.
                if engine.edge_achat_vivant():
                    engine.noter_sante_edge("ok", "prêt")
                else:
                    engine.noter_sante_edge("ko", "navigateur fermé")
        # Boucle ~50 ms : réaction quasi instantanée à l'import.
        reste = 0.05 - (time.perf_counter() - t)
        if reste > 0:
            await asyncio.sleep(reste)


def attendre_tableau(dashboard, ready, delai=60):
    """Attend le tableau. Un PC chargé peut mettre plus de 8 s à le lancer ;
    un port occupé l'arrête aussitôt, inutile alors d'attendre."""
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        if ready.wait(0.2):
            return True
        if not dashboard.is_alive():
            return ready.is_set()
    return False


def fermer_tableau(dashboard, ready, stop, delai=16):
    """Laisse le tableau arrêter lui-même son Searcher.

    Tué trop tôt, il le laisserait orphelin, à importer sans fin. S'il devient
    prêt pendant la fermeture, STOP doit encore lui parvenir."""
    fin = time.monotonic() + delai
    while dashboard.is_alive() and time.monotonic() < fin:
        if ready.is_set():
            stop.touch()
        dashboard.join(0.2)
    if dashboard.is_alive():
        dashboard.terminate()


async def main(*, dossier_reel=None, avant_tableau=None):
    cfg = config()
    if simulation_active(cfg):
        cfg = dict(cfg, dry_run=True)
    if not cfg["dry_run"] and not permitted(cfg):
        raise SystemExit("Mode réel bloqué sans autorisation de la plateforme.")
    root = ROOT / ("simulation" if cfg["dry_run"] else "local")
    if dossier_reel is not None:
        if not permitted(cfg) or not (dossier_reel / "ram.sqlite").is_file():
            raise SystemExit("Mode réel ou historique des dépenses indisponible.")
        root = dossier_reel
    root.mkdir(exist_ok=True)
    from session_discord import reserver
    if dossier_reel is None:
        verrou = reserver(root)
    if cfg["dry_run"]:
        await asyncio.to_thread(reprendre_simulations, root)
    logging.basicConfig(
        filename=root / "discord.log", **dict(JOURNAL, level=logging.INFO)
    )
    async with (
        async_playwright() as pw,
        discord.Client(
            intents=discord.Intents(guilds=True, messages=True, message_content=True)
        ) as client,
    ):
        await connexion(client)
        channel = await private_channel(client, cfg)
        engine = Achat(root, cfg, None)
        engine.edge_ctx = None
        engine.pw_context = None
        page = None
        if permitted(cfg):
            import edge_projet

            try:
                pw_stop, ctx, page = await edge_projet.ouvrir()
            except Exception as exc:
                # Edge d'achat non ouvert : la santé le dit tout de suite (ko), jamais « inconnu ».
                engine.noter_sante_edge("ko", f"ouverture Edge impossible : {type(exc).__name__}")
                raise
            await asyncio.to_thread(
                input,
                "Connecte-toi à Vinted dans la fenêtre Edge du projet (une seule fois, la session reste) puis Entrée. ",
            )
            engine.edge_ctx = (pw_stop, ctx)
            engine.pw_context = ctx
            engine.page = page
            # Edge d'achat prêt dès le démarrage, sans attendre un premier checkout.
            engine.noter_sante_edge("ok", "prêt")
        if dossier_reel is not None:
            await asyncio.to_thread(avant_tableau)
            verrou = reserver(root)
        from veille_watchdog import lancer

        try:
            # Le mode local hors Discord passe exclusivement par resell_v1 service.
            lancer(root, simulation=cfg["dry_run"])
        except OSError as exc:
            logging.warning("Démarrage de la veille impossible (%s)", type(exc).__name__)
        ready = mp.Event()
        autobuy_queue = mp.Queue()
        dashboard = mp.Process(
            target=serve, args=(root, cfg, True, ready, None, autobuy_queue)
        )
        dashboard.start()
        tasks = []
        motif_arret = "fin du bot"
        try:
            if not await asyncio.to_thread(attendre_tableau, dashboard, ready):
                raise SystemExit(
                    "Le tableau met trop de temps à démarrer. Relance le bot."
                    if dashboard.is_alive()
                    else "Tableau indisponible. Vérifie le port."
                )
            # Salons autobuy/autocop : connect() lancé UNE fois d'abord, l'attente
            # de la passerelle se fait via la tâche déjà créée (jamais avant connect).
            installer = None
            try:
                from salons_pilote import installer as _installer_fn
                installer = _installer_fn
            except ImportError:
                logging.info("salons_pilote absent : panneaux non installés.")
            tasks = [
                asyncio.create_task(client.connect()),

            ]

            async def _installer_salons():
                if installer is None:
                    return None
                try:
                    await client.wait_until_ready()
                    return await installer(
                        client, engine.root, channel.recipient.id, cfg
                    )
                except Exception as exc:
                    logging.warning("Panneaux indisponibles (%s)", type(exc).__name__)
                    return None

            debut_veille = time.time()
            engine.panneaux = await asyncio.wait_for(_installer_salons(), timeout=45)
            try:
                from salon_autocop import installer as installer_autocop
                from salons_pilote import prive as salon_prive

                guilds = [g for g in client.guilds if g.owner_id == channel.recipient.id]
                if len(guilds) == 1:
                    engine.salon_autocop = await installer_autocop(
                        client,
                        engine.root,
                        channel.recipient.id,
                        cfg,
                        salon_prive,
                        guilds[0],
                        mp=channel,
                        publier=False,
                    )
            except Exception as exc:
                logging.warning("Salon reglages-autocop indisponible (%s)", type(exc).__name__)
            try:
                from style_discord import enregistrer_commandes as enregistrer_serveur
                from studio_revente import enregistrer_commandes as enregistrer_revente
                from rapport_nuit import enregistrer_commandes as enregistrer_bilan
                from commandes_multicompte_nego import (
                    enregistrer_commandes as enregistrer_multicompte_nego,
                )
                from connecter import (
                    enregistrer_commandes_fiscalite_colis,
                    enregistrer_commandes_litiges_backup,
                    enregistrer_commandes_objectifs_etiquettes,
                    enregistrer_commandes_capital_diagnostic,
                    enregistrer_commandes_pieces_tendances,
                    enregistrer_commandes_planning_horaire,
                )

                guilds = [g for g in client.guilds if g.owner_id == channel.recipient.id]
                if len(guilds) == 1:
                    enregistrer_serveur(client, channel.recipient.id, guilds[0])
                    enregistrer_revente(
                        client, channel.recipient.id, lambda: engine.root, guilds[0]
                    )
                    enregistrer_bilan(
                        client,
                        channel.recipient.id,
                        lambda: engine.root,
                        lambda: cfg,
                        guilds[0],
                    )
                    enregistrer_multicompte_nego(
                        client,
                        channel.recipient.id,
                        lambda: engine.root,
                        lambda: cfg,
                        guilds[0],
                    )
                    enregistrer_commandes_fiscalite_colis(
                        client,
                        channel.recipient.id,
                        lambda: engine.root,
                        lambda: cfg,
                        guilds[0],
                    )
                    enregistrer_commandes_pieces_tendances(
                        client,
                        channel.recipient.id,
                        lambda: engine.root,
                        lambda: cfg,
                        guilds[0],
                    )
                    enregistrer_commandes_litiges_backup(
                        client,
                        channel.recipient.id,
                        lambda: engine.root,
                        lambda: cfg,
                        guilds[0],
                    )
                    enregistrer_commandes_objectifs_etiquettes(
                        client,
                        channel.recipient.id,
                        lambda: engine.root,
                        lambda: cfg,
                        guilds[0],
                    )
                    enregistrer_commandes_capital_diagnostic(
                        client,
                        channel.recipient.id,
                        lambda: engine.root,
                        lambda: cfg,
                        guilds[0],
                    )
                    enregistrer_commandes_planning_horaire(
                        client,
                        channel.recipient.id,
                        lambda: engine.root,
                        lambda: cfg,
                        guilds[0],
                    )
            except Exception as exc:
                logging.warning("Commandes revente/serveur/bilan indisponibles (%s)", type(exc).__name__)
            # Une seule synchro après /reglages /statut /autocop /revente /serveur /bilan
            # /negociation /multicompte /urssaf /colis /pieces /tendances
            # /litige /backup /objectifs /etiquette /capital /diagnostic
            # /taux-horaire /planning.
            # En arrière-plan : 45 s + 1 retry, jamais bloquant pour le démarrage.
            try:
                from salon_autocop import planifier_sync_commandes

                guilds = [g for g in client.guilds if g.owner_id == channel.recipient.id]
                tree = getattr(client, "tree", None)
                if tree is not None and len(guilds) == 1:
                    engine.tache_sync = planifier_sync_commandes(tree, guilds[0])
            except Exception as exc:
                logging.warning("Synchro des commandes slash indisponible (%s)", type(exc).__name__)
            salon = getattr(engine.panneaux, "reglages", None)
            if salon is not None:
                salon.mp = channel
                salon.moteur = engine
                await salon.actualiser()
            brancher_alertes(
                engine,
                channel.recipient.id,
                mp=channel,
                panneaux=engine.panneaux,
            )
            try:
                import vinted_searcher

                loop = asyncio.get_running_loop()

                def _alerte_vinted(message):
                    asyncio.run_coroutine_threadsafe(
                        engine.alerter_urgence(message), loop
                    )

                vinted_searcher.definir_alerte(_alerte_vinted, root=root)
            except Exception:
                logging.warning("Alerte Vinted non branchée.")

            async def trace(titre, prix, resultat):
                if engine.panneaux is not None:
                    await engine.panneaux.trace(titre, prix, resultat)

            engine.trace = trace
            tasks.append(asyncio.create_task(watch(client, engine, debut_veille, channel, autobuy_queue=autobuy_queue)))
            while dashboard.is_alive() and not (root / "STOP").exists():
                for t in tasks:
                    if t.done():
                        t.result()
                        if (root / "STOP").exists():
                            break
                        motif_arret = "connexion Discord ou veille terminée"
                        return
                await asyncio.sleep(0.1)
            motif_arret = "fichier STOP trouvé" if (root / "STOP").exists() else "tableau CRM fermé"
        except BaseException as exc:
            motif_arret = cause(exc)
            raise
        finally:
            noter_arret(root, f"bot Discord, {motif_arret}")
            if ready.is_set():
                (root / "STOP").touch()
            for tache_sync in (
                getattr(engine, "tache_sync", None),
                getattr(getattr(engine, "salon_autocop", None), "tache_sync", None),
                getattr(getattr(engine.panneaux, "reglages", None), "tache_sync", None),
            ):
                if tache_sync is not None:
                    tache_sync.cancel()
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await asyncio.to_thread(fermer_tableau, dashboard, ready, root / "STOP")
            if page and engine.pending and not page.is_closed():
                await asyncio.to_thread(
                    input,
                    "Bot arrêté. Vérifie la commande dans Edge puis Entrée pour fermer.",
                )
            if engine.edge_ctx:
                import edge_projet

                await edge_projet.fermer(*engine.edge_ctx)
                engine.noter_sante_edge("ko", "arrêté")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        print("Bot arrêté.", type(exc).__name__)
        raise SystemExit(1) from None
