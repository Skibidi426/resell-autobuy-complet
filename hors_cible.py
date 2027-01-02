"""Dit si une annonce relevée n'est pas l'article cherché (coque, chargeur, DVD…).

Le moteur d'alerte rejette déjà ces annonces, mais elles restent dans l'historique :
les écrans du CRM (pépites, réparation, argus, tendances) s'en servent pour ne pas
les compter comme des téléphones ou des barrettes. Affichage et cotes seulement :
rien ici ne décide d'une alerte ou d'un achat.
"""

import math
import re
from functools import lru_cache

# Débuts des motifs écrits par ``niches.analyse_iphone`` et ``searcher.analyser_ram``.
_MOTIFS_ACCESSOIRE = ("rejet rentabilite : rejet : accessoire", "type, état ou pertinence")
_MOTIF_ACCESSOIRE_RELEVE = "accessoire hors cible"
# D'anciens relevés portent ce motif sur de vrais téléphones (« vendu avec coque ») :
# au-dessus de ce prix, seul le titre décide.
_PRIX_MOTIF_SUR_CTS = 6000
_MOTIF_PRIX = "prix trop bas pour un téléphone"

# Mots que le filtre des alertes ne connaît pas encore. Ici, une erreur ne coûte qu'une ligne affichée.
_ACCESSOIRE_ETRANGER = re.compile(
    r"\b(?:telefoon)?hoes(?:jes?)?\b|\bsleeve\b|\bback ?cover\b|\bhousing\b|\btarjetero\b|\bbolso\b|\bcartera\b|"
    r"\bscatol[ae] vuot[ae]\b|\bpanzerglas\b|h(?:ü|u|ue)lle\b|\bpower ?bank\b|\bcargador\b|\bcaricatore\b|"
    r"\b[ée]couteurs?\b|\bbattery pack\b|\bpochettes?\b"
)
# « iPhone 13 met hoesje » reste un téléphone : seul ce qui précède « avec » est lu.
_AVEC = re.compile(r"\+|&|\b(?:avec|with|met|mit|con|com|incl\w*|inkl\w*|et)\b")
_CAPACITE = re.compile(r"\b(?:64|128|256|512)\s*(?:go|gb|g)\b|\b1\s*(?:to|tb)\b")


def _motif(item):
    return str(item.get("motif") or item.get("raison_rejet") or item.get("raison") or "").strip().lower()


def _prix_cts(item):
    """Un prix entier est en centimes (comme dans les deux bases), un prix à virgule en euros."""
    prix = item.get("prix_cts") if item.get("prix_cts") is not None else item.get("prix")
    if type(prix) is float and math.isfinite(prix):
        prix = round(prix * 100)
    return prix if type(prix) is int and prix > 0 else None


def _dit_iphone(item, titre):
    return str(item.get("niche") or "").strip().lower() == "iphone" or "iphone" in str(titre or "").lower()


@lru_cache(maxsize=8192)
def _titre_accessoire(titre):
    bas = titre.lower()
    if not _CAPACITE.search(bas) and _ACCESSOIRE_ETRANGER.search(_AVEC.split(bas, maxsplit=1)[0]):
        return True
    try:
        from analyse_claude import pas_un_telephone

        return bool(pas_un_telephone(titre))
    except Exception:
        return False


def est_accessoire(item):
    """Vrai si le motif de rejet ou le titre dit que l'article n'est pas celui cherché."""
    if not isinstance(item, dict):
        return False
    motif = _motif(item)
    if motif.startswith(_MOTIFS_ACCESSOIRE):
        return True
    if motif.startswith(_MOTIF_ACCESSOIRE_RELEVE) and (_prix_cts(item) or 0) < _PRIX_MOTIF_SUR_CTS:
        return True
    titre = str(item.get("titre") or item.get("title") or "")
    return _dit_iphone(item, titre) and _titre_accessoire(titre[:250])


def est_hors_cible(item):
    """``est_accessoire``, ou un prix trop bas pour être celui d'un téléphone."""
    if not isinstance(item, dict):
        return False
    if est_accessoire(item) or _motif(item).startswith(_MOTIF_PRIX):
        return True
    prix = _prix_cts(item)
    if not prix or not _dit_iphone(item, item.get("titre") or item.get("title")):
        return False
    from niches import PRIX_MIN_IPHONE

    return prix < min(PRIX_MIN_IPHONE.values())
