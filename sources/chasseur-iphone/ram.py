"""
Lecture des annonces de barrettes de RAM : type (DDR3/4/5), format (PC portable ou PC fixe), capacité,
nombre de barrettes, fréquence. Tout vient du texte : aucune requête ici.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from analyse import ARNAQUES, MARCHE_PAS, PAS_TESTE, _c, _cherche, annonce_achat
from analyse import normaliser as _normaliser
from references import decoder

TAILLES = (1, 2, 4, 8, 12, 16, 24, 32, 48, 64, 96, 128)

# -- type ---------------------------------------------------------------------
RE_TYPE = re.compile(r"\bd[dr]?d?r{1,2}[ -]*([2345])(?=l?\b|[ -]|\d{4})|\bpc-?([2345])l?(?=[ -]|\b)|\bdd([2345])\b")
RE_VIEUX = re.compile(r"\bddr1\b|\bddr ?-? ?(?:400|333|266)\b|\bsd-?ram\b|\bpc ?-?(?:100|133|2100|2700|3200)\b(?=.*\bddr1?\b(?! ?[345]))|\brimm\b|\bddr2\b|\bpc2\b|\bedo\b")
# seulement pour les annonces vagues : « ram 512 mb ddr PC-3200U » date de 2004 (mais « ram pc 3200 ddr4 16go » est une bonne annonce)
RE_DDR1_VAGUE = re.compile(r"\bpc ?-?(?:2100|2700|3200) ?u?\b|(?<!\d)(?:128|256|512) ?(?:mb|mo)\b|\b(?:256|512) ?\+ ?(?:256|512)\b")
GAMMES_DDR3 = re.compile(r"\bripjaws x\b(?! ?5)|\bxms ?3\b|\bpcl ?-? ?3\b|\bpc ?-? ?3l\b|\bhyper ?x (?:blu|genesis|beast)\b|\bballistix (?:sport|tactical)\b(?=.*\b1[368]\d\d\b)")
# Références des fabricants : (motif, type, format)
REFERENCES = [
    (r"\bm471a", 4, "portable"), (r"\bm378a", 4, "fixe"), (r"\bm39[13]a", 4, "serveur"), (r"\bm386a", 4, "serveur"),
    (r"\bm425r", 5, "portable"), (r"\bm323r", 5, "fixe"), (r"\bm32[14]r", 5, "serveur"), (r"\bm471b", 3, "portable"), (r"\bm378b", 3, "fixe"),
    (r"\bct\d+g4s", 4, "portable"), (r"\bct\d+g4[dr]", 4, "fixe"), (r"\bct\d+g\d\dc\d\ds", 5, "portable"), (r"\bct\d+g\d\dc\d\du", 5, "fixe"),
    (r"\bkvr(?:21|24|26|29|32)s", 4, "portable"), (r"\bkvr(?:21|24|26|29|32)[nu]", 4, "fixe"), (r"\bkcp4\d\ds", 4, "portable"), (r"\bkcp4\d\d[nu]", 4, "fixe"),
    (r"\bkvr(?:48|52|56)s", 5, "portable"), (r"\bkvr(?:48|52|56)u", 5, "fixe"), (r"\bkf4\d\dc", 4, "fixe"), (r"\bkf4\d\ds", 4, "portable"),
    (r"\bkf5\d\dc", 5, "fixe"), (r"\bkf5\d\ds", 5, "portable"), (r"\bhma[a\d]\w*s6", 4, "portable"), (r"\bhma[a\d]\w*u6", 4, "fixe"), (r"\bhma[a\d]\w*r7", 4, "serveur"),
    (r"\bhmcg\w*s0", 5, "portable"), (r"\bhmcg\w*u0", 5, "fixe"), (r"\bmta\d+atf\w*hz", 4, "portable"), (r"\bmta\d+atf\w*az", 4, "fixe"),
    (r"\bcmk\d+gx4", 4, "fixe"), (r"\bcmk\d+gx5", 5, "fixe"), (r"\bcms[xo]\d+gx4", 4, "portable"), (r"\bcms[xo]\d+gx5", 5, "portable"),
]
REFERENCES = [(re.compile(m), t, f) for m, t, f in REFERENCES]

# -- format ---------------------------------------------------------------------
PORTABLE = re.compile(r"so ?-?dimms?|\bsodi(?:m|um)\b|\bportables?\b|\blaptops?\b|\bnotebooks?\b|\bport[áa]til(?:es)?\b|\bportatil[ei]\b|\bordi(?:nateur)?s? portables?\b|\bfury impact\b|\bsc0\b|\b260 ?-?(?:pin|broches)\b|\bnuc\b|\bcso?dimm\b|(?:8500|10600|12800|14900|17000|19200|21300|23400|25600)s\b|\bpc[345]l?-?\d{4,5}\w{0,2}-s")
FIXE = re.compile(r"\bu ?-?dimm\b|(?<!so)(?<!so )(?<!so-)\bdimm\b|\bpc (?:fixe|gamer|de bureau)\b|\bfixe\b|\bdesktops?\b|\bsobremesa\b|\bfisso\b|\b288 ?-?(?:pin|broches)\b|\btour\b|(?:8500|10600|12800|14900|17000|19200|21300|23400|25600)u\b|\bpc[345]l?-?\d{4,5}\w{0,2}-u")
GAMER = re.compile(r"vengeance|trident|ripjaws|fury (?:beast|renegade)|hyper ?x|predator|savage|ballisti[xc]|dominator|t-?force|delta|viper|venom|aegis|flare|\brgb\b|\blpx\b|\bthor\b|spectrix|\bxpg\b|\bxmp\b|\bexpo\b")
RGB = re.compile(r"\brgb\b|\brbg\b|\bargb\b")
SERVEUR = re.compile(r"(?<!qualit[ée] )(?<!non )(?:\br ?-?dimms?\b|\blr ?-?dimms?\b|\bregistered\b|\becc ?-?reg\b|\breg ?-?ecc\b|\bserv(?:eu|e)rs?\b|\bservidor\b|\b(?:pc4|pc5)-?\d{4,5}\w{0,2}-r|\bpoweredge\b|\bproliant\b)")
ECC = re.compile(r"(?<!non )(?<!non-)(?<!no )(?<!sans )\becc\b")

# -- capacité ---------------------------------------------------------------------
G = r"(?:go|gb|gigas?|giga ?octets?|g)\b"
RE_BRUIT = re.compile(r"\b[1248]\s?r\s?x\s?\d+\b|\bc(?:l|as) ?-?\d+\b|\b\d+\s?cl\b|\b\d/\d\b|\b\d+[.,]\d+ ?v\b")
RE_NX = re.compile(rf"\b(\d{{1,2}})\s?[x×*]\s?(\d{{1,3}})\s?{G}")                      # 2x8 Go
RE_XN = re.compile(rf"\b(\d{{1,3}})\s?{G[:-2]}\s?[x×*]\s?(\d{{1,2}})\b(?!\s?\d*\s?(?:go|gb|g)\b)")   # 8 Go x2
RE_XX = re.compile(r"\b(\d{1,2})\s?[x×*]\s?(\d{1,3})\b(?!\s?(?:mm|cm|mb|mo|mhz|\d))")    # 2x8, 16x2
RE_PLUS = re.compile(rf"\b(\d{{1,2}})\s?(?:{G})?\s?\+\s?(\d{{1,2}})\s?(?:{G}|\)|(?=ddr))")         # 8+8 Go
RE_OU = re.compile(rf"\b(\d{{1,3}})\s?(?:{G})?\s?(?:ou|or|oder|o)\s(\d{{1,3}})\s?{G}")
RE_CAP = re.compile(rf"\b(\d{{1,3}})\s?{G}")
CHIFFRES = {"deux": 2, "two": 2, "due": 2, "dos": 2, "zwei": 2, "twee": 2, "trois": 3, "three": 3, "tre": 3, "quatre": 4, "four": 4, "quattro": 4, "cuatro": 4, "vier": 4}
NB = r"(\d{1,2}|" + "|".join(CHIFFRES) + ")"
RE_NOMBRE = re.compile(rf"\b{NB}\s?(?:x\s)?(?:barr?ett?es?|barres?|modules?|moduli|m[óo]dulos?|sticks?|banchi|memori[ae]s?|cartes? m[ée]moires?|ram|riegel|st[üu]ck|pi[èe]ces?)\b"
                       rf"|\b(?:lot|lotto|lote|set|kit|paire) (?:de |di |of |mit )?{NB}\b(?!\s?{G})")  # « kit de 16 Go » : la taille, pas 16 barrettes
RE_SANS_UNITE = re.compile(rf"\b{NB}\s?(?:barrettes?|modules?|sticks?) (?:ram |ddr\d )?de (8|16|24|32|48)\b(?!\s?(?:€|e\b|eur|mhz|\d|[.,]\d|x))")  # « 2 barrettes de 16 »
RE_CHACUNE = re.compile(r"\bchacune?s?\b|\bchaque\b|\beach\b|\bcad(?:auna|a una|auno)\b|\bcada una?\b|\bje(?:weils)? \d|\bpro (?:st[üu]ck|riegel)\b|\bl'une\b|\bl'unit[ée]\b")
RE_UNITE_PRIX = re.compile(r"€\s?/\s?(?:u\b|unit|barr|pi[èe]ce|st)|(?:prix|€|euros?)[^.;\n]{0,10}\bs[ée]par[ée]ment\b|\bs[ée]par[ée]ment (?:à|a|pour) \d|(?:prix|€|euros?)\s?(?:par|/|à l'|a l'|l'|la)\s?(?:barr?ett?e|unit[ée]|pi[èe]ce|module|stick)|(?:€|euros?)\s?pi[èe]ce\b|(?:price|prezzo|precio|pre[çc]o|preis|prijs|€|euros?) (?:per|por|pro|je|cada|al?|à) ?(?:barr?ett?a|module?|m[óo]dulo|modul|stick|riegel|unit|unidad\w*|pezzo|pieza)\b|l'unit[ée]|\bper piece\b|\bpro st[üu]ck\b|(?:prix|€|euros?)[^.;\n]{0,12}(?:chacune?|chaque|each|cadauna|cada una)\b")

# « Total capacity: 8GB », « 32 Go au total », « 2GB per module »
RE_TOTAL = re.compile(rf"(?:capacit[ée] totale|total capacity|capacidad total|capacit[àa] totale|gesamtkapazit[äa]t|\btotal[ei]?|\btot\.?|\bgesamt|\binsgesamt)\s?(?:de|di|:|=|von)?\s?(\d{{1,3}})\s?{G}"
                      rf"|\b(\d{{1,3}})\s?{G}\s?(?:de ram )?(?:au total|en tout|en total|in total|\btotal[ei]?\b|in totale|insgesamt|gesamt)")
RE_PAR = re.compile(rf"\b(\d{{1,3}})\s?{G}\s?(?:per module|per stick|each|chacune?|par barrette|la barrette|pro riegel|je riegel|cadauna?|cada una?|ciascun[oa]|l'une)\b")
RE_MHZ = re.compile(r"\bpc[45]-?(\d{4})[a-z]{1,2}-|\b(\d{4})\s?(?:mhz|mt/?s|mts|v\b|aa\b|t\b|mh\b)|\bddr[345]l?[ -]*(\d{4})\b|\b(1066|1333|1600|1866|2133|2400|2666|2933|3000|3200|3600|4000|4800|5200|5600|6000|6400|6800|7200|8000)\b")
PC_MHZ = {"10600": 1333, "12800": 1600, "17000": 2133, "19200": 2400, "21300": 2666, "23400": 2933, "25600": 3200, "28800": 3600, "38400": 4800, "41600": 5200, "44800": 5600, "48000": 6000}
RE_CL = re.compile(r"\bc(?:l|as) ?-?(\d{2})\b|\b(\d{2}) ?cl\b")
MARQUES = ("corsair", "g.skill", "gskill", "kingston", "crucial", "samsung", "sk hynix", "hynix", "micron", "teamgroup", "lexar", "patriot", "adata", "timetec",
           "pny", "ramaxel", "goodram", "silicon power", "biwin", "juhor", "dell", "hp", "lenovo", "nanya", "elpida")

# « Je passe à 64 Go » : la mémoire qui remplace celle qui est vendue
REMPLACANTE = re.compile(rf"\b(?:pass(?:e|é|ée?s|er|age|ant) (?:à|a|sur|en|vers)|remplac\w+ par|upgrad\w+(?: (?:to|vers|à|a|en|auf|su))?|j'ai (?:maintenant|d[ée]sormais|rachet[ée]|repris)"
                         rf"|je garde|gewechselt auf|umgestiegen auf|passato a)\b[^.,;\n]{{0,20}}?\b(?:\d{{1,2}}\s?[x×*]\s?)?\d{{1,3}}\s?{G}(?:\s?(?:au total|en tout|total))?")
# « Je vends la boîte vide », « sans les barrettes »
RIEN_DEDANS = re.compile(r"\b(?:bo[îi]tes?|emballages?|blisters?|cartons?) (?:d'origine )?(?:vides?|seule?s?)\b|\bempty box\b|\bbox only\b|\bscatol[ae] vuot[ae]\b|\bcajas? vac[íi]as?\b|\bleere (?:verpackung|ovp|box)\b"
                         r"|\bsans (?:les? |la )?(?:barr?ett?es?|modules?|m[ée]moires?|ram)\b|\b(?:barr?ett?es?|modules?|ram) (?:non |pas )(?:inclu|fourni|comprise)")

# -- hors sujet et risques ----------------------------------------------------------
PAS_DE_LA_RAM = re.compile(
    r"\badapt(?:ateu|e|ato)r\w*|\bdissipat\w*(?=.*\b(?:seul|sans|vide)\b)|\bcarte m[èe]re\b|\bmotherboard\b|\bscheda madre\b|\bplaca base\b|\bmainboard\b|\bprocesseur\b|\bcpu\b|\bryzen\b|\bcore i\d\b"
    r"|\bcomposants?\b|\bcomponent[ei]?s?\b|\bssd\b|\bhdd\b|\bdisques? durs?\b|\bnvme\b|\bcartes? (?:graphiques?|wi-?fi|m[ée]re)\b|\balim(?:entation)?\b|\blp ?ddr|\bvram\b|\bcartes? sd\b|\bmicro ?sd\b|\bcl[ée] usb\b"
    r"|\bimprimante\b|\bbo[îi]tes? vides?\b|\bempty box\b|\b(?:solo|only|juste la) (?:scatola|box|bo[îi]te)\b|\bporte-?cl[ée]s?\b|\bbijou\b|\bcherche\b|\brecherche\b|\bcerco\b|\bbusco\b|\bsuche\b|\blooking for\b")
# Le titre commence par autre chose que de la mémoire : accessoire, échange, ou ordinateur complet
AUTRE_OBJET = re.compile(
    r"^\W*(?:lots? (?:de )?)?(?:\d+ )?(?:(?:radiateurs?|dissipateurs?|heatsinks?|ventilateurs?|refroidiss\w+|supports?|emballages?|blisters?)\b(?=.*\b(?:ram|ddr\d|barrettes?|m[ée]moires?)\b)"
    r"|(?:[ée]change|troc|scambio|cambio|tausche|swap) (?!ou\b|possible|o\b|or\b|oder\b))|\b(?:rtx|gtx) ?\d{3,4}\b|\bradeon\b")
ORDINATEUR = re.compile(r"^\W*(?:pc|ordinateurs?|ordi|laptops?|notebooks?|macbooks?|mini ?-?pc|tour|unit[ée] centrale|thinkpad|port[áa]til|computer)\b")
MOT_RAM = re.compile(r"\bram\b|\bbarr?ett?es?\b|m[ée]moires?\b|\bmemor\w+|\bso ?-?dimm|\b[ur]?dimm|\bmodul\w*|\bsticks?\b|\briegel\b|\bbanc(?:o|hi)\b")
FAUSSE = re.compile(r"\bfausses? (?:ram|barrettes?|m[ée]moires?)\b|\b(?:fake|dummy) ram\b|\bfalsa ram\b|\b(?:dummy|factices?|d[ée]corati(?:ve|on|f)s?|light(?:ing)? (?:enhancement )?kit|kit (?:d'?[ée]clairage|lumi[èe]re)|sans m[ée]moire|no memory|placeholder|filler|attrappe)\b")
_BARRETTE = r"\b(?:barrettes?|modules?|sticks?|ram)\b"
_SUITE = r"(?:(?!\b(?:sans|pas|jamais|aucune?|ni|non|carte|pc)\b)[^.,;\n]){0,25}"  # « sans pin abîmée » et « ma carte mère est morte » ne comptent pas
# Signes d'une pièce abîmée, communs à la RAM et aux SSD
BLESSURES = (
    r"\b(?:pins?|broches?|contacts?|connecteurs?)\b" + _SUITE + r"\b(?:ab[îi]m[ée]e?s?|cass[ée]e?s?|tordue?s?|manquante?s?|br[ûu]l[ée]e?s?)\b",
    r"\binstables?\b|\bunstable\b|\bplantages?\b|\bcrash(?:es|s)?\b|\bfreezes?\b|(?:d[ée]marre|boote?|s'allume) (?:pas|plus) avec",
)
RISQUES = [
    ("Pas testée", PAS_TESTE[1] + _c(r"non test[ée]e?s?|pas (?:pu |encore |[ée]t[ée] )?test[ée]?\w*|jamais test[ée]|untested|not tested|ungetestet|nicht getestet|non testat\w*|sin (?:probar|testear)|niet getest|non so se|je ne sais pas si|pas s[ûu]re? (?:que |qu'|quelle|laquelle|si )|sans garantie de fonctionnement|\b[àa] tester\b|vendue?s? (?:en l'|dans l')[ée]tat|aucune id[ée]e si")),
    ("Barrette en panne", _c(r"\bhs\b|hors service|en panne|d[ée]fectueu\w*|not working|\bfaulty\b|\bdefekt\b|\bdead\b|non funzion\w*|no funciona\w*|" + MARCHE_PAS + r"|\bhors (?:d')?usage\b|\bpour bricoleu|\bne (?:marche|fonctionne) que (?:une?|\d|sur une?|dans une?)\b|(?:^|[.,;!\n(] ?)(?:cass[ée]e?s?|fissur[ée]e?s?)\b|(?<!0 )(?<!z[ée]ro )\berreurs? (?:au|aux|lors du|pendant le) tests?\b|\bil en manque\b|\bgrill(?:[ée]e?s?|er)\b|\bfai(?:t|sait|sant) planter|\b(?:1|une) (?:barrettes? )?sur (?:2|deux|4|quatre) (?:qui )?(?:marche|fonctionne)|ne (?:fonctionne|marche)\w* (?:pas|plus)|pour pi[èe]ces?\b|for parts|werkt niet|n[ãa]o (?:funciona|liga)|(?:funktioniert|geht) nicht|(?:doesn'?t|does not|don'?t) work|nie dzia[łl]a|\bguast[oaie]\b|\brott[oaie]\b|\brot[oa]s?\b|\bavariad[oa]s?\b|\baveriad[oa]s?\b|\bkaputt\b|\bkapot\b|\bfallan?\b|schermat[ae] blu|pantallas? azul|ecr[ãa]s? azu|blauw scherm|\b[ée]crans? bleus?|blue ?screen|memtest(?:(?!\b(?:sans|pas|aucune?|z[ée]ro|0|no|without)\b)[^.;\n]){0,20}(?:erreur|error)|(?<!\b0 )(?<!z[ée]ro )(?<!sans )(?<!aucune )(?<!pas d')(?<!\bno )(?<!without )\b(?:erreurs?|errors?)[^.;\n]{0,20}memtest",
                             r"\bn(?:e (?:sont|sera|seront|semble)|'est|'[ée]tai\w*)[^.,;\n]{0,10}(?:pas|plus) (?:toujours |bien |toutes? )?(?:reconnue?s?|d[ée]tect[ée]e?s?)\b|\bne (?:les?|la) (?:reconna[îi]t|d[ée]tecte|voit) (?:pas|plus)\b",
                             _BARRETTE + _SUITE + r"\b(?:mortes?|cass[ée]e?s?|grill[ée]e?s?|cram[ée]e?s?|ab[îi]m[ée]e?s?|endommag[ée]e?s?|(?:pas|plus|non) (?:reconnue?s?|d[ée]tect[ée]e?s?))\b",
                             *BLESSURES)),
    ("Pas d'envoi", _c(r"mains? propres? (?:uniquement|seulement)|nur abholung|kein versand|only pick ?up|pick ?up only|solo (?:ritiro|consegna) a mano|s[óo]lo en mano|pas d'envoi")),
]


@dataclass
class Ram:
    type: int = 0                 # 3, 4, 5 (0 = inconnu)
    format: str = ""              # « portable » (SO-DIMM), « fixe » (DIMM), « serveur » (ECC registered)
    total: int = 0                # Go en tout
    nb: int = 1                   # nombre de barrettes
    mhz: int = 0
    cl: int = 0
    marque: str = ""
    gamer: bool = False
    rgb: bool = False
    ecc: bool = False
    type_deduit: bool = False     # déduit de la fréquence
    format_deduit: bool = False   # supposé
    composition: str = ""         # « 8 + 16 Go » quand les barrettes sont différentes
    capacite_douteuse: bool = False  # « 2 barrettes 8 Go » : 8 Go chacune ou en tout ?

    @property
    def unite(self) -> int:
        return self.total // max(self.nb, 1)

    @property
    def classe(self) -> str:
        """Clé pour comparer les prix : même type, même format, même capacité en tout."""
        return f"ddr{self.type} {self.format or '?'} {self.total}" if self.type and self.total else ""

    @property
    def nom(self) -> str:
        cap = f"{self.total} Go" + (f" ({self.composition or f'{self.nb}×{self.unite}'})" if self.nb > 1 else "") if self.total else "capacité ?"
        return f"RAM {f'DDR{self.type}' if self.type else 'type ?'} {cap}"

    def resume(self) -> str:
        f = {"portable": "PC portable", "fixe": "PC fixe", "serveur": "serveur"}.get(self.format, "format ?")
        return " · ".join(filter(None, [f + (" (supposé)" if self.format_deduit and self.format else ""), f"{self.mhz} MHz" if self.mhz else "", f"CL{self.cl}" if self.cl else "",
                                        self.marque, "RGB" if self.rgb else "", "ECC" if self.ecc else ""]))


def normaliser(texte: str) -> str:
    return _normaliser((texte or "").replace("_", " "))


def _nombre(x: str) -> int:
    return CHIFFRES.get(x) or int(x)


def _capacite(t: str) -> tuple[int, int, bool]:
    """(Go en tout, nombre de barrettes, doute). « 16 Go (2x8) » = 16 ; « 2 barrettes de 8 Go » = 16."""
    t = RE_BRUIT.sub(" ", t)
    caps = [c for c in (int(x) for x in RE_CAP.findall(t)) if c in TAILLES]
    def valide(n, u):
        return 1 <= n <= 8 and u in TAILLES and n * u <= 256
    for motif, ordre in ((RE_NX, 1), (RE_XN, -1), (RE_XX, 0)):
        for m in motif.finditer(t):
            a, b = int(m.group(1)), int(m.group(2))
            if ordre == -1:
                a, b = b, a
            elif ordre == 0 and a > b:   # « 16 x 2 »
                a, b = b, a
            elif ordre == 0 and a == b == 4 and 32 in caps:
                continue
            if valide(a, b) and (ordre or b >= 2):
                return a * b, a, False
            if ordre == 1 and valide(b, a) and b <= 4:  # « 8x2 Go » : deux barrettes de 8
                return a * b, b, False
    if (m := RE_PLUS.search(t)) and int(m.group(1)) in TAILLES and int(m.group(2)) in TAILLES:
        return int(m.group(1)) + int(m.group(2)), 2, False
    if not caps:
        if (m := RE_SANS_UNITE.search(t)) and _nombre(m.group(1)) <= 8:
            return _nombre(m.group(1)) * int(m.group(2)), _nombre(m.group(1)), False
        return 0, 1, False
    if (m := RE_OU.search(t)):  # « 128 Go ou 64 Go » : plusieurs lots, le prix est sûrement celui du plus petit
        return min(int(m.group(1)), int(m.group(2))), 1, True
    n = next((_nombre(x) for m in RE_NOMBRE.finditer(t) for x in m.groups() if x), 1)
    u = min(caps)
    if n > 1 and n <= 20 and u in TAILLES:
        if max(caps) == n * u:           # « 2 barrettes de 8 Go, 16 Go en tout »
            return max(caps), n, False
        if n > 2 or RE_CHACUNE.search(t) or re.search(rf"{NB}\s?(?:barrettes?|modules?|sticks?|m[óo]dulos?|moduli|banchi)\s?(?:ram |m[ée]moire |ddr\d )*(?:de|di|da|of|von|à)\s?{u}\b", t):
            return n * u, n, False
        return u, n, True                # « lot de 2 barrettes de RAM 8 Go » : on compte le plus petit
    return max(caps), 1, False


def lire_ram(titre: str, description: str = "") -> Ram:
    tete, t = (REMPLACANTE.sub(" ", normaliser(x)) for x in (titre, f"{titre}\n{description}"))
    r = Ram()

    ref = next(((ty, fo) for motif, ty, fo in REFERENCES if motif.search(t)), None)
    m = RE_TYPE.search(tete) or RE_TYPE.search(t)
    if m:
        r.type = int(next(g for g in m.groups() if g))
    elif ref:
        r.type = ref[0]
    m = RE_MHZ.search(tete) or RE_MHZ.search(t)
    if m:
        r.mhz = int(next(g for g in m.groups() if g))
    if not 800 <= r.mhz <= 9000:
        r.mhz = 0
    if not r.mhz and (m := re.search(r"(?<!\d)(" + "|".join(PC_MHZ) + r")(?!\d)", t)):
        r.mhz = PC_MHZ[m.group(1)]
    if not r.type and GAMMES_DDR3.search(t):  # gammes qui n'ont existé qu'en DDR3 : sans ça, comptées en DDR4
        r.type, r.type_deduit = 3, True
    if not r.type and r.mhz and not RE_VIEUX.search(t):
        r.type, r.type_deduit = 5 if r.mhz >= 4800 else 4 if r.mhz >= 2133 else 3 if r.mhz >= 1066 else 0, True
    if r.type == 2 or (not re.search(r"ddr ?-?[345]|pc[345]", tete) and RE_VIEUX.search(tete)):
        r.type = 2

    r.gamer, r.rgb, r.ecc = bool(GAMER.search(t)), bool(RGB.search(t)), bool(ECC.search(t))
    if SERVEUR.search(t) or (ref and ref[1] == "serveur"):
        r.format = "serveur"
    elif PORTABLE.search(tete):
        r.format = "portable"
    elif FIXE.search(tete):
        r.format = "fixe"
    elif ref:
        r.format = ref[1]
    elif PORTABLE.search(t) and not FIXE.search(t):
        r.format = "portable"
    elif FIXE.search(t):
        r.format = "fixe"
    elif r.gamer:
        r.format, r.format_deduit = "fixe", True

    r.total, r.nb, r.capacite_douteuse = _capacite(tete)
    if description and (not r.total or r.capacite_douteuse or r.nb == 1):
        total, nb, doute = _capacite(REMPLACANTE.sub(" ", normaliser(description)))
        if total and not doute and (not r.total or (r.capacite_douteuse and total in (r.total, r.total * r.nb)) or (r.nb == 1 and total == r.total)):
            r.total, r.nb, r.capacite_douteuse = total, nb if nb > 1 else r.nb, False
    explicite = next((int(m.group(1) or m.group(2)) for m in RE_TOTAL.finditer(t)), 0)
    if explicite in TAILLES and explicite != r.total and explicite >= r.nb:
        r.total, r.capacite_douteuse = explicite, False
    elif r.nb > 1 and not explicite and (m := RE_PAR.search(t)) and int(m.group(1)) in TAILLES:
        r.total, r.capacite_douteuse = int(m.group(1)) * r.nb, False
    if (not r.type or not r.total or not r.format) and (e := decoder(f"{titre}\n{description}")):  # l'étiquette dit ce que le vendeur a oublié
        r.type, r.format, r.mhz = r.type or e.type, r.format or e.format, r.mhz or e.mhz
        if not r.total and e.unite:
            r.total, r.nb = e.unite * max(r.nb, e.nb), max(r.nb, e.nb)
    if r.nb == 2 and (m := RE_PLUS.search(RE_BRUIT.sub(" ", t))):
        a, b = int(m.group(1)), int(m.group(2))
        if a != b and a + b == r.total:
            r.composition = f"{a} + {b} Go"
    if (m := RE_CL.search(t)):
        r.cl = int(m.group(1) or m.group(2))
    r.marque = next((x.replace("gskill", "g.skill").title().replace("G.Skill", "G.Skill").replace("Sk ", "SK ") for x in MARQUES if re.search(rf"\b{re.escape(x)}\b", t)), "")
    return r


def pas_de_la_ram(titre: str, description: str = "") -> str:
    """Raison d'écarter l'annonce, ou « »."""
    t = normaliser(titre)
    if annonce_achat(titre, description):
        return "quelqu'un qui cherche à acheter, pas à vendre"
    if FAUSSE.search(normaliser(f"{titre}\n{description}")):
        return "fausse barrette décorative (sans mémoire)"
    if RIEN_DEDANS.search(normaliser(f"{titre}\n{description}")):
        return "emballage seul, sans la mémoire"
    if AUTRE_OBJET.search(t) or (ORDINATEUR.search(t) and not MOT_RAM.search(t)):
        return "pas de la RAM seule (ordinateur, accessoire ou échange)"
    if PAS_DE_LA_RAM.search(t):
        return "pas seulement de la RAM (adaptateur, composant, lot...)"
    return ""


@dataclass
class DiagRam:
    risques: list[str] = field(default_factory=list)
    arnaques: list[str] = field(default_factory=list)
    prix_unitaire: bool = False   # « prix par barrette » : le total affiché n'est que pour une


def diagnostiquer_ram(texte: str) -> DiagRam:
    t = normaliser(texte)
    d = DiagRam(prix_unitaire=bool(RE_UNITE_PRIX.search(t)))
    d.risques = [l for l, motifs in RISQUES if _cherche(motifs, t, False)]
    d.arnaques = [l for l, motifs in ARNAQUES if _cherche(motifs, t, False)]
    return d


# ---------------------------------------------------------------------------
# Valeur : prix de VENTE réaliste d'occasion (relevé Vinted du 22/12/2026, 768 annonces)
# ---------------------------------------------------------------------------
VALEURS = {
    (3, "portable"): {4: 7, 8: 14, 16: 22}, (3, "fixe"): {4: 7, 8: 12, 16: 22},
    # 8 Go vérifié le 22/12 : des barrettes à 20 et 22 € toujours en vente après plus d'une journée
    (4, "portable"): {4: 9, 8: 20, 16: 42, 32: 112, 64: 260}, (4, "fixe"): {4: 9, 8: 20, 16: 45, 32: 100, 64: 210},
    (5, "portable"): {8: 82, 16: 130, 32: 290, 48: 400, 64: 560}, (5, "fixe"): {8: 75, 16: 150, 32: 330, 48: 430, 64: 580},
}


def valeur_base(r: Ram) -> float | None:
    if r.format == "serveur" or not r.type or not r.total:
        return None
    f = r.format or "portable"  # format inconnu : le moins cher des deux
    table = VALEURS.get((r.type, f))
    if not table:
        return None
    if r.total in table:
        return float(table[r.total])
    if r.nb > 1 and r.unite in table:
        return table[r.unite] * r.nb * 0.9
    bas = [c for c in table if c < r.total]
    return table[max(bas)] * r.total / max(bas) * 0.9 if bas else None


def ajuster(valeur: float, r: Ram) -> tuple[float, list[str]]:
    """Ajuste selon la fréquence et la gamme. Renvoie (valeur, détails lisibles)."""
    detail, facteur = [], 1.0
    def plus(f, texte):
        nonlocal facteur
        facteur *= f
        detail.append(f"{texte} {'+' if f > 1 else '−'}{abs(round((f - 1) * 100))} %")
    if r.type == 4 and r.mhz:
        if r.mhz <= 2400:
            plus(0.88, f"{r.mhz} MHz")
        elif r.mhz >= 3600:
            plus(1.12, f"{r.mhz} MHz")
    if r.type == 5 and r.mhz >= 6000:
        plus(1.05, f"{r.mhz} MHz")
    if r.rgb and r.format != "portable":
        plus(1.5 if r.type <= 4 else 1.1, "RGB")   # relevé du 22/12 : kits RGB affichés 1,5 fois le prix d'un kit ordinaire, kits gamer 1,3 fois
    elif r.gamer and r.format != "portable":
        if r.type <= 4:  # la DDR5 pour PC fixe est presque toujours gamer : déjà dans le prix de départ
            plus(1.3, "gamme gamer")
    if r.nb >= 4 and r.total <= 32:
        plus(0.85, f"{r.nb} petites barrettes")
    if r.ecc and r.format != "serveur":
        plus(0.75, "ECC")
    return round(valeur * facteur, 2), detail
