"""Réglages live persistés hors secrets.

Les valeurs de `config.toml` restent la base. Un overlay `reglages.json`
(à côté du projet) enregistre uniquement les clés éditables depuis Discord.
Aucun jeton, cookie ou mot de passe n'est lu ni écrit ici.
"""
from __future__ import annotations

import logging
import os
import re
import time
from pathlib import Path

from fichiers import ecrire_json, lire_json

ROOT = Path(__file__).resolve().parent
# AUTOBUY_REGLAGES : autre emplacement, utilisé par les tests pour ne jamais
# lire ni modifier les vrais réglages (processus enfants compris).
FICHIER = Path(os.environ.get("AUTOBUY_REGLAGES") or ROOT / "reglages.json")
CLES = (
    "plafond_euros",
    "plafond_livre_euros",
    "budget_jour",
    "format_ram",
    "mots_inclus",
    "mots_exclus",
    "dry_run",
    "source_annonces",
    "niches_actives",
    "max_autocops_par_jour",
    "offre_vinted_active",
    "reponses_vinted_active",
    "mes_annonces_active",
    "alerte_etat_a_demander",
    "mes_annonces_heures",
    "avis_photos_active",
)
MONTANTS = ("plafond_euros", "plafond_livre_euros", "budget_jour")
FORMATS = {"any", "dimm", "sodimm"}
SOURCES = {"dossier", "vinted"}
SECRET = re.compile(
    r"token|secret|cookie|password|bearer|jeton|mot.?de.?passe|[\w-]{25,}",
    re.I,
)


def _chemin(fichier=None):
    return Path(fichier) if fichier is not None else FICHIER


def lire_overlay(fichier=None):
    """Réglages enregistrés. Un fichier abîmé est refusé, jamais ignoré :
    sinon le plafond ou le mode de config.toml reviendrait sans prévenir."""
    chemin = _chemin(fichier)
    try:
        data = lire_json(chemin)
        if not isinstance(data, dict):
            raise ValueError
        connus = {k: data[k] for k in CLES if k in data}
        return valider(connus) if connus else {}
    except FileNotFoundError:
        return {}
    except (OSError, TypeError, ValueError):
        raise ValueError(f"{chemin.name} illisible : corrige-le ou supprime-le.") from None


def fusionner(cfg, overlay=None, fichier=None):
    """Applique l'overlay sur une copie de cfg. N'ajoute aucune clé secrète."""
    out = dict(cfg)
    extra = lire_overlay(fichier) if overlay is None else dict(overlay)
    for cle in CLES:
        if cle in extra:
            out[cle] = extra[cle]
    out.setdefault("budget_jour", out.get("budget_jour", "50.00"))
    out["mots_inclus"] = _mots(out.get("mots_inclus") or [])
    out.setdefault("mots_exclus", list(out.get("mots_exclus") or []))
    out.setdefault("plafond_livre_euros", out.get("plafond_euros"))
    out.setdefault("format_ram", "any")
    out.setdefault("source_annonces", "dossier")
    return out


def _cents(value):
    s = str(value).strip().replace(",", ".")
    if not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,2})?", s):
        raise ValueError("Montant invalide")
    a, _, b = s.partition(".")
    return int(a) * 100 + int(b.ljust(2, "0"))


def _montant(valeur, maximum=5000, minimum=1):
    texte = str(valeur).strip().removesuffix("€").strip().replace(",", ".")
    n = _cents(texte)
    if not minimum <= n <= maximum:
        raise ValueError(f"Montant refusé : entre {minimum / 100:g} et {maximum / 100:g} €")
    return f"{n // 100}.{n % 100:02d}"


def _mots(valeur):
    if isinstance(valeur, str):
        brut = [p.strip() for p in re.split(r"[,;\n]", valeur) if p.strip()]
    elif isinstance(valeur, (list, tuple)):
        brut = [str(p).strip() for p in valeur if str(p).strip()]
    else:
        raise ValueError("Liste de mots invalide")
    propres = []
    for mot in brut:
        if SECRET.search(mot) or len(mot) > 40 or not re.search(r"\w{2}", mot):
            raise ValueError("Mot refusé : 2 à 40 caractères, rien de sensible")
        if mot.lower() not in {m.lower() for m in propres}:
            propres.append(mot)
    if len(propres) > 40:
        raise ValueError("40 mots maximum par liste")
    return propres


def valider(mises_a_jour):
    if not isinstance(mises_a_jour, dict) or not mises_a_jour:
        raise ValueError("Aucun réglage")
    inconnu = set(mises_a_jour) - set(CLES)
    if inconnu:
        raise ValueError("Clé non autorisée")
    out = {}
    if "plafond_euros" in mises_a_jour:
        out["plafond_euros"] = _montant(mises_a_jour["plafond_euros"], 5000)
    if "plafond_livre_euros" in mises_a_jour:
        out["plafond_livre_euros"] = _montant(mises_a_jour["plafond_livre_euros"], 5000)
    if "budget_jour" in mises_a_jour:
        out["budget_jour"] = _montant(mises_a_jour["budget_jour"], 500000, 100)
    if "format_ram" in mises_a_jour:
        brut = str(mises_a_jour["format_ram"]).strip().lower().replace("-", "")
        if brut in ("sodimm", "so dimm"):
            brut = "sodimm"
        if brut not in FORMATS:
            raise ValueError("format_ram doit être any, dimm ou sodimm")
        out["format_ram"] = brut
    for cle in ("mots_inclus", "mots_exclus"):
        if cle in mises_a_jour:
            out[cle] = _mots(mises_a_jour[cle])
    if "dry_run" in mises_a_jour:
        v = mises_a_jour["dry_run"]
        if isinstance(v, str):
            t = v.strip().lower()
            if t in ("1", "true", "oui", "simulation"):
                v = True
            elif t in ("0", "false", "non", "live", "reel", "réel"):
                v = False
        if type(v) is not bool:
            raise ValueError("dry_run doit être vrai ou faux")
        out["dry_run"] = v
    # Bouton « Envoyer l'offre », assistant de réponse, gestionnaire d'annonces et photos pour l'avis de Claude. Absent = coupé.
    # Alerte iPhone « Sous le prix, état à demander » : absent = active.
    for cle in ("offre_vinted_active", "reponses_vinted_active", "mes_annonces_active", "avis_photos_active", "alerte_etat_a_demander"):
        if cle in mises_a_jour:
            if type(mises_a_jour[cle]) is not bool:
                raise ValueError(f"{cle} doit être vrai ou faux")
            out[cle] = mises_a_jour[cle]
    if "mes_annonces_heures" in mises_a_jour:  # passages sur ses propres annonces, jamais la nuit
        heures = mises_a_jour["mes_annonces_heures"]
        if (not isinstance(heures, (list, tuple)) or not 1 <= len(heures) <= 3
                or any(type(h) is not int or not 7 <= h <= 22 for h in heures) or len(set(heures)) != len(heures)):
            raise ValueError("mes_annonces_heures : une à trois heures différentes, entre 7 et 22")
        out["mes_annonces_heures"] = sorted(heures)
    if "source_annonces" in mises_a_jour:
        src = str(mises_a_jour["source_annonces"]).strip().lower()
        if src not in SOURCES:
            raise ValueError("source_annonces doit être dossier ou vinted")
        out["source_annonces"] = src
    if "niches_actives" in mises_a_jour:
        brut_n = mises_a_jour["niches_actives"]
        if not isinstance(brut_n, list) or not brut_n:
            raise ValueError("niches_actives doit contenir au moins une niche")
        propres_n = []
        for x in brut_n:
            n = str(x).strip().lower()
            if n not in ("ddr5", "iphone", "ddr4"):
                raise ValueError("niche inconnue : " + n)
            if n not in propres_n:
                propres_n.append(n)
        out["niches_actives"] = propres_n
    if "max_autocops_par_jour" in mises_a_jour:
        raw_m = mises_a_jour["max_autocops_par_jour"]
        if isinstance(raw_m, bool):
            raise ValueError("max_autocops_par_jour doit être un entier entre 0 et 10")
        try:
            mv = int(raw_m)
        except (TypeError, ValueError):
            raise ValueError("max_autocops_par_jour doit être un entier entre 0 et 10")
        if not (0 <= mv <= 10):
            raise ValueError("max_autocops_par_jour doit être entre 0 et 10")
        out["max_autocops_par_jour"] = mv
    if "plafond_euros" in out and "plafond_livre_euros" in out:
        if _cents(out["plafond_euros"]) > _cents(out["plafond_livre_euros"]):
            raise ValueError("Le plafond livré doit couvrir le prix article")
    return out


def preparer(mises_a_jour, cfg):
    """Vérifie des changements par rapport aux réglages en service, sans rien écrire."""
    propres = valider(mises_a_jour)
    actuel = {**cfg, **propres}
    article = actuel.get("plafond_euros", "50")
    livre = actuel.get("plafond_livre_euros", article)
    if _cents(article) > _cents(livre):
        if "plafond_euros" in propres:
            raise ValueError("Le plafond livré doit couvrir le prix article. Monte-le d'abord.")
        if "plafond_livre_euros" in propres:
            # Un article plus cher que le total livré ne passe jamais : il baisse avec lui.
            propres["plafond_euros"] = livre
    communs = {m.lower() for m in actuel.get("mots_inclus") or []} & {
        m.lower() for m in actuel.get("mots_exclus") or []
    }
    if communs:
        raise ValueError(f"« {min(communs)} » ne peut pas être à la fois obligatoire et exclu.")
    if propres.get("dry_run") is False and cfg.get("autorisation_plateforme") is not True:
        raise ValueError("Mode réel bloqué : autorisation_plateforme n'est pas à true dans config.toml.")
    return propres


def enregistrer(mises_a_jour, fichier=None, cfg=None):
    """Persiste l'overlay. Refuse toute clé hors liste blanche."""
    if cfg is None:
        try:
            from searcher import config as charger

            cfg = charger()
        except (OSError, ValueError):
            cfg = {
                "plafond_euros": "50.00",
                "plafond_livre_euros": "50.00",
                "budget_jour": "50.00",
            }
    overlay = lire_overlay(fichier)
    overlay.update(preparer(mises_a_jour, fusionner(cfg, overlay)))
    ecrire_json(_chemin(fichier), overlay, indent=2)
    return overlay


def _texte_reglement(chemin):
    try:
        return chemin.read_text("utf-8-sig")
    except FileNotFoundError:
        return None


_CACHE_RELIRE = {}


def relire(cfg):
    """Met cfg à jour. Faux si un réglage est illisible : les derniers valides restent.

    cfg est partagé avec le moteur : le propriétaire, son MP et le port, fixés au
    démarrage, ne changent jamais ici.

    Un programme lancé en simulation y reste jusqu'au prochain lancement : Edge n'est
    pas ouvert et ses données sont dans simulation/. dry_run_choisi garde le choix fait.

    Relit toujours le contenu réel des deux fichiers (aucun cache d'horodatage :
    Windows retarde parfois mtime). Si rien n'a changé depuis le dernier
    chargement valide, on renvoie True sans revalider : la boucle de veille
    appelait config() plusieurs fois par 50 ms, ce qui bloquait la boucle
    asyncio sous charge Windows.
    """
    from searcher import config

    try:
        from searcher import ROOT

        tom = _texte_reglement(Path(ROOT) / "config.toml")
        overlay = _texte_reglement(_chemin())
        cle = (id(cfg), str(Path(ROOT) / "config.toml"), str(_chemin()), tom, overlay)
        cache = _CACHE_RELIRE.get("valide")
        if (
            cache is not None
            and cache[0] == cle
            and all(cfg.get(k) == v for k, v in cache[1].items())
        ):
            return True
    except OSError:
        cle = None
    lance_en_simulation = cfg.get("lance_en_simulation", cfg.get("dry_run", True))
    try:
        live = config()
    except (OSError, ValueError):
        return False
    cfg.update((k, v) for k, v in live.items() if k not in ("proprietaire_id", "mp_id", "port"))
    cfg.update(
        lance_en_simulation=lance_en_simulation,
        dry_run_choisi=live["dry_run"],
        dry_run=lance_en_simulation or live["dry_run"],
    )
    if cle is not None:
        _CACHE_RELIRE["valide"] = (cle, dict(cfg))
    return True


def sensible(changements):
    """Argent, mode réel ou recherche Vinted : une confirmation privée est exigée."""
    return (
        any(cle in changements for cle in MONTANTS)
        or changements.get("dry_run") is False
        or changements.get("source_annonces") == "vinted"
    )


def mots_inclus_ok(x, cfg):
    """Vrai si l'annonce contient un des mots obligatoires, ou si aucun n'est demandé.

    Même comparaison que les mots exclus du Searcher : sans accents ni majuscules."""
    from searcher import clean

    texte = clean(f"{x.get('titre', '')} {x.get('description', '')}")
    mots = cfg.get("mots_inclus") or []
    return not mots or any(clean(mot) in texte for mot in mots)


def pause_active(root):
    return (Path(root) / "PAUSE").exists()


def pauser(root):
    Path(root).mkdir(parents=True, exist_ok=True)
    (Path(root) / "PAUSE").touch()


def reprendre(root):
    (Path(root) / "PAUSE").unlink(missing_ok=True)


def noter_alerte(root, texte):
    """Garde une alerte envoyée. Une trace perdue ne doit jamais arrêter la veille."""
    chemin = Path(root) / "alertes.json"
    try:
        data = lire_json(chemin)
        if not isinstance(data, list):
            data = []
    except (OSError, ValueError):
        data = []
    ligne = time.strftime("%d/%m %H:%M · ") + " ".join(str(texte).split())[:240]
    data.append(ligne)
    try:
        ecrire_json(chemin, data[-20:])
    except OSError as exc:
        logging.warning("Alerte non notée (%s)", type(exc).__name__)
    return data[-20:]


def dernieres_alertes(root, n=5):
    chemin = Path(root) / "alertes.json"
    try:
        data = lire_json(chemin)
        if isinstance(data, list):
            return [str(x) for x in data[-n:]]
    except (OSError, ValueError):
        pass
    return []


def budget_jour_centimes(root, cfg):
    """Budget que le moteur applique vraiment : celui du pilote, sinon budget_jour."""
    import pilote

    if (Path(root) / pilote.FICHIER).is_file():
        return pilote.budget_centimes(pilote.charger(root))
    try:
        return _cents(cfg.get("budget_jour", "50.00"))
    except ValueError:
        return 5000


def budget_restant_centimes(root, cfg):
    total = budget_jour_centimes(root, cfg)
    try:
        from achat import Achat

        depense = Achat(root, cfg, None).depense_journaliere()
    except Exception:
        depense = 0
    if depense is None:
        return None
    return max(0, total - depense)


def achat_en_cours(moteur):
    return moteur is not None and (moteur.lock.locked() or moteur.pending)


def abreger(texte, maximum):
    return texte if len(texte) <= maximum else texte[: maximum - 1].rstrip(" ,") + "…"


def resume(root, cfg, moteur=None):
    """État affiché dans Discord, toujours sous la limite de 2000 caractères.

    moteur : moteur d'achat lancé dans ce programme, None pour les panneaux seuls."""
    from discord.utils import escape_markdown

    import pilote

    if (Path(root) / "STOP").exists():
        etat = "Arrêt demandé (STOP) · relance le bot pour reprendre"
    else:
        etat = "Pause" if pause_active(root) else "En cours"
    reste = budget_restant_centimes(root, cfg)
    reste_txt = "inconnu" if reste is None else f"{reste / 100:.2f} €"
    livre = cfg.get("plafond_livre_euros", cfg.get("plafond_euros"))
    simulation = cfg.get("dry_run", True)
    reel_prevu = simulation and not cfg.get("dry_run_choisi", True)
    if moteur is None:
        programme = "panneaux seuls, aucun achat possible"
    else:
        programme = "moteur d'achat lancé" + (", ACHAT EN COURS" if achat_en_cours(moteur) else "")
    if cfg.get("autocop"):
        auto = pilote.charger(root)
        actif = auto.get("arme") and auto.get("confirme")
        autocop = f"{'actif' if actif else 'arrêté'}, {auto.get('plafond_euros', livre)} € par achat"
    else:
        autocop = "désactivé dans config.toml"
    # Les titres viennent des vendeurs : aucun lien déguisé dans le panneau.
    alertes = [abreger(escape_markdown(a), 110) for a in reversed(dernieres_alertes(root))]
    latence_txt = "aucune"
    try:
        from searcher import database

        with database(root) as db:
            row = db.execute(
                "SELECT detection_ms, checkout_ms, total_ms FROM latences "
                "ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if row:
            latence_txt = (
                f"détection {row[0]:.0f} ms · checkout {row[1]:.0f} ms · "
                f"total {row[2]:.0f} ms"
            )
    except Exception:
        pass
    lignes = [
        f"**{etat}** · {'Simulation' if simulation else 'ACHATS RÉELS'}"
        + (" (réel au prochain Lancer-Autobuy.bat)" if reel_prevu else ""),
        f"Programme · {programme}",
        f"Source · `{cfg.get('source_annonces', 'dossier')}`",
        f"Plafond article · {cfg.get('plafond_euros')} € · "
        f"Plafond livré · {livre} €",
        f"Autocop · {autocop}",
        f"Seuil autocop · {cfg.get('seuil_autocop_euros', '0.00')} €"
        + (" (désactivé, plafond livré)" if str(cfg.get("seuil_autocop_euros", "0.00")) in ("0", "0.00", "0.0") else ""),
        f"Niches · {', '.join(cfg.get('niches_actives') or ['ddr5'])}",
        f"Budget jour restant · {reste_txt} / {budget_jour_centimes(root, cfg) / 100:.2f} €",
        f"Format RAM · `{str(cfg.get('format_ram', 'any')).strip().lower()}`",
        "Mots obligatoires · " + (abreger(", ".join(cfg.get("mots_inclus") or []), 300) or "aucun"),
        "Mots exclus · " + (abreger(", ".join(cfg.get("mots_exclus") or []), 300) or "aucun"),
        "Dernière latence · " + latence_txt,
        "Santé · " + _texte_sante(root),
        "Dernières alertes · " + ("\n".join(["", *alertes]) if alertes else "aucune"),
    ]
    return "\n".join(lignes)


def _texte_sante(root):
    try:
        import crm

        sante = crm.lire_sante(root)
        if not sante:
            return "en attente"
        bits = []
        for nom in ("searcher", "edge_recherche", "edge_achat", "discord"):
            item = sante.get(nom)
            if item:
                bits.append(f"{nom} {item.get('statut', '?')}")
        return " · ".join(bits) or "en attente"
    except Exception:
        return "indisponible"
