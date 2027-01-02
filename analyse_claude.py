"""Analyse multilingue iPhone portée depuis le chercheur Claude historique (chasseur-iphone/analyse.py).

Lecture des descriptions FR/EN/IT/ES/DE/NL/PT/PL avec gestion des négations,
correction des fautes courantes, détection d'accessoires au début du titre
(sans rejeter un vrai iPhone vendu avec coque / verre trempé / capas),
et extraction des pannes réparables, blocages (iCloud/MDM/volé/opérateur) et arnaques.
"""
import re
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Modèle et stockage
# ---------------------------------------------------------------------------

RE_MODELE = re.compile(r"i\s?phone\s*(1[0-7])\s*(?:(pro\s*max|pro|max|mini|plus)(?![a-zà-ÿ]))?", re.I)  # « 13 protection offerte » n'est pas un 13 Pro
VARIANTES = {"promax": " Pro Max", "max": " Pro Max", "pro": " Pro", "mini": " mini", "plus": " Plus"}

RE_STOCKAGE = re.compile(r"\b(64|128|256|512)\s*(?:go|gb|g|gigas?|g[ée]gas?)\b", re.I)
RE_TERA = re.compile(r"\b1\s*(?:to|tb)\b", re.I)


def modele_depuis_texte(texte: str) -> str | None:
    m = RE_MODELE.search(texte or "")
    if not m:
        return None
    variante = (m.group(2) or "").lower().replace(" ", "")
    if not variante and m.group(1) in ("16", "17"):
        # 16e, 17e et Air sont d'autres téléphones, bien moins chers que le 16 ou le 17.
        suite = texte[m.end(1):]
        if re.match(r"e\b|\s+e(?=\s*(?:\d|$|[-,.(]))", suite, re.I):
            return f"iPhone {m.group(1)}e"
        if m.group(1) == "17" and re.match(r"\s*air\b", suite, re.I):
            return "iPhone Air"
    return f"iPhone {m.group(1)}{VARIANTES.get(variante, '')}"


def trouver_modele(titre: str, modele_vinted: str) -> str | None:
    """Le titre gagne (le champ Vinted est souvent mal rempli), sauf si le
    champ Vinted est juste plus précis (« iPhone 13 » → « iPhone 13 Pro »)."""
    du_titre = modele_depuis_texte(titre)
    du_champ = modele_depuis_texte(modele_vinted)
    if du_titre and du_champ and du_champ.startswith(du_titre) and len(du_champ) > len(du_titre):
        return du_champ
    return du_titre or du_champ


# « iCloud 1 To offert » : la place en ligne, pas celle du téléphone
EN_LIGNE = re.compile(r"(?:cloud|drive|en ligne)\W{0,3}(?:de |avec )?$|^\W{0,2}(?:de |d'|d’|sur |en )?(?:stockage |espace )?(?:i?cloud|google drive|en ligne)", re.I)


# « Je suis passé au 15 Pro 256 Go », « remplacé par un PC avec RTX 4070 » : ce qu'il a pris à la place n'est pas à vendre.
_APPAREIL = r"(?:i\s?phone|mac\w*|i\s?mac|pc|ordi\w*|laptop|t[ée]l[ée]phone|samsung|galaxy|pixel|mod[èe]le|1\d (?:pro|plus|max|mini))\b"
AUTRE_APPAREIL = re.compile(
    r"\b(?:(?:pass[ée]e?s?|passe|passer|passage) (?:[àa]|au|sur)|remplac[ée]e?s? par|(?:achet[ée]|pris|re[çc]u|command[ée]|achat d['’]|avoir) (?=(?:un |une )?(?:nouve|autre))|(?:upgraded|switched) to)"
    rf"\s*(?:(?:un|une|le|mon|nouveau|nouvel|autre|an?|new)\s+){{0,3}}{_APPAREIL}(?:(?!\bcelui-ci\b)[^.!?\n])*", re.I)


def trouver_stockage(texte: str) -> int | None:
    texte = AUTRE_APPAREIL.sub(" ", texte or "")
    for m in RE_TERA.finditer(texte or ""):
        if not (EN_LIGNE.search(texte[max(0, m.start() - 20):m.start()]) or EN_LIGNE.match(texte[m.end():m.end() + 30])):
            return 1024
    m = RE_STOCKAGE.search(texte)
    return int(m.group(1)) if m else None


# ---------------------------------------------------------------------------
# Détection des pannes et des risques
# ---------------------------------------------------------------------------

NEGATION = re.compile(
    r"\b(jamais|pas|aucun|aucune|aucunes|sans|ni|non|rien|z[ée]ro|no|not|never|geen|kein|keine|nessuna?|ning[úu]n|ninguna|nenhuma?|sin|ohne|senza|zonder|without|n[ãa]o|nem|sem|niet|nicht|nunca|nie|nooit|bez|brak"
    r"|(?<!en )(?<!fin )(?<!but )(?<!du )(?<!le )(?<!\d )mai(?= (?:stat|cadut|bagnat|apert|ripar|avut|usat|rott)|\s*$))\b"  # italien ; « en mai » est un mois
)
FIN_DE_PHRASE = re.compile(r"[.!?\n,;]|\b(?:(?:mais|but|aber|pero|maar|par contre|cependant|sauf)\b|et (?=(?:ils?|elles?|[çc]a|on|je)\b|j'|(?:l'|l[ae] |les )[\w-]+(?: [\w-]+)? (?:est|sont|ont)\b)|and (?=(?:it|the)\b)|und (?=(?:es|er)\b))")  # « pas de boîte mais il a pris l'eau »
DEJA_NEGATIF = re.compile(r"ne |n'|s'allume (?:plus|pas)|(?:won'?t|doesn'?t|does not|will not|can'?t|no longer|stopped|not) |(?:geht|gaat|startet|start|springt|l[äa]dt|laadt|doet) |l[äa]sst sich|"
                          r"non |no |n[ãa]o |nem |deixou |dej[óo] |nie |nu |nejde|nezap|nenab[íi]j|nem |inte |ikke |g[åa]r inte", re.I)


def _cherche(motifs: list[re.Pattern], texte: str, negation_dans_match: bool) -> re.Match | None:
    """Renvoie le premier passage qui correspond, en ignorant ceux qui sont niés
    (« jamais cassé », « pas d'oxydation », « écran sans fissure »)."""
    for motif in motifs:
        for m in motif.finditer(texte):
            debut = max(0, m.start() - 30)
            zone, ici = texte[debut:m.end()], m.start() - debut
            avant = zone[max((f.end() for f in FIN_DE_PHRASE.finditer(zone) if f.end() <= ici), default=0):ici]
            deja_negatif = not negation_dans_match and DEJA_NEGATIF.match(m.group(0))  # « pas bloqué iCloud et ne s'allume plus »
            if NEGATION.search(avant) and not deja_negatif:
                continue
            if negation_dans_match and NEGATION.search(m.group(0)):
                continue
            return m
    return None


def _c(*motifs: str) -> list[re.Pattern]:
    return [re.compile(m, re.I) for m in motifs]


# Pannes réparables : (clé de coût, libellé, motifs, négation dans le passage interdite ?)
_AVANT = r"(?:[ée]cran|display|screen|scherm|schermo|pantalla|bildschirm|ecr[ãa])"
_ARRIERE = r"(?:achterscherm|achterkant|achterzijde|achterglas|back(?: ?glass| ?cover)?|retro|posteriore|(?:tapa |parte )?trasera|traseira|r[üu]ckseite|r[üu]ckglas|dos|arri[èe]re)"
_CASSE = r"(?:defect|kapot|gebarsten|gebroken|broken|cracked|smashed|damaged|rott[aieo]|crepat[aieo]|rot[oa]s?|partid[oa]s?|quebrad[oa]s?|kaputt|defekt|gebrochen|cass[ée]e?s?|fissur[ée]e?s?|hs)"
_ET = r"[^.,;!\n]{0,12}? ?(?:\ben\b|\band\b|\be\b|\by\b|\bund\b|\bet\b|&|\+)[^.,;!\n]{0,14}?"
# « Scherm en achterscherm is defect », « screen and back are broken » : les deux sont à changer
DEVANT_DERRIERE = rf"\b(?:{_AVANT}\b{_ET}\b{_ARRIERE}|{_ARRIERE}\b{_ET}\b{_AVANT})\b[^.,;!\n]{{0,15}}?\b{_CASSE}\b"
# « Da sostituire batteria e vetro posteriore » : la liste vient après (ou avant) « à changer »
_VITRE_DOS = r"(?:vetro (?:posteriore|dietro|sul retro)|scocca|retro\b|(?:tapa|parte|cristal|carcasa) trasera|vitre arri[èe]re|face arri[èe]re|\bdos\b|back ?glass|back ?cover|r[üu]ckseite|r[üu]ckglas|achterkant|achterglas|achterzijde)"
_BONNE = r"(?! ?(?:est |[èe] |is |ist )?(?:neu|nuov|nueva|new|nieuw|nickel|ok\b|bonne?|buon|good|perfe|parfait|intact|sans|al \d|all|[àa] \d|\d))"
_A_CHANGER = r"(?:[àa] (?:changer|remplacer)|da (?:cambiare|sostituire)|(?:hay que |para |a )cambiar|needs?(?: a)?(?: new)?|requires?(?: a)?(?: new)?)"
_DOIT_ETRE = r"[^.,;!\n]{0,20}?(?:da (?:cambiare|sostituire)|m[üu]ss(?:te|en|t)?\b[^.,;!\n]{0,20}?(?:tausch|gewechselt|ersetzt|erneuert)|moet(?:en)?\b[^.,;!\n]{0,12}?vervangen|needs? (?:to be )?(?:replac|chang)|(?:hay que|para) cambiar)"
DOS_A_CHANGER = (rf"{_A_CHANGER} ?:? ?[^.,;!\n]{{0,25}}?{_VITRE_DOS}{_BONNE}", rf"{_VITRE_DOS}{_DOIT_ETRE}")
_PILE = r"\b(?:batterie|batteria|bater[ií]a|battery|batterij|accu|akku)\b"
PILE_A_CHANGER = (rf"{_A_CHANGER} ?:? ?[^.,;!\n]{{0,25}}?{_PILE}{_BONNE}", rf"{_PILE}{_DOIT_ETRE}")

PANNES = [
    ("ecran", "Écran (cassé / HS)", _c(
        DEVANT_DERRIERE,
        r"[ée]cran[^.,;!\n]{0,25}?\b(cass|fissur|bris|f[êe]l|explos|endommag|ab[îi]m|impact)",
        r"[ée]cran\s+(hs|mort|noir|ko)\b",
        r"(cass|fissur|bris|explos)\w*[^.,;!\n]{0,25}?([àa] l'avant|devant|(des|de) (deux|2) c[ôo]t[ée]s|de partout|recto.?verso)",
        r"[ée]cran[^.,;!\n]{0,20}?(lignes?|t[âa]ches?|tactile (hs|ne)|clignot|pixels?|vert\b|bav)",
        r"[ée]cran[^.,;!\n]{0,15}?(?:\btraits?\b|\bd[ée]coll[ée]e?\b|\bse d[ée]colle|\bse soul[èe]ve|\bbouge tout seul|\brayures? profondes?|\btr[èe]s ray[ée])",
        r"[ée]cran[^.,;!\n]{0,12}?(?:jauni|br[ûu]l[ée]|\bsombre|\bmarqu[ée])|\bimages? fant[ôo]mes?|\bmarquage (?:d'|sur l'|de l')?[ée]cran|\br[ée]tro-?[ée]clairage[^.,;!\n]{0,10}?(?:hs|faible|ne )|\bbris de glace|\b(?:verre|glace) (?:cass|fissur|bris)|\bf[êe]lures?\b|\bfendill|\bpetits? [ée]clats?\b|\bimpacts?[^.,;!\n]{0,25}?[ée]cran|\bluminosit[ée] (?:tr[èe]s )?faible",
        r"\b(?:rayures? profondes?|gross?es? rayures?)[^.,;!\n]{0,12}?[ée]cran|\blignes? (?:vertes?|roses?|blanches?|noires?|verticales?|horizontales?)\b|\bpixels? morts?\b|\bghost ?touch",
        r"\btactile[^.,;!\n]{0,15}?(?:capricieu|\bbe?ug|d[ée]conne|\blag|r[ée]pond mal|al[ée]atoire|par moment)",
        r"[ée]cran[^.,;!\n]{0,15}?ne (marche|fonctionne|s'affiche) (plus|pas)",
        r"(changer|remplacer|refaire)\s+(l'|le |la )?([ée]cran|vitre avant)",
        r"[ée]cran\s+(?:est |serait |sera |[ée]tant )?[àa]\s+(changer|remplacer|refaire|r[ée]par)",
        r"(sauf|[àa] part|hormis|except[ée]?|mis [àa] part)\s+(le |la |les |l')?([ée]cran|tactile)(?![^.,;!\n]{0,15}ray)",
        r"\btactile[^.,;!\n]{0,15}?(hs|ne (marche|fonctionne|r[ée]pond)|(?:marche|fonctionne|r[ée]pond) (?=(?:plus|pas)\b(?! (?:mal|que|ou moins))))",
        r"\b(cass|fissur|bris|f[êe]l|explos)\w*[^.,;!\n]{0,15}?[ée]cran",
        r"vitre(?!\s+arri)(?!\s+(de la |des |du |de l')?(cam|objectif|appareil|photo|lentille))(\s+avant)?[^.,;!\n]{0,15}?(cass|fissur|bris|f[êe]l)",
        r"vitre\s+(avant|devant|[àa]\s*l\W?\s*avant)[^.,;!\n]{0,40}?(cass|fissur|bris|f[êe]l)",
        r"(cracked|broken|smashed)\s+(screen|display)",
        r"(screen|display)\s+(is\s+)?(cracked|broken|smashed)",
        r"(display|bildschirm)[^.,;!\n]{0,15}?(kaputt|gebrochen|gesprungen|defekt)",
        r"\bscherm[^.,;!\n]{0,15}?(\bdefect\b|kapot|\bstuk\b|gebroken|barst|scheur|beschadigd)",
        r"(gebroken|kapot)\s+scherm",
        r"(?:schermo|display|vetro)(?! (?:posteriore|dietro|retro|sul retro))[^.,;!\n]{0,15}?(rott[oi]|crepat[oi]|incrinat[oi]|scheggiat[oi]|danneggiat[oi])",
        r"(?:lignes?|bandes?|t[âa]ches?|traits?|barres?) (?:verte?s?|noire?s?|blanche?s?|ros[ée]s?|violet\w*|verticales?|horizontales?|de couleur)?[^.,;!\n]{0,12}?(?:sur|[àa]|dans|de) (?:l'|mon |son )?[ée]cran|[ée]cran[^.,;!\n]{0,20}?(?:bandes?|traits?|barres?) (?:vert|noir|blanc|ros|violet|vertical|horizontal)",
        r"(?:da |bisogna |cambiare |sostituire )+(?:solo |soltanto )?(?:lo |il )?(?:schermo|display|vetro)\b(?! ?(?:posteriore|dietro|retro|sul retro))|(?:schermo|display)[^.,;!\n]{0,15}?da (?:cambiare|sostituire|riparare)",
        r"(?:cambiar|sustituir|reemplazar)\s+(?:solo |s[óo]lo )?(?:la )?pantalla|pantalla[^.,;!\n]{0,15}?(?:para|por|a) cambiar",
        r"pantalla[^.,;!\n]{0,10}?(rota|rajada)",
        r"(display|ecr[ãa]|visor|tela)[^.;!\n]{0,25}?(linhas?|riscas?|manchas?|partid|rachad|quebrad|danificad|estragad)",
    ), True),
    ("ecran", "Écran (plus d'affichage)", _c(  # la négation fait partie de la panne
        r"\baucun (?:visuel\w*|affichage)\b|\b(?:pas|plus) d'affichage\b|\b(?:pas|plus) d'image\b|[ée]cran (?:qui )?ne s'allume (?:plus|pas)|\bno display\b|\bblack screen\b|\bkein bild\b|\bschermo nero\b|\bpantalla negra\b|\bne d[ée]tecte (?:plus|pas) (?:le |les |mon |mes )?doigts?",
    ), False),
    ("dos", "Dos (cassé / à changer)", _c(
        r"(\bdos\b|vitre arri[èeé]re|face arri[èeé]re|coque arri[èeé]re|back\s?glass)[^.,;!\n]{0,20}?(cass|fissur|bris|f[êe]l|explos|en miettes|ab[îi]m)",
        r"(?<!cam[ée]ra )(?<!objectif )(?<!photo )\b(?:arri[èe]re|coque) (?:est |un peu |compl[èe]tement )?(?:cass|fissur|bris|f[êe]l)",
        r"(cass|fissur|bris|explos)\w*[^.,;!\n]{0,25}?(au dos|[àa] l'arri[èeé]re|derri[èeé]re|(des|de) (deux|2) c[ôo]t[ée]s|de partout|recto.?verso)",
        r"(\bdos\b|derri[èe]re|vitre arri[èeé]re|face arri[èeé]re|coque arri[èeé]re)[^.,;!\n]{0,10}?(changer|remplacer|refaire|r[ée]par)",
        r"(changer|remplacer|refaire)\s+(le |la )?(\bdos\b|derri[èe]re|vitre arri[èeé]re|face arri[èeé]re)",
        r"(vetro|scocca|parte|lato|cover)\s+(posteriore|dietro|sul retro)[^.,;!\n]{0,20}?(crepat|rott[oa]|scheggiat|incrinat|dannegg)",
        r"(tapa|cristal|parte|carcasa|vidrio)\s+(trasera|trasero|de atr[áa]s)[^.,;!\n]{0,20}?(\brot[oa]\b|agrietad|rajad|da[ñn]ad)",
        r"(r[üu]ckseite|r[üu]ckglas|glasr[üu]ckseite|backcover)[^.,;!\n]{0,25}?(gesprungen|gebrochen|gerissen|kaputt|defekt|\brisse?\b|spr[üu]ng|\bbr[üu]che?\b|\bsch[äa]den\b|\bbesch[äa]digt)",
        r"\bhinten\b(?! kamera)[^.,;!\n]{0,20}?(gesprungen|gebrochen|gerissen|kaputt|defekt|\brisse?\b|spr[üu]ng|\bbr[üu]che?\b|\bsch[äa]den\b|\bbesch[äa]digt)",
        r"(gesprungen|gebrochen|gerissen|kaputt|\brisse?\b|\bspr[üu]nge?\b|\bbr[üu]che?\b|\bsch[äa]dens?\b|\bbesch[äa]digt)[^.,;!\n]{0,20}?(\bhinten\b|r[üu]ckseite|r[üu]ckglas|backcover)",
        # « Gebraucht hinten siehe auf den Fotos » : personne ne renvoie aux photos pour un dos intact
        r"\b(?:hinten|r[üu]ckseite)\b[^.,;!\n]{0,12}?\b(?:siehe|sieht man|wie auf)\b[^.,;!\n]{0,12}?(?:fotos?|bild)|(?<!cam[ée]ra )(?<!vitre )\b(?:dos|arri[èe]re|derri[èe]re)\s*[:(-]?\s*voir (?:les |la |sur les )?photos?|\b(?:retro|dietro)\b[^.,;!\n]{0,8}?\b(?:vedi|vedere|come da) (?:le )?foto",
        DEVANT_DERRIERE, *DOS_A_CHANGER,
        r"(?:traseir[oa]|tampa de tr[áa]s|vidro de tr[áa]s|parte de tr[áa]s)[^.,;!\n]{0,20}?(partid|rachad|quebrad|danificad|estragad|estalad)",
        r"(?:achterkant|achterzijde|achterglas|achterscherm)[^.,;!\n]{0,20}?(\bdefect\b|kapot|\bstuk\b|gebarsten|barst|gebroken|beschadigd|scheur)|barst\w*[^.;!\n]{0,25}?achterkant|\bback\s+(glass\s+)?(is\s+)?(cracked|broken|smashed)|(cracked|broken|smashed)\s+back",
    ), True),
    ("connecteur_charge", "Connecteur de charge", _c(
        r"faux contact[^.,;!\n]{0,20}?(?:charg|prise|\bport\b|connecteur)|(?:charg|prise|\bport\b|connecteur)\w*[^.,;!\n]{0,15}?faux contact|\bconnecteur[^.,;!\n]{0,20}?\b(?:[àa]|ou) (?:nettoyer|changer|remplacer)",
        r"(port|connecteur|prise|lightning)[^.,;!\n]{0,20}?(\bhs\b|d[ée]fect|ab[îi]m|cass|ne (marche|fonctionne))",
    ), True),
    ("connecteur_charge", "Ne charge plus (connecteur ou carte mère)", _c(
        r"ne (se )?charge (plus|pas)|\bcharge (?:uniquement|seulement|que) (?:en |par |avec |sur )?(?:le |la |l')?(?:sans fil|induction|magsafe)",
        r"ne (?:se )?(?:re)?charge (?:qu'|que |uniquement )(?:en |par |avec |sur )?(?:l'|la |le |un )?(?:sans fil|induction|magsafe|chargeur [àa] induction)",
        r"(?:\bn[ãa]o|\bnem|\bdeixou de) (?:est[áa] a |quer )?(?:carrega|carregar|carregou|carregando|carregava)\b",
        r"\bno (?:me |se )?carga\b|\bdej[óo] de cargar\b|\bnon (?:si )?(?:ri)?carica\b|\bl[äa]e?dt nicht\b|\blaadt niet\b|\bnie [łl]aduje\b|\bnu (?:se )?[îi]ncarc[ăa]\b|\bnenab[íi]j[íi]\b",
        r"\b(?:won'?t|doesn'?t|does not|will not|no longer|stopped) charg(?:e|es|ing)\b",
        r"(sauf|[àa] part|hormis|except[ée]?|mis [àa] part)\s+(le |la |les |l')?(re)?charge\b",
    ), False),
    ("vitre_camera", "Vitre de caméra cassée", _c(
        r"(vitre|lentille|verre|cache)[^.,;!\n]{0,10}?(de la |des |de l'|du )?(cam[ée]ra|appareil photo|objectif)s?[^.,;!\n]{0,15}?(cass|fissur|bris|f[êe]l)",
        r"(cass|fissur|bris)\w*[^.,;!\n]{0,10}?(vitre|lentille) (de la |des |du )?(cam[ée]ra|objectif)",
        r"(cass|fissur|bris|f[êe]l|[ée]clat|impact)\w*[^.,;!\n]{0,20}?(verre|vitre|lentille|contour)?[^.,;!\n]{0,15}?(?:autour|au niveau|sur|pr[èe]s|à côté) (?:de |du |des |de la |le |la |l'|les )*(cam[ée]ra|objectif|appareil photo)",
    ), True),
    ("camera", "Caméra", _c(
        r"(cam[ée]ra|appareil photo|objectif|lentille)[^.,;!\n]{0,20}?(\bhs\b|cass|fissur|bris|ne (marche|fonctionne)|flou|tremble|vibre|noir)",
        r"(cam[ée]ra|appareil photo|objectif)s?[^.,;!\n]{0,15}?[àa]\s+(changer|remplacer|refaire|r[ée]par)",
        r"(sauf|[àa] part|hormis|except[ée]?|mis [àa] part)\s+(le |la |les |l')?(cam[ée]ra|appareil photo)",
    ), True),
    ("haut_parleur", "Haut-parleur / écouteur", _c(
        r"(haut[- ]?parleur|[ée]couteur interne|son)[^.,;!\n]{0,20}?(\bhs\b|gr[ée]sill|ne (marche|fonctionne)|cass|faible|crache)",
        r"(pas de|plus de|aucun) son\b",
        r"(sauf|[àa] part|hormis|except[ée]?|mis [àa] part)\s+(le |la |les |l')?(haut[- ]?parleur|son|[ée]couteur)",
    ), True),
    ("haut_parleur", "Haut-parleur / écouteur", _c(  # la négation fait partie de la panne
        r"\bn'entend[s]? (?:rien|pas|plus)[^.,;!\n]{0,15}?(?:appel|correspondant|interlocuteur)",
        r"on (n'entend|entend (pas|plus|mal)) (pas |plus |rien )?(les gens|la personne|l'interlocuteur|en appel|pendant les appels|(?:lors|au moment) des appels|au t[ée]l[ée]phone)",
        r"\b(?:pas de|plus de|aucun) son\b",
    ), False),
    ("micro", "Micro", _c(
        r"microfone[^.;!\n]{0,25}?(anomalia|avariad|problema|falha|n[ãa]o (?:funciona|d[áa]))|microphone[^.;!\n]{0,25}?(not work|broken|faulty|issue|problem)",
        r"\bmicro(phone)?s?\b[^.,;!\n]{0,20}?(\bhs\b|ne (marche|fonctionne)|cass|d[ée]fect)",
        r"(personne ne|on ne) m'entend|\bm'entend (?=pas|plus|mal)|\bmicro (?:coup[ée]|muet)",
        r"(sauf|[àa] part|hormis|except[ée]?|mis [àa] part)\s+(le |la |les |l')?micro",
    ), True),
    ("boutons", "Bouton (volume / allumage)", _c(
        r"(?:cambiare|sostituire|rott[oi]|non funziona\w*)[^.;!\n]{0,30}?(?:puls\w+|tast[oi]) (?:del |di )?(?:volume|accensione)|(?:puls\w+|tast[oi]) (?:del |di )?(?:volume|accensione)[^.;!\n]{0,20}?(?:rott|non funz|da cambiare)",
        r"bouton[^.,;!\n]{0,25}?(\bhs\b|cass|bloqu|enfonc|ne (marche|fonctionne|r[ée]pond))",
        r"(sauf|[àa] part|hormis|except[ée]?|mis [àa] part)\s+(le |la |les |l')?(les )?boutons?",
    ), True),
]

# Si la panne de gauche est trouvée, celle de droite est déjà comprise dedans.
COMPRIS_DANS = {"camera": "vitre_camera"}

# Mots qui veulent dire « batterie à changer »
BATTERIE_MOTS = _c(
    *PILE_A_CHANGER,
    r"\bbateria[^.,;!\n]{0,15}?\b(?:fraca|viciada|estragada|gasta|inchada)\b|(?:trocar|substituir|mudar) (?:a |de )?bateria\b",
    r"batterie[^.,;!\n]{0,15}?\b(hs|faible|fatigu[ée]e?|us[ée]e|morte|[àa] changer|[àa] remplacer|service|entretien|d[ée]grad|gonfl|ne tient|se (?:vide|d[ée]charge) (?:tr[èe]s |trop |assez )?(?:vite|rapidement)|dure (?=pas\b|peu\b|[1-3] ?h)|(?=non reconnue))|\bne tient (?=(?:pas|plus) la (?:journ|charge))",
    r"battery[^.,;!\n]{0,15}?\b(weak|dead|service|degraded|swollen)",
    r"batterie\s+(est\s+)?[àa]\s+(changer|remplacer|refaire|r[ée]par)",
    r"(sauf|[àa] part|hormis|except[ée]?|mis [àa] part)\s+(le |la |les |l')?batterie",
    # autres langues (« Akku wurde ausgetauscht » = déjà changée : pas concerné)
    r"akku\w*[^.,;!\n]{0,60}?(muss|m[üu]sste|sollte)[^.,;!\n]{0,20}?(tausch|gewechselt|ersetzt|erneuert)",
    r"akku\w*\s+(ist\s+)?(defekt|kaputt|schwach|schlecht)|(neuer akku|akkutausch|akkuwechsel)\s+(ist\s+)?(n[öo]tig|erforderlich|f[äa]llig)",
    r"battery[^.,;!\n]{0,20}?(needs?|should|has to|must)[^.,;!\n]{0,15}?(replac|chang)|(needs?|requires?) (a )?(new battery|battery replacement)",
    r"bater[ií]a[^.,;!\n]{0,15}?\b(cambiar|agotada|degradada|mala)\b|cambiar la bater[ií]a",
    r"batteria[^.,;!\n]{0,15}?\b(da (cambiare|sostituire)|esausta)|(cambiare|sostituire) la batteria",
    r"(batterij|accu)[^.,;!\n]{0,15}?\b(moet vervangen|vervangen worden|slecht|kapot)",
)
BATTERIE_POURCENT = _c(
    r"batterie (?:[àa] |: ?|est [àa] )?(\d{2})\b(?! ?(?:%|€|eur|h\b|heure|min|mah|go|mois|jour|cycle))",  # « santé batterie 71 »
    r"(?:batterie|battery|batterij|akku|batteria|bater[ií]a|capacit[ée](?: maximale)?)[^.,;!\n]{0,30}?(\d{2,3})\s?%",
    r"(\d{2,3})\s?%[^.,;!\n]{0,25}?(?:batterie|battery|batterij|akku|batteria|bater[ií]a|de sant[ée]|de capacit|de salud|di vita|health)",
)
# Sous 50 %, un pourcentage seul est souvent la charge du moment : il faut que la santé soit nommée.
BATTERIE_USEE = re.compile(
    r"(?:(?:sant[ée]|capacit[ée]|[ée]tat)(?: maximale?)?(?: (?:de )?(?:la )?batterie)?|batterie health|battery health)\s*(?:est |:|=|[àa] )*\s*(\d{2})\s?%"
    r"|batterie[^.,;!\n]{0,12}?(\d{2})\s?% (?:de |d')(?:sant[ée]|capacit[ée])"
)

POUR_PIECES = "Vendu pour pièces"
PANNE_INCONNUE = "Ne fonctionne pas (panne non précisée)"
# Dans un titre seul, ces deux-là ne suffisent pas à écarter : la description dit peut-être que c'est juste l'écran.
A_NUANCER = {POUR_PIECES, PANNE_INCONNUE}

VERROU = (r"(?:(?<!d[ée])(?<!d[ée][ -])\bbloqu(?:[ée]e?s?|er)\b|\bverrouill(?:[ée]e?s?|er)\b|\blocked\b|\bbloqueado\b|\bbloccato\b|"
          r"\bgesperrt\b|\bvergrendeld\b|\bbloqueada\b|\bzablokowan\w*|\bblokad\w*)")

MARCHE_PAS = r"(?:ne )?(?:marche|fonctionne)(?:nt)? (?:pas|plus)\b(?! (?:mal|trop mal|que|ou moins|tr[èe]s|toujours|avec|sans|sur|en|le|la|les|bien que|de|cher)\b| [ld]')"

PAS_TESTE = ("Pas testé par le vendeur", _c(
    r"\bsans v[ée]rification|\bpas de chargeur pour (?:le |la )?test|\bvendue? tel(?:le)? quel(?:le)?\b|\b[àa] vos risques|\bsais pas s(?:'il|i (?:il|[çc]a|elle)) (?:marche|fonctionne)",
    r"\bpas pu (?:le |la |les |l')?(?:tester|essayer|v[ée]rifier)|\bpas eu (?:l'occasion|le temps) de (?:le |la |les |l')?(?:tester|essayer)|\bjamais (?:test[ée]|essay[ée])e?s?\b|\bne (?:peux|peut) pas garantir|\bne garanti[st] (?:pas|rien)",
    r"\bnon test[ée]|\bpas (?:pu |[ée]t[ée] )?(?:le |l')?test(?:er|[ée]e?)\b|\bsans test\b|je ne sais pas (?:s'il|si (?:[çc]a|il|le (?:t[ée]l[ée]phone|pc)|elle)) (?:fonctionne|marche|s'allume|d[ée]marre)",
    r"\bsans (?:aucune )?garantie de fonctionnement|\buntested\b|\bnot tested\b|nicht getestet|ungetestet|non testat[oi]|\bsin (?:probar|testear)|niet getest|n[ãa]o testad[oa]"))

# Risques : on n'achète pas (ou on fait très attention)
RISQUES = [
    # iPhone 13 à 60 € « travando muito » : souvent une nappe ou la carte mère, impossible à savoir avant de l'ouvrir
    ("Se bloque ou redémarre tout seul", _c(
        r"\btravand?o?\b|\btrava (?:muito|bastante)|reinicia (?:sozinho|solo|sol[oa]s?)|se reinicia|si (?:riavvia|blocca) (?:da solo|spesso|continuamente)|startet (?:immer |st[äa]ndig )?neu|h[äa]ngt sich auf"
        r"|red[ée]marre (?:tout seul|en boucle|sans (?:arr[êe]t|cesse)|toutes les|constamment|en permanence|r[ée]guli[èe]rement)|\bse rallume tout seul|\bfig[ée]e?\b|(?<!tactile )\bbe?ug(?:s|ue|gue)?\b|(?<!tactile )\blags?\b|(?<![ée]cran )s'[ée]teint (?:tout seul|sans raison|apr[èe]s \d|au bout de|quand il veut|brusquement|d'un coup|souvent|parfois|constamment|r[ée]guli[èe]rement)|se bloque (?:souvent|fr[ée]quemment|tout le temps|r[ée]guli[èe]rement)|(?:re(?:starts|boots)|freez(?:es|ing)|boot ?loop)|si spegne (?:da sol[oa]|spesso|dopo)|se apaga (?:sol[oa]|a los|cada)|desliga(?:-se)? sozinh|\bgeht (?:immer |st[äa]ndig |pl[öo]tzlich |einfach |von selbst |nach \w+ \w+ )aus\b|\bgeht aus (?:nach|wenn|sobald)|schaltet sich (?:(?!nicht|nie|kein)\w+ ){0,3}(?:ab|aus)\b|valt (?:steeds |vanzelf |zomaar )?uit\b|(?:shuts?|turns?|switches|powers?) (?:down|off) (?:by itself|on its own|random|after|sudden)")),
    # « iPhone 13 senza display e scheda madre » à 50 € : une coque vide
    ("Pièces manquantes (écran ou carte mère)", _c(
        r"\b(?:sans|manque|il manque|senza|manca|ohne|without|missing|sin|falta|zonder)\s+(?:(?:l[ae]s?|l'|une?|il|lo|the|das|die|el|het|de)\s?)?"
        r"(?:[ée]cran|display|schermo|bildschirm|screen|pantalla|scherm|carte m[èe]re|scheda madre|scheda logica|platine|mainboard|logic ?board|motherboard|placa (?:base|madre)|moederbord)\b"
        r"(?!\s*(?:de protection|protect|protettiv|cass|fissur|ray|kratz|scratch|graffi|rayad|crack|burn|schutz))")),
    ("Touch ID HS", _c(r"\b(?:touch ?id|(?:lecteur d')?empreintes?|bouton home)[^.,;!\n]{0,12}?(?:\bhs\b|ne (?:marche|fonctionne)|cass|d[ée]sactiv)|\bsans touch ?id\b")),
    ("Face ID HS", _c(
        r"face\s?id[^.;!\n]{0,15}?(n[ãa]o (?:funciona|d[áa])|no funciona|non funziona|not work|doesn'?t work|broken|funktioniert nicht|geht nicht|werkt niet|avariad)",
        r"face\s?id[^.,;!\n]{0,20}?(\bhs\b|ne (marche|fonctionne|s'active)|fonctionne (pas|plus)|marche (pas|plus)|d[ée]sactiv|indisponible|kaputt|\bko\b|pas dispo|d[ée]fect|cass)",
        r"(sans|pas de|plus de)\s+(le\s+)?face\s?id",
        r"face\s?id\s*[:=]?\s*(non|no)\b",
        r"(sauf|[àa] part|hormis|except[ée]?|mis [àa] part)\s+(le |la |les |l')?face\s?id",
        r"face\s?id[^.,;!\n]{0,10}?[àa]\s+(changer|remplacer|refaire|r[ée]par)",
        r"reconnaissance faciale[^.,;!\n]{0,20}?(\bhs\b|ne (?:marche|fonctionne)|(?:fonctionne|marche) (?:pas|plus)|d[ée]sactiv|indisponible)",
    )),
    ("Ne s'allume pas", _c(
        r"ne s'allume (plus|pas)|s'allume (plus|pas)|n'allume|ne d[ée]marre (plus|pas)|\bveut (?:pas|plus) (?:s'allumer|d[ée]marrer)|\brefuse de (?:s'allumer|d[ée]marrer)",
        r"\bplus rien ne se passe|\bne r[ée]agit (?:pas|plus)|\bne se ral{1,2}ume (?:pas|plus)|\b[ée]teint depuis\b|\bn'a (?:plus |jamais )(?:red[ée]marr|ral{1,2}um|remarch|refonctionn)|\b(?:plus |pas |aucune? )(?:aucune |de )?r[ée]action\b",
        r"bloqu[ée]e? (?:en|sur|dans) (?:le |la )?(?:mode )?(?:recovery|dfu|restauration|r[ée]cup[ée]ration)|\bmode (?:recovery|dfu)\b|\b(?:plus|pas) (?:aucun )?signe de vie|(?:bloqu[ée]e?|reste|fig[ée]e?|coinc[ée]e?|s'arr[êe]te) (?:bloqu[ée]e? |fig[ée]e? )?(?:sur|[àa]) (?:la |le )?(?:pomme|logo)|en boucle|boot\s?loop|red[ée]marre (tout seul|sans arr[êe]t)",
        r"no (?:se )?(enciende|prende|arranca)|dej[óo] de encender|non si (?:accende|avvia)|geht nicht (mehr )?an|gaat niet (meer )?aan|(won'?t|doesn'?t|does not) turn on",
        # « Deixou de carregar e não ligou mais » (portugais) : iPhone 12 mini mort à 40 €, annoncé « Bon état »
        r"(?:\bn[ãa]o|\bnem|\bdeixou de) (?:est[áa] a |quer |mais )?(?:se )?(?:ligou|liga|acende|acendeu|arranca|arrancou|d[áa] sinal)\b|\bdeixou de (?:ligar|acender|funcionar|dar sinal)|\bn[ãa]o (?:est[áa] a|quer) (?:ligar|acender)",
        r"(?:won'?t|doesn'?t|does not|will not|no longer|stopped|can'?t|not) (?:even )?(?:charg(?:e|es|ing) (?:or|nor|and) )?(?:turn(?:s|ing)? (?:it )?on|power(?:s|ing)? (?:it )?on|boot(?:s|ing)?(?: up)?)\b",
        r"startet nicht|springt nicht an|l[äa]sst sich nicht (?:mehr )?(?:ein|an)schalten|start niet|(?:geen|sin|nessun|sem|aucun|kein) (?:teken van leven|se[ñn]al(?:es)? de vida|segno di vita|sinal de vida|signe de vie|lebenszeichen)",
        r"\bnie (?:w[łl][ąa]cza|uruchamia)|\bnu (?:se )?(?:mai )?(?:porne[șsş]te|aprinde|deschide)|nejde zapn|nezap(?:ne|[íi]n[áa])|startar inte|g[åa]r inte (?:att )?(?:starta|ig[åa]ng)|(?:starter|t[æa]nder) ikke|nem kapcsol",
    )),
    ("Dégât des eaux", _c(
        r"oxyd|tomb[ée]e?s? (dans|à) l'eau|dans l'eau|d[ée]g[âa]ts? des eaux|water damage|humidit[ée]",
        r"\bpris (?:un peu )?(?:l'eau|de l'eau|un bain)|\btomb[ée]e?s? (?:dans|[àa]) (?:la |le |les |un |une |mon |ma )?(?:piscine|mer|toilettes?|wc|baignoire|lavabo|[ée]vier|lac|rivi[èe]re|seau|bain|flaque)|\binfiltration d'eau|\bcontact avec (?:de )?(?:l'eau|l'humidit|un liquide|du liquide)|machine [àa] laver|\bpass[ée]e? (?:[àa] la|en) machine|(?<!verre )(?<!vitre )(?<!glace )\btremp[ée]\b|\bsorti de l'eau|\bdans (?:le|du) riz\b|\bpris la pluie|\bbu[ée]e\b|\bcondensation\b",
        r"wasserschaden|ins wasser|waterschade|in (?:het )?water gevallen|cadut[oa] in acqua|dann[oi] da acqua|(?:cay[óo]|ca[íi]do) al agua|da[ñn]os? por agua|\bmojado\b|ca[íi]u [àan]a? ?[áa]gua|\bmolhado\b|liquid damage|\bzalan[yea]\b|\bzalaniu\b",
    )),
    # Un châssis plié : l'écran neuf ne se pose pas à plat et casse
    ("Châssis plié ou tordu", _c(
        r"\b(?:ch[âa]ssis|cadre|coque|bo[iî]tier|i\s?phone|t[ée]l[ée]phone|appareil|portable)\b(?:(?!\b(?:pas|non|jamais|ni|sans|not|nicht|no)\b)[^.,;!\n]){0,25}?\b(?:pli[ée]e?|tordue?|voil[ée]e?|courb[ée]e?)\b(?! (?:(?:en|dans) (?:sa|son|la) (?:bo[iî]te|housse)|offert|fourni|inclu))",
        r"\b(?:frame|phone|chassis|housing|iphone)\b(?:(?!\b(?:pas|non|jamais|ni|sans|not|nicht|no)\b)[^.,;!\n]){0,15}?\b(?:bent|bend)\b|\b(?:geh[äa]use|rahmen|iphone|handy)\b(?:(?!\b(?:pas|non|jamais|ni|sans|not|nicht|no)\b)[^.,;!\n]){0,15}?\bverbogen|\b(?:telaio|scocca|iphone)\b(?:(?!\b(?:pas|non|jamais|ni|sans|not|nicht|no)\b)[^.,;!\n]){0,15}?\bpiegat[oa]|\b(?:chasis|marco|iphone)\b(?:(?!\b(?:pas|non|jamais|ni|sans|not|nicht|no)\b)[^.,;!\n]){0,15}?\bdoblad[oa]")),
    ("Carte mère", _c(r"carte m[èe]re(?! (?:ok\b|nickel|impeccable|saine|intacte|fonctionne\b|parfait|en bon))|motherboard|logic board|scheda (?:madre|logica)|placa (?:base|madre|m[ãa]e)|mainboard|hauptplatine|moederbord|p[łl]yta g[łl][óo]wna|court[- ]circuit|short[- ]?circuit|kurzschluss|\bchauffe (?:beaucoup|[ée]norm[ée]ment|fort|trop|anormalement|tout seul)|\bsurchauffe",
                       # puces soudées et erreurs de restauration : jamais une simple pièce à changer
                       r"\bpuce (?:audio|tactile|de charge|wi-?fi)|\btouch ic\b|\baudio ic\b|\btristar\b|\berreur (?:itunes|\d{2,4})\b|\bne se restaure (?:pas|plus)|\bimpossible (?:de |[àa] )?(?:le |la )?restaurer|\brestauration impossible",
                       r"\bchauffe\b(?! (?:pas|plus|jamais|normal|l[ée]g|peu|un peu))|\bbr[ûu]lant|\bmicro[- ]?soud|\bnappe arrach|\barrach[ée]e? de la carte|\bcomposants? (?:grill|hs\b|manquant)|\bc'est la carte\b|\bd[ée]charge en veille",
                       r"\b(?:wi-?fi|bluetooth)[^.,;!\n]{0,12}?(?:\bhs\b|gris[ée]|ne (?:marche|fonctionne|s'active)|cass)|\b(?:plus|pas) de (?:wi-?fi|bluetooth)\b")),
    ("Réseau ou carte SIM", _c(
        r"\bbaseband\b|\b(?:plus de|pas de|aucun|no|kein|nessun|geen) (?:r[ée]seau|signal|netz|netwerk|segnale|service)\b(?! ?-?(?:probl|wifi))|\b(?:ne )?capte (?:pas|plus|rien)\b(?! (?:mal|que))|\bne (?:prend|trouve|accroche) (?:pas|plus) (?:le |de |aucun )?r[ée]seau|\bimei (?:inconnu|absent|vide|manquant)|recherche de r[ée]seau",
        r"(?:lecteur|tiroir|slot|port|prise|emplacement)[^.,;!\n]{0,12}?\bsim\b[^.,;!\n]{0,20}?(?:\bhs\b|ne (?:marche|fonctionne|lit|d[ée]tecte)|cass|d[ée]fect)|\b(?:ne )?(?:lit|d[ée]tecte|reconna[iî]t) (?:pas|plus) (?:la |ma |les )?(?:carte )?sim",
        r"\bsim (?:refus[ée]e|non valide|invalide)|\bappels? impossibles?|\bne passe (?:plus|pas) d'appel|\breste en recherche",
        r"\bsim\b[^.,;!\n]{0,12}?(?:non|pas|plus|jamais) (?:reconnue?|d[ée]tect[ée]e?|lue?)\b",
        r"\bno (?:reconoce|lee|detecta) (?:la |el |ninguna )?(?:tarjeta )?sim\b|\bnon (?:legge|riconosce|rileva) (?:la |le )?(?:scheda )?sim\b|\bn[ãa]o (?:reconhece|l[êe]|dete[c]?ta) (?:o |a )?(?:cart[ãa]o )?sim\b"
        r"|\bno sim (?:card )?(?:detected|found|reading)\b|\bsim(?:[- ]?(?:karte|kaart|card))?(?: \w+)? (?:nicht (?:mehr )?erkannt|niet herkend|non (?:riconosciut|rilevat|lett)a|no (?:reconocid|detectad)a|not (?:detected|recogni[sz]ed|read))")),
    PAS_TESTE,
    (POUR_PIECES, _c(r"\bpour (?:la )?r[ée]cup(?:[ée]ration)?\b", r"(pour|en|que pour) (les )?pi[èe]ces?\b(?! de (monnaie|collection))|pi[èe]ces d[ée]tach[ée]es|for parts|voor onderdelen|ersatzteil|per ricambi",
                             r"(?:para|por) (?:piezas|repuestos|despiece|partes)|para pe[çc]as|per pezzi|(?:pezzi|parti|parte) di ricambio|come ricamb\w+|provare a ripararl\w|f[üu]r bastler|bastler|spare parts",
                             r"\bx\s+(pezzi|ricambi|piezas|pi[èe]ces|parts)\b|\bpe[çc]as (?:ou|e|/|para|p/) ?(?:repara|arranj|conserto)|\bp(?:/|ara) ?(?:repara[çc][ãa]o|reparar|arranjar|arranjo|conserto)\b|\bs[óo] (?:para )?pe[çc]as\b|na cz[ęe][śs]ci|pentru piese|na (?:n[áa]hradn[ée] )?diel[yov]|na d[íi]ly|alkatr[ée]sznek|f[öo]r delar|til reservedele"
                             r"|donatore|donor (phone|device)|\bdespiece\b|ersatzteilspender")),
    ("IMEI blacklisté", _c(r"blacklist|black list|liste noire", rf"\bimei\b[^.,;!\n]{{0,12}}?{VERROU}|\b(?:blocage|bloccato|bloqueado|gesperrt)[^.,;!\n]{{0,10}}?\bimei\b")),
    # Un téléphone volé ou trouvé ne s'achète pas : c'est du recel, et il sera bloqué tôt ou tard.
    ("Téléphone volé ou trouvé", _c(
        r"(?:^|[.,;!\n(]|\b(?:mini|pro|max|go|gb|\d{1,3}|xr|xs|x))\s*vol[ée]\b",
        r"(?:t[ée]l[ée]phone|iphone|portable|appareil)\s+(?:qui\s+)?(?:est |a |[ée]tait |m'a )?(?:[ée]t[ée] )?(?:vol[ée]e?|trouv[ée]e?)\b(?! (?:en (?:magasin|boutique)|chez))",
        r"\btrouv[ée]e? (?:dans (?:la rue|le (?:bus|train|m[ée]tro|tram)|un parc)|par terre|sur (?:la route|la plage|le trottoir))|\bd[ée]clar[ée]e? (?:comme )?(?:perdue?|vol[ée]e?)\b|\b(?:stolen|gestohlen|rubato|robado|gestolen) (?:iphone|phone)|(?:iphone|phone) (?:is |was )?(?:stolen|gestohlen|rubato|robado)"
        r"|\b(?:reportad[oa]|denunciad[oa]|segnalat[oa]|reported|als)\b[^.,;!\n]{0,12}?\b(?:robad[oa]|rubat[oa]|gestohlen|stolen|roubad[oa]|gestolen)\b")),
    ("Copie, pas un vrai iPhone", _c(
        r"\bcontrefa[çc]ons?\b",
        r"(?:\br[ée]plique|\bcopie|\bclone|\bimitation|\bfaux|\bfake|\bdummy|\bfactice|\bmaquette)\s+(?:de |d'|du |l')*(?:t[ée]l[ée]phone|i\s?phone)|\b(?:finto|falso) iphone",
        rf"\biphone\b(?:(?!{_AVANT}|batterie|coque)[^.,;!\n]){{0,20}}?\b(?:r[ée]plique|factice|dummy|clone|imitation|maquette|copie (?:android|chinoise|parfaite|conforme|1))",
        r"\b(?:tourne|fonctionne|syst[èe]me|copie|version) (?:sous |sur )?android\b",
        r"(?<!coque )(?<!bo[iî]te )(?<!pomme )\bfactice\b(?! (?:offert|fourni|inclus))|\b(?:une|belle|bonne|simple) r[ée]plique\b|\br[ée]plique (?:parfaite|exacte|1)")),
    # iPhone 13 Pro à 150 € : « Entro na zona de Lisboa em dinheiro » : à prendre sur place, en espèces
    ("Pas d'envoi (à aller chercher)", _c(
        r"(?:remise|en) (?:en )?mains? propres? (?:uniquement|seulement|exclusivement|only)|(?:uniquement|seulement|que) (?:une )?(?:remise )?en mains? propres?|\b(?:je )?n'envoi[es]? pas\b(?! (?:sans|le|avant|apr[èe]s|[àa] l'[ée]tranger|hors|en dehors))|pas d'envoi(?! (?:le|la|avant|apr[èe]s|pendant|samedi|dimanche|sans|ce |cette|[àa] l'[ée]tranger|hors))|\ben esp[èe]ces (?:uniquement|seulement)",
        r"\bnur (?:an )?(?:selbst)?abhol\w+|\bkein(?:en)? versand|\bpick ?-?up only|\bcollection only|\bcash only|\bno (?:shipping|postage)\b(?! cost| fee)|\balleen (?:ophalen|afhalen)",
        r"\b(?:solo|soltanto|esclusivamente) (?:ritiro|consegna|scambio) a mano|\bnon spedisco|\bs[óo]lo (?:entrega )?en mano|\bno (?:hago|realizo) env[íi]os?",
        r"\b(?:s[óo]|apenas|somente) (?:entrega )?em m[ãa]os?|\bn[ãa]o (?:fa[çc]o|aceito) (?:envios?|portes)|\bn[ãa]o envio\b(?! (?:sem|antes|para fora))|\b(?:entrego|entro|entrega) (?:s[óo] )?(?:na|em) (?:zona|m[ãa]os?)\b[^.\n]{0,40}?\bdinheiro|\bpagamento em dinheiro")),
]

# ---------------------------------------------------------------------------
# Téléphones bloqués : compte iCloud, code oublié, entreprise, opérateur
# ---------------------------------------------------------------------------
# Négation collée au mot (« non bloqué », « keine iCloud-Sperre », « ohne SIM-Lock »). Plus stricte que
# NEGATION : dans « ne marche pas, bloqué iCloud », le « pas » ne parle pas du blocage.
NEG = (r"(?:non|pas|plus|jamais|aucun|aucune|sans|ni|not|no|never|without|isn'?t|nicht|kein|keine|keinen|ohne|nie|"
       r"sin|senza|nessuna?|geen|niet|zonder|sem|n[ãa]o|nunca|nooit|bez|brak)")
NEG_JUSTE_AVANT = re.compile(rf"\b{NEG}[\s:-]+(?:(?:de|d'|du tout|le|un|une|any|an?|the|[ée]t[ée]|est|est[áa]|compte|blocage|"
                             rf"probl[èe]me|lock)\s*){{0,2}}$", re.I)
NEG_DEDANS = re.compile(rf"\b{NEG}\b", re.I)

SECRET = r"(?:mots? de passe|mdp|codes?|identifiants?|password|passcode|passwort|kennwort|pin|contrase[ñn]a|c[óo]digo|clave|codice|wachtwoord|senha)"
COMPTE = r"(?:i\s?cloud|apple[\s-]?id|compte apple|identifiant apple|(?:account|cuenta|conta) (?:de |da )?apple|apple[\s-](?:account|konto))"
MOTS = r"(?:[\w']+\s+){0,3}?"
RETIRE = r"supprim|d[ée]connect|dissoci|d[ée]sassoci|retir|enlev|d[ée]sactiv|d[ée]li[ée]|effac|remov|gel[öo]scht|abgemeldet" \
    r"|entfernt|rimoss|scollegat|quitad|eliminad|desvinculad|desassociad|removid|verwijderd|afgemeld|usuni[ęe]t"
# Compte encore dessus, dans les langues des vendeurs qu'on voit sur Vinted France
ENCORE_DESSUS = (r"(?:ancora(?! (?:in|sotto|sigillat|nuov)\w*)|collegat[oa]|attiv[oa]|activ[oa]|ativ[oa]|asociad[oa]|associad[oa]|vinculad[oa]|ligad[oa]|aktiv|verkn[üu]pft|verbunden|"
                 r"gekoppeld|actief|er nog op|nog erop|linked|still (?:on|active|logged|signed|there))")
A_RETIRER = r"\b(?:[àa]|faut|faudra(?:it)?|devez|reste [àa])\s+(?:le |l')?(?:supprimer|d[ée]connecter|retirer|enlever|d[ée]sactiver|d[ée]bloquer|d[ée]verrouiller)\b"
IMPOSSIBLE = (rf"(?:\bimpossible (?:de |d'|[àa] )(?:le |l'|la |me |se )?(?:{RETIRE})|\bn'arrive (?:pas|plus) [àa] (?:le |l'|la |me |se )?(?:{RETIRE})"
              rf"|\b(?:peux|peut|pouvons|sais|sait|r[ée]ussi\w*) (?:pas|plus) (?:[àa] )?(?:le |l'|la |me |se )?(?:{RETIRE}))")

# (libellé, l'état bloqué : aucune négation permise, l'oubli : la négation en fait partie)
BLOQUES = [
    ("iCloud / compte bloqué", _c(
        rf"{VERROU}[^.,;!\n]{{0,25}}?{COMPTE}",
        rf"{COMPTE}[^.,;!\n]{{0,20}}?({VERROU}|\bactiv[ée]\b|\bli[ée]\b|\bencore\b(?! (?:sous )?garanti)|\bconnect[ée]\b)",
        rf"{COMPTE}(?:(?!{RETIRE})[^.,;!\n]){{0,20}}?\b{ENCORE_DESSUS}\b|\b(?:linked|connected|signed in|logged in|collegato|vinculado|asociado|associado|ligado|gekoppeld|verbunden|verkn[üu]pft)\b[^.,;!\n]{{0,20}}?{COMPTE}",
        rf"{COMPTE}[\s-]*(is\s+|est\s+)?(lock\b|sperre|by\s?pass)|#?bloqu[ée]e?icloud|blocage\s+{COMPTE}",
        rf"{COMPTE}[^.,;!\n]{{0,20}}?(\b(?:actif|pr[ée]sent)\b|\btoujours\b(?!\s+(?:d[ée]|supprim|retir|libre|ok|(?:sous )?garanti)))|\bby\s?pass\w*[^.,;!\n]{{0,15}}?{COMPTE}",
        rf"\bprobl[èe]mes?\s+(?:d'|de |avec |sur )?(?:l'|le |mon |un )?(?:compte )?{COMPTE}|\bli[ée]e?\s+[àa]\s+(?:un|mon|son|l'ancien|le)\s+compte\b",
        rf"{A_RETIRER}[^.,;!\n]{{0,15}}?{COMPTE}|{COMPTE}[^.,;!\n]{{0,10}}?{A_RETIRER}|{VERROU}\s+(?:au |par (?:le |l')?|[àa] l'|[àa] )?(?:propri[ée]taire|organisation|owner)\b",
        r"\bcompte (?:est )?(?:toujours|encore) (?:connect|acti[fv]|li[ée]|dessus|pr[ée]sent)|\bverrouillage (?:de l')?activation\b(?! (?:est )?(?:d[ée]sactiv|retir|supprim))",
        r"\b(?:[ée]cran|page|demande) d'activation\b|(?<!mon )(?<!votre )\bcompte\b(?: \w+)? dessus\b",
        rf"\bdemande\s+(?:encore |toujours )?(?:un |l'|le |mon )?(?:code |compte |mot de passe )?{COMPTE}|(?<!je )\bdemande (?:encore |toujours )?(?:un|le|l'ancien|son) (?:compte|identifiant)\b",
        r"\b(?:localiser(?: mon iphone)?|find my(?: iphone)?|dov'[èe]|buscar mi iphone)\b[^.,;!\n]{0,20}?\b(?:activ[ée]e?|allum[ée]|attivo|activado|enabled|turned on)\b",
        rf"{VERROU}[^.,;!\n]{{0,15}}?\b(?:hello|bonjour)\b|\b(?:en )?mode perdu\b|\blost mode\b|\bmodalit[àa] smarrito\b|\bmodo perdido\b",
        r"compte[^.,;!\n]{0,15}?(icloud|apple)[^.,;!\n]{0,15}?(dessus|\bencore(?! (?:sous )?garanti)|\bli[ée]\b|\bconnect)",
        r"\bactivation impossible\b|\bimpossible (?:de |d'|[àa] )(?:l'|le )?(?:r[ée])?activer\b(?! (?:face|touch|le|la|les|l')\b)",
        r"(verrouillage d'activation|activation\s?lock(ed)?|aktivierungssperre|bloqueo de activaci[óo]n|blocco (di )?attivazione|"
        r"activeringsslot)(?!\s*(est|is|:)?\s*(off|d[ée]sactiv|retir|removed|supprim|non\b|no\b|aus\b))",
    ), _c(
        rf"\b(oubli[ée]\w*|perdu|forgot(ten)?|lost|vergessen|olvid\w+|dimenticat\w+|vergeten|esqueci)\s+{MOTS}{COMPTE}",
        rf"{COMPTE}[^.;!\n]{{0,25}}?\b(oubli[ée]e?|perdu|forgot(ten)?|lost|vergessen|vergeten|inconnu)\b",
        rf"\b(plus|pas)\s+(d')?acc[èe]s\s+{MOTS}(compte|{COMPTE})",
        rf"\b(?:pas|jamais)\s+(?:encore )?(?:{RETIRE})\w*\s+(?:son |le |leur |mon |l')?(?:compte|{COMPTE})\b|\bno (?:access to {COMPTE}|{COMPTE} (?:access|login))\b",
        # « iCloud pas supprimé », « le compte n'a pas été retiré », « impossible de l'enlever »
        rf"(?:{COMPTE}|\blocaliser\b)[^.;!\n]{{0,25}}?\b(?:pas|non|jamais|not|nicht|niet|n[ãa]o|no)\s+(?:encore |[ée]t[ée] |pu [êe]tre |been |wurde |est[áa] |foi |[èe] (?:stat[oa] )?)*(?:{RETIRE})",
        r"\bbloquead[oa] n(?:o|a) (?:conta )?i\s?cloud",  # portugais : « no iCloud » veut dire « sur iCloud »
        rf"{IMPOSSIBLE}[^.;!\n]{{0,30}}?\b(?:compte|{COMPTE}|localiser)\b|\b(?:compte|localiser|{COMPTE})\b[^.;!\n]{{0,45}}?{IMPOSSIBLE}",
        rf"\b(?:compte|{COMPTE}|session)\b[^.,;!\n]{{0,12}}?\b(?:de mon (?:ex|fils|fr[èe]re|mari|p[èe]re|copain|ami|cousin|neveu)|de ma (?:fille|s[œo]e?ur|femme|m[èe]re|copine|cousine|ni[èe]ce)|de l'ancien|du pr[ée]c[ée]dent|d'un autre|d'une autre|de quelqu'un)\b(?![^.;!\n]{{0,30}}(?:{RETIRE}))",
        rf"(don'?t|do not|can'?t|no longer)\s+{MOTS}(access|log\s?in|sign out)[^.;!\n]{{0,15}}?{COMPTE}",
    )),
    ("Bloqué par un code / mot de passe oublié", _c(
        rf"{VERROU}\s+{MOTS}{SECRET}|\b(password|passcode|code)[\s-]+(locked|bloqu[ée]e?)\b",
        rf"\b(iphone|t[ée]l[ée]phone|appareil|portable|phone|tel)\s+(\d\d\s+)?((pro|max|mini|plus|est|is|\d+\s?(go|gb))\s+){{0,4}}{VERROU}",
        r"(?<!localiser mon )(?<!localiser l')(?<!find my )\biphone\s+(est\s+|is\s+)?(indisponible|d[ée]sactiv[ée]|disabled|unavailable|deaktiviert|nicht verf[üu]gbar)\b",
        r"security lockout|verrouillage de s[ée]curit[ée]|\bimpossible (?:de |d'|[àa] )?(?:le |la |l')?d[ée](?:verrouill|bloqu)|\b(?:faut|faudra|reste [àa]) (?:le |la |l')?d[ée](?:verrouiller|bloquer)\b|(?<!facile )(?<!simple )(?<!rapide )\b[àa] d[ée](?:bloquer|verrouiller)\b"
        r"|\b(?:il faut|n[ée]cessite) (?:un |le )(?:code|mot de passe)\b(?! (?:postal|promo))|\bvendu bloqu[ée]\b|\bil est bloqu[ée]\b(?! (?:sur|chez|[àa]|en|dans|op[ée]|r[ée]seau|sfr|orange|free|bouygues))"
        r"|(?:\bil est |^|[.,;!\n(] ?)verrouill[ée]\b(?! (?:sur|chez|op[ée]|r[ée]seau|sfr|orange|free|bouygues))",
    ), _c(
        r"\bsession (?:apple |icloud )?(?:pas|non) ferm|\bpas d[ée]connect[ée]e? d(?:'|u |e )(?:i ?cloud|compte|apple)",
        r"\ba mis un (?:code|mot de passe)\b|\b(?:code|mot de passe) a [ée]t[ée] chang[ée] par|\br[ée]initialisation impossible|\b(?:impossible|peux pas|peut pas|arrive pas)\b[^.,;!\n]{0,12}?r[ée]initialis",
        r"\bsans les? (?:codes?|mots? de passe|identifiants?)\b",
        rf"\b(oubli[ée]\w*|perdu|forgot(ten)?|lost|vergessen\w*|olvid\w+|dimenticat\w+|vergeten|esqueci)\s+{MOTS}{SECRET}\b",
        rf"\b{SECRET}\s+[^.;!\n]{{0,30}}?\b(oubli[ée]e?s?|perdus?|inconnue?s?|forgotten|lost|unknown|vergessen|vergeten|olvidad[ao]|dimenticat[ao])\b",
        rf"\b(ai|a|sais|sait|connais|conna[iî]t|connai|poss[èe]de|rappelle|souviens|souvient|retrouve)\s+(plus|pas)\s+"
        rf"(du |(de |d')?(le |les |mon |mes |l'|son |ses )){MOTS}{SECRET}\b",
        rf"\b(don'?t|do not|can'?t|cannot)\s+(know|remember|have|find)\s+(the |my |its |his |her ){MOTS}{SECRET}\b",
        rf"\bno\s+(recuerdo|s[ée]|tengo)\s+(la |el |mi ){MOTS}{SECRET}\b|\bnon\s+(ricordo|ho|so)\s+(la |il |pi[ùu] ){MOTS}{SECRET}\b",
    )),
    ("Géré par une entreprise (MDM)", _c(
        r"\bmdm\b|remote management|gestion [àa] distance|profil (?:d'entreprise|de gestion)|\bsupervis[ée]\b|g[ée]r[ée] par (?:une |l'|mon )?(?:organisation|entreprise|[ée]cole)",
        r"\bappartien\w* (?:encore |toujours )?[àa] (?:mon |ma |une |l'|son )?(?:ancienne? )?(?:entreprise|soci[ée]t[ée]|[ée]cole|employeur|travail|bo[iî]te)\b",
        rf"\bintune\b|\bautopilot\b|\benr[ôo]l[ée]e?\b|{VERROU}\s+par (?:mon |ma |l'|une |la )?(?:ancienne? )?(?:entreprise|soci[ée]t[ée]|[ée]cole|employeur)",
    ), []),
]
OPERATEUR = _c(
    rf"{VERROU}\s+(sur |sous |chez |to |on )?(le |the )?(op[ée]rateur|sfr|orange|bouygues|free|r[ée]seau|network|carrier|vodafone|o2|ee)\b",
    r"\b(network|carrier|sim)[\s-]?locked\b",
    r"\bblocco\s+(del(l'|\s)?\s*)?(gestore|operatore|sim|rete)|\bsim\s+bloccata|\bbloccato\s+(con |su |dal? )?(gestore|operatore|tim\b|t-?mobile|at&t)",
    r"\bbloqueo\s+de\s+(operador|red|sim)|\bbloqueado\s+(por|con|de|a)\s+(la\s+)?(operador|compa[ñn][íi]a|movistar|orange|vodafone)|blocage\s+(op[ée]rateur|sim)",
    r"\bnet[\s-]?lock\b|\block(ed)?\s+(to|on)\s+(t-?mobile|at&t|verizon|vodafone|o2|ee|three)\b",
    r"\bsim[\s-]?lock[ée]?\b(?!\s*[-:/(]?\s*(free|frei|libre|non\b|no\b|nein|aucun|vrij))",
)


def telephone_bloque(t: str) -> list[str]:
    """Les blocages annoncés dans un texte normalisé (compte iCloud, code oublié, MDM)."""
    trouves = []
    for libelle, etat, oubli in BLOQUES:
        if _etat_bloque(etat, t) or any(m.search(t) for m in oubli):
            trouves.append(libelle)
    return trouves


def _etat_bloque(motifs: list[re.Pattern], t: str) -> bool:
    return any(not NEG_JUSTE_AVANT.search(t[max(0, m.start() - 40):m.start()]) and not NEG_DEDANS.search(m.group(0))
               for motif in motifs for m in motif.finditer(t))


# Le téléphone ne marche pas (en général, pas une pièce précise).
# Si une panne précise est trouvée, c'est juste une note ; sinon c'est un risque (panne inconnue).
NE_MARCHE_PAS = _c(
    r"(t[ée]l[ée]phone|iphone|appareil|portable|mobile)\s+(qui\s+)?ne\s+(fonctionne|marche)\s+(pas|plus)",
    r"(t[ée]l[ée]phone|iphone|portable)\s+(est\s+)?(hs|en panne|mort|d[ée]fectueux|non fonctionnel|[àa] r[ée]parer)\b",
    r"^\W*hs\b|je ne sais pas (?:ce qu'il a|d'o[ùu] (?:[çc]a|cela) vient)|panne inconnue",
    r"\bhors d'usage\b|\br[ée]paration (?:rat[ée]e|[ée]chou[ée]e|sans succ[èe]s)|\bsans succ[èe]s\b|\bmal r[ée]par[ée]",
    r"\bnon fonctionnel|hors service|pour (bricoleur|r[ée]paration|r[ée]parateur)|vendu pour r[ée]paration",
    r"\bn[ãa]o (?:est[áa] a )?(?:funciona|funcionar)\b|\bavariad[oa]\b|\bcom (?:avaria|defeito)\b|\bnie dzia[łl]a\b|\buszkodzon|\bnu func[țt]ioneaz[ăa]|\bnefunk[čc]n|fungerar inte|virker ikke|nem m[űu]k[öo]dik",
    r"\bno funciona|no funcional|averiad|para reparar|non funziona|non funzionante|guasto|da riparare",
    r"\biphone\b(?:(?!zonder|geen|ohne|kein|sans|aucun|\bno\b|niet|nicht)[^.,;!\n]){0,20}?\b(?:defect|defekt|kaputt|kapot|broken|rotto|roto)\b",
    r"funktioniert nicht|werkt niet|not working|doesn'?t work|does not work|faulty|for repair",
    # sans sujet, ou juste après le modèle : « iPhone 12 marche plus », « 64 Go, ne marche pas »
    r"(?:^|[.,;!\n(:]|\b(?:il|mais|mini|pro|max|plus|go|gb|\d{1,3}|se|xr|xs|x))\s*(?:il )?" + MARCHE_PAS,
    r"(?:^|[.,;!\n(:]|\b(?:il|mais|mini|pro|max|go|gb|\d{1,3}|se|xr|xs|x))\s*(?:il )?(?:est )?(?:morte?|hs|[àa] r[ée]parer)\b",
)

# Arnaques classiques : le vendeur veut être payé ou contacté hors de Vinted.
# « Pas de PayPal », « pas de virement » sont ignorés (négation) : ce sont des vendeurs prudents.
ARNAQUES = [
    # Dell G15 à 250 € : « Apenas a fotografia do computador para venda », caché au milieu de la description
    ("c'est la PHOTO qui est vendue, pas l'objet", _c(
        # iPhone 13 à 110 € : tout est écrit comme une vraie annonce, puis « attention je vends des photos »
        r"\b(?:je |j'|on )?(?:vends?|vendons) (?:juste |que |uniquement |seulement |ici )*(?:des|les|la|une|ces|cette) (?:photos?|images?)\b|\bvente (?:de |des |d'une )(?:photos?|images?)\b|\b(?:vendo|vendiamo) (?:solo |s[óo]lo |apenas )?(?:foto|fotos|le foto|as fotos|las fotos|imagens|im[áa]genes)\b"
        r"|\b(?:selling|i sell) (?:only |just )?(?:the |a )?(?:photos?|pictures?|images?)\b|\bverkaufe (?:nur )?(?:die |das |ein )?(?:fotos?|bild(?:er)?)\b|\bverkoop (?:alleen )?(?:de |een )?(?:foto'?s?)\b",
        r"\b(?:seule?(?:ment)?|uniquement|juste|que) (?:la |une |de la )?(?:photo|image|impression)(?:graphie)?\b[^.\n]{0,40}?\b(?:vendue?|[àa] vendre|en vente|vente)|\b(?:vends?|vendue?|vente)\b[^.\n]{0,25}?\b(?:la |une )?(?:photo|image)(?:graphie)? (?:uniquement|seulement|imprim[ée]e|de l'(?:objet|article|ordi\w*|iphone))",
        r"\b(?:apenas|somente|s[óo]) a (?:fotografia|foto|imagem)\b[^.\n]{0,40}?\b(?:venda|vender)|\b(?:solo|solamente|s[óo]lo|soltanto) la (?:foto\w*|imagen|immagine)\b[^.\n]{0,40}?\b(?:vend\w+|venta|vendita)|\bse vende (?:solo |s[óo]lo )?la foto",
        r"\b(?:only|just) (?:the |a )?(?:photo|picture|image|photograph)\b[^.\n]{0,40}?\b(?:sale|sold|selling)|\bselling (?:only )?(?:the |a )?(?:photo|picture)\b|\bnur (?:das |ein )?(?:foto|bild)\b[^.\n]{0,40}?\b(?:verkauf\w*|verkaufe)|\balleen de foto\b[^.\n]{0,40}?\b(?:te koop|verkoop)",
    )),
    # SSD Samsung à 75 €, 0 avis : « veuillez fournir capture crystal disk info avec santé ≥95% » : une consigne laissée dans un texte de robot
    ("texte de robot jamais relu", _c(
        r"\bveuillez (?:fournir|ajouter|ins[ée]rer|joindre|pr[ée]ciser) (?:une |la |des |les |le |vos )?(?:capture|photo|image|preuve|description|prix|num[ée]ro de s[ée]rie)|\b(?:please )?(?:provide|insert|attach) (?:a |the |your )?(?:screenshot|photo|picture|serial number|description) (?:here|of the|showing)"
        r"|\[(?:ins[ée]r|insert|ajoute|votre|your)[^\]]{0,40}\]|\ben tant qu'(?:ia|intelligence artificielle|assistant)\b|\bas an ai\b|\bvoici (?:une |la )(?:description|annonce)(?: \w+){0,3} (?:pour|optimis)")),
    ("paiement hors Vinted (virement, PayPal...)", _c(
        r"\bvirements?\b", r"pay\s?pal", r"\blydia\b", r"\bwero\b", r"western union", r"mandat cash",
        r"neosurf|paysafe|transcash", r"\brib\b",
        r"(paiement|payer|pay[ée]|r[èe]glement)[^.,;!\n]{0,20}?(hors|en dehors|sans passer|en direct|directement)",
        r"\b(?:no|not|non|kein|geen|fuera de|fora d[ao]|fuori (?:da )?|outside (?:of )?|off|au[ßs]+erhalb (?:von )?|buiten) ?(?:por |en |su |on |via |[üu]ber )?vinted\b",
        r"hors (de )?vinted|en dehors de vinted|sans passer par vinted|pas (par|via) vinted",
    )),
    ("contact hors Vinted (WhatsApp, numéro...)", _c(
        r"whats\s?app|\bwhats\b(?!\s+(in|include|the|wrong|new))|\bwsp\b", r"\btelegram\b", r"\bsnap(chat)?\b", r"\binsta(gram)?\b",
        r"(?<!\d)0[67](?:[ .-]?\d{2}){4}(?!\d)", r"\+\s?33\s?[67]",
        r"(?<![\w.+-])[\w.+-]+@[\w-]+\.(com|fr|net|org)\b",
        r"(contact|[ée]cri|appel|joign)\w*([- ]?(moi|nous))?\s+(par|au|en)\s+(sms|t[ée]l[ée]phone|tel|mail|e-?mail)\b",
        r"\bmon (num[ée]ro|num|06|07)\b",
    )),
]

# Annonces qui ne sont pas un téléphone complet (boîte vide, châssis, coque, support, écran seul...).
_MOT_ACCESSOIRE_DEBUT = (
    r"bo[iî]tes?|box(?:es)?|scatola|scatole|cajas?|doos|karton|verpackung|emballages?|packaging|"
    r"ch[âa]ss?i{1,2}s?|carcas[as]a?s?|scocca|scocche|telaio|geh[äa]use|rahmen|housing|behuizing|obudowa|"
    r"coques?|housses?|[ée]tuis?|covers?|cases?|fundas?|custodi[ae]|h[üu]llen?|handyh[üu]llen?|capas?|"
    r"bumpers?|skins?|kartenetui|handschlaufe|"
    r"nappes?|vitres?|carte m[èe]re|cam[ée]ras?|pi[èe]ces?\b|"
    r"chargeurs?|c[âa]bles?|cables?|adaptateurs?|adapters?|supports?|support[oi]|soportes?|halter\w*|holders?|tr[ée]pieds?|"
    r"verres?(?:\s+tremp[ée]s?)?|protections?|prot[èe]ges?(?:[- ]?[ée]crans?)?|"
    r"films?(?:\s+protect\w*)?|pel[ií]culas?|pellicol[ae]|schutzfoli\w*|panzerglas|"
    r"screen\s+protect\w*|tempered\s+glass|stickers?|autocollants?|"
    r"[ée]crans?\s+de\s+protection|mag\s?safe"
)

PAS_UN_TELEPHONE_TITRE = re.compile(
    r"^\W*(?:(?:lot|lots|set|pack|kit|paire|duo|trio)\s*(?:de\s+|d')?)?(?:(?:dos|deux|trois|quatre|cinq|\d+)\s*(?:de\s+|d'|x\s*)?)?"
    r"(?:" + _MOT_ACCESSOIRE_DEBUT + r")\b",
    re.I,
)

# Titre qui ne commence pas par le mot accessoire mais vend clairement un accessoire pour iPhone
# (ex. "iPhone 14 Pro Case - Cute Pink", "Amazon iPhone 13 Pro Handyhülle Transparent",
# "iPhone Adapter für Kopfhörer", "Guess Kartenetui & Handschlaufe", "VR model:Q-VR8").
# Toujours évalué sur la partie PRINCIPALE du titre (avant +, avec, with, con, mit, inclus, fourni).
ACCESSOIRE_TITRE_PRINCIPAL = re.compile(
    r"\b(?:handyh[üu]llen?|kartenetui|handschlaufe|screen\s+protect\w*|verres?\s+tremp[ée]s?|"
    r"protections?\s+(?:d'?[ée]cran|[ée]cran)|prot[èe]ges?[- ]?[ée]crans?|protector\s+de\s+pantalla|"
    r"bo[iî]tes?\s+(?:vide|seule)|empty\s+box|supporto\s+auto|support\s+(?:voiture|auto|magsafe)|"
    r"car\s+(?:mount|holder)|ladekabel|adapter\s+f[üu]r|pi[èe]ces?\s+de\s+rechange|vitres?\s+arri[èe]res?|"
    r"display\s+reparatur|vr\s+model|\bvr\b)\b|"
    r"\bi\s?phone\b[^+,;\n]{0,30}?\b(?:case|cases|cover|covers|funda|fundas|coque|coques|"
    r"h[üu]lle|h[üu]llen|capa|capas|custodia|adapter|adaptateur|charger|chargeur|cable|c[âa]ble|"
    r"holder|mount|support|supporto|soporte|box|bo[iî]te|protector|pellicola|pel[ií]cula|film)\b",
    re.I,
)

_SEP_BUNDLE = re.compile(r"\s*(?:\+|\b(?:avec|with|con|mit|inclus|fourni|offert|offerte|incl\.?|comprensivo)\b)", re.I)

ECRAN_SEUL_TITRE = re.compile(r"^\W*([ée]cran|display|schermo|pantalla|scherm|bildschirm)\b", re.I)
# Quelqu'un qui propose de réparer, pas qui vend un appareil
SERVICE_REPARATION = _c(
    r"^\W*(leer bien\s*|lire\s*)?(cambio de (cualquier )?(pantalla|bater[ií]a)|reparaci[óo]n(es)? de|r[ée]parations? (d'|de |toutes|tous|t[ée]l[ée]phone|iphone|smartphone|pc\b|ordinateur)|"
    r"(remplacement|changement) (d'|de )(?![^.\n]{0,40}?(?:\bfaite?\b|effectu|r[ée]alis|il y a|r[ée]cent))|riparazion[ei]|(handy|display|iphone|laptop)[- ]?reparatur|(screen|phone|iphone|laptop) repairs?\b|servicio t[ée]cnico)",
    r"\b(je|on|nous) r[ée]par(e|ons) (vos|votre|tous|toutes|tout)\b|\b(reparamos|ripariamo|wir reparieren|we repair|i repair|i fix)\b|"
    r"los precios depender[áa]n|tu eliges la calidad|(tarif|prix)s? (selon|en fonction) (le |du |de )?(mod[èe]le|la panne)",
    r"\b(?:display|screen|[ée]cran|iphone)\s+reparatur\b",
)
PAS_UN_TELEPHONE_TEXTE = _c(
    r"bo[iî]te (vide|seule)|(?<!manque )\b(?:uniquement|seulement|juste|que) (?:la |le |les |l')?(?:bo[iî]te|ch[âa]ssis|coque|accessoires?|emballage)\b|\bbo[iî]te[^.,;!\n]{0,20}?(?:uniquement|seulement)",
    r"(vendu|vends)\s+sans\s+(le\s+)?t[ée]l[ée]phone|pas de t[ée]l[ée]phone|t[ée]l[ée]phone non (inclus|fourni)",
    r"^\W*(?:(?:bonjour|salut|hello|bjr)\W+)?(?:je )?vends? (?:un |mon |le )?(?:ch[âa]ss?i{1,2}s?|coque|funda|cover|case|chargeur|c[âa]ble|verre tremp[ée]|support)\b",
    r"empty box|box only|only (the )?box|solo (la )?scatola|nur (die )?(ovp|verpackung)|"
    r"\b(?:coque|case|cover|funda|h[üu]lle|custodia|chargeur|c[âa]ble)\s+(?:seule?|only|uniquement)\b",
)
DOMMAGE_VAGUE = _c(r"\b(endommag|ab[îi]m[ée]|d[ée]fectueu|cass[ée]|hs\b|en panne|[àa] r[ée]parer|damaged|broken|kaputt|defekt|rotto|roto|rota)")


# « je cherche iphone 14 pro » à 100 € : quelqu'un qui veut acheter, pas vendre
_CHERCHE = (r"(?:(?:bonjour|salut|hello|hi|ciao|hola|hallo)\W+)?(?:je |j'|ich |i'?m |i am |we are )?(?:cherche|recherche|ach[èe]te|cerco|busco|compro|procuro|suche|kaufe|looking for|searching for|want to buy|wtb|gezocht|zoek)\b"
            r"(?! (?:[àa] (?:vendre|[ée]changer|m'en)|di vendere|vender|zu verkaufen))")
ANNONCE_ACHAT = re.compile(r"^\W*" + _CHERCHE)


def annonce_achat(titre: str, texte: str = "") -> bool:
    """L'annonce commence par « je cherche », « cerco », « suche »... dans le titre ou dans la description."""
    return bool(ANNONCE_ACHAT.search(normaliser(titre).strip()) or ANNONCE_ACHAT.search(normaliser(texte).strip()))


LIRE_DESCRIPTION = re.compile(r"\b(?:lire|lis|lisez|voir|regarde[zr]?)\b[^.\n]{0,12}\b(?:descr\w*|annonce|infos?)\b|\b(?:leggi|leggere)\b[^.\n]{0,12}\b(?:descr\w*|annuncio)\b"
                              r"|\bread\b[^.\n]{0,12}\bdescr\w*|\b(?:beschreibung|text) lesen\b|\ble(?:er|e|r|ia) (?:la |a )?descr\w*|\blees (?:de )?(?:beschrijving|tekst)\b")


# « Unica pecca display non originale » : le téléphone marche, mais se revend moins cher (message « pièce inconnue » dans les réglages)
_ECRAN = r"(?:[ée]cran|display|schermo|screen|bildschirm|pantalla|ecr[ãa]|scherm)"
ECRAN_NON_ORIGINAL = re.compile(_ECRAN + r"\b[^.,;!\n]{0,25}?\b(?:(?:non|pas|not|no|nicht|n[ãa]o|niet)(?: est| d')? ?(?:l')?(?:original\w*|origine|apple)|compatible|copie|incell|in-cell|g[ée]n[ée]rique|aftermarket|replica|kompatibel)"
                                r"|(?:non|not)[- ]?original " + _ECRAN)


def ecran_non_original(texte: str) -> bool:
    return bool(ECRAN_NON_ORIGINAL.search(normaliser(texte)))


# « Reserver pour Danind » : annonce créée pour un acheteur précis, déjà vendue en pratique
RESERVE_POUR = re.compile(r"\br[ée]serv(?:[ée]e?s?|er|e) ?(?:pour|[àa]|par)\b(?! ?(?:les?|la|des?|un|une|tout|toute|vous|toi|ceux|connaisseurs?|bricoleurs?|usage|l')\b)"
                          r"|\breserved (?:for|to)\b(?! ?(?:the|a|all|you)\b)|\breserviert f[üu]r\b|\bris?ervat[oaie] (?:a|per)\b(?! ?(?:chi|tutti|voi|te)\b)"
                          r"|\breservad[oa]s? (?:para|a)\b(?! ?(?:quem|quien|todos)\b)|\bgereserveerd voor\b|^\W*r[ée]serv[ée]e?\b(?! ?(?:aux?|[àa]|pour|de|du)\b)")


def reserve_pour(texte: str) -> bool:
    return bool(RESERVE_POUR.search(normaliser(texte)))


def titre_reserve(titre: str) -> bool:
    """« lire la description » ou « réservé » dans le titre : pas d'alerte éclair avant d'avoir lu l'annonce."""
    return bool(LIRE_DESCRIPTION.search(normaliser(titre))) or reserve_pour(titre)


def service_reparation(titre: str, texte: str = "") -> bool:
    return any(m.search(normaliser(titre)) or m.search(normaliser(texte)) for m in SERVICE_REPARATION)


def pas_un_telephone(titre: str, texte: str = "") -> bool:
    """True si l'annonce vend une pièce, une boîte, un service ou un accessoire, pas un iPhone complet.

    Un vrai iPhone vendu avec coque / verre trempé / capas (« iPhone 13 + 2 capas + 2 películas »,
    ou description « toujours protégé avec coque et verre trempé ») reste gardé.
    """
    titre_n = normaliser(titre)
    if PAS_UN_TELEPHONE_TITRE.search(titre_n) or service_reparation(titre, texte) or annonce_achat(titre, texte):
        return True
    # « Écran iPhone 13 » = une pièce ; « Écran cassé iPhone 13 » = un téléphone à réparer
    if ECRAN_SEUL_TITRE.search(titre_n) and not re.search(r"cass|fissur|bris|f[êe]l|hs\b|explos|broken|cracked|kaputt|defekt|rott|roto", titre_n):
        return True
    # Partie principale du titre (avant "+ 2 capas", "avec coque", "with case", etc.)
    principal = _SEP_BUNDLE.split(titre_n, maxsplit=1)[0].strip()
    if principal and ACCESSOIRE_TITRE_PRINCIPAL.search(principal) and not re.search(r"\b(?:64|128|256|512)\s*(?:go|gb)\b|\b1\s*(?:to|tb)\b", principal, re.I):
        # Exception : "iPhone 13 display broken/kaputt/defekt" est un téléphone à écran cassé
        if not re.search(r"\b(?:display|screen|[ée]cran)\s+(?:defekt|kaputt|broken|cracked|cass|fissur|hs)\b", principal):
            return True
    return any(_cherche(PAS_UN_TELEPHONE_TEXTE, normaliser(x), negation_dans_match=False) for x in (titre, texte) if x)


ICLOUD_OK = _c(r"i\s?cloud(?:(?!\b(?:pas|non|jamais|impossible)\b)[^.,;!\n]){0,20}?(d[ée]connect|supprim|retir|enlev|libre|d[ée]bloqu|\bok\b|rimoss|scollegat|elimina|quitad|removid|abgemeldet|entfernt|gel[öo]scht|verwijderd|removed|signed out|clean|propre)",
               r"\b(?:non|pas|aucun|sans|senza|sin|ohne|kein|keine|no|not|geen|libre de|free of) (?:de )?(?:bloqu[ée]e?|blocage|blocco|bloqueo|sperre|slot|lock(?:ed)?)? ?(?:sur |par |con |di |de |d')?i\s?cloud",
               r"(sans|pas de|pas|aucun|kein|geen|no|nessun|sin|sem|senza)\s+(compte\s+)?i\s?cloud",
               r"localiser[^.,;!\n]{0,20}?d[ée]sactiv")


# Pour laisser passer une annonce, ICLOUD_OK est complété par les tournures des vendeurs honnêtes.
RETIRE_FAIT = r"(?:d[ée]connect|supprim|retir|enlev|dissoci|d[ée]sactiv|d[ée]verrouill|d[ée]bloqu)[ée]e?s?"
ICLOUD_SAIN = ICLOUD_OK + _c(
    r"i\s?cloud(?:(?!\b(?:pas|non|jamais|impossible)\b)[^.,;!?\n]){0,20}?d[ée](?:sactiv|verrouill)[ée]",
    r"i\s?cloud (?:non|pas|jamais) (?:bloqu|verrouill)[ée]",
    rf"\b{RETIRE_FAIT} (?:de |d[' ] ?|du )?(?:l[' ] ?|mon |son )?(?:compte )?i\s?cloud",
    r"\blibre de tout compte i\s?cloud")
# Mêmes annonces honnêtes dans les autres langues de Vinted : « libero da iCloud », « vrij van iCloud », « iCloud free »
_COMPTE = r"(?:account|compte|conto|cuenta|conta|konto)"
ICLOUD_LIBRE = _c(
    rf"\b(?:liber[oa] da|libre de|livre de|vrij van|free (?:of|from)|frei von|priv[oa] di) (?:{_COMPTE} )?i\s?cloud\b(?! ?(?:storage|speicher))",
    rf"\b(?:senza|sin|sem|ohne|zonder|without) {_COMPTE} i\s?cloud\b",
    r"i\s?cloud[- ](?:free|liber[oa]|libre|livre|frei|vrij)\b(?! ?(?:storage|space|speicher|trial))",
    rf"\b(?:signed|logged) out (?:of|from) (?:the |my )?i\s?cloud\b",
    rf"\b(?:scollegat|disconness)[oa] (?:da|dal|dall[' ]) ?(?:{_COMPTE} )?i\s?cloud\b",
    r"\b(?:aus|von)(?: der| meiner)? i\s?cloud (?:\([^)\n]{0,30}\) ?)?(?:abgemeldet|entfernt|gel[öo]scht)")
ICLOUD_NIE = re.compile(r"\b(?:pas|non|not|no|nicht|n[ãa]o|niet|never|jamais|nunca|mai|isn't|noch)(?: \w+)? $")
# Promesse ou condition : ce n'est pas encore fait
ICLOUD_FUTUR = re.compile(r"\b(?:will|would|verr[àa]|sar[àa]|wird|werde[nt]?|ser[áa]|wordt|zal)\b")
ICLOUD_PROMIS = re.compile(r"\b(?:can|could|if|once|when|before|after|until|prima|dopo|quando|se(?! (?:entrega|vende|env[ií]a))|kann|wenn|nach|vor|sobald|"
                           r"cuando|antes|despu[ée]s|depois|puede|pode|kan|als|voor de|na)\b")
# « sera retiré », « après l'achat », « pas encore déconnecté d'iCloud » : ce n'est pas fait
ICLOUD_DOUTE = re.compile(r"\b(?:sera|serai|seront|apr[èe]s|avant de|d[èe]s|quand|lorsque|si|bient[ôo]t|impossible|"
                          r"pas s[ûu]re?|sais pas|demande[rz]?|peut|peux|pourra|devrait|possible|normalement|sauf|bypass\w*|contourn\w*)\b", re.I)


def icloud_sain(texte: str) -> bool:
    """True si chaque mention d'iCloud dit clairement qu'il est retiré ou libre. Dans le doute : False."""
    t = normaliser(texte)
    if telephone_bloque(t):
        return False
    couverts = []
    for motif in ICLOUD_SAIN + ICLOUD_LIBRE:
        for m in motif.finditer(t):
            debut = max((f.end() for f in re.finditer(r"[.,;!?\n]", t[:m.start()])), default=0)
            fin = re.search(r"[.,;!?\n]|$", t[m.end():])
            phrase = t[debut:m.end() + fin.start()]
            if ICLOUD_DOUTE.search(phrase) or fin.group(0) == "?" or re.match(r"er|ir\b", t[m.end():]):
                continue
            if re.match(RETIRE_FAIT, m.group(0)) and re.search(r"\b(?:pas|non|jamais)\b", t[debut:m.start()]):
                continue
            # « not iCloud free » : la négation porte sur « free », pas sur iCloud
            libre_nie = re.match(r"(?:non|pas|not|no|nicht|niet)\b", m.group(0)) and re.match(r"[- ](?:free|liber[oa]|libre|livre|frei|vrij)\b", t[m.end():])
            if libre_nie or ICLOUD_NIE.search(t[debut:m.start()]) or ICLOUD_FUTUR.search(phrase):
                continue
            if motif in ICLOUD_LIBRE and ICLOUD_PROMIS.search(phrase):
                continue
            couverts.append(m.span())
    return all(any(a <= m.start() and m.end() <= b for a, b in couverts) for m in re.finditer(r"i\s?cloud", t))


@dataclass
class Diagnostic:
    reparations: list[tuple[str, str]] = field(default_factory=list)  # (clé de coût, libellé)
    risques: list[str] = field(default_factory=list)
    arnaques: list[str] = field(default_factory=list)  # paiement / contact hors Vinted : jamais d'alerte
    notes: list[str] = field(default_factory=list)
    batterie_pourcent: int | None = None
    bloque: list[str] = field(default_factory=list)  # iCloud, code oublié, MDM : inutilisable, jamais d'alerte

    @property
    def abime(self) -> bool:
        return bool(self.reparations or self.risques)


# Fautes courantes des vendeurs, corrigées avant toute lecture : « bloké », « sallume pu », « code oublier »
_CASSER = r"(?:p[ée]t(?:[ée]e?s?|er)|[ée]clat(?:[ée]e?s?|er)|niqu(?:[ée]e?s?|er)|flingu(?:[ée]e?s?|er)|d[ée]fonc(?:[ée]e?s?|er)|explos(?:[ée]e?s?|er)|[ée]toil(?:[ée]e?s?|er)|foutue?s?|fendue?s?)\b"
FAUTES = [(re.compile(motif), mot) for motif, mot in (
    (r"\b(d[ée])?blo(?:ck|k)(ée?s?)\b", r"\1bloqu\2"), (r"\bbloker\b", "bloquer"),
    (r"\b(d[ée])?v[ée]r{1,2}ou(?:il{1,2}|y)(?=[ée]|er|ag)", r"\1verrouill"),
    (r"\bsuprim(?=[ée]|er)", "supprim"), (r"\boxid", "oxyd"), (r"\bfisur", "fissur"), (r"\bsurchaufe", "surchauffe"), (r"\bchaufe", "chauffe"),
    (r"\bs ?'? ?al{1,2}ume\b", "s'allume"), (r"\bd[ée]m{1,2}ar{1,2}e\b", "démarre"), (r"\btien\b", "tient"),
    (r"\blancien", "l'ancien"), (r"\best bloque\b", "est bloqué"), (r"\brap{1,2}el{1,2}e\b", "rappelle"), (r"\bds\b", "dans"), (r"\ba prit\b", "a pris"), (r"\ble temp\b", "le temps"), (r"\bmdp\b", "mot de passe"),
    (r"\b(?:dalle|lcd)(?= (?:est |tactile )?(?:hs|cass|fissur|bris|morte?\b|explos|fendu|[àa] (?:changer|remplacer)))", "écran"), (r"\b([ée])teind\b", r"\1teint"), (r"\bbaret", "barret"), (r"\bdefectueu\b|\bdéfectueu\b", "défectueux"),
    (r"\b(allume|marche|fonctionne|charge|d[ée]marre|capte|vibre|sonne|r[ée]pond|lit|reconna[iî]t) plu?\b|\b(allume|marche|fonctionne|charge|d[ée]marre|capte|vibre|sonne|r[ée]pond|lit|reconna[iî]t) pu\b",
     lambda m: f"{m[1] or m[2]} plus"),
    # « marche plus vite qu'avant » n'est pas une panne
    (r"(?<!ne )(?<!ne s')\b(allume|marche|fonctionne|tourne|charge|d[ée]marre|capte|sonne|r[ée]pond|lit|reconna[iî]t) plus (?=(?:vite|rapidement|rapide|longtemps|fort|loin|de \d|que)\b)", r"\1 davantage "),
    # « le micro marche plus » : le « ne » oublié est remis, toutes les règles s'en servent
    (r"(\bn'y |\bne (?:les? |la |se |me |lui |nous |vous |l'|y )?)?\b(s'allume|marchent|marche|fonctionnent|fonctionne|chargent|charge|capte|d[ée]marre|r[ée]pond|r[ée]agit|d[ée]tecte|reconna[iî]t|tient|lit|prend) (plus(?! (?:vite|rapidement|longtemps|souvent)\b)|pas)\b"
     r"(?! (?:mal|trop mal|que|ou moins|cher|une?|besoin|de|\d+)\b| d')", lambda m: m[0] if m[1] else "ne " + m[0]),
    (r"\bleau\b", "l'eau"), (r"\bjai\b", "j'ai"), (r"\bje c\b", "je sais"), (r"\bbcp\b", "beaucoup"), (r"\bpr (?=pi[èe]ces?\b)", "pour "), (r"\bh\.s\b\.?", "hs"),
    (r"\b(codes?|mots? de passe|mdp|password|identifiants?)( (?:est |a [ée]t[ée] )?)oublier\b", r"\1\2oublié"), (r"\b(i ?cloud) activer\b", r"\1 activé"),
    (r"\bbloquer (?=(?:sur|[àa]) (?:la |le |l')?(?:pomme|logo|[ée]cran))", "bloqué "), (r"\b(t[ée]l[ée]phone|iphone|portable)( (?:est )?)voler\b", r"\1\2volé"), (r"\btrouver (?=dans (?:la rue|le (?:bus|train|m[ée]tro|tram)|un parc)|par terre)", "trouvé "),
    (r"\bfatiguer\b", "fatigué"), (r"\b(non|pas|est) d[ée]co\b", r"\1 déconnecté"),
    (rf"\b((?:[ée]crans?|vitres?|verre|dos|face|arri[èe]re|avant)(?: (?:est|un peu|tout|compl[èe]tement))? ){_CASSER}", r"\1cassé"),
    (rf"\b((?:batterie|carte m[èe]re|connecteur|cam[ée]ra|tactile|haut-parleur)(?: (?:est|un peu|tout|compl[èe]tement))? ){_CASSER}", r"\1hs"),
)]


def normaliser(texte: str) -> str:
    texte = (texte or "").replace("’", "'").replace("`", "'")
    texte = re.sub(r"[ \t\u00a0\u202f]+", " ", texte).lower()
    for motif, mot in FAUTES:
        texte = motif.sub(mot, texte)
    return re.sub(r"\bà (chang|remplac|r[ée]par)[ée]e?s?\b", r"à \1er", texte)  # « batterie à changé » = à changer


# Le prix affiché n'est pas le vrai : « prezzo indicativo, non comprare », « ne pas acheter, faire offre »
FAUX_PRIX = re.compile(
    r"prezzo (?:puramente |solo |[èe] )?(?:indicativo|simbolico|fittizio|finto|a caso)|\bnon (?:comprate|comprare|acquistare|acquistate)\b(?! (?:se|senza))"
    r"|prix (?:est |affich[ée] est )?(?:purement |juste |seulement )?(?:indicatif|fictif|symbolique|au hasard|bidon)|faux prix"
    r"|\bne pas (?:l')?acheter\b(?=\s*\.|[^.\n]{0,30}(?:!|direct|avant|tout de suite|prix|offre|$))|\bn'achet(?:ez|e) pas\b"
    r"|precio (?:orientativo|simb[óo]lico|ficticio|falso)|\bno compr(?:ar|en|e|[ée]is)\b(?! si)|(?:do not|don'?t) buy\b(?! if)|(?:fake|not the real|placeholder) price|price is not (?:real|correct)"
    r"|\b(?:cambio|modifico|aggiorno|cambier[òo]) (?:l')?(?:annuncio|il prezzo)\b|accordiamo (?:sulla cifra|sul prezzo)"
    r"|\bje (?:change|changerai|modifie|modifierai) (?:l'annonce|le prix)\b|\b(?:cambio|modifico) (?:el anuncio|el precio)\b|(?:i will|i'?ll|will) (?:change|adjust) the (?:price|listing)"
    r"|(?:kein|nicht der) (?:echter |richtiger? )?preis\b|preis (?:ist )?(?:nur )?(?:symbolisch|platzhalter)|nicht (?:direkt |sofort )?kaufen|niet (?:direct )?kopen|prijs is (?:indicatief|fictief)", re.M)


FAUX = "faux prix : le vendeur demande de ne pas acheter"  # une annonce écartée ainsi n'apprend rien au marché


def faux_prix(texte: str) -> bool:
    """Le vendeur met un prix bidon pour être vu, et demande de ne pas acheter."""
    return FAUX_PRIX.search(normaliser(texte)) is not None


INQUIETANT = _c(r"\bprobl[èe]mes?\b|\bsoucis?\b|\bd[ée]fauts?\b|\bpannes?\b|\bimpossible\b|\barrach|\bgrill[ée]|\bcram[ée]|\bbr[ûu]l[ée]|\banomalie|\bdysfonction|\bcapricieu|\bbizarre|\brefus|\bs'arr[êe]te\b"
                r"|\bmarche (?:mal|moyen|une fois sur)|\br[ée]parateur\b|\bbloqu[ée]|\bab[îi]m[ée]|\bcass[ée]|\bne (?:marche|fonctionne|r[ée]pond|tient|peut|veut)\b|\bhs\b")


def phrases_a_lire(t: str) -> list[str]:
    """Au plus deux phrases inquiétantes où le bot ne reconnaît aucune panne : l'acheteur doit les lire."""
    suspectes = [p.strip() for p in re.split(r"[.!?\n;]+", t[:3000]) if _cherche(INQUIETANT, p, negation_dans_match=False)]
    muettes = []
    for p in list(dict.fromkeys(suspectes))[:6]:
        d = diagnostiquer(p, filet=False)
        if not d.abime and not d.arnaques:
            p = re.sub(r"\s+", " ", re.sub(r"(?:https?:|www\b)\S*|[\[\]()*_`~|<>@#\\]", " ", p)).strip()  # texte du vendeur : ni lien ni mention
            muettes.append(p if len(p) <= 90 else p[:87].rstrip() + "…")
    return muettes[:2]


def diagnostiquer(texte: str, seuil_batterie: int = 82, filet: bool = True) -> Diagnostic:
    t = normaliser(texte)
    d = Diagnostic()

    deja = set()
    for cle, libelle, motifs, neg in PANNES:
        if cle in deja or COMPRIS_DANS.get(cle) in deja:
            continue
        if _cherche(motifs, t, negation_dans_match=neg):
            d.reparations.append((cle, libelle))
            deja.add(cle)
            if libelle.startswith("Ne charge plus"):
                d.notes.append("« Ne charge plus » peut venir de la carte mère, pas seulement du connecteur")
            if cle == "ecran" and re.search(r"[ée]cran\s+(noir|mort)", t):
                d.notes.append("Écran noir : ça peut être plus grave qu'un écran cassé")

    pourcents = []
    for motif in BATTERIE_POURCENT:
        for m in motif.finditer(t):
            valeur = int(m.group(1))
            if 50 <= valeur <= 100:
                pourcents.append(valeur)
    pourcents += [v for m in BATTERIE_USEE.finditer(t) if 10 <= (v := int(m.group(1) or m.group(2))) < 50]
    if pourcents:
        d.batterie_pourcent = min(pourcents)
    if (d.batterie_pourcent is not None and d.batterie_pourcent < seuil_batterie) or _cherche(BATTERIE_MOTS, t, True):
        d.reparations.append(("batterie", "Batterie à changer"))
        if "gonfl" in t or "swollen" in t:
            d.notes.append("Batterie gonflée : vérifie que l'écran n'a pas été poussé")

    d.bloque = telephone_bloque(t)
    d.risques += d.bloque
    if _etat_bloque(OPERATEUR, t):
        d.risques.append("Bloqué opérateur")
    for libelle, motifs in RISQUES:
        if _cherche(motifs, t, negation_dans_match=False):
            d.risques.append(libelle)

    if _cherche(NE_MARCHE_PAS, t, negation_dans_match=False) and "Ne s'allume pas" not in d.risques:
        if d.reparations:
            d.notes.append("L'annonce dit que le téléphone ne marche pas : vérifie que c'est seulement à cause de "
                           + ", ".join(l.lower() for _, l in d.reparations))
        else:
            d.risques.append(PANNE_INCONNUE)

    # « Pour pièces » avec une panne claire et réparable (écran cassé...) : une note, pas un refus.
    # La batterie seule n'explique pas une vente pour pièces, et un autre risque garde le refus.
    pannes = [l for c, l in d.reparations if c != "batterie"]
    if d.risques == [POUR_PIECES] and pannes:
        d.risques.clear()
        d.notes.append("Vendu « pour pièces » : demande une vidéo qui prouve que le seul problème, c'est "
                       + " + ".join(l.lower() for l in pannes))

    for libelle, motifs in ARNAQUES:
        if _cherche(motifs, t, negation_dans_match=False):
            d.arnaques.append(libelle)

    if (_cherche(ICLOUD_OK, t, negation_dans_match=False) or re.search(r"i\s?cloud", t) and icloud_sain(t)) and not d.bloque:
        d.notes.append("Le vendeur dit qu'iCloud est déconnecté (demande quand même la preuve)")
    elif not d.bloque and re.search(COMPTE, t):  # tournure inconnue : ne pas laisser croire que tout va bien
        d.notes.append("⚠️ L'annonce parle d'iCloud sans dire clairement qu'il est retiré : demande la preuve")

    if not d.reparations and not d.risques and _cherche(DOMMAGE_VAGUE, t, negation_dans_match=True):
        d.notes.append("L'annonce parle d'un dommage sans dire lequel : demande des précisions et des photos")
    if filet:
        d.notes += [f"À lire toi-même : « {p} »" for p in phrases_a_lire(t)]

    return d


# ---------------------------------------------------------------------------
# Adaptateur vers classification_annonce / moteur_rentabilite
# ---------------------------------------------------------------------------

_PANNE_MAP = {
    "ecran": "ecran_casse",
    "dos": "dos_casse",
    "batterie": "batterie_faible",
    "camera": "camera_hs",
    "vitre_camera": "camera_hs",
    "connecteur_charge": "connecteur_charge",
}


def analyser_annonce_claude(titre: str, description: str = "", seuil_batterie: int = 82) -> dict:
    """Analyse multilingue unifiée (FR/EN/IT/ES/DE/NL/PT/PL) pour classification_annonce."""
    titre = str(titre or "")
    description = str(description or "")
    texte = f"{titre} ; {description}" if description else titre
    t_norm = normaliser(texte)
    diag = diagnostiquer(texte, seuil_batterie=int(seuil_batterie), filet=False)

    rejet = None
    if annonce_achat(titre, description):
        rejet = "recherche"
    elif pas_un_telephone(titre, description):
        rejet = "accessoire"
    elif diag.bloque:
        blob_b = " ".join(diag.bloque).lower()
        if "vol" in blob_b or "blacklist" in blob_b:
            rejet = "vole"
        elif "mdm" in blob_b or "activation" in blob_b:
            rejet = "activation"
        else:
            rejet = "icloud"
    elif diag.arnaques or faux_prix(texte):
        rejet = "arnaque"
    else:
        # Rejets directs voulus par Walid (pas de revue manuelle)
        for r in diag.risques:
            rl = r.lower()
            if "carte m" in rl:
                rejet = "carte_mere"
                break
            if "eau" in rl or "oxyd" in rl:
                rejet = "oxyde"
                break
            if "contrefa" in rl or "clone" in rl or "faux" in rl:
                rejet = "clone"
                break
            if "face id" in rl:
                rejet = "face_id"
                break
            if "allume pas" in rl:
                rejet = "ne_demarre_plus"
                break
            if "opérateur" in rl or "operateur" in rl:
                rejet = "operateur"
                break
            if "pour pièces" in rl or "pour pieces" in rl:
                rejet = "pour_pieces"
                break
            if "ne fonctionne pas" in rl or "panne non précisée" in rl:
                rejet = "ne_fonctionne_pas"
                break
        if rejet is None and re.search(
            r"\b(?:pour pi[èe]ces?|for parts|per pezzi|para piezas|als ersatzteil|voor onderdelen|para pe[çc]as)\b",
            t_norm,
        ):
            rejet = "pour_pieces"

    pannes = set()
    for cle, _lib in diag.reparations:
        mapped = _PANNE_MAP.get(cle)
        if mapped:
            pannes.add(mapped)

    revue_signaux = []
    for r in diag.risques:
        rl = r.lower()
        if "face id" in rl:
            pannes.add("face_id_hs")
        elif "allume pas" in rl:
            pannes.add("ne_demarre_plus")
        elif "touch id" in rl or "redémarre" in rl or "pièces manquantes" in rl:
            pannes.add("autre_panne")
            revue_signaux.append(r)
        elif "pas testé" in rl:
            revue_signaux.append(r)

    suspect = bool(diag.arnaques or faux_prix(texte))
    return {
        "rejet": rejet,
        "pannes": sorted(pannes),
        "batterie_pct": diag.batterie_pourcent,
        "non_origine": ecran_non_original(texte),
        "suspect": suspect,
        "revue_signaux": revue_signaux,
        "diagnostic": diag,
    }
