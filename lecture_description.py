"""Lit toute l'annonce avant de la juger : la description passe avant le prix.

Rien ne passe en silence : une phrase que le module ne comprend pas est rendue
dans ``a_lire``. Sur la RAM, seule niche payée automatiquement, elle crée un doute.

Trois verdicts :
- ``refus`` : une panne, un blocage ou un piège est écrit quelque part ;
- ``doute`` : rien de grave, mais rien ne prouve que l'article marche ;
- ``ok``    : le vendeur dit que ça marche, et rien ne le contredit.

Le texte est découpé en morceaux de phrase. Une négation (« aucune fissure »)
n'efface que le mot qu'elle vise, jamais la suite : « jamais eu de problème écran
fissuré » reste un refus. Et une phrase qui parle d'une pièce (écran, caméra…)
doit être clairement positive : un mot inconnu suffit à créer un doute.
Module pur : ni réseau, ni fichier écrit.
"""
from __future__ import annotations

import copy
import logging
import re
import sys
import types
import unicodedata
from functools import lru_cache
from pathlib import Path

LOG = logging.getLogger("autobuy.lecture")
NICHES = ("iphone", "ddr5", "ddr4")
GROS_FILTRE = Path(__file__).resolve().parent / "sources" / "chasseur-iphone" / "analyse.py"
EXTRAIT_MAX = 90
TEXTE_MAX = 6000
SEUIL_BATTERIE = 80


def _ou(*mots):
    return "(?:" + "|".join(mots) + ")"


# --- 1. Remise au propre -----------------------------------------------------
_VERBE = _ou(
    "march(?:e|ent|ait|aient)", "fonction(?:ne|nent|nait|naient)", "allum(?:e|ent)", "demarr(?:e|ent)",
    "charg(?:e|ent)", "capt(?:e|ent)", "repond(?:ent)?", "reagi(?:t|ssent)", "detect(?:e|ent)", "reconnai(?:t|ssent)",
    "tien(?:t|nent)", "vibr(?:e|ent)", "sonn(?:e|ent)", "lit", "lisent", "boot(?:e|ent)?", "activ(?:e|ent)", "connect(?:e|ent)",
    "affich(?:e|ent)", "prend", "prennent", "enten(?:d|ds|dent)", "va", "vont", "fait", "font", "tourn(?:e|ent)", "s'ouvre",
    "glisse", "clique", "verrouille", "deverrouille", "zoome", "filme", "pass(?:e|ent)", "voi(?:t|ent)", "suit", "suivent", "eclaire",
)
_FAUTES = [(re.compile(a), b) for a, b in (
    (r"[’`´]", "'"), (r"\bh[^\S\n]?[.\-/][^\S\n]?s\b\.?", "hs"), (r"\bh s\b", "hs"), (r"([a-z])\1{2,}", r"\1"),
    (r"\bfonction?ne?(?=nt\b|\b)(?<!fonction)", "fonctionne"), (r"\bfonctione", "fonctionne"), (r"\bmarches?\b", "marche"),
    (r"\bs ?'? ?al{1,2}ume", "s'allume"), (r"\bcam(?:e)?ras?\b", "camera"), (r"\becrans?t?\b", "ecran"), (r"\bbat{1,2}erie?s?\b", "batterie"),
    (r"\bdefau(?:t?s?|x)\b", "defaut"), (r"\bdefectu\w*", "defectueux"), (r"\bpro?bl?em+e?s?\b|\bpb\b|\bsoucis?\b", "probleme"),
    (r"\bcass(?:er|es?|ees?)\b|\bcas(?:er|ee|ees)\b", "casse"), (r"\bfis{1,2}ur\w*", "fissure"), (r"\boxid", "oxyd"), (r"\bbrok?en\b", "broken"),
    (r"\bfac(?:e|ial) ?id\b|\bfaceid\b", "face id"), (r"\btouch ?id\b", "touch id"), (r"\bhaut[ -]?parleurs?\b", "haut parleur"),
    (r"\bwi[ -]?fi\b", "wifi"), (r"\bi ?cloud\b", "icloud"), (r"\bmdp\b", "mot de passe"), (r"\bpr (?=pieces?\b)", "pour "),
    (r"\bblo(?:ck|k|qu)(?:er|es?|ees?)\b", "bloque"), (r"\bdeblo(?:ck|k|qu)(?:er|es?|ees?)\b", "debloque"),
    (r"\bca\b|\bsa\b(?= " + _VERBE + ")", "ca"), (r"\bappareils? photos?\b", "camera"), (r"\bpieces?\b", "piece"),
    (rf"\b({_VERBE}) (?:pa|pas?s)\b", r"\1 pas"), (rf"\b({_VERBE}) (?:pu|plu)\b", r"\1 plus"),
    (r"\bpart(?:out| tout)\b", "partout"), (r"[\u274c\U0001F6AB\u26d4]", " croix rouge "), (r"[\u2705\u2714\u2611\U0001F44D\U0001F44C]", " ok "), (r"[^\S\n]+", " "),
    # « il faut » et « y a » écrits à l'oral, listes à tirets
    # « Displayschaden », « Glasbruch », « schermschade » : l'allemand et le néerlandais collent la pièce et le dégât.
    (r"\b(display|bildschirm|glas|scherm|ruckseiten?|rahmen|gehause|akku|batterie|kamera|wasser|water|sturz|hardware)"
     r"(?=(?:schaden|schade|bruche?|defekt\w*|risse?|breuk)\b)", r"\1 "),
    (r"\bspider[ -]?app\b", "ecran casse"),
    (r"\bfo (?=le |la |les |que )", "faut "), (r"\blancien", "l'ancien"),
)]


def normaliser(texte):
    """Minuscules, sans accent, fautes courantes corrigées, lignes gardées."""
    brut = unicodedata.normalize("NFKD", str(texte or "").replace("œ", "oe"))
    if not brut.isascii():
        brut = "".join(c for c in brut if c < "\x80" or not (unicodedata.combining(c) or unicodedata.category(c) == "Cf"))
    brut = brut.lower()
    brut = re.sub(r"(?<=[a-z])@(?=[a-z])", "a", brut)  # « c@mera »
    brut = re.sub(r"(?<![\w'])(?:[a-z] ){2,}[a-z](?!\w)", lambda m: m[0].replace(" ", ""), brut)  # « h s », « e c r a n »
    brut = re.sub(r"[\r\n]+", "\n", brut)
    for motif, mot in _FAUTES:
        brut = motif.sub(mot, brut)
    return "\n".join(x for x in (ligne.strip() for ligne in brut.split("\n")) if x)


# Tournures rassurantes ou neutres, retirées avant de chercher une panne.
_NEUTRE = re.compile("|".join((
    r"\b(?:defaut|probleme|panne|rayures?|casse|fissure|chocs?|reparations?)(?: connus?)? ?[:=] ?(?:aucune?s?|non|0|zero|neant|rien|ras|no|none)\b",
    r"\bpar defaut\b", r"\b(?:achet\w*|command\w*|pris\w*|recue?|erreur)(?: \w+){0,2} (?:par erreur|d'achat|de commande)\b", r"\bpar erreur\b",
    r"\b(?:en cas de|au moindre|si (?:vous avez |tu as |il y a )?(?:un |le moindre |des )?) ?(?:probleme|question)\b",
    r"\bn'hesitez? (?:pas|surtout pas)\b", r"\bpas (?:cher|chere|mal|de chance)\b", r"\bnon negociable\b",
    r"\banti[ -]?(?:chocs?|casse|rayures?)\b", r"\bsans (?:prise de tete|engagement)\b", r"\bpas (?:serieux|sérieux)\b",
    r"\b(?:remboursement|retour)s?(?: \w+){0,3} (?:probleme|panne)\b", r"\bpas d[e'] ?(?:echange|retour|remise|negociation)s?\b",
    # « il ne rame pas, ne bug pas, ne chauffe pas »
    r"\b(?:ne |n')?(?:(?:se |s')?(?:rame|bugg?u?e?|beugu?e?|lagg?u?e?|chauffe|surchauffe|plante|freeze?|crash?e?|redemarre|clignote|gresille|decolle)) (?:pas|jamais)(?: (?:du tout|tout seul))?\b",
    r"\bcomme (?:vous |on |tu )?(?:pouvez |peut |peux )?(?:le |la |les )?(?:voir|constat\w+) (?:sur|dans) (?:les |la )?(?:photos?|images?)\b",
    r"\b(?:il |elle )?(?:ne )?manque (?:rien|pas)\b", r"\bpas (?:un|une) seule? (?:probleme|rayure|defaut|fissure|panne)\b",
    r"\b(?:jamais|pas) (?:ete )?(?:pris|tombee?s?|passee?s?|en contact|sejourne\w*)(?: \w+){0,3} (?:l' ?)?eau\b", r"\bni repris ni echange\b", r"\bpaiement (?:securise|par|via|sur) (?:par |via |sur )?vinted\b",
)))

# --- 2. Morceaux de phrase et négations --------------------------------------
_SAUF = _ou("sauf", "hormis", "excepte", "mis a part", "a part", "hors mis", "excepted?", "apart from", "tranne", "a parte", "salvo", "excepto",
            "menos", "behalve", "ausser", "exceto", "a l'exception d[eu]s?", "en dehors d[eu]s?")
_MAIS = _ou("mais", "par contre", "cependant", "toutefois", "en revanche", "neanmoins", "malgre", "car", "parce que", "vu que", "puisque", "donc",
            "but", "however", "because", "ma", "pero", "però", "perche", "porque", "maar", "want", "aber", "weil", "mas", "sinon", "depuis",
            r"et (?=(?:ils?|elles?|on|ca|je|ne|n'|c'est|le|la|les|l'|mon|son)\b)", r"and (?=(?:it|the)\b)", r"e (?=(?:il|la|non|lo)\b)")
_COUPE = re.compile(rf"[.!?;,\n()\[\]]+|(?<= )[-–—•/|]+(?= )|\b(?P<sauf>{_SAUF})\b|\b{_MAIS}(?=\s|$)")

_MOTS_NEG = _ou(
    "pas", "aucune?s?", "sans", "jamais", "ni", "zero", "0", "non", "nulle?", "rien",
    "no", "not", "never", "without", "none", "nessun[oa]?", "mai", "senza", "niente", "sin", "ningun[oa]?", "nunca", "geen", "nooit", "zonder", "niet",
    "kein(?:e|en|er|erlei)?", "nie", "ohne", "nicht", "nenhuma?", "sem", "nao", "frei von", "vrij van", "priv[oaie] di", "libre de", "livre de", "free of",
)
_NEG = re.compile(r"\b" + _MOTS_NEG + r"\b")
# Seule réponse admise après le mot : « rayures : aucune ». « Défaut pas gênant » reste un défaut.
_NEG_APRES = re.compile(r"^\s*[:=]?\s*(?:aucune?s?|non|zero|0|rien|neant|ras|no|none)\s*$")
# Mots permis entre la négation et sa cible. Tout autre mot coupe la négation :
# « jamais utilisé écran fissuré » et « aucun souci écran cassé » restent des refus.
_LIEN = re.compile(r"^(?:\s|'|" + _MOTS_NEG + r"\b|" + _ou(
    "d", "de", "du", "des", "pour", "fur", "compatible", "avec", "la", "le", "les", "l", "un", "une", "a", "au", "aux", "eu", "eut", "ete", "est", "soit", "y", "sur", "dans", "ou", "et", "ni",
    "connue?s?", "gros(?:se|ses)?", "petite?s?", "grande?s?", "moindre", "seule?", "visibles?", "traces?", "signes?", "marques?", "presence", "type", "sorte", "niveau",
    "meme", "vraiment", "particulier\\w*", "apparente?s?", "majeure?s?", "mineure?s?", "important\\w*", "present\\w*", "quelconque", "autres?", "reel\\w*", "technique\\w*",
    "the", "any", "a", "of", "on", "been", "or", "major", "other", "di", "il", "lo", "alcun\\w*", "stat[oa]", "o", "e", "el", "ha", "sido", "und", "oder", "en", "van", "von", "der", "die", "das", "einen?",
    "ecran", "batterie", "camera", "dos", "vitre", "face", "id", "reseau", "wifi", "bluetooth", "charge", "son", "micro", "boutons?", "chassis", "coque", "fonctionnement", "utilisation", "barrettes?", "ram", "memoire", "display", "bildschirm", "glas", "scherm", "sturz", "wasser", "water",
    # « keinerlei Mängel oder Beschädigungen », « geen barsten of diepe beschadigingen ».
    "mangeln?", "macken", "kratzern?", "gebrauchsspuren", "gebruikssporen", "barsten", "krassen", "risse", "surface", "sonstigen?", "gro(?:ss|ß)en?", "tiefen?", "diepe", "grote", "sichtbaren?", "zichtbare",
) + r"\b)*$")


def _morceaux(texte):
    """Liste de (morceau, après_un_sauf)."""
    out, debut, sauf = [], 0, False
    for m in _COUPE.finditer(texte):
        out.append((texte[debut:m.start()].strip(" :"), sauf))
        debut, sauf = m.end(), bool(m.group("sauf"))
    out.append((texte[debut:].strip(" :"), sauf))
    return [(x, s) for x, s in out if x]


def _nie(morceau, debut, fin):
    """Vrai si une négation vise ce mot, et rien d'autre avant lui."""
    avant = morceau[max(0, debut - 80):debut]
    negations = list(_NEG.finditer(avant))
    if negations and _LIEN.match(avant[negations[-1].end():]):
        return True
    return bool(_NEG_APRES.match(morceau[fin:]))


# --- 3. Vocabulaire ----------------------------------------------------------
_ORGANES = {
    "ecran_casse": ("ecran(?! arriere)", "vitre(?! arriere| du dos)", "dalle", "lcd", "oled", "tactile", "affichage", "display", "screen", "schermo(?! posteriore)", "vetro(?! (?:posteriore|(?:di )?dietro))",
                    "pantalla", "scherm", "bildschirm", "ecra", "pixels?", "retro ?eclairage", "luminosite", "face avant", "facade", "bords?"),
    "dos_casse": ("dos", "arriere", "face arriere", "vitre arriere", "vitre du dos", "back ?(?:glass|cover)?", "ecran arriere", "schermo posteriore", "vetro (?:posteriore|(?:di )?dietro)", "scocca", "trasera", "achterkant",
                  "achterglas", "ruckseite", "chassis?", "cadre", "contour", "tranche"),
    "camera_hs": ("camera", "cameras", "photos?(?= (?:floue?s?|sombres?))", "objectif", "lentille", "flash", "facetime", "zoom", "auto ?focus", "mise au point",
                  "stabilisateur", "capteur photo", "fotocamera", "camara", "kamera", "lens"),
    "face_id_hs": ("face id", "touch id", "empreinte", "reconnaissance faciale", "capteur(?! photo)", "capteurs", "proximite", "faceid"),
    "micro_hp_hs": ("micro", "micros", "microphone", "haut parleur", "hp", "ecouteurs?(?= (?:interne|du haut|hs|gresil))", "son", "audio", "speaker", "volume sonore",
                    "altoparlante", "microfono", "altavoz", "lautsprecher", "luidspreker", "vibreur", "vibration", "vibrations"),
    "connecteur_charge": ("port", "prise", "connecteur", "lightning", "usb ?-?c", "charge", "recharge", "induction", "magsafe", "charging", "ricarica", "carga"),
    "batterie_faible": ("batterie", "autonomie", "batteria", "bateria", "battery", "batterij", "akku", "accu"),
    "autre_panne": ("boutons?", "volume", "power", "home", "switch", "silencieux", "touches?", "wifi", "bluetooth", "gps", "nfc", "apple pay", "reseau", "signal",
                    "sim", "esim", "tiroir sim", "lecteur sim", "antenne", "gyroscope", "boussole", "accelerometre", "true tone", "carte mere", "3d touch",
                    "haptique", "tasto", "tasti", "boton", "botones", "knop", "taste", "button"),
}
_ORGANES_RAM = {
    "autre_panne": ("barrettes?", "ram", "memoire", "modules?", "kit", "puces?", "pins?", "broches?", "contacts?", "connecteurs?", "pcb", "slot", "rgb", "led",
                    "eclairage", "dissipateur", "radiateur", "stick", "pc", "ordinateur", "xmp", "expo"),
}
# État mauvais : seul, il suffit. Une négation juste avant l'annule.
_MAUVAIS = _ou(
    "hs", "ko", "defaut", "defectueux", "defaillan\\w*", "panne", "probleme", "bemol", "casse", "fissure", "fele\\w*", "bris(?:e|ee|es|ees)", "eclat(?:e|ee|es|ees)",
    "explos(?:e|ee|es|ees)", "fendue?s?", "tordue?s?", "vrille\\w*", "abim\\w*", "endommag\\w*", "deteriore\\w*", "oxyd\\w*", "corro\\w*", "gonfl\\w*", "rouill\\w*",
    "bugs?", "bugue\\w*", "beugs?", "beugue\\w*", "bugge\\w*", "plant(?:e|ent|age|ages)", "freez\\w*", "crash\\w*", "lags?", "lague\\w*", "rament?", "saccad\\w*",
    "surchauff\\w*", "chauff(?:e|ent)", "clignot\\w*", "scintill\\w*", "gresill\\w*", "gresil\\w*", "dysfonction\\w*", "anomalies?", "instabl\\w*", "capricieu\\w*",
    "erreurs?", "errors?", "artefacts?", "bsod", "ecran bleus?", "corromp\\w*", "morte?s?", "crame\\w*", "grille(?:e|es|r)?(?! tarifaire)", "brule\\w*", "foutue?s?", "fichue?s?",
    "nase", "naze", "kaputt?", "inutilisable\\w*", "irreparable\\w*", "incomplete?s?", "manqu(?:e|ent|ant|ante|antes|ants)", "lache", "tombe(?:e|es)?", "chute", "noye\\w*", "humidite",
    "redemarr\\w*", "reboot\\w*", "bootloop", "boucle", "aleatoire\\w*", "difficilement", "malheureusement", "bricoleurs?", "bidouilleurs?", "collectionneurs?", "reparateurs?",
    "piece inconnue", "pieces inconnues", "(?:piece|batterie|ecran) inconnue?", "fatigue(?:e|es)?", "defraichi\\w*", "enfonce(?:e|es)?", "decoll\\w*", "ghost ?touch",
    "burn ?in", "echo", "plant(?:er|ee?s?|ait)", "pliee?s?", "miettes?", "trous?", "toile d'araignee", "plongeon", "piscine", "toilettes", "lavabo", "machine a laver", "pluie", "devis", "bricol\\w*", "insensible\\w*", "refuse(?:e|es|s)?", "echec", "echoue\\w*", "bleutee?s?", "delave\\w*", "authentique", "falha\\w*", "flecken", "macchie", "manchas?", "a la ramasse", "a verifier", "da controllare",
    "borros[oa]s?", "macchiat\\w*", "sfocat\\w*", "rayad[oa]s?", "blurry", "s'arrete", "se coupe", "saut(?:e|ee|es|ees)", "muet(?:te)?s?", "tousse", "deconn(?:e|ent|er|ait)", "dejante\\w*", "merde\\w*", "galere\\w*",
 "arrache(?:e|es)?", "inacti(?:f|ve|fs|ves)", "irregulier\\w*", "secouer", "tapoter", "forcer", "mal", "disparue?s?", "se perd", "reparables?", "restauration", "itunes",
    "deteriora\\w*", "lesion\\w*", "graves?(?! precedent)", "sinistre", "hic", "imparfait\\w*", "mauvais\\w*", "pourri\\w*", "degrad\\w*", "defaillance", "perce(?:e|es)?",
    # italien, espagnol, portugais, néerlandais, allemand, anglais
    "rott[oaie]", "guast[oaie]", "difett\\w*", "danneggiat\\w*", "crepat\\w*", "cadut\\w*", "problem[aei]s?", "rot[oa]s?", "averiad\\w*", "danad\\w*", "defectuos\\w*", "agrietad\\w*",
    "golpes?", "partid[oa]s?", "quebrad\\w*", "avariad\\w*", "defekt\\w*", "gesprungen", "gebrochen", "beschadig\\w*", "breuk\\w*", "valt (?:\\w+ )?uit", "risse", "sprung", "gebarsten", "kapot", "stuk", "barst\\w*",
    "broken", "cracked", "cracks?", "damaged?", "faulty", "defective", "dead", "issues?", "smashed", "shattered",
    "schaden", "schade", "bruche?", "bent (?:frame|chassis|corner|body|housing)", "(?:frame|chassis|corner|body|housing) (?:is )?bent", "riss", "mangel", "\\w*fehler\\w*", "wackelkontakt", "barst", "krapoet", "barulho", "ruido", "rumore", "danos?", "avarias?", "defeitos?", "problemas?", "guasti", "guasto", "graffiato",
    "flicker\\w*", "glitch\\w*", "unresponsive", "stuck", "loose", "worn", "lento", "lenta",
)
# Expressions négatives par elles-mêmes : aucune négation ne les annule.
_NON_VITE = r"(?! (?:vite|rapide\w*|longtemps|fort|loin|qu(?:e|'a)\w* (?:bien|parfait)|cher|mal\b))"
_REFUS = tuple((nom, re.compile(motif)) for nom, motif in (
    ("ne marche pas", rf"\b(?:ne |n'|s')?(?:(?:me |se |s'|m'|l'|nous |y )?){_VERBE}(?: \w+)? (?:pas|plus)\b{_NON_VITE}(?! (?:de probleme|un seul probleme|a \d))"),
    ("ne marche pas", rf"\bne? ?(?:s'|se |m'|me |l')?{_VERBE} (?:que|qu')"),
    ("marche mal", rf"\b{_VERBE} (?:\w+ )?(?:mal|moyen\w*|bizarre\w*|difficilement|parfois|par moments?|une fois sur|a moitie|quand (?:elle|il|ca) veut|encore|peut[ -]etre|par intermittence|de temps en temps)\b"),
    ("ne marche pas", rf"\brien (?:ne |n')?(?:s'|se )?(?!a )(?:{_VERBE}|se passe)\b"),
    ("ne marche pas", r"\bs'est tue?s?$"),
    ("ne marche pas", r"\b(?:non|pas|plus|peu) (?:fonctionnel\w*|utilisable\w*|reconnue?s?|detecte\w*|disponible|dispo|operationnel\w*|stable|exploitable)\b"),
    ("ne marche pas", r"\bimpossible (?:de|d'|a)\b|\bpeut (?:pas|plus)\b"),
    ("par moments", r"\b(?:de temps en temps|par moments?|une fois sur (?:deux|trois|2|3)|par intermittence|pas toujours|pas a chaque fois|pas tout le temps)\b"),
    ("s'éteint tout seul", r"\b(?:s'eteint|s'eteignent|se coupe|se ferme|se bloque|se fige|se vide|se decharge) ?(?:tout(?:e)? seule?|tres vite|vite|rapidement|a \d+|sans raison|souvent)?\b"),
    ("fonction absente", r"\b(?:plus|pas|sans|aucune?) (?:de |d')?(?:son|audio|reseau|signal|face id|touch id|wifi|bluetooth|image|affichage|tactile|vibreur|vibration|camera|true tone|charge)\b(?! (?:deforme|defaut|probleme))"),
    ("réparation à faire", r"\b(?:a|faut|faudra|falloir|faudrait|devra|doit|prevoir(?: de)?|necessite(?: de)?|besoin (?:de|d')|reste a|penser a|juste)(?: \w+){0,2} (?:changer|remplacer|reparer|refaire|revoir|nettoyer|recoller|ressouder)\b"),
    ("réparation à faire", r"\b(?:a prevoir|a reparer|a changer|a remplacer|a revoir|a refaire|a retaper|a nettoyer|en reparation|bonne a changer|en service|entretien requis)\b"),
    ("pour pièces", r"\bpour (?:les )?piece\b|\ben l'? ?etat\b|\bdans l'etat\b|\bas is\b|\bno returns?\b|\bfor parts\b|\bspares?\b|\bper pezzi\b|\bpara piezas?\b|\bpara pecas\b|\bfur bastler\b|\bvoor onderdelen\b|\bvendue?s? (?:tel quel|telle quelle)\b"),
    ("non testé", r"\bplus de quoi (?:le |la |les )?tester\b|\bno probad\w*|\bda provare\b|\bpas (?:de garantie (?:que|qu'|de|du)|garantie?s?)\b|\bsans (?:aucune )?garantie (?:de|d'|que|du|qu')|\b(?:sin|senza|without|no|ohne|geen) (?:\w+ )?(?:garant\w*|garanzi\w*|warrant\w*) (?:de|di|of|that|auf|que|che)\b|\bpas (?:eu |pris |trouve )?(?:le |de )?temps\b|\b(?:non|pas|jamais|pas pu|pas encore|not|un)[ -]?(?:ete |pu (?:le |la |les )?)?test(?:ee?s?|er|ed)\b|\ba tester\b|\bsans garantie(?: (?:de|d'|que|du|qu')|\s*$)|\bnon testat\w*|\bsin probar\b|\bniet getest\b|\b(?:nicht|un)getestet\b|\bnicht getestet\b"),
    ("vendeur pas sûr", r"\bidk\b|\b(?:don'?t|do not) know\b|\bno idea\b|\bnon so se\b|\bno se si\b|\bweiss nicht\b|\bgaranti[st]? rien\b|\bprobablement\b|\bpeut[ -]etre\b|"
                        r"\b(?:ne |n'|j'? ?)?(?:sais|connais|connait|garantis?|garantit) (?:pas|plus)\b|\baucune idee\b|\bdevrait (?:marcher|fonctionner|aller)\b|\bnormalement (?:ca |elle |il )?(?:marche|fonctionne)\b|\bje pense qu|\bne peux? (?:pas|plus)\b"),
    ("réparation à faire", r"\b(?:va|vanno|da|deve|devono|si deve|hay que|tiene que|para|precisa|necesita|serve|bisogna)(?: \w+){0,2} (?:cambi\w*|sostitu\w*|ripara\w*|arregl\w*|repar\w*|troca\w*|mettere)\b"
                             r"|\b(?:muss|musste|sollte|moet|moeten|needs?|requires?|must)(?: \w+){0,4} (?:getauscht|gewechselt|ersetzt|erneuert|repariert|vervangen|gerepareerd|replac\w*|repair\w*|chang\w*|fix\w*)\b|\bneeds? (?:a |an )?(?:new|repair|replacement|fixing)\b"),
    ("marche seulement en partie", r"\bpas (?:sur|avec) (?:amd|intel|un|une|le|la|les|tous|toutes|mon|ma)\b|\bun[e]? (?:\w+ )?sur (?:deux|trois|2|3|4)\b|\b(?:une|un) seule? (?:\w+ )?(?:marche|fonctionne)|\bonly (?:one|works)\b|\b(?:sort|marche|fonctionne|charge) (?:seulement|uniquement|que)\b|\bdoit etre (?:tenue?|bien|maintenue?)\b|\bappuyer (?:fort|tres|longtemps|plusieurs)\b"),
    ("eau", r"\b(?:pris|tombee?s?|contact|sejourne\w*|passee?s?|degats?|traces?)(?: \w+){0,3} (?:l'? ?)?eau\b|\bwater ?damage\w*"),
    ("autre langue : ne marche pas", r"\b(?:non|no|nao|nem|ne) (?:si )?(?:funziona\w*|funciona\w*|va\b|carica|carga|accende|enciende|liga|works?|prende|parte|legge|riconosc\w*|detecta)"
                                     r"|\b(?:werkt|laadt|doet|start|gaat|funktioniert|geht|ladt|startet|reagiert)(?: \w+){0,2} (?:niet|nicht|nie)\b"
                                     r"|\b(?:doesn'?t|does not|don'?t|do not|won'?t|will not|can'?t|cannot|isn'?t|is not|not|no longer|stopped|never)(?: \w+)? (?:work\w*|charg\w*|turn\w*|power\w*|boot\w*|respond\w*|detect\w*|recogni\w*|function\w*)\b"
                                     r"|\bdura poco\b|\b(?:non|ya no)(?: \w+)? (?:piu|funciona\w*|carga|enciende)\b|\bnicht (?:\w+ )?(?:funktion\w*|erkannt)\b|\best[ae] mal\b"),
))
_REFUS_IPHONE = tuple((nom, re.compile(motif)) for nom, motif in (
    ("compte ou code bloqué", r"\b(?:connais|connait|sais|ai|a|retrouve) (?:pas|plus) (?:le |son |mon )?(?:code|mot de passe|identifiant)|\b(?:code|mot de passe|identifiant)(?: \w+){0,2} (?:oublie\w*|perdu\w*|inconnu\w*)\b"
                              r"|\boublie\w* (?:le |mon |son )?(?:code|mot de passe|identifiant)|\bdemande (?:un |le |l'|son )?(?:code|identifiant|compte|mot de passe)|\bancien(?:ne)? (?:proprietaire|compte)\b"
                              r"|\bcompte(?: \w+){0,2} (?:encore|toujours)\b|\b(?:verrouillage|verrou) d'activation\b|\bactivation lock\b"),
    ("compte ou code bloqué", r"\b(?:reste|y a|avec) (?:encore )?mon compte\b|\blocaliser mon (?:iphone|telephone)\b(?! (?:est )?(?:desactive|coupe|eteint))|\biphone (?:est )?(?:desactive|indisponible|verrouille)\b"),
    ("origine douteuse", r"\b(?:trouvee?|ramassee?|volee?|perdue?) (?:en|dans|sur|a|puis|au|par terre|chez)\b|\bimei (?:non fourni|inconnu|illisible|efface)\b|\bprovenance inconnue\b"),
    ("bloqué opérateur", r"\bbloque(?: (?:sur|chez|par|a|operateur|reseau))* ?(?:sfr|orange|bouygues|free|sosh|red|operateur|vodafone|movistar|tim)\b|\bsim ?lock\w*"),
    ("blacklisté", r"\bblack ?list\w*|\bliste noire\b"),
    ("géré par une entreprise", r"\bmdm\b|\bgestion a distance\b|\bsupervise\w*|\bprofil (?:d')?entreprise\b"),
    ("écran ou pièce non d'origine", r"\b(?:ecran|batterie|vitre|dalle) (?:d'une )?(?:autre|sans) marque\b|\b(?:ecran|vitre|dalle|batterie|piece|display|schermo)(?: \w+){0,4} (?:generique|compatible|adaptable|copie|incell|tft|premier prix|non officiel\w*|pas (?:d'origine|officiel\w*|original\w*)|non (?:d'origine|original\w*|genuine|authentique)|aftermarket|marque inconnue|lcd)\b"),
    ("ce n'est pas le téléphone", r"\bsans (?:le |l'|son )?(?:telephone|iphone|appareil)\b|\b(?:telephone|iphone) (?:non inclus|pas inclus|non fourni)\b|\b(?:boite|emballage|coque|carton|facture) (?:seule?|vide|uniquement|only)\b"
                                  r"|\b(?:telephone|iphone|appareil|modele) (?:factice|de demonstration|de demo|d'exposition)\b|\bfactice\b|\bdummy\b|\breplique\b|\bclone\b|\bimitation\b|\bcontrefacon\b"
                                  r"|^(?:je )?(?:vends? |vend |lot de |lot |\\d+ |une? )*(?:l'|un |une |le |la |uniquement |seulement |juste )*(?:boite|emballage|coque|etui|housse|chargeur|cable|chassis|chasi+s?|carcasse|carte mere|nappe|vitre|verre trempe|(?:ecran|batterie|camera|dalle)(?= (?:\w+ ){0,3}pour (?:un |mon )?(?:iphone|apple)))\b(?! (?:et|offert|fourni|inclus))"
                                  r"|^(?:je )?vends? (?:l'|un |une |le |la |uniquement |seulement |juste )*(?:ecran|batterie|camera|dalle|piece|boite|coque|etui|housse|chargeur|cable)\b"),
))
# « Carte mère OK » dans un téléphone complet parle de son état, pas d'une carte vendue seule.
_ETAT_SAIN = (r"(?: (?:est|reste))?(?: (?:100 ?%|totalement|enti[eè]rement|parfaitement|tout [aà] fait))?"
              r" (?:ok|nickel|impeccable|saine|fonctionnelle|fonctionne(?: (?:tr[eè]s bien|bien|parfaitement))?"
              r"|(?:en )?(?:tr[eè]s )?(?:bon|parfait) [eé]tat(?: de (?:marche|fonctionnement))?)")
_CARTE_SAINE = re.compile(r"(?:(?:et|mais|la|sa) )*carte mere" + _ETAT_SAIN)
_CARTE_SAINE_BRUTE = re.compile(r"\bcarte m[eè]re" + _ETAT_SAIN + r"(?!\w)", re.I)
# Le reste du téléphone doit être cité, sans rien qui annonce une vente à la pièce.
_AUTRE_PARTIE = re.compile(r"\b(?:ecran|vitre|batterie|face ?id|camera|dos|boutons?)\b")
_VENTE_PIECE = re.compile(
    r"\b(?:seule?s?|seulement|uniquement|only|juste (?:la|elle)|nue|a part|separement|demontee?|retiree?|recuperee?|extraite?|provient|provenant|le reste (?:est |a ete )?vendu"
    r"|sans (?:l'? ?)?(?:ecran|telephone|iphone|appareil|chassis|batterie)|(?:vends?|vente)(?: \w+){0,2} carte)\b"
)


_ETAT_VITRE = re.compile(r"(?:la )?vitre(?: avant| arriere| du dos)?(?: et (?:la )?(?:face|vitre|dos)(?: avant| arriere)?)?"
                         r" (?:est |a ete |toujours |jamais |en |tres |legerement |completement |un peu )*(?:proteg\w*|fissure\w*|casse\w*|fele\w*|raye\w*|intacte?s?|impecc\w*|nickel|parfait\w*|(?:bon|excellent) etat|sans rayures?|a changer)\b")


def _carte_saine(morceau, titre, texte):
    return bool(_CARTE_SAINE.fullmatch(morceau.strip(" :-*")) and "carte mere" not in normaliser(titre)
                and _AUTRE_PARTIE.search(texte) and not _VENTE_PIECE.search(texte))


def sans_carte_saine(titre, passage, texte=None):
    """Retire « carte mère OK » pour les filtres qui la liraient comme une panne.

    Rien n'est retiré si une seule mention de la carte mère n'est pas clairement saine."""
    texte = _nettoyer(f"{titre}\n{passage}") if texte is None else texte
    cartes = [m for m, _ in _morceaux(texte) if "carte mere" in m]
    if cartes and all(_carte_saine(m, titre, texte) for m in cartes):
        return _CARTE_SAINE_BRUTE.sub(" ", passage)
    return passage


_REFUS_RAM = tuple((nom, re.compile(motif)) for nom, motif in (
    ("ce n'est pas de la vraie RAM", r"\bfactice\b|\bfausse? (?:ram|barrette|memoire)|\bdummy\b|\bdecorati\w*|\b(?:autocollants?|stickers?|boite|emballage|dissipateurs?|radiateurs?|coque) (?:seule?s?|vides?|uniquement)\b|\brgb uniquement\b"),
    ("ce n'est pas de la vraie RAM", r"\b(?:boites?|emballages?|blisters?) (?:seule?s?|vides?)\b|^(?:lot de )?(?:stickers?|autocollants?)\b|\bprovenance inconnue\b"),
    ("mauvais type de RAM", r"\bregistered\b|\brdimm\b|\blrdimm\b|\becc\b(?= (?:reg|serveur|server))"),
    ("vient d'une machine en panne", r"\b(?:pc|ordinateur|portable|machine|tour) (?:\w+ ){0,3}(?:en panne|hs|mort|qui (?:ne |s'))"),
    ("prix à l'unité", r"\b\d+ ?(?:€|euros?|e|eur) (?:la|l'|par|chaque|chacune?|piece|l'une)\b|\bpiece$"),
    ("incomplet", r"\ben single\b|\bperdue?s?\b|\bil manque\b|\bdepareill\w*"),
    ("prix à l'unité", r"\bprix (?:pour|d'|de|a) ?(?:une|l'|la|1)\b(?: seule)? ?(?:barrette|unite|piece)?|\bl'unite\b|\bpar barrette\b"),
    ("capacité mal reconnue", r"\bau lieu d(?:e|es)\b(?! ?\d+(?:[.,]\d+)? ?(?:e\b|€|eur))"),
    ("instable", r"\b(?:stable|fonctionne|marche|tourne) (?:seulement|uniquement|que) (?:a|en|sous|jusqu)|\binstable\b"),
))
_ARNAQUES = re.compile(r"\b(?:what'?s? ?app|telegram|snapchat|western union|paypal|virement|mandat cash|lydia|paylib|revolut|hors vinted|en dehors de vinted|entre (?:proches|amis)|par mail|numero de telephone|bizum|satispay|"
                       r"bonifico|transferencia|bank transfer|uberweisung)\b|\b0[67](?:[ .-]?\d{2}){4}\b|\+33 ?[67]")
_FAUX_PRIX = re.compile(r"\bne pas acheter\b|\bn'achetez pas\b|\bprix (?:non definitif|indicatif|fictif|symbolique|au hasard|bidon|a debattre en prive)\b|\bfaux prix\b|\b(?:do not|don'?t) buy\b|\bnon comprare\b|\bno comprar\b")
# Lu phrase entière : « vendue car j'ai changé de pc » n'est pas une annonce déjà vendue.
_PAS_A_VENDRE = re.compile(r"^(?:je )?(?:re)?cherche\b|\bj'achete\b|\breserve(?:e|es)? ?(?:pour|a\b|$)|\breserve(?:e|es)?$|\bdeja vendue?s?\b|^(?:article |annonce )?vendue?s?$|\bechange (?:contre|avec)\b|^wanted\b|^(?:ich )?suche\b|^cerco\b|^busco\b")
_PHRASE = re.compile(r"[.!?;,\n()\[\]]+")
# État mauvais seulement s'il parle d'un organe : « écran noir » oui, « iPhone noir » non.
_ETAT_ORGANE = _ou("noire?s?", "floue?s?", "mort", "faibles?", "usee?s?", "lente?s?", "lents?", "figee?s?", "grisee?s?", "coince(?:e|es)?", "bloque", "dures?", "molle?s?", "mou", "jaunie?s?", "sombres?",
                    "traits?", "lignes?", "taches?", "rayures? profondes?", "impacts?", "chocs?", "choc", "absente?s?", "desactive\\w*", "indisponibles?", "etouffee?s?", "sature\\w*", "deforme\\w*",
                    "bouge\\w*", "souleve\\w*", "croix rouge", "mediocre\\w*", "limite\\w*", "reparee?s?", "flou", "bruits?", "gratte\\w*", "saute\\w*", "poco", "piegee?s?",
                    "troubles?", "poussieres?", "points?", "voile\\w*", "buee", "jeu", "trace(?= dans)", "non(?=\\s*$)", "rouge", "fragile\\w*", "aleas", "difficile\\w*")
_DOUTE = tuple((nom, re.compile(motif)) for nom, motif in (
    ("rayures ou chocs", r"\b(?:rayures?|raye(?:e|es)?|chocs?|impacts?|coups?|bosses?|graffi\w*|kratzer|krassen|krasjes?|scratch\w*|arana\w*)\b"),
    ("pièce déjà changée", r"\b(?:ecran|vitre|camera|face id|connecteur|carte mere)(?: \w+){0,4} (?:changee?s?|remplacee?s?|reparee?s?|refaite?s?)\b(?! (?:chez|par) apple)"),
    ("pièce déjà changée", r"\b(?:pantalla|cristal|schermo|vetro|display|bildschirm|screen|scherm|ecra)(?: \w+){0,4} (?:cambiad\w*|sostituit\w*|replaced|getauscht|ausgetauscht|gewechselt|erneuert|vervangen|trocad\w*|substituid\w*)\b"),
    ("à lire", r"\b(?:voir|regarde[zr]|lire|lisez|cf) (?:les |la |bien |attentivement |toute )*(?:photos?|description|annonce|images?|details?)\b"),
    ("positif nié", r"\bpas (?:tres |trop |si |vraiment |super |le |la |totalement |entierement |completement |toujours )*(?:top|terrible|bon\w*|parfait\w*|nickel|super|propres?|genial\w*|intact\w*|excellent\w*|impeccables?|d'origine|original\w*|100)\b"),
    ("sans garantie", r"\b(?:pas de|sans(?: aucune?)?|aucune|plus de) garantie\b"),
    ("réserve du vendeur", r"\b(?:juste|seule?|seulement|uniquement|unique|simplement(?= (?:un|une|le|la|l'))|petit (?:hic|bemol|detail|truc)|nb|a savoir|a noter|attention|precision|il faut|faut|doit etre|quand meme|quasi\w*|presque|environ|"
                           r"solo|unic[oa]|lo unico|only|just|nur|alleen|enkel|apenas|unica|leider|purtroppo|sfortunatamente|desgraciadamente|lamentablemente|infelizmente|unfortunately|helaas)\b"),
))
# « (voir photos) » tout seul : à regarder, mais pas un doute si le vendeur dit que tout fonctionne.
_VOIR_PHOTOS = re.compile(r"(?:voir|regarde[zr]|cf) (?:les |bien |toutes )*(?:photos?|images?)")
_MICRO_RAYURES = re.compile(r"\b(?:micro|legeres?|petite?s?|fines?|quelques|infimes?|tres)[ -]?(?:legeres? |petites? |micro[ -]?)?(?:rayures?|traces?|marques?)\b")
# Preuve que ça marche. « Bon état » seul parle de l'aspect : ce n'est pas une preuve.
_PREUVES = re.compile(
    r"\b(?:fonctionn(?:e|el|elle|els|elles|ent|ant|ait|aient)|fonctionnement|marche(?:nt)?|teste(?:e|es)?|operationnel\w*|stables?|parfait etat|etat parfait|jamais (?:utilise\w*|servi\w*|ouvert\w*)|sous (?:blister|garantie|scelle)|reconditionne\w*|"
    r"(?:aucune?|sans(?: aucune?)?|pas de|pas d'|zero|jamais eu de) (?:probleme|defaut|panne|erreur)|rien a signaler|(?:boutons?|camera|face id|micro|vibreur|wifi|son|reseau) (?:est |sont )?ok|ras|tout (?:est )?ok|"
    r"funzionant\w*|funziona\w*|perfett[oe] (?:stato|condizioni)|perfette condizioni|condizioni perfette|mai usat\w*|nessun (?:difetto|problema)|funciona\w*|funcional\w*|perfecto estado|perfectas condiciones|perfeito estado|nunca usad\w*|"
    r"(?:doet|doen) het (?:nog )?(?:steeds )?(?:prima|goed|perfect|uitstekend)|werkt|werken|werkend|funktionier\w*|funktionsfahig\w*|voll funktions\w*|einwandfrei\w*|works?|working|perfect condition|never used|no issues|memtest (?:ok|passe\w*))\b")
_ENUM_NOMS = _ou("rayures?", "chocs?", "coups?", "impacts?", "traces?", "marques?", "fissure", "defaut", "probleme", "panne", "casse", "bosses?", "eclats?", "graffi", "kratzer", "krassen", "schade", "mangel", "scratch\\w*", "defeitos?", "difett\\w*")
# « Aucune rayure, fissure ou défaut » : toute la liste est niée, si elle finit la phrase.
_RX_ENUM_NOMS = re.compile(r"\b" + _ENUM_NOMS + r"\b")
_ENUM = re.compile(r"\b(?:aucune?s?|sans|pas d[e']|pas le moindre|zero|nessun[oa]?|senza|sin|ningun[oa]?|geen|keine?|ohne|no|without|sem|nenhuma?) ?(?:gros(?:se)? |petite? |moindre )?" + _ENUM_NOMS
                   + r"(?:(?: ?, ?| (?:ou|et|ni|or|and|y|e|o|und|oder|en|of) )(?:de |d'|aucune? |sans |ni )?" + _ENUM_NOMS + r")+(?=\s*(?:[.,;!?\n)]|$))")
_NEUTRE_BRUT = re.compile(r"\b(?:ne |n')?(?:rame|bugu?e?|lagu?e?|chauffe|plante|freeze?) (?:pas|jamais)\b|\ben cas de (?:probl[èe]me|souci)[^.\n]{0,40}", re.I)


# Ce qui rend une phrase sur une pièce clairement positive ou neutre.
_SAIN = re.compile(
    r"\b(?:ok|nickel|impec\w*|parfait\w*|perfet\w*|perfect\w*|perfeit\w*|neu(?:f|ve|fs|ves)|nuov\w*|nuev\w*|new|neue?r?|nieuw\w*|bon(?:ne|s|nes)?|buon\w*|buen\w*|gut\w*|goed\w*|good|great|excellent\w*|fonctionn\w*|marche\w*|"
    r"funzion\w*|funcion\w*|funktion\w*|werk\w*|works?|working|einwandfrei\w*|operationnel\w*|intacte?s?|propres?|clean|super|top|genial\w*|magnifique\w*|sublime\w*|merveille|(?:d')?origine|original\w*|proteg\w*|protection|trempe|film|offert\w*|inclus\w*|fourni\w*|"
    r"livre\w*|sous garantie|sante|capacite|health|salute|salud|capaciteit|\d+ ?(?:mah|mpx?|megapixels?|pouces?|hz|k|w)|oled|retina|teste\w*|debloque\w*|tient (?:bien|toute|tres bien|la journee)|"
    r"jamais (?:ete )?(?:change|repare|ouvert|demonte|remplace|touche|casse|tombe)\w*|(?:change|remplace)e?s? (?:chez|par) apple)\b|\d ?%"
    r"|(?<!non )(?<!no )(?<!poco )(?<!mal )\b(?:operativ[oaie]|integr[oaie]|cuidad[oa]s?|unbeschadigt|onbeschadigd|intakt)\b")
# Une protection posée sur l'écran n'est pas l'écran : sa phrase ne dit rien de la dalle.
_PROTECTION = re.compile(
    r"\b(?:\d+ )?(?:screen ?protectors?|protector(?:es)? (?:de |para )?(?:la )?pantallas?|cristal(?:es)? templados?|vetr[oi] (?:protettiv[oi]|temperat[oi])(?: (?:per|sull?o?|dello) (?:lo |il )?(?:schermo|display))?"
    r"|pellicol[ae] protettiv[ae](?: (?:per|sull?o?|dello) (?:lo |il )?(?:schermo|display))?|(?:display|bildschirm)?(?:panzer)?schutz(?:folien?|glas(?:er)?)|panzer(?:glas\w*|schutz\w*)"
    r"|beschermglas|beschermcover|screen ?protected|(?:vitres?|ecran|film|verre) (?:de protection|protect(?:eur|rice)s?|trempee?s?)|protege[ -]ecrans?|peliculas? (?:de )?(?:vidro|protetoras?|protecao))"
    r"(?: (?:op|auf|sur|en|on|no|sul|sullo)(?: (?:het|dem|la|the|l'))? ?(?:scherm|display|ecran|pantalla|screen|schermo|ecra))?\b")
# « Schermo immacolato », « kratzerfrei », « sin arañazos » : écran sain, sauf si une négation précède.
_SAIN_LANGUES = re.compile(
    r"(?<!non )(?<!non in )(?<!no )(?<!not )(?<!not in )(?<!nicht )(?<!nicht in )(?<!niet )(?<!niet in )(?<!nao )(?<!poco )\b(?:"
    r"immacolat\w*|impecc?ab[il]\w*|impecavel|ottim[oaie]|excelente|excellent|heile?|kratzerfrei|krasvrij|makellos\w*|tadellos\w*|unversehrt\w*|gepflegt\w*|gaaf|mooie|intact[oa]s?|intatt[oa]|flawless|pristine|geschutzt"
    r"|(?:senza|sin|sem|zonder|ohne|without|no|keine?|keinerlei|geen|nessun\w*|ningun\w*|nenhum\w*)(?: \w+)? (?:graffi\w*|rigatur\w*|aranazos?|rasgunos?|riscos?|krassen|krasjes|kratzern?|scratches|marks?))\b")
_COURANTS = frozenset("""
    a ai as au aux avec ce ces cet cette ca c ci d dans de des du elle elles en est et eu entre fait il ils j je l la le les leur leurs lui ma mais me mes moi mon n ne nos notre nous on ont ou par pas pour qu que qui s sa se ses si son sont
    sous sur t ta te tes toi ton tu un une vos votre vous y tout tous toute toutes tres bien plus aussi donc car comme encore meme sinon avant apres iphone telephone phone apple smartphone appareil modele portable mobile pro max mini vends vend
    vendu vendre bonjour hello salut noir noire blanc blanche bleu bleue rouge vert verte rose or gris grise violet mauve minuit etoile stellaire midnight starlight sideral graphite couleur coloris taille version etat ancien annee
    go gb to tb fonction fonctions option options avant arriere cote cotes haut bas gauche droite double triple grand angle ultra selfie principal principale photo photos video videos mode nuit portrait cinematique hd full
    the and is are with of my it its this il lo i gli con di e per mio el los las y con mi der die das und mit von mein ist het een met en van mijn o os as com do da meu no na
    including includes incluso inclusa inclusi incluido incluida incluidos incluyendo inklusive
    boite cable chargeur coque facture adaptateur ecouteurs housse etui notice emballage carton accessoires recharge magsafe lightning usb type compris ddr5 ddr ram memoire barrette barrettes kit dimm sodimm mhz mt cl ghz xmp expo rgb led
""".split())


# Phrases banales d'une annonce saine : raison de la vente, envoi, politesse.
# « 2x16 Go 5600 MHz CL30 » : ligne technique, rien à comprendre de plus.
_TECHNIQUE = re.compile(r"\b\d+ ?(?:go|gb|to|tb|mhz|mt|ghz|cm|mm|pouces?|v|w)\b|\bddr ?5\b|\bcl ?\d+|\b(?:u|so)-?dimm\b|\bpc5-|\d{4,}")
_BANALS = frozenset("""
    ideal montage gaming jeu jeux bureautique udimm utiles technique techniques donnees daten technische hersteller marca marke fabricante produttore formato memoria modulo modulos moduli module modules ordenador ordinateurs portatil portatile
    computer laptops notebook acquistata acquistato comprada questa questo questi estas esta este sono beide zusammen bieten insgesamt gesamt compatibili kompatibel geeignet compatibile compatibles adapte adaptee adaptes convient
    si avez suis mettre overclocke overclockee overclockees overclockes valide validee comprada comprado kaum benutzt getestet venduta venduto smontata ecc utilizada usada usado gebraucht
    achat achete achetee acheter acquis utilise utilisee utilisation usage servi peu mois an ans annees jour jours semaine semaines depuis suite cause changement change changer passe passage upgrade evolution cadeau noel anniversaire
    envoi envoye envoie expedition expedie colis suivi soigne soignee rapide rapidement main propre remise livraison mondial relay vinted poste chronopost bulle protege protegee protection question questions hesitez hesite contacter message messages
    disponible dispo merci cordialement bonne journee soiree prix negociable ferme euros eur facture ticket caisse preuve garantie certificat orange sfr bouygues free fnac darty amazon boulanger ldlc topachat materiel net back market
    samsung corsair kingston crucial gskill skill fury vengeance trident hynix micron adata teamgroup patriot lexar lenovo hp dell asus acer msi gigabyte asrock intel amd ryzen core pc portable ordinateur fixe gamer tour desktop laptop
    marque reference ref modele numero serie frequence latence tension volts total lot lots pack ensemble paire deux trois quatre une seul fois compatible processeur carte mere installer installe monte montee demonte demontee retire retiree
    provient provenant vient issu issue ancien ancienne nouveau nouvelle nouvel autre autres femme mari fille fils pere mere ami frere soeur travail boulot plus besoin sert servait inutile double doublon vente vendue vendus vendues cede
    possede possedait eu avais etait avoir etre faire fait peut peux possible possibles voir demande demander renseignement renseignements information informations infos details photo photos description conforme identique reel reelle
    reinitialise reinitialisee reset efface effacee compte icloud deconnecte deconnectee supprime supprimee retire code operateur operateurs desimlocke debloque pret prete emploi servir utiliser allumer branche brancher
    toujours souvent tellement assez vraiment simplement juste environ presque quelques petit petite petits petites grand grande beau belle joli jolie magnifique sublime excellent excellente propre soigneux soigneuse entretenu entretenue
    fumeur maison non sans rien jamais aucun aucune seulement chez apres pendant durant lors quand parce puisque afin via vers entre contre dessus dessous dedans dehors ici cela ceci celui celle ceux
    android google pixel galaxy huawei xiaomi watch airpods ipad macbook sim esim double nano capacite stockage cycles sante originale original reconditionne reconditionnee occasion garanti
    for sale selling bought used new phone from shipping fast price upgraded hello thanks please contact very been has have only since because box charger vendo vendesi usato spedizione prezzo ottimo stato perche ho comprato nuovo scatola originale caricatore
    envio precio comprado hace meses caja cargador estado regalo verkaufe verkauft handy gekauft versand preis jahre monate weil neues ovp originalverpackung zustand verkoop gekocht verzenden nieuw doos oplader staat vendo comprei caixa carregador
    sehr alle funktionen volledig jaar oud estetico esteticamente giorni anni uso signos normales segni usura normali
""".split())


def _incomprise(morceau):
    """Phrase entière que rien n'explique : ni positive, ni banale. Rendue au propriétaire."""
    if _TECHNIQUE.search(morceau) or _SAIN.search(morceau) or _PREUVES.search(morceau) or _RX_MAUVAIS.search(morceau) or _RX_ENUM_NOMS.search(morceau):
        return False
    mots = [m for m in re.findall(r"[a-z]{3,}", morceau) if m not in _COURANTS and m not in _BANALS]
    for cle_motifs in _RX_ORGANES.values():
        mots = [m for m in mots if not any(motif.fullmatch(m) for motif in cle_motifs.values())]
    return bool(mots)


def _incompris(morceau, organes):
    """Phrase sur une pièce, sans rien de positif, avec au moins un mot que l'on ne connaît pas."""
    if not organes or _SAIN.search(morceau) or _SAIN_LANGUES.search(morceau) or _RX_MAUVAIS.search(morceau) or _RX_ENUM_NOMS.search(morceau):
        return False  # positif, ou panne déjà niée par le vendeur
    reste = _MICRO_RAYURES.sub(" ", morceau)
    for cle in organes:
        for motif in (_RX_ORGANES["iphone"].get(cle), _RX_ORGANES["ddr5"].get(cle)):
            reste = motif.sub(" ", reste) if motif else reste
    return any(mot not in _COURANTS for mot in re.findall(r"[a-z]{2,}", reste))


# --- 4. Lecture --------------------------------------------------------------
@lru_cache(maxsize=1)
def _gros_filtre():
    """Le filtre du bot iPhone, chargé tel quel. Absent : on s'en passe."""
    nom = "_gros_filtre_iphone"
    try:
        # Lu puis compilé en mémoire : rien n'est écrit dans sources/, pas même un cache.
        module = types.ModuleType(nom)
        module.__file__ = str(GROS_FILTRE)
        sys.modules[nom] = module
        exec(compile(GROS_FILTRE.read_text(encoding="utf-8"), str(GROS_FILTRE), "exec"), module.__dict__)
        return module
    except Exception:
        sys.modules.pop(nom, None)
        LOG.warning("Filtre du bot iPhone introuvable, lecture avec les règles locales seulement")
        return None


# Raisons qu'aucune pièce ne répare : jamais acceptées, même sur un iPhone « à réparer ».
_GRAVES = {
    "eau", "non testé", "vendeur pas sûr", "compte ou code bloqué", "origine douteuse", "bloqué opérateur", "blacklisté", "géré par une entreprise",
    "ce n'est pas le téléphone", "ce n'est pas un téléphone à vendre", "paiement ou contact hors Vinted", "faux prix", "pas à vendre",
}
_CLES_GROS_FILTRE = {"ecran": "ecran_casse", "batterie": "batterie_faible", "dos": "dos_casse", "vitre_arriere": "dos_casse", "camera": "camera_hs", "face_id": "face_id_hs",
                     "micro": "micro_hp_hs", "haut_parleur": "micro_hp_hs", "connecteur": "connecteur_charge", "charge": "connecteur_charge"}


_RX_ORGANES = {
    niche: {cle: re.compile(r"\b" + _ou(*mots) + r"\b") for cle, mots in table.items()}
    for niche, table in (("iphone", _ORGANES), ("ddr5", _ORGANES_RAM))
}


# Sur une RAM, « barrette » ou « kit » sont partout : seules ces pièces rendent la phrase suspecte.
_RX_PIECE_RAM = re.compile(r"\b(?:puces?|pins?|broches?|contacts?|connecteurs?|pcb|slot|eclairage|dissipateur|radiateur)\b")


def _organes_cites(morceau, niche):
    sans = _PROTECTION.sub(" ", morceau) if niche == "iphone" else morceau
    return [cle for cle, motif in _RX_ORGANES[niche].items() if motif.search(sans)]


def _premier(motif, morceau, annulable=True):
    for m in motif.finditer(morceau):
        if not annulable or not _nie(morceau, m.start(), m.end()):
            return m
    return None


_RX_MAUVAIS = re.compile(r"\b" + _MAUVAIS + r"\b")
_RX_ETAT_ORGANE = re.compile(r"\b" + _ETAT_ORGANE + r"\b")


def _nettoyer(brut):
    return _ENUM.sub(" aucun probleme ", _NEUTRE.sub(" ", normaliser(brut)))


def _inquiete(passage):
    return any(_premier(_RX_MAUVAIS, m) or _premier(_RX_ETAT_ORGANE, m) for m, _ in _morceaux(_nettoyer(passage)))


def lire(titre, description="", niche="iphone", filet=True):
    """Verdict sur l'annonce entière, avec les passages qui l'expliquent.

    Le tableau relit jusqu'à 100 annonces à chaque nouveauté : le résultat d'un
    même texte est gardé en mémoire, et l'appelant en reçoit sa propre copie.
    ``filet=False`` saute les notes « À lire » du gros filtre : le verdict
    refus / les défauts restent ceux du diagnostic, seuls les doutes baissent.
    """
    niche = str(niche or "").strip().lower()
    if niche not in NICHES:
        niche = "iphone"
    return copy.deepcopy(
        _lire(str(titre or ""), str(description or ""), niche, bool(filet))
    )


@lru_cache(maxsize=1024)
def _lire(titre, description, niche, filet=True):
    brut = re.sub(r"\s*\n\s*", "\n", re.sub(r"([^\w\s])\1{3,}", r"\1\1\1", f"{titre or ''}\n{description or ''}"[:TEXTE_MAX]))
    texte = _nettoyer(brut)
    propres = _REFUS_IPHONE if niche == "iphone" else _REFUS_RAM
    refus, doutes, preuves, defauts, graves, a_lire = [], [], [], [], [], []

    def noter(liste, nom, morceau, organes=()):
        extrait = re.sub(r"\s+", " ", morceau)[:EXTRAIT_MAX]
        if (nom, extrait) not in liste:
            liste.append((nom, extrait))
        if liste is refus and nom in _GRAVES:
            graves.append(nom)
        defauts.extend(o for o in organes if o not in defauts)

    du_titre = {m for m, _ in _morceaux(_nettoyer(str(titre or "")))}
    for phrase in _PHRASE.split(texte):
        if _premier(_PAS_A_VENDRE, phrase.strip(" :-*")):
            noter(refus, "pas à vendre", phrase.strip())
    for morceau, sauf in _morceaux(texte):
        organe = _organes_cites(morceau, "ddr5" if niche == "ddr4" else niche)
        if niche != "iphone":
            autres = r"\bddr[ -]?[1235]\b" if niche == "ddr4" else r"\bddr[ -]?[1-4]\b"
            if _premier(re.compile(autres + r"(?! (?:non|pas))"), morceau):
                noter(refus, "mauvais type de RAM", morceau, organe or ["autre_panne"])
        inconnu = organe or ["autre_panne"]
        avant, avant_doutes = len(refus), len(doutes)
        for nom, motif in _REFUS:
            if motif.search(morceau):
                noter(refus, nom, morceau, inconnu)
        for nom, motif in propres:
            if nom == "ce n'est pas le téléphone" and _carte_saine(morceau, titre, texte):
                continue
            if nom == "ce n'est pas le téléphone" and morceau not in du_titre and _ETAT_VITRE.match(morceau):
                continue
            if _premier(motif, morceau):
                noter(refus, nom, morceau)
        if _premier(_RX_MAUVAIS, morceau):
            noter(refus, "panne ou dégât", morceau, inconnu)
        if organe and _premier(_RX_ETAT_ORGANE, morceau) and not _MICRO_RAYURES.search(morceau):
            noter(refus, "panne ou dégât", morceau, organe)
        # « Aucun problème à part des petites rayures sur l'écran » : usure, pas une panne.
        if sauf and organe and len(refus) == avant and not _MICRO_RAYURES.search(morceau):
            noter(refus, "exception annoncée", morceau, organe)
        if _premier(_ARNAQUES, morceau):
            noter(refus, "paiement ou contact hors Vinted", morceau)
        if _FAUX_PRIX.search(morceau):
            noter(refus, "faux prix", morceau)
        if len(refus) == avant:
            for nom, motif in _DOUTE:
                if _premier(motif, morceau) and not (nom == "rayures ou chocs" and _MICRO_RAYURES.search(morceau)):
                    noter(doutes, nom, morceau)
            concerne = organe if niche == "iphone" else [o for o in organe if _RX_PIECE_RAM.search(morceau)]
            if len(doutes) == avant_doutes and _incompris(morceau, concerne):
                noter(doutes, "phrase à vérifier", morceau, concerne)
            if len(doutes) == avant_doutes and morceau not in du_titre and _incomprise(morceau):
                a_lire.append(re.sub(r"\s+", " ", morceau)[:EXTRAIT_MAX])
            m = _PREUVES.search(morceau)
            if m:
                preuves.append(m.group(0))

    if niche == "iphone":
        from analyse_claude import icloud_sain

        gros = _gros_filtre()
        if gros is not None:
            d = gros.diagnostiquer(
                sans_carte_saine(titre, _NEUTRE_BRUT.sub(" ", brut), texte),
                seuil_batterie=SEUIL_BATTERIE,
                filet=bool(filet),
            )
            for cle, libelle in d.reparations:
                noter(refus, libelle, libelle, [_CLES_GROS_FILTRE.get(cle, "autre_panne")])
            for libelle in list(d.risques) + list(d.arnaques):
                noter(refus, libelle, libelle)
                if not libelle.startswith("Vendu pour pièces"):
                    graves.append(libelle)
            if gros.annonce_achat(str(titre or ""), str(description or "")) or gros.pas_un_telephone(str(titre or ""), str(description or "")):
                noter(refus, "ce n'est pas un téléphone à vendre", str(titre or ""))
            for note in d.notes:
                if "parle d'iCloud sans dire" in note and icloud_sain(brut):
                    continue  # « vrij van iCloud », « libero da iCloud » : dit clairement, dans une autre langue
                cite = re.search(r"« (.+) »", note)
                if cite and not _inquiete(cite.group(1)):
                    continue
                if note.startswith(("À lire", "⚠", "L'annonce parle d'un dommage")):
                    noter(doutes, "à lire", note)
    if niche == "iphone" and preuves and not refus:
        renvois = [d for d in doutes if d[0] == "à lire" and _VOIR_PHOTOS.fullmatch(d[1].strip())]
        doutes = [d for d in doutes if d not in renvois]
        a_lire += [extrait for _, extrait in renvois]
    a_lire = list(dict.fromkeys(a_lire))
    if niche != "iphone":
        for passage in a_lire:
            noter(doutes, "phrase à vérifier", passage)
    if not preuves:
        noter(doutes, "rien ne dit que ça marche", str(description or titre or "").strip())
    verdict = "refus" if refus else "doute" if doutes else "ok"
    return dict(
        verdict=verdict,
        niche=niche,
        refus=[dict(raison=n, extrait=e) for n, e in refus],
        doutes=[dict(raison=n, extrait=e) for n, e in doutes],
        defauts=defauts,
        graves=sorted(set(graves)),
        preuves=sorted(set(preuves)),
        a_lire=a_lire,
        resume=("; ".join(f"{n} : « {e} »" for n, e in (refus or doutes)[:3]) or "Rien d'inquiétant dans l'annonce."),
    )
