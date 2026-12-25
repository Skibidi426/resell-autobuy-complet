"""Moteur d'Autocop programmable multi-règles.

Persistance atomique dans ``regles_autocop.json`` (backup ``.bak``).
Les presets iPhone restent inactifs à l'initialisation ; seules les règles
DDR5 sont actives, en mode autobuy.
"""
from __future__ import annotations

import copy
import json
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from fichiers import ecrire_json, lire_json
from filtre_iphone import (
    DEFAUTS,
    LIBELLES_DEFAUTS_FORMULAIRE,
    analyser_iphone,
    cout_reparation,
    description_vague,
    detecter_modele,
    etendre_defauts_formulaire,
    normaliser,
    prix_revente_conseille,
    REVENTE_CONSEILLEE,
)

FICHIER = "regles_autocop.json"
COMPTEURS = "compteurs_regles.json"
MODES = ("autocop", "autobuy", "surveillance")
NICHES = ("iphone", "ddr5", "custom")
BADGE_VAGUE = "⚠️ Description trop vague pour autocop, validation manuelle requise"
MOTIF_AUTOCOP_DDR5_SEUL = (
    "Autocop refusé : paiement automatique autorisé uniquement "
    "pour la niche DDR5 (RAM à moins de 50 €). "
    "Les iPhone restent disponibles en AUTOBUY manuel."
)
PLAFOND_AUTOCOP_DDR5_EUROS = 50.0


def motif_refus_autocop_regle(regle):
    """Raison de refus si une règle demande un paiement auto hors DDR5 < 50 €."""
    if not isinstance(regle, dict):
        return MOTIF_AUTOCOP_DDR5_SEUL
    mode = str(regle.get("mode") or "").strip().lower()
    if mode != "autocop":
        return ""
    niche = str(regle.get("niche") or "").strip().lower()
    if niche != "ddr5":
        return MOTIF_AUTOCOP_DDR5_SEUL
    try:
        article = float(regle.get("prix_max_article") or 0)
        livre = float(regle.get("prix_max_livre") or 0)
    except (TypeError, ValueError):
        return "Autocop refusé : plafond DDR5 illisible. RAM uniquement à moins de 50 €."
    if article > PLAFOND_AUTOCOP_DDR5_EUROS or livre > PLAFOND_AUTOCOP_DDR5_EUROS:
        return (
            "Autocop refusé : RAM DDR5 uniquement à moins de 50 € "
            "(plafond propriétaire)."
        )
    return ""

CHAMPS = (
    "id",
    "nom",
    "actif",
    "niche",
    "mode",
    "modeles",
    "formats",
    "stockage_min_go",
    "prix_max_article",
    "prix_max_livre",
    "prix_revente_estime",
    "cout_reparation_estime",
    "marge_min_euros",
    "roi_min_pct",
    "defauts_autorises",
    "defauts_interdits",
    "exiger_zero_defaut",
    "garde_fou_description_vague",
    "mots_requis",
    "mots_exclus",
    "avis_vendeur_min",
    "note_vendeur_min",
    "budget_jour_regle",
    "max_achats_jour",
    "priorite",
)


def _preset(ident, nom, **kw):
    base = dict(
        id=ident,
        nom=nom,
        actif=False,
        niche="iphone",
        mode="autobuy",
        modeles=[],
        formats=[],
        stockage_min_go=0,
        prix_max_article=0.0,
        prix_max_livre=0.0,
        prix_revente_estime=0.0,
        cout_reparation_estime=0.0,
        marge_min_euros=20.0,
        roi_min_pct=10.0,
        defauts_autorises=[],
        defauts_interdits=list(DEFAUTS),
        exiger_zero_defaut=False,
        garde_fou_description_vague=True,
        mots_requis=[],
        mots_exclus=[],
        avis_vendeur_min=0,
        note_vendeur_min=0.0,
        budget_jour_regle=200.0,
        max_achats_jour=2,
        priorite=50,
    )
    base.update(kw)
    return base


PRESETS_AUTOCOP = {
    "iphone13-propre": _preset(
        "iphone13-propre",
        "iPhone 13 propre",
        modeles=["iPhone 13"],
        stockage_min_go=128,
        prix_max_article=140.0,
        prix_max_livre=155.0,
        prix_revente_estime=190.0,
        exiger_zero_defaut=True,
        defauts_autorises=[],
        defauts_interdits=list(DEFAUTS),
        mode="autocop",
        priorite=80,
    ),
    "iphone13-batterie": _preset(
        "iphone13-batterie",
        "iPhone 13 batterie",
        modeles=["iPhone 13"],
        stockage_min_go=128,
        prix_max_article=120.0,
        prix_max_livre=135.0,
        prix_revente_estime=190.0,
        cout_reparation_estime=25.0,
        defauts_autorises=["batterie_faible"],
        defauts_interdits=[d for d in DEFAUTS if d != "batterie_faible"],
        priorite=70,
    ),
    "iphone13-ecran": _preset(
        "iphone13-ecran",
        "iPhone 13 écran",
        modeles=["iPhone 13"],
        stockage_min_go=128,
        prix_max_article=90.0,
        prix_max_livre=105.0,
        prix_revente_estime=190.0,
        cout_reparation_estime=65.0,
        defauts_autorises=["ecran_casse", "cosmetique"],
        defauts_interdits=[d for d in DEFAUTS if d not in ("ecran_casse", "cosmetique")],
        priorite=65,
    ),
    "iphone13-mini-propre": _preset(
        "iphone13-mini-propre",
        "iPhone 13 mini propre",
        modeles=["iPhone 13 mini"],
        stockage_min_go=128,
        prix_max_article=130.0,
        prix_max_livre=145.0,
        prix_revente_estime=180.0,
        exiger_zero_defaut=True,
        defauts_autorises=[],
        mode="autocop",
        priorite=75,
    ),
    "iphone14-propre": _preset(
        "iphone14-propre",
        "iPhone 14 propre",
        modeles=["iPhone 14"],
        stockage_min_go=128,
        prix_max_article=180.0,
        prix_max_livre=195.0,
        prix_revente_estime=235.0,
        exiger_zero_defaut=True,
        defauts_autorises=[],
        mode="autocop",
        priorite=82,
    ),
    "iphone14-batterie": _preset(
        "iphone14-batterie",
        "iPhone 14 batterie",
        modeles=["iPhone 14"],
        stockage_min_go=128,
        prix_max_article=155.0,
        prix_max_livre=170.0,
        prix_revente_estime=235.0,
        cout_reparation_estime=25.0,
        defauts_autorises=["batterie_faible"],
        defauts_interdits=[d for d in DEFAUTS if d != "batterie_faible"],
        priorite=72,
    ),
    "iphone14-ecran": _preset(
        "iphone14-ecran",
        "iPhone 14 écran",
        modeles=["iPhone 14"],
        stockage_min_go=128,
        prix_max_article=120.0,
        prix_max_livre=135.0,
        prix_revente_estime=235.0,
        cout_reparation_estime=75.0,
        defauts_autorises=["ecran_casse", "cosmetique"],
        defauts_interdits=[d for d in DEFAUTS if d not in ("ecran_casse", "cosmetique")],
        priorite=66,
    ),
    "iphone12-reparer": _preset(
        "iphone12-reparer",
        "iPhone 12 à réparer",
        modeles=["iPhone 12", "iPhone 12 mini"],
        stockage_min_go=64,
        prix_max_article=70.0,
        prix_max_livre=85.0,
        prix_revente_estime=135.0,
        defauts_autorises=["batterie_faible", "ecran_casse", "dos_casse", "cosmetique"],
        defauts_interdits=[
            d
            for d in DEFAUTS
            if d not in ("batterie_faible", "ecran_casse", "dos_casse", "cosmetique")
        ],
        marge_min_euros=25.0,
        priorite=55,
    ),
    "iphone15-reparer": _preset(
        "iphone15-reparer",
        "iPhone 15 à réparer",
        modeles=["iPhone 15", "iPhone 15 Plus"],
        stockage_min_go=128,
        prix_max_article=200.0,
        prix_max_livre=220.0,
        prix_revente_estime=320.0,
        defauts_autorises=["batterie_faible", "ecran_casse", "dos_casse", "cosmetique"],
        defauts_interdits=[
            d
            for d in DEFAUTS
            if d not in ("batterie_faible", "ecran_casse", "dos_casse", "cosmetique")
        ],
        priorite=60,
    ),
    "ddr5-16go-pepite": _preset(
        "ddr5-16go-pepite",
        "DDR5 16 Go pépite",
        niche="ddr5",
        mode="autobuy",
        modeles=["16"],
        stockage_min_go=16,
        prix_max_article=35.0,
        prix_max_livre=42.0,
        prix_revente_estime=55.0,
        marge_min_euros=8.0,
        roi_min_pct=15.0,
        defauts_autorises=[],
        defauts_interdits=[],
        mots_requis=["ddr5"],
        budget_jour_regle=50.0,
        max_achats_jour=2,
        priorite=90,
        actif=True,
    ),
    "ddr5-16go-autobuy": _preset(
        "ddr5-16go-autobuy",
        "DDR5 16 Go autobuy",
        niche="ddr5",
        mode="autobuy",
        modeles=["16"],
        stockage_min_go=16,
        prix_max_article=50.0,
        prix_max_livre=50.0,
        prix_revente_estime=55.0,
        marge_min_euros=3.0,
        roi_min_pct=5.0,
        defauts_autorises=[],
        defauts_interdits=[],
        mots_requis=["ddr5"],
        budget_jour_regle=50.0,
        max_achats_jour=3,
        priorite=40,
        actif=True,
    ),
    "ddr5-32go-pepite": _preset(
        "ddr5-32go-pepite",
        "DDR5 32 Go pépite",
        niche="ddr5",
        mode="autobuy",
        modeles=["32"],
        stockage_min_go=32,
        prix_max_article=50.0,
        prix_max_livre=50.0,
        prix_revente_estime=90.0,
        marge_min_euros=15.0,
        roi_min_pct=20.0,
        defauts_autorises=[],
        defauts_interdits=[],
        mots_requis=["ddr5"],
        budget_jour_regle=50.0,
        max_achats_jour=1,
        priorite=85,
        actif=True,
    ),
}


@dataclass
class RegleAutocop:
    id: str
    nom: str
    actif: bool = True
    niche: str = "custom"
    mode: str = "autobuy"
    modeles: list = field(default_factory=list)
    formats: list = field(default_factory=list)
    stockage_min_go: int = 0
    prix_max_article: float = 0.0
    prix_max_livre: float = 0.0
    prix_revente_estime: float = 0.0
    cout_reparation_estime: float = 0.0
    marge_min_euros: float = 0.0
    roi_min_pct: float = 0.0
    defauts_autorises: list = field(default_factory=list)
    defauts_interdits: list = field(default_factory=list)
    exiger_zero_defaut: bool = False
    garde_fou_description_vague: bool = True
    mots_requis: list = field(default_factory=list)
    mots_exclus: list = field(default_factory=list)
    avis_vendeur_min: int = 0
    note_vendeur_min: float = 0.0
    budget_jour_regle: float = 0.0
    max_achats_jour: int = 0
    priorite: int = 50

    def to_dict(self):
        return asdict(self)


@dataclass
class DecisionAutocop:
    decision: str
    regle: dict | None
    defauts: list
    red_flags: list
    score_confiance: int
    cout_reparation: float
    marge_nette: float
    roi_pct: float
    raison_downgrade: str
    explications: list
    modele: str = ""
    stockage_go: int = 0
    batterie_pct: int | None = None
    cout_total: float = 0.0
    prix_revente: float = 0.0
    vague: bool = False

    def to_dict(self):
        return asdict(self)


def _liste(valeur):
    if valeur is None:
        return []
    if isinstance(valeur, str):
        return [x.strip() for x in valeur.split(",") if x.strip()]
    return [str(x).strip() for x in valeur if str(x).strip()]


def valider_regle(data, partiel=False):
    if not isinstance(data, dict):
        raise ValueError("Règle invalide")
    src = dict(data)
    if not partiel:
        src.setdefault("id", uuid.uuid4().hex[:10])
        src.setdefault("nom", src["id"])
        src.setdefault("actif", True)
        src.setdefault("niche", "custom")
        src.setdefault("mode", "autobuy")
    out = {}
    if not partiel or "id" in src:
        ident = str(src.get("id") or "").strip()
        if not ident or len(ident) > 40:
            raise ValueError("Identifiant de règle invalide")
        out["id"] = ident
    if not partiel or "nom" in src:
        nom = str(src.get("nom") or "").strip()[:80]
        if not nom:
            raise ValueError("Nom de règle requis")
        out["nom"] = nom
    if not partiel or "actif" in src:
        out["actif"] = bool(src.get("actif"))
    if not partiel or "niche" in src:
        niche = str(src.get("niche") or "custom").strip().lower()
        if niche not in NICHES:
            raise ValueError("Niche inconnue")
        out["niche"] = niche
    if not partiel or "mode" in src:
        mode = str(src.get("mode") or "autobuy").strip().lower()
        if mode not in MODES:
            raise ValueError("Mode inconnu")
        out["mode"] = mode
    for cle in ("modeles", "formats", "defauts_autorises", "defauts_interdits", "mots_requis", "mots_exclus"):
        if not partiel or cle in src:
            out[cle] = _liste(src.get(cle))
    for cle, cast, mini, maxi in (
        ("stockage_min_go", int, 0, 2048),
        ("avis_vendeur_min", int, 0, 100000),
        ("max_achats_jour", int, 0, 100),
        ("priorite", int, 0, 1000),
    ):
        if not partiel or cle in src:
            try:
                val = cast(src.get(cle) or 0)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{cle} invalide") from exc
            if not mini <= val <= maxi:
                raise ValueError(f"{cle} hors bornes")
            out[cle] = val
    for cle in (
        "prix_max_article",
        "prix_max_livre",
        "prix_revente_estime",
        "cout_reparation_estime",
        "marge_min_euros",
        "roi_min_pct",
        "note_vendeur_min",
        "budget_jour_regle",
    ):
        if not partiel or cle in src:
            try:
                val = float(str(src.get(cle) if src.get(cle) not in (None, "") else 0).replace(",", "."))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{cle} invalide") from exc
            if val < 0 or val > 100000:
                raise ValueError(f"{cle} hors bornes")
            out[cle] = round(val, 2)
    for cle in ("exiger_zero_defaut", "garde_fou_description_vague"):
        if not partiel or cle in src:
            out[cle] = bool(src.get(cle))
    return out


def _chemin(root):
    return Path(root) / FICHIER


def etat_vide():
    return dict(pause_urgence=False, initialise=False, regles=[])


def _regles_defaut():
    ids = ("ddr5-16go-pepite", "ddr5-16go-autobuy", "ddr5-32go-pepite")
    return [copy.deepcopy(PRESETS_AUTOCOP[i]) for i in ids]


MOTIF_PAUSE_URGENCE = "Pause d'urgence Autocop active. Aucun clic Payer."
MOTIF_PAUSE_ILLISIBLE = (
    "regles_autocop.json corrompu ou illisible. "
    "Autocop bloqué (fail-closed). Aucun clic Payer."
)


def _etat_corrompu():
    """Fichier présent mais illisible : pause forcée, jamais pause_urgence=False."""
    return dict(
        pause_urgence=True,
        initialise=True,
        regles=[],
        corrompu=True,
        motif=MOTIF_PAUSE_ILLISIBLE,
    )


def lire_pause_urgence_securite(root):
    """Lit pause_urgence pour l'autocop.

    Fichier absent : pas de pause (premier lancement).
    Fichier présent mais JSON invalide ou erreur d'E/S : fail-closed.
    Retourne (bloque, motif).
    """
    p = _chemin(root)
    try:
        existe = p.exists()
    except OSError:
        return True, MOTIF_PAUSE_ILLISIBLE
    if not existe:
        return False, ""
    try:
        etat = lire_json(p)
        if not isinstance(etat, dict):
            raise ValueError("etat invalide")
        if etat.get("pause_urgence"):
            return True, MOTIF_PAUSE_URGENCE
        return False, ""
    except FileNotFoundError:
        return False, ""
    except (OSError, ValueError, json.JSONDecodeError):
        return True, MOTIF_PAUSE_ILLISIBLE


def _etat_depuis_dict(etat):
    if not isinstance(etat, dict):
        raise ValueError("etat invalide")
    etat = dict(etat)
    etat.setdefault("pause_urgence", False)
    etat.setdefault("regles", [])
    etat.setdefault("initialise", True)
    etat.setdefault("corrompu", False)
    return etat


def _lire_etat_json(chemin):
    etat = lire_json(chemin)
    return _etat_depuis_dict(etat)


def _texte_json_etat_valide(texte):
    try:
        data = json.loads(texte)
    except (TypeError, ValueError, json.JSONDecodeError):
        return False
    return isinstance(data, dict)


def _chemin_bak(root):
    p = _chemin(root)
    return p.with_name(p.name + ".bak")


def _charger_bak_valide(root):
    bak = _chemin_bak(root)
    try:
        if not bak.is_file():
            return None
        return _lire_etat_json(bak)
    except (OSError, ValueError, json.JSONDecodeError, FileNotFoundError):
        return None


def _ecrire_etat_principal(root, etat):
    """Écrit regles_autocop.json sans toucher au .bak."""
    root = Path(root)
    root.mkdir(exist_ok=True, parents=True)
    p = _chemin(root)
    propre = dict(
        pause_urgence=bool(etat.get("pause_urgence")),
        initialise=True,
        regles=[valider_regle(r) for r in etat.get("regles") or []],
    )
    tmp = p.with_name(p.name + "." + uuid.uuid4().hex + ".tmp")
    tmp.write_text(json.dumps(propre, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)
    return propre


def charger(root, amorcer=True):
    p = _chemin(root)
    try:
        return _lire_etat_json(p)
    except FileNotFoundError:
        etat = dict(pause_urgence=False, initialise=True, regles=_regles_defaut())
        if amorcer:
            sauvegarder(root, etat)
        return etat
    except (OSError, ValueError, json.JSONDecodeError):
        # Fichier présent mais corrompu : pause forcée. Restaurer le .bak s'il est valide.
        bak_etat = _charger_bak_valide(root)
        if bak_etat is not None:
            restaure = dict(bak_etat)
            restaure["pause_urgence"] = True
            restaure["initialise"] = True
            restaure.setdefault("regles", [])
            try:
                _ecrire_etat_principal(root, restaure)
            except OSError:
                pass
            restaure["corrompu"] = True
            restaure["restaure_bak"] = True
            restaure["motif"] = MOTIF_PAUSE_ILLISIBLE
            return restaure
        return _etat_corrompu()


def sauvegarder(root, etat):
    root = Path(root)
    root.mkdir(exist_ok=True, parents=True)
    p = _chemin(root)
    actuel_valide = False
    if p.exists():
        try:
            actuel = p.read_text(encoding="utf-8")
            actuel_valide = _texte_json_etat_valide(actuel)
            # Ne jamais recopier un fichier corrompu (ni un contenu vide de secours) dans le .bak.
            if actuel_valide:
                bak = p.with_name(p.name + ".bak")
                tmp_bak = bak.with_name(bak.name + "." + uuid.uuid4().hex + ".tmp")
                tmp_bak.write_text(actuel, encoding="utf-8")
                tmp_bak.replace(bak)
        except OSError:
            pass
        if not actuel_valide:
            bak_etat = _charger_bak_valide(root)
            # Corruption sans .bak valide : ne rien écraser, rester fail-closed.
            if bak_etat is None:
                return dict(
                    pause_urgence=True,
                    initialise=True,
                    regles=[],
                    corrompu=True,
                    motif=MOTIF_PAUSE_ILLISIBLE,
                )
    return _ecrire_etat_principal(root, etat)


def lister_regles(root):
    return list(charger(root).get("regles") or [])


def trouver(root, ident):
    ident = str(ident or "").strip()
    for r in lister_regles(root):
        if r.get("id") == ident:
            return r
    return None


def upsert(root, data):
    etat = charger(root)
    propre = valider_regle(data)
    regs = []
    remplace = False
    for r in etat.get("regles") or []:
        if r.get("id") == propre["id"]:
            fusion = dict(r)
            fusion.update(propre)
            fusion = valider_regle(fusion)
            motif = motif_refus_autocop_regle(fusion)
            # Une règle iPhone autocop héritée peut être désactivée, jamais réactivée.
            if motif and fusion.get("actif"):
                raise ValueError(motif)
            regs.append(fusion)
            remplace = True
        else:
            regs.append(r)
    if not remplace:
        motif = motif_refus_autocop_regle(propre)
        if motif:
            raise ValueError(motif)
        regs.append(propre)
    etat["regles"] = regs
    sauvegarder(root, etat)
    return propre if not remplace else trouver(root, propre["id"])


def supprimer(root, ident):
    etat = charger(root)
    avant = len(etat.get("regles") or [])
    etat["regles"] = [r for r in etat.get("regles") or [] if r.get("id") != str(ident)]
    if len(etat["regles"]) == avant:
        raise ValueError("Règle introuvable")
    sauvegarder(root, etat)
    return dict(deleted=True, id=str(ident))


def activer_preset(root, ident, actif=True, mode=None):
    if ident not in PRESETS_AUTOCOP:
        raise ValueError("Preset inconnu")
    preset = copy.deepcopy(PRESETS_AUTOCOP[ident])
    existante = trouver(root, ident)
    if existante:
        preset = dict(existante)
    preset["actif"] = bool(actif)
    if mode:
        preset["mode"] = mode
    motif = motif_refus_autocop_regle(preset)
    if motif:
        # Activation 1-clic d'un preset iPhone : AUTOBUY manuel, jamais autocop.
        if str(mode or "").strip().lower() == "autocop":
            raise ValueError(motif)
        if str(preset.get("niche") or "").strip().lower() != "ddr5":
            preset["mode"] = "autobuy"
        else:
            raise ValueError(motif)
    return upsert(root, preset)


def pause_urgence(root, actif=True):
    etat = charger(root)
    # Corruption sans .bak valide : lever la pause ne doit rien réécrire.
    if (
        not actif
        and etat.get("corrompu")
        and not etat.get("restaure_bak")
        and not (etat.get("regles") or [])
    ):
        return True
    etat["pause_urgence"] = bool(actif)
    sauvegarder(root, etat)
    if not actif and etat.get("corrompu") and not etat.get("restaure_bak"):
        return True
    return bool(actif)


def _jour():
    return time.strftime("%Y-%m-%d")


def charger_compteurs(root):
    p = Path(root) / COMPTEURS
    try:
        data = lire_json(p)
        if not isinstance(data, dict) or data.get("jour") != _jour():
            return dict(jour=_jour(), par_regle={})
        data.setdefault("par_regle", {})
        return data
    except (OSError, ValueError, FileNotFoundError, json.JSONDecodeError):
        return dict(jour=_jour(), par_regle={})


def sauver_compteurs(root, data):
    ecrire_json(Path(root) / COMPTEURS, data, indent=1)


def noter_achat_regle(root, ident, montant_euros):
    data = charger_compteurs(root)
    slot = data["par_regle"].setdefault(str(ident), dict(achats=0, depense=0.0))
    slot["achats"] = int(slot.get("achats") or 0) + 1
    slot["depense"] = round(float(slot.get("depense") or 0) + float(montant_euros or 0), 2)
    sauver_compteurs(root, data)
    return slot


def stats_jour(root):
    data = charger_compteurs(root)
    return dict(jour=data.get("jour"), par_regle=data.get("par_regle") or {}, pause_urgence=charger(root).get("pause_urgence"))


def _prix_euros(annonce):
    prix = annonce.get("prix") if isinstance(annonce, dict) else annonce
    try:
        from searcher import prix_en_euros

        return prix_en_euros(prix, annonce if isinstance(annonce, dict) else None)
    except Exception:
        try:
            return float(str(prix).replace(",", "."))
        except (TypeError, ValueError):
            return 0.0


def _avis_note(annonce):
    avis = annonce.get("avis_vendeur", annonce.get("avis"))
    note = annonce.get("note_vendeur", annonce.get("note"))
    try:
        avis_n = int(avis) if avis not in (None, "") else None
    except (TypeError, ValueError):
        avis_n = None
    try:
        note_n = float(note) if note not in (None, "") else None
    except (TypeError, ValueError):
        note_n = None
    return avis_n, note_n


def _format_ddr5(annonce, texte):
    brut = str(annonce.get("format") or "").strip()
    if brut:
        n = normaliser(brut).replace("-", "").replace(" ", "")
        if n in ("sodimm", "so"):
            return "SO-DIMM"
        if n == "dimm":
            return "DIMM"
        return brut
    t = normaliser(texte)
    if re.search(r"\bso[-\s]?dimm\b", t):
        return "SO-DIMM"
    if re.search(r"\bdimm\b", t):
        return "DIMM"
    return ""


def _ddr5_go(annonce, texte):
    if annonce.get("go"):
        try:
            return int(annonce["go"])
        except (TypeError, ValueError):
            pass
    t = normaliser(texte)
    if "ddr5" not in t and "ddr 5" not in t:
        return 0
    kit = re.search(r"\b2\s*[x×]\s*8\s*(?:go|gb)\b", t)
    if kit:
        return 16
    kit32 = re.search(r"\b2\s*[x×]\s*16\s*(?:go|gb)\b", t)
    if kit32:
        return 32
    m = re.search(r"\b(16|32)\s*(?:go|gb)\b", t)
    return int(m.group(1)) if m else 0


def _quota_ok(regle, compteurs, prix):
    if not compteurs:
        return True, ""
    slot = (compteurs.get("par_regle") or compteurs).get(regle["id"]) or {}
    if isinstance(compteurs.get("par_regle"), dict):
        slot = compteurs["par_regle"].get(regle["id"]) or {}
    elif regle["id"] in compteurs:
        slot = compteurs.get(regle["id"]) or {}
    achats = int(slot.get("achats") or 0)
    depense = float(slot.get("depense") or 0)
    maxi = int(regle.get("max_achats_jour") or 0)
    budget = float(regle.get("budget_jour_regle") or 0)
    if maxi and achats >= maxi:
        return False, f"Quota d'achats atteint pour {regle['id']} ({achats}/{maxi})"
    if budget and depense + prix > budget + 1e-9:
        return False, f"Budget jour de la règle {regle['id']} dépassé"
    return True, ""


def _match_mots(texte, requis, exclus):
    t = normaliser(texte)
    for mot in exclus or []:
        if normaliser(mot) and normaliser(mot) in t:
            return False, f"Mot exclu : {mot}"
    for mot in requis or []:
        if normaliser(mot) and normaliser(mot) not in t:
            return False, f"Mot requis absent : {mot}"
    return True, ""


def _evaluer_une(annonce, regle, analyse, compteurs):
    titre = str(annonce.get("titre") or "")
    desc = str(annonce.get("description") or "")
    texte = f"{titre} {desc}"
    prix = _prix_euros(annonce)
    port = float(annonce.get("port") or 0)
    protection = float(annonce.get("protection") or 0)
    livre = prix + port + protection
    expl = []
    if not regle.get("actif"):
        return None
    ok, raison = _match_mots(texte, regle.get("mots_requis"), regle.get("mots_exclus"))
    if not ok:
        return None
    avis, note = _avis_note(annonce)
    if regle.get("avis_vendeur_min") and avis is not None and avis < int(regle["avis_vendeur_min"]):
        return None
    if regle.get("note_vendeur_min") and note is not None and note < float(regle["note_vendeur_min"]):
        return None
    if regle.get("prix_max_article") and prix > float(regle["prix_max_article"]) + 1e-9:
        return None
    if regle.get("prix_max_livre") and livre > float(regle["prix_max_livre"]) + 1e-9:
        return None

    niche = regle.get("niche")
    defauts = list(analyse.get("defauts") or [])
    flags = list(analyse.get("red_flags") or [])
    modele = analyse.get("modele") or ""
    stockage = int(analyse.get("stockage_go") or 0)
    if niche == "iphone":
        if flags:
            return dict(rejet=True, raison="Red flags : " + ", ".join(flags), flags=flags)
        if not modele:
            return None
        modeles = [normaliser(m) for m in (regle.get("modeles") or [])]
        if modeles and normaliser(modele) not in modeles:
            return None
        if regle.get("stockage_min_go") and stockage and stockage < int(regle["stockage_min_go"]):
            return None
        if regle.get("stockage_min_go") and not stockage:
            expl.append("Stockage non précisé")
    elif niche == "ddr5":
        go = _ddr5_go(annonce, texte)
        if "ddr5" not in normaliser(texte) and "ddr 5" not in normaliser(texte):
            return None
        voulus = [str(x) for x in (regle.get("modeles") or [])]
        if voulus and str(go) not in voulus and go not in [int(x) for x in voulus if str(x).isdigit()]:
            if str(go) not in voulus:
                return None
        if regle.get("stockage_min_go") and go < int(regle["stockage_min_go"]):
            return None
        formats = [str(x).strip() for x in (regle.get("formats") or []) if str(x).strip()]
        if formats:
            fmt = _format_ddr5(annonce, texte)
            if fmt and fmt not in formats:
                return None
        stockage = go
        modele = f"DDR5 {go} Go" if go else "DDR5"
    else:
        modeles = [normaliser(m) for m in (regle.get("modeles") or [])]
        if modeles and not any(m in normaliser(texte) for m in modeles):
            return None

    if flags:
        return dict(rejet=True, raison="Red flags : " + ", ".join(flags), flags=flags)

    interdits = set(regle.get("defauts_interdits") or [])
    autorises = set(regle.get("defauts_autorises") or [])
    if regle.get("exiger_zero_defaut") and defauts:
        return None
    for d in defauts:
        if d in interdits and d not in autorises:
            return None
        if autorises and d not in autorises and d in DEFAUTS:
            if not regle.get("exiger_zero_defaut"):
                return None

    cout = float(analyse.get("cout_reparation") or 0)
    if regle.get("cout_reparation_estime") and not cout:
        cout = float(regle["cout_reparation_estime"])
    revente = float(regle.get("prix_revente_estime") or analyse.get("prix_revente") or 0)
    if niche == "ddr5" and not revente:
        revente = 55.0 if stockage == 16 else (90.0 if stockage == 32 else 0)
    cout_total = round(livre + cout, 2)
    marge = round(revente - cout_total, 2) if revente else 0.0
    roi = round((marge / cout_total) * 100, 2) if cout_total else 0.0
    if regle.get("marge_min_euros") and marge < float(regle["marge_min_euros"]):
        return None
    if regle.get("roi_min_pct") and roi < float(regle["roi_min_pct"]):
        return None

    quota_ok, quota_raison = _quota_ok(regle, compteurs or {}, prix)
    if not quota_ok:
        return dict(rejet=True, raison=quota_raison, quota=True)

    decision = regle.get("mode") or "autobuy"
    downgrade = ""
    vague = bool(analyse.get("vague"))
    motif_niche = motif_refus_autocop_regle(regle)
    if decision == "autocop" and not motif_niche:
        niche_annonce = str(
            annonce.get("niche") or analyse.get("niche") or ""
        ).strip().lower()
        if niche_annonce != "ddr5" or "iphone" in normaliser(texte):
            motif_niche = MOTIF_AUTOCOP_DDR5_SEUL
        elif prix > PLAFOND_AUTOCOP_DDR5_EUROS or livre > PLAFOND_AUTOCOP_DDR5_EUROS:
            motif_niche = (
                "Autocop refusé : RAM DDR5 uniquement à moins de 50 € "
                "(plafond propriétaire)."
            )
    if decision == "autocop" and motif_niche:
        decision = "autobuy"
        downgrade = motif_niche
        expl.append(motif_niche)
    if (
        decision == "autocop"
        and regle.get("exiger_zero_defaut")
        and regle.get("garde_fou_description_vague", True)
        and (vague or (defauts and not regle.get("defauts_autorises")))
    ):
        decision = "autobuy"
        downgrade = BADGE_VAGUE
        expl.append(BADGE_VAGUE)
    expl.append(f"Règle {regle['nom']} ({regle['id']}) · mode {regle.get('mode')}")
    if defauts:
        expl.append("Défauts : " + ", ".join(defauts))
    expl.append(f"Marge nette estimée {marge:.2f} € · ROI {roi:.2f} %")
    return dict(
        decision=decision,
        regle=regle,
        defauts=defauts,
        red_flags=flags,
        cout_reparation=cout,
        marge_nette=marge,
        roi_pct=roi,
        raison_downgrade=downgrade,
        explications=expl,
        modele=modele,
        stockage_go=stockage,
        cout_total=cout_total,
        prix_revente=revente,
        vague=vague,
    )


def _analyse_annonce(annonce):
    titre = str(annonce.get("titre") or "")
    desc = str(annonce.get("description") or "")
    prix = _prix_euros(annonce)
    port = float(annonce.get("port") or 0)
    protection = float(annonce.get("protection") or 0)
    texte = f"{titre} {desc}"
    if detecter_modele(texte) or "iphone" in normaliser(texte):
        fiche = analyser_iphone(titre, desc, prix=prix, port=port, protection=protection)
        return fiche
    # DDR5 / custom : lire d'abord la description pour détecter pannes et défauts.
    go = _ddr5_go(annonce, texte)
    niche_detectee = "ddr5" if go or "ddr5" in normaliser(texte) else "custom"
    revente = 55.0 if go == 16 else (90.0 if go == 32 else 0.0)
    livre = prix + port + protection
    marge = round(revente - livre, 2) if revente else 0.0
    roi = round((marge / livre) * 100, 2) if livre else 0.0
    score = 80 if go else 50
    red_flags = []
    defauts = []
    vague = False
    try:
        from lecture_description import lire as lire_desc

        lu = lire_desc(titre, desc, "ddr5")
        refus = list(dict.fromkeys(
            str(r.get("raison") or "").strip()
            for r in (lu.get("refus") or [])
            if str(r.get("raison") or "").strip()
        ))
        doutes = list(dict.fromkeys(
            str(d.get("raison") or "").strip()
            for d in (lu.get("doutes") or [])
            if str(d.get("raison") or "").strip()
        ))
        if lu.get("verdict") == "refus" and refus:
            red_flags.extend(refus)
            defauts.extend(refus)
            score = 0
        elif lu.get("verdict") == "doute" and doutes:
            defauts.extend(doutes)
            vague = True
            score = min(score, 40)
    except Exception:
        pass
    if annonce.get("motif"):
        motif_str = str(annonce.get("motif")).strip()
        if motif_str and motif_str not in red_flags:
            red_flags.append(motif_str)
        if motif_str and motif_str not in defauts:
            defauts.append(motif_str)
        score = min(score, 40)
    return dict(
        modele=f"DDR5 {go} Go" if go else "",
        stockage_go=go,
        batterie_pct=None,
        red_flags=red_flags,
        defauts=defauts,
        vague=vague,
        cout_reparation=0.0,
        prix_revente=revente,
        cout_total=livre,
        marge_nette=marge,
        roi_pct=roi,
        score_confiance=score,
        niche=niche_detectee,
    )


def evaluer_annonce_regles(annonce, regles, compteurs_jour=None):
    """Évalue une annonce contre les règles. Retourne une DecisionAutocop."""
    if not isinstance(annonce, dict):
        raise ValueError("Annonce invalide")
    analyse = _analyse_annonce(annonce)
    flags = list(analyse.get("red_flags") or [])
    expl = []
    try:
        from score_vendeur import evaluer_vendeur

        ev_vendeur = evaluer_vendeur(annonce)
        if ev_vendeur.get("bloquer_autocop"):
            motif = ev_vendeur.get("motif") or "Vendeur suspect"
            return DecisionAutocop(
                decision="rejet",
                regle=None,
                defauts=[],
                red_flags=flags + ["vendeur_suspect"],
                score_confiance=int(ev_vendeur.get("score") or 0),
                cout_reparation=0.0,
                marge_nette=0.0,
                roi_pct=0.0,
                raison_downgrade="",
                explications=[motif],
                modele=analyse.get("modele") or "",
                stockage_go=int(analyse.get("stockage_go") or 0),
                batterie_pct=analyse.get("batterie_pct"),
            )
    except Exception:
        return DecisionAutocop(
            decision="rejet",
            regle=None,
            defauts=[],
            red_flags=flags + ["vendeur_scoring"],
            score_confiance=0,
            cout_reparation=0.0,
            marge_nette=0.0,
            roi_pct=0.0,
            raison_downgrade="",
            explications=["Scoring vendeur indisponible : validation manuelle requise"],
            modele=analyse.get("modele") or "",
            stockage_go=int(analyse.get("stockage_go") or 0),
            batterie_pct=analyse.get("batterie_pct"),
        )
    if flags:
        return DecisionAutocop(
            decision="rejet",
            regle=None,
            defauts=list(analyse.get("defauts") or []) or list(flags),
            red_flags=flags,
            score_confiance=int(analyse.get("score_confiance") or 0),
            cout_reparation=0.0,
            marge_nette=0.0,
            roi_pct=0.0,
            raison_downgrade="",
            explications=["Rejet immédiat : " + ", ".join(flags)],
            modele=analyse.get("modele") or "",
            stockage_go=int(analyse.get("stockage_go") or 0),
            batterie_pct=analyse.get("batterie_pct"),
            vague=bool(analyse.get("vague")),
        )
    actives = [r if isinstance(r, dict) else r.to_dict() for r in (regles or [])]
    actives = [valider_regle(r) for r in actives]
    actives.sort(key=lambda r: int(r.get("priorite") or 0), reverse=True)
    meilleur = None
    for regle in actives:
        res = _evaluer_une(annonce, regle, analyse, compteurs_jour)
        if not res:
            continue
        if res.get("rejet"):
            if res.get("flags"):
                return DecisionAutocop(
                    decision="rejet",
                    regle=regle,
                    defauts=list(analyse.get("defauts") or []),
                    red_flags=res["flags"],
                    score_confiance=int(analyse.get("score_confiance") or 0),
                    cout_reparation=float(analyse.get("cout_reparation") or 0),
                    marge_nette=0.0,
                    roi_pct=0.0,
                    raison_downgrade="",
                    explications=[res.get("raison") or "Rejet"],
                    modele=analyse.get("modele") or "",
                    stockage_go=int(analyse.get("stockage_go") or 0),
                    batterie_pct=analyse.get("batterie_pct"),
                )
            expl.append(res.get("raison") or "Quota")
            continue
        meilleur = res
        break
    if not meilleur:
        return DecisionAutocop(
            decision="rejet",
            regle=None,
            defauts=list(analyse.get("defauts") or []),
            red_flags=flags,
            score_confiance=int(analyse.get("score_confiance") or 0),
            cout_reparation=float(analyse.get("cout_reparation") or 0),
            marge_nette=float(analyse.get("marge_nette") or 0),
            roi_pct=float(analyse.get("roi_pct") or 0),
            raison_downgrade="",
            explications=expl or ["Aucune règle active ne correspond"],
            modele=analyse.get("modele") or "",
            stockage_go=int(analyse.get("stockage_go") or 0),
            batterie_pct=analyse.get("batterie_pct"),
            cout_total=float(analyse.get("cout_total") or 0),
            prix_revente=float(analyse.get("prix_revente") or 0),
            vague=bool(analyse.get("vague")),
        )
    return DecisionAutocop(
        decision=meilleur["decision"],
        regle=meilleur["regle"],
        defauts=meilleur["defauts"],
        red_flags=meilleur["red_flags"],
        score_confiance=int(analyse.get("score_confiance") or 0),
        cout_reparation=meilleur["cout_reparation"],
        marge_nette=meilleur["marge_nette"],
        roi_pct=meilleur["roi_pct"],
        raison_downgrade=meilleur["raison_downgrade"],
        explications=meilleur["explications"],
        modele=meilleur.get("modele") or "",
        stockage_go=int(meilleur.get("stockage_go") or 0),
        batterie_pct=analyse.get("batterie_pct"),
        cout_total=meilleur.get("cout_total") or 0.0,
        prix_revente=meilleur.get("prix_revente") or 0.0,
        vague=bool(meilleur.get("vague")),
    )


def snapshot(root):
    etat = charger(root)
    return dict(
        pause_urgence=bool(etat.get("pause_urgence")),
        regles=etat.get("regles") or [],
        presets=[
            dict(id=k, nom=v["nom"], niche=v["niche"], mode=v["mode"], actif_defaut=bool(v.get("actif")))
            for k, v in PRESETS_AUTOCOP.items()
        ],
        stats=stats_jour(root),
    )


def enrichir_annonce(root, item):
    """Attache la décision programmable sur une fiche déjà analysée."""
    if not isinstance(item, dict):
        return item
    try:
        etat = charger(root, amorcer=False)
        if etat.get("pause_urgence") or etat.get("corrompu"):
            item["decision_regle"] = "surveillance"
            item["raison_regle"] = (
                etat.get("motif") or "Pause d'urgence Autocop"
            )
            return item
        prix = item.get("prix")
        annonce = dict(
            titre=item.get("titre") or "",
            description=item.get("description") or "",
            prix=prix,
            go=item.get("go"),
            url=item.get("url"),
            ts=item.get("ts"),
            disponible=item.get("disponible"),
            niche=item.get("niche"),
            avis_vendeur=item.get("avis_vendeur"),
            note_vendeur=item.get("note_vendeur"),
            vendeur=item.get("vendeur"),
            nb_avis=item.get("nb_avis"),
            nb_ventes=item.get("nb_ventes"),
            anciennete_jours=item.get("anciennete_jours"),
            motif=item.get("motif"),
        )
        dec = evaluer_annonce_regles(annonce, etat.get("regles") or [], charger_compteurs(root))
        item["decision_regle"] = dec.decision
        item["regle_id"] = (dec.regle or {}).get("id") or ""
        item["regle_nom"] = (dec.regle or {}).get("nom") or ""
        item["score_confiance"] = dec.score_confiance
        item["defauts_detectes"] = dec.defauts
        item["red_flags"] = dec.red_flags
        item["marge_nette"] = dec.marge_nette
        item["roi_pct"] = dec.roi_pct
        item["cout_reparation"] = dec.cout_reparation
        deja = str(item.get("raison_downgrade") or "").strip()
        nouveau = str(dec.raison_downgrade or "").strip()
        if deja and nouveau and nouveau not in deja:
            item["raison_downgrade"] = deja + " · " + nouveau
        elif deja:
            item["raison_downgrade"] = deja
        else:
            item["raison_downgrade"] = nouveau
        item["modele_filtre"] = dec.modele
        if item.get("raison_downgrade"):
            item["alerte_vague"] = item["raison_downgrade"]
    except Exception:
        pass
    return item


MARGE_CIBLE_IPHONE = 95.0
MARGE_CIBLE_DDR5 = {16: 17.0, 32: 25.0}
REVENTE_CONSEILLEE_DDR5 = {16: 55.0, 32: 90.0}
FRAIS_LIVRAISON_IPHONE = 15.0
FRAIS_LIVRAISON_DDR5 = 7.0
RATIO_AGRESSIF = 0.85

GROUPES_MODELES_IPHONE = {
    "iphone-11": ("iPhone 11",),
    "iphone-11-pro-max": ("iPhone 11 Pro", "iPhone 11 Pro Max"),
    "iphone-12": ("iPhone 12",),
    "iphone-12-mini": ("iPhone 12 mini",),
    "iphone-12-pro-max": ("iPhone 12 Pro", "iPhone 12 Pro Max"),
    "iphone-13": ("iPhone 13",),
    "iphone-13-mini": ("iPhone 13 mini",),
    "iphone-13-pro-max": ("iPhone 13 Pro", "iPhone 13 Pro Max"),
    "iphone-14": ("iPhone 14",),
    "iphone-14-plus": ("iPhone 14 Plus",),
    "iphone-14-pro-max": ("iPhone 14 Pro", "iPhone 14 Pro Max"),
    "iphone-15": ("iPhone 15",),
    "iphone-15-plus": ("iPhone 15 Plus",),
    "iphone-15-pro-max": ("iPhone 15 Pro", "iPhone 15 Pro Max"),
}

OPTIONS_MODELES_IPHONE = (
    ("iphone-11", "iPhone 11"),
    ("iphone-11-pro-max", "iPhone 11 Pro/Max"),
    ("iphone-12", "iPhone 12"),
    ("iphone-12-mini", "iPhone 12 mini"),
    ("iphone-12-pro-max", "iPhone 12 Pro/Max"),
    ("iphone-13", "iPhone 13"),
    ("iphone-13-mini", "iPhone 13 mini"),
    ("iphone-13-pro-max", "iPhone 13 Pro/Max"),
    ("iphone-14", "iPhone 14"),
    ("iphone-14-plus", "iPhone 14 Plus"),
    ("iphone-14-pro-max", "iPhone 14 Pro/Max"),
    ("iphone-15", "iPhone 15"),
    ("iphone-15-plus", "iPhone 15 Plus"),
    ("iphone-15-pro-max", "iPhone 15 Pro/Max"),
)

OPTIONS_STOCKAGE = (("stock-64", "64 Go min", 64), ("stock-128", "128 Go min", 128), ("stock-256", "256 Go min", 256))
OPTIONS_RAM = (
    ("ddr5-16", "DDR5 16 Go"),
    ("ddr5-32", "DDR5 32 Go"),
    ("dimm", "DIMM"),
    ("sodimm", "SO-DIMM"),
)


def _euro_conseil(valeur, approx=False):
    v = float(valeur)
    txt = f"{int(round(v))}" if abs(v - round(v)) < 1e-9 else f"{v:.2f}"
    return f"~{txt} €" if approx else f"{txt} €"


def _modeles_iphone_depuis(modeles):
    noms = []
    for brut in modeles or []:
        cle = str(brut or "").strip()
        if cle in GROUPES_MODELES_IPHONE:
            for nom in GROUPES_MODELES_IPHONE[cle]:
                if nom not in noms:
                    noms.append(nom)
        elif cle in REVENTE_CONSEILLEE or cle.startswith("iPhone"):
            if cle not in noms:
                noms.append(cle)
        elif cle.lower().startswith("iphone"):
            titre = cle.replace("-", " ")
            # "iphone 13" → "iPhone 13"
            parts = titre.split()
            if parts:
                nom = "iPhone " + " ".join(parts[1:])
                nom = nom.replace(" pro max", " Pro Max").replace(" pro", " Pro")
                nom = nom.replace(" plus", " Plus").replace(" mini", " mini")
                if nom not in noms:
                    noms.append(nom)
    return noms


def _capacites_ram(modeles):
    caps = []
    for brut in modeles or []:
        t = normaliser(brut)
        if t in ("16", "ddr5 16 go", "ddr5-16", "ddr5 16"):
            if 16 not in caps:
                caps.append(16)
        elif t in ("32", "ddr5 32 go", "ddr5-32", "ddr5 32"):
            if 32 not in caps:
                caps.append(32)
        elif "16" in t and "ddr" in t:
            if 16 not in caps:
                caps.append(16)
        elif "32" in t and "ddr" in t:
            if 32 not in caps:
                caps.append(32)
    return caps


def _libelle_defauts(defauts_autorises):
    groupes = [str(x) for x in (defauts_autorises or [])]
    if not groupes or groupes == ["zero"] or "zero" in groupes:
        etendus = etendre_defauts_formulaire(groupes)
        if not etendus:
            return "propre"
    etendus = etendre_defauts_formulaire(groupes) or [
        d for d in groupes if d in DEFAUTS
    ]
    if not etendus:
        return "propre"
    if etendus == ["batterie_faible"] or groupes == ["batterie_faible"]:
        return "batterie à changer"
    labels = []
    for g in groupes:
        if g in LIBELLES_DEFAUTS_FORMULAIRE and g != "zero":
            labels.append(LIBELLES_DEFAUTS_FORMULAIRE[g].split("(")[0].strip().lower())
    if labels:
        return ", ".join(labels)
    return ", ".join(etendus)


def _ligne_iphone(modele, defauts, stockage=0):
    revente = prix_revente_conseille(modele, stockage)
    cout, _ = cout_reparation(modele, defauts)
    marge = MARGE_CIBLE_IPHONE
    prix = round(revente - cout - marge, 2)
    if prix < 1:
        prix = 1.0
    libelle = _libelle_defauts(defauts if defauts else ["zero"])
    ligne = (
        f"{modele} ({libelle}) : revente {_euro_conseil(revente, True)} − "
        f"pièce {_euro_conseil(cout, True)} − marge cible {_euro_conseil(marge)} → "
        f"prix max conseillé : {_euro_conseil(prix)}"
    )
    return dict(
        modele=modele,
        revente=revente,
        cout=cout,
        marge=marge,
        prix_max=prix,
        ligne=ligne,
        niche="iphone",
    )


def _ligne_ddr5(go):
    revente = float(REVENTE_CONSEILLEE_DDR5.get(int(go)) or 0)
    marge = float(MARGE_CIBLE_DDR5.get(int(go)) or 17.0)
    prix = round(revente - marge, 2)
    if prix < 1:
        prix = 1.0
    ligne = (
        f"DDR5 {int(go)} Go : revente {_euro_conseil(revente, True)} − "
        f"pièce {_euro_conseil(0, True)} − marge cible {_euro_conseil(marge)} → "
        f"prix max conseillé : {_euro_conseil(prix)}"
    )
    return dict(
        modele=f"DDR5 {int(go)} Go",
        revente=revente,
        cout=0.0,
        marge=marge,
        prix_max=prix,
        ligne=ligne,
        niche="ddr5",
        go=int(go),
    )


def calculer_prix_max_conseille(niche, modeles, defauts_autorises):
    """Prix max conseillé = revente estimée − coût de réparation − marge cible nette.

    Pour plusieurs modèles, retient le plus prudent (minimum). ``niche`` vaut
    ``iphone``, ``ddr5`` ou ``les-deux``.
    """
    niche = str(niche or "").strip().lower().replace("_", "-")
    if niche in ("ram", "ram ddr5", "ddr"):
        niche = "ddr5"
    if niche in ("deux", "both", "iphone+ram", "iphone-ram"):
        niche = "les-deux"
    groupes = [str(x) for x in (defauts_autorises or [])]
    zero = (not groupes) or ("zero" in groupes)
    defauts = [] if zero else (etendre_defauts_formulaire(groupes) or [d for d in groupes if d in DEFAUTS])
    details = []
    if niche in ("iphone", "les-deux", "custom"):
        noms = _modeles_iphone_depuis(modeles)
        if not noms and niche == "iphone":
            noms = ["iPhone 13"]
        for nom in noms:
            details.append(_ligne_iphone(nom, defauts))
    if niche in ("ddr5", "les-deux"):
        caps = _capacites_ram(modeles)
        if not caps and niche == "ddr5":
            caps = [16]
        for go in caps:
            details.append(_ligne_ddr5(go))
    if not details:
        details.append(_ligne_iphone("iPhone 13", defauts) if niche != "ddr5" else _ligne_ddr5(16))
    choisi = min(details, key=lambda d: d["prix_max"])
    prix = float(choisi["prix_max"])
    agressif = round(prix * RATIO_AGRESSIF, 2)
    lignes = [d["ligne"] for d in details]
    par_niche = {}
    for d in details:
        slot = par_niche.setdefault(d["niche"], dict(d))
        if d["prix_max"] < slot["prix_max"]:
            par_niche[d["niche"]] = dict(d)
    return dict(
        prix_max=prix,
        prix_max_agressif=agressif,
        marge_cible=float(choisi["marge"]),
        marge_nette_estimee=float(choisi["marge"]),
        revente=float(choisi["revente"]),
        cout_reparation=float(choisi["cout"]),
        modele=choisi["modele"],
        niche=choisi["niche"],
        lignes=lignes,
        details=details,
        par_niche=par_niche,
        explication="\n".join(lignes),
        defauts=defauts,
        zero_defaut=zero and niche != "ddr5",
    )


def enregistrer_regles_formulaire(root, etat):
    """Crée ou met à jour les règles du formulaire guidé dans regles_autocop.json."""
    produit = str((etat or {}).get("produit") or "").strip().lower()
    if produit not in ("iphone", "ddr5", "les-deux"):
        raise ValueError("Produit requis")
    mode = str((etat or {}).get("mode") or "autobuy").strip().lower()
    if mode not in MODES:
        raise ValueError("Mode inconnu")
    calc = calculer_prix_max_conseille(
        produit,
        list((etat or {}).get("modeles_iphone") or []) + list((etat or {}).get("modeles_ram") or []),
        (etat or {}).get("defauts") or [],
    )
    prix_article = (etat or {}).get("prix_max_article")
    prix_livre = (etat or {}).get("prix_max_livre")
    marge = (etat or {}).get("marge_min_euros")
    budget = (etat or {}).get("budget_jour")
    source = str((etat or {}).get("source_prix") or "conseille")
    libre = source == "libre"
    crees = []
    if produit in ("iphone", "les-deux"):
        modeles = list((etat or {}).get("modeles_iphone") or [])
        if not modeles:
            raise ValueError("Choisis au moins un modèle iPhone")
        slot = (calc.get("par_niche") or {}).get("iphone") or calc
        if libre and prix_article not in (None, ""):
            article = float(prix_article)
        else:
            article = float(slot["prix_max"])
            if source == "agressif":
                article = round(article * RATIO_AGRESSIF, 2)
        if libre and prix_livre not in (None, ""):
            livre = float(prix_livre)
        else:
            livre = article + FRAIS_LIVRAISON_IPHONE
        marge_min = float(marge if marge not in (None, "") else slot["marge"])
        defauts = [] if (etat or {}).get("zero_defaut") else list(calc.get("defauts") or [])
        data = dict(
            id="guide-iphone",
            nom="Formulaire iPhone",
            actif=True,
            niche="iphone",
            mode=mode,
            modeles=modeles,
            stockage_min_go=int((etat or {}).get("stockage_min_go") or 0),
            prix_max_article=round(article, 2),
            prix_max_livre=round(livre, 2),
            prix_revente_estime=float(slot.get("revente") or 0),
            cout_reparation_estime=float(slot.get("cout") or 0),
            marge_min_euros=round(marge_min, 2),
            defauts_autorises=defauts,
            defauts_interdits=[d for d in DEFAUTS if d not in defauts],
            exiger_zero_defaut=bool((etat or {}).get("zero_defaut")),
            garde_fou_description_vague=True,
            budget_jour_regle=float(budget if budget not in (None, "") else 200),
            max_achats_jour=2,
            priorite=75,
        )
        crees.append(upsert(root, data))
    if produit in ("ddr5", "les-deux"):
        caps = [str(x) for x in ((etat or {}).get("capacites_ram") or [])]
        if not caps:
            caps = [str(x) for x in _capacites_ram((etat or {}).get("modeles_ram") or [])]
        if not caps:
            raise ValueError("Choisis au moins une capacité DDR5")
        slot = (calc.get("par_niche") or {}).get("ddr5") or calc
        if libre and prix_article not in (None, ""):
            article = float(prix_article)
        else:
            article = float(slot["prix_max"])
            if source == "agressif":
                article = round(article * RATIO_AGRESSIF, 2)
        if libre and prix_livre not in (None, "") and produit == "ddr5":
            livre = float(prix_livre)
        else:
            livre = article + FRAIS_LIVRAISON_DDR5
        marge_defaut = float(slot["marge"])
        if produit == "les-deux" and not libre:
            marge_min = marge_defaut
        else:
            marge_min = float(marge if marge not in (None, "") else marge_defaut)
        data = dict(
            id="guide-ddr5",
            nom="Formulaire DDR5",
            actif=True,
            niche="ddr5",
            mode=mode,
            modeles=caps,
            formats=list((etat or {}).get("formats_ram") or []),
            stockage_min_go=min(int(c) for c in caps),
            prix_max_article=round(article, 2),
            prix_max_livre=round(livre, 2),
            prix_revente_estime=float(slot.get("revente") or 0),
            cout_reparation_estime=0.0,
            marge_min_euros=round(marge_min, 2),
            defauts_autorises=[],
            defauts_interdits=[],
            mots_requis=["ddr5"],
            budget_jour_regle=float(budget if budget not in (None, "") else 50),
            max_achats_jour=2,
            priorite=88,
        )
        crees.append(upsert(root, data))
    return crees
