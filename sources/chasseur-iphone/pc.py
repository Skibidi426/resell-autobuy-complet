"""
PC portables : lire une annonce (modèle, processeur, RAM, disque, pannes) et estimer sa valeur.

Tout vient du texte (titre, modèle Vinted, description). Quand le processeur n'est pas écrit, sa
génération est déduite du modèle (ThinkPad T480 -> 8e génération, EliteBook 840 G3 -> 6e...).
Sans processeur ni modèle reconnu, le PC n'est pas estimé : pas d'alerte au hasard.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from analyse import annonce_achat, ARNAQUES, AUTRE_APPAREIL, BATTERIE_POURCENT, MARCHE_PAS, PANNES, PAS_TESTE, _c, _cherche, normaliser, service_reparation, telephone_bloque

# ---------------------------------------------------------------------------
# Ce qui n'est pas un PC portable à revendre
# ---------------------------------------------------------------------------

PAS_UN_PC = re.compile(
    r"^\W*(\d+\s*x?\s+)?(chargeurs?|adaptateur|alimentation|charger|power (supply|adapter)|netzteil|ladeger[äa]t|cargador|caricatore|caricabatterie|oplader|"
    r"batteries?|battery|akku|bater[ií]a|sacoche|housse|sac\b|pochette|coque|cover|case|sleeve|tasche|funda|custodia|"
    r"dalle|carte m[èe]re|motherboard|mainboard|scheda madre|barrettes?|ram\b|m[ée]moire|ssd|hdd|disque dur|hard disk|festplatte|disco duro|"
    r"docking|dock\b|station d'accueil|support|souris|mouse|webcam|ventilateur|charni[èe]res?|nappe|touches?\b|"
    r"placa (base|madre)|placas?\b|moederbord|pantalla (para|de)|teclado (para|de)|schermo per|tastiera per|toetsenbord|bildschirm f[üu]r|[ée]cran pour|clavier pour|"
    r"[ée]cran (?:complet|seul|lcd|led|de remplacement|de rechange|(?:d')?ordinateur|(?:de )?pc portable)|bloc [ée]cran|(?:display|screen|lcd) (?:assembly|for)|display f[üu]r|display per|imac|apple imac|monitor|moniteur|imprimante|imprimante 3d|elegoo|carte graphique|processeur|scheda video|grafikkarte|tarjeta gr[áa]fica|bo[iî]tier|"
    r"(je )?(cherche|recherche|ach[èe]te)|suche|busco|cerco|gezocht)\b", re.I)
PAS_UN_PC_TEXTE = _c(
    r"ordinateur (pour )?enfants?|\bv-?tech\b|\bclementoni\b|\blexibook\b|jouet|spielzeug|lerncomputer|juguete|giocattolo",
    r"\bfactice\b|\bdummy\b|\battrappe\b",
    r"windows\s*(95|98|2000|me|xp|vista)\b|vintage|r[ée]tro\b(?!\s*-?\s*[ée]clair)|de collection|da collezione|coleccionista|anno 19\d\d|pentium (ii|iii|4|m)\b|\b486\b",
    r"(extra[íi]d[oa]|r[ée]cup[ée]r[ée]e?|extracted|taken|provenant|ausgebaut|estratt[oa]) (de |d'|du |from |aus |da )(un |une |a |einem )?(pc|msi|asus|hp|dell|lenovo|acer|laptop|port[áa]til)",
    r"\bandroid\b[^.;\n]{0,30}netbook|netbook[^.;\n]{0,30}\bandroid\b",
)
# À ne chercher que dans le titre : dans une description, ces mots parlent souvent d'autre chose
PAS_UN_PC_TITRE = _c(
    r"[ée]cran portable|portable monitor|tragbarer monitor|creaci[óo]n de p[áa]gina|site web|\bformation\b",
    r"\blot (de )?\d|\bkonvolut\b|\blotto (di )?\d|\blote (de )?\d|\bjob lot\b",
)
FIXE = re.compile(r"\b(pc fixe|pc fisso|fisso|desktop|sobremesa|torre|tower|tour|unit[ée] centrale|all.in.one|tout.en.un|mini.?pc|mac mini|optiplex|"
                  r"pro\s?desk|elite\s?desk|think\s?centre|esprimo|sff|micro pc|usff|think\s?station|torre)\b", re.I)
CHROMEBOOK = re.compile(r"chrome\s?book|chrome\s?os", re.I)
TABLETTE = re.compile(r"\b(ipad|galaxy tab|tablette android|fire hd)\b", re.I)

# ---------------------------------------------------------------------------
# Processeur
# ---------------------------------------------------------------------------

RE_INTEL = re.compile(r"\b(?:core\s*)?i\s?([3579])\s*(?:cpu|processor|processeur|vpro)?[\s\-_:@]*(\d{4,5}|\d{3}(?=u?m\b))(?!\s?(?:go|gb|g|tb|to|mhz|hz)\b)\s?([a-z]{0,2}\d?)\b")
RE_INTEL_GAMME = re.compile(r"\b(?:core\s*)?i\s?-?([3579])\b(?!\s*(?:go|gb|cm|pouces|inch|zoll|h\b))")
RE_GEN = re.compile(r"\b(\d{1,2})\s*(?:[eèª°º.]|[èe]me|th|rd|nd|st|a|de|ta|va|ma)?\s*-?\s*(?:g[ée]n(?:[ée]rations?|eration|eraci[óo]n|erazione|eratie)?)\b")
RE_GEN_COURTE = re.compile(r"\bi[3579]\s?-?\s?(\d{1,2})\s?(?:th|[èe]me|e|º|ª)\b")
RE_ULTRA = re.compile(r"core\s*ultra|\bultra\s*[579]\b")
RE_RYZEN = re.compile(r"\bryzen\s*(?:™\s*)?([3579])?\s*(?:pro\s*)?-?\s*(\d{4})?")
RE_N100 = re.compile(r"\bn(?:95|97|100|150|200|305|355)\b")
RE_BAS = re.compile(r"\bhp stream|\bstream 1[134]\b|\bcloudbook|\bceleron|\bpentium|\batom\b|\bathlon|\bsempron|\bturion|core\s?(?:2|duo)|dual.?core|\bn\d{4}\b|\bj\d{4}\b|\bz\d{4}\b|"
                    r"\bamd\s*(?:a[4-9]|a1[02]|e[12]?|c)\s*-?\s*\d|\ba(?:4|6|8|9|10|12)[\s-]\d{4}|\be[12]-\d{4}")
RE_COREM = re.compile(r"\bcore\s*m[357]?\b|\bm[357]-?\s?\d[yY]\d\d")
RE_ARM = re.compile(r"snapdragon|\barm\b|qualcomm|surface (?:rt|pro x)|windows rt")

RE_MAC = re.compile(r"mac\s?book|\bmac\s?mini\b|\bmac\s+(air|pro)\b")
RE_APPLE_M = re.compile(r"\bm\s?([1-5])\b(?!\.)")
RE_ANNEE = re.compile(r"\b(20[01]\d|202[0-6])\b")
# Référence Apple au dos -> année la plus ancienne possible
A_MAC = {"a1369": 2010, "a1370": 2010, "a1465": 2012, "a1466": 2012, "a1278": 2009, "a1286": 2009, "a1425": 2012, "a1398": 2012,
         "a1502": 2013, "a1534": 2015, "a1706": 2016, "a1707": 2016, "a1708": 2016, "a1932": 2018, "a1989": 2018, "a1990": 2018,
         "a2159": 2019, "a2141": 2019, "a2179": 2020, "a2251": 2020, "a2289": 2020}
A_MAC_FIN = {"a1369": 2011, "a1370": 2011, "a1465": 2015, "a1466": 2017, "a1278": 2012, "a1286": 2012, "a1425": 2013, "a1398": 2015,
             "a1502": 2015, "a1534": 2017, "a1706": 2017, "a1707": 2017, "a1708": 2017, "a1932": 2019, "a1989": 2019, "a1990": 2019}
RE_MAC_12 = re.compile(r"mac\s?book\s*(?:air |pro )?12\b(?![.,]\d)|\ba1534\b|\b12\s*(?:\"|''|”|pouces|zoll|inch|pollici|pulgadas)")  # vendu de 2015 à 2017 seulement
A_MAC_M = {"a2337": 1, "a2338": 1, "a2681": 2, "a2941": 2, "a2442": 1, "a2485": 1}

# Génération Intel déduite du modèle : (motif, fonction ou nombre)
HP_G = {1: 4, 2: 5, 3: 6, 4: 7, 5: 8, 6: 8, 7: 10, 8: 11, 9: 12, 10: 13, 11: 14}
TP_DIZAINE = {2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 7, 8: 8, 9: 8}  # T4[x]0 / X2[x]0
TP_GEN = {1: 10, 2: 11, 3: 12, 4: 13, 5: 14}                    # T14/X13/L14/E14 Gen n
SURFACE_PRO = {3: 4, 4: 6, 5: 7, 6: 8, 7: 10, 8: 11, 9: 12}
SURFACE_LAPTOP = {1: 7, 2: 8, 3: 10, 4: 11, 5: 12}


def _nb(x, defaut=None):
    try:
        return int(x)
    except (TypeError, ValueError):
        return defaut


def generation_du_modele(t: str) -> int | str | None:
    """La génération Intel d'après le nom du modèle, ou « ryzen » / « bas » (None si on ne sait pas)."""
    if re.search(r"\b(?:pro\s?book|elite\s?book)\s*(?:x360\s*)?(?:4[45]5|6[3-5]5|7[2-5]5|8[2-6]5)\b", t):  # chez HP, un modèle qui finit par 5 est un AMD
        return "ryzen"
    if (m := re.search(r"\bpav[ei]l+ion\s*(g|dv|dm)-?\s?([1-9])", t)):  # Pavilion g6, dv7, dm4 : 2010-2013, pas une 8e génération
        return 3 if m.group(1) == "g" else 2
    if (m := re.search(r"\b(?:elite\s?book|pro\s?book|zbook|hp)\b[^.;\n]{0,25}?\bg\s?(\d{1,2})\b", t)):
        n = _nb(m.group(1))
        if re.search(r"\bhp\s*2[45]\d\b", t):  # HP 250 G6 = 6e/7e génération, G7 = 8e...
            return {3: 4, 4: 5, 5: 6, 6: 7, 7: 8, 8: 10, 9: 12, 10: 13}.get(n)
        if re.search(r"\b10[1-4]0\b", t):  # EliteBook 1030 / 1040 : numérotation à part
            return {1: 5, 2: 7, 3: 8, 4: 8, 5: 8, 6: 8, 7: 10, 8: 11, 9: 12, 10: 13}.get(n)
        return HP_G.get(n)
    if (m := re.search(r"\b(?:elite\s?book)\s*(?:folio\s*)?(8[4-7]60|2[15]\d0|8[4-7]70|9470|2170)\w?\b", t)):
        return 3 if m.group(1)[2] == "7" else 2
    if (m := re.search(r"\bx1\s*(?:carbon|yoga)?[^.;\n]{0,12}?(?:gen(?:eration)?\.?\s*(\d{1,2})|(\d{1,2})\s*(?:th|e|[èe]me|st|nd|rd|\.)?\s*gen)", t)):
        n = _nb(m.group(1) or m.group(2))
        return {1: 3, 2: 4, 3: 5, 4: 6, 5: 7, 6: 8, 7: 8, 8: 10, 9: 11, 10: 12, 11: 13, 12: 14}.get(n)
    if (m := re.search(r"\b[tlxepy]1[3456]s?\b[^.;\n]{0,12}?gen(?:eration)?\.?\s*(\d)", t)):
        return TP_GEN.get(_nb(m.group(1)))
    if re.search(r"thinkpad\s*[tlxe]1[3456]s?\b", t):
        return 10
    if (m := re.search(r"\b[tl]\s?[45]([2-9])0[spi]?\b", t)) or (m := re.search(r"\bx\s?[23]([2-9])[015][se]?\b", t)) \
            or (m := re.search(r"\be\s?[45]([3-9])[015]\b(?<!e5\d\d0)", t) if "thinkpad" in t else None):
        return TP_DIZAINE.get(_nb(m.group(1)))
    if re.search(r"\blatitude\b[^.;\n]{0,12}?\b3310\b", t):  # exception : 8e génération malgré son numéro
        return 8
    if (m := re.search(r"\blatitude\b[^.;\n]{0,12}?\be?\s?([3567])(\d)(\d)0\b", t)):
        serie, milieu = m.group(2), _nb(m.group(3))
        if re.search(r"\blatitude\b[^.;\n]{0,12}?\be\s?[567]\d[2-7]0\b", t):
            return {2: 2, 3: 3, 4: 4, 5: 5, 7: 6}.get(milieu)
        if milieu in (4, 5, 7, 8, 9) and serie in "23459" and milieu >= 5:
            return {5: 5, 7: 6, 8: 7, 9: 8}[milieu]
        return {0: 8, 1: 10, 2: 11, 3: 12, 4: 13, 5: 14}.get(milieu)
    if (m := re.search(r"\bxps\s*(?:13|15)?\s*-?\s*9([3-5])(\d)0\b", t)):
        return {4: 5, 5: 6, 6: 7, 7: 8, 8: 8, 9: 10, 0: 10, 1: 11, 2: 12}.get(_nb(m.group(2)))
    if (m := re.search(r"\bsurface\s*pro\s*([3-9])\b", t)):
        return SURFACE_PRO.get(_nb(m.group(1)))
    if (m := re.search(r"\bsurface\s*laptop\s*([1-5])\b", t)):
        return SURFACE_LAPTOP.get(_nb(m.group(1)))
    # Codes Acer (A515-51G) et Asus (X512JA) : la génération est dans la référence
    if (m := re.search(r"\ba[1357]1[1457]-([2-5])(\d)[a-z]{0,2}\b", t)):
        if m.group(1) == "5":
            return {0: 7, 1: 7, 2: 8, 3: 8, 4: 10, 5: 10, 6: 11, 7: 12, 8: 13}.get(_nb(m.group(2)))
        return {"4": "ryzen", "3": "bas", "2": "bas"}[m.group(1)]
    if re.search(r"asus|vivobook|zenbook", t):
        if re.search(r"\b[elx](?:200|205|402|403|406|410|510)[a-z]{0,2}\b", t):
            return "bas"
        if (m := re.search(r"\b(?:ux|x|k|f|r|s|m|e|p|n)\d{4}([a-z])[a-z]?\b", t)):  # 4 chiffres : 2021 et après
            return {"e": 11, "z": 12, "v": 13, "d": "ryzen", "i": "ryzen", "q": "ryzen", "y": "ryzen"}.get(m.group(1))
        if re.search(r"\b(?:x|k|f|r|p|n|g|gl)(?:4[5-9]|5[15]|7[5-7])\dj[a-z]?\b", t) and not re.search(r"\bx5[15][25]j[ap]\b", t):
            return 4  # X550JK, N551J, R510J : 2014-2015 (à ne pas confondre avec X512JA, 10e génération)
        if (m := re.search(r"\b(?:ux|x|k|f|r|s|m|e|p|n)\d{3}([a-z])[a-z]?\b", t)):
            return {"c": 3, "v": 3, "l": 4, "u": 6, "f": 8, "j": 10, "e": 11, "d": "ryzen", "i": "ryzen",
                    "m": "bas", "n": "bas", "s": "bas"}.get(m.group(1))
        if (m := re.search(r"\b[xkna]\d{2}([a-z])[a-z]?\b", t)):  # K53S, X55V : 2011-2013
            return {"s": 2, "e": 2, "h": 2, "v": 3, "c": 3, "l": 4, "u": "bas", "b": "bas", "t": "bas"}.get(m.group(1))
    return None


@dataclass
class Specs:
    nom: str = ""
    classe: str = ""              # intel8, ryzen5, bas, n100, corem, mac_m1, mac2017... ("" = inconnu)
    cpu: str = ""                 # « i5-8250U », « Ryzen 5 3500U », « M1 »
    gamme: int = 5                # i3 / i5 / i7
    gen: int | None = None
    ram: int | None = None
    stockage: int | None = None
    disque: str = ""              # SSD, HDD, eMMC
    taille: float | None = None
    gpu: str = ""
    mac: bool = False
    chromebook: bool = False
    deduit: bool = False          # génération déduite du modèle, pas écrite
    fixe: bool = False            # PC fixe, mini PC
    serie: str = ""               # série gamer : tuf, legion, rog...
    douteuse: bool = False        # série ou modèle donné seulement par le champ « modèle » de Vinted : à vérifier sur les photos
    prisee: bool = False          # référence recherchée : série gamer, RTX, XPS, X1 Carbon, MacBook M1...

    @property
    def jeu(self) -> str:
        """La carte graphique, si elle décide du prix (« rtx 3060 »), sinon ""."""
        g = self.gpu.lower()
        return g if g in (GPU_FIXE if self.fixe else GPU_PORTABLE) else ""

    @property
    def classe_prix(self) -> str:
        """Le groupe de PC comparables, pour apprendre les prix."""
        if self.fixe:
            return f"fixe {self.classe} {self.jeu}".strip() if self.classe else ""
        if self.jeu:
            return f"jeu {self.jeu}"
        # vieille carte (GTX 780M, 860M...) ou vieux processeur : le nom de la série ne vaut plus rien
        if self.serie and not self.gpu and (self.gen or 99) >= 8 and not self.classe.startswith("mac"):
            return f"serie {self.serie}"
        return self.classe

    @property
    def windows11(self) -> bool:
        """Compatible officiellement avec Windows 11 (Intel 8e génération, Ryzen 2000 et plus récents)."""
        if self.mac or self.chromebook:
            return False
        return bool((self.classe.startswith("intel") and (self.gen or 0) >= 8) or self.classe in ("ultra", "n100", "arm")
                    or self.classe.startswith("ryzen"))

    def resume(self) -> str:
        cpu = self.cpu or (f"{self.gen}e gén. (déduite du modèle)" if self.gen else "processeur ?")
        disque = (f"{self.stockage} Go" if self.stockage and self.stockage < 1000 else f"{self.stockage // 1000} To") if self.stockage else "disque ?"
        return " · ".join(filter(None, [cpu, f"{self.ram} Go RAM" if self.ram else "RAM ?", f"{disque} {self.disque}".strip(),
                                        f'{self.taille:g}"' if self.taille else "", self.gpu]))


# Séries qui se revendent vite. Valeur prudente quand l'annonce ne dit pas la carte graphique
# (relevé Vinted du 21/12/2026 : TUF médiane 569 € sur 101 annonces, Legion 690 € sur 90...).
SERIES = {"tuf": 360, "zephyrus": 480, "rog": 400, "strix": 400, "legion": 420, "loq": 520, "ideapad gaming": 340, "omen": 260, "victus": 400,
          "nitro": 290, "predator": 380, "helios": 380, "katana": 500, "cyborg": 520, "stealth": 380, "raider": 600, "vector": 700, "gf63": 320,
          "alienware": 380, "razer blade": 550, "aorus": 450, "g15": 400}
RE_SERIE = re.compile(r"\b(ideapad gaming|razer blade|zephyrus|tuf|strix|rog|legion|loq|omen|victus|nitro|predator|helios|katana|cyborg|stealth|raider|"
                      r"vector|gf63|alienware|aorus|g15)\b")
RE_PRISE = re.compile(r"\b(xps|thinkpad\s*x1|x1\s*(?:carbon|nano|extreme)|zenbook|surface laptop|framework|steam deck|rog ally|legion go)\b")

# Portable gamer (i5 / Ryzen 5, 16 Go, 512 Go) selon sa carte : prix demandé médian sur Vinted, moins ~20 %
GPU_PORTABLE = {"gtx 950m": 130, "gtx 960m": 165, "gtx 965m": 170, "gtx 970m": 200, "gtx 1050": 230, "gtx 1050 ti": 235, "gtx 1060": 290, "gtx 1070": 300,
                "gtx 1080": 380, "gtx 1650": 285, "gtx 1650 ti": 330, "gtx 1660": 340, "gtx 1660 ti": 370, "rtx 2050": 380, "rtx 2060": 410, "rtx 2070": 470,
                "rtx 2080": 540, "rtx 3050": 430, "rtx 3050 ti": 445, "rtx 3060": 560, "rtx 3070": 600, "rtx 3070 ti": 680, "rtx 3080": 850,
                "rtx 4050": 600, "rtx 4060": 730, "rtx 4070": 900, "rtx 4080": 1300, "rtx 4090": 1700, "rtx 5050": 650, "rtx 5060": 850,
                "rtx 5070": 1250, "rtx 5070 ti": 1500, "rtx 5080": 1900, "rtx 5090": 2600}
# Carte seule d'occasion (pour les PC fixes) : prix demandé médian, moins ~15 %
GPU_FIXE = {"gtx 750 ti": 25, "gtx 960": 38, "gtx 970": 40, "gtx 980": 55, "gtx 980 ti": 70, "gtx 1050": 38, "gtx 1050 ti": 50, "gtx 1060": 62, "gtx 1070": 95,
            "gtx 1070 ti": 100, "gtx 1080": 110, "gtx 1080 ti": 145, "gtx 1650": 68, "gtx 1650 super": 72, "gtx 1660": 95, "gtx 1660 super": 118, "gtx 1660 ti": 120,
            "rtx 2060": 180, "rtx 2060 super": 195, "rtx 2070": 205, "rtx 2070 super": 225, "rtx 2080": 240, "rtx 2080 super": 255, "rtx 2080 ti": 290,
            "rtx 3050": 180, "rtx 3060": 300, "rtx 3060 ti": 295, "rtx 3070": 315, "rtx 3070 ti": 335, "rtx 3080": 470, "rtx 3080 ti": 540, "rtx 3090": 700,
            "rtx 4060": 330, "rtx 4060 ti": 380, "rtx 4070": 480, "rtx 4070 super": 560, "rtx 4070 ti": 620, "rtx 4080": 850, "rtx 4080 super": 900, "rtx 4090": 1700,
            "rtx 5050": 230, "rtx 5060": 420, "rtx 5060 ti": 530, "rtx 5070": 580, "rtx 5070 ti": 820, "rtx 5080": 1350, "rtx 5090": 2500,
            "rx 470": 45, "rx 480": 60, "rx 570": 50, "rx 580": 67, "rx 590": 78, "rx 5500 xt": 85, "rx 5600 xt": 140, "rx 5700": 170, "rx 5700 xt": 200,
            "rx 6400": 60, "rx 6500 xt": 75, "rx 6600": 210, "rx 6600 xt": 215, "rx 6650 xt": 230, "rx 6700 xt": 300, "rx 6750 xt": 320, "rx 6800": 430,
            "rx 6800 xt": 540, "rx 6900 xt": 580, "rx 7600": 230, "rx 7700 xt": 370, "rx 7800 xt": 460, "rx 7900 xt": 620, "rx 7900 xtx": 780, "rx 9060 xt": 560,
            "rx 9070": 720, "rx 9070 xt": 840}
# PC fixe sans carte graphique (i5, 8 Go, SSD 256)
VALEUR_FIXE = {"intel1": 20, "intel2": 30, "intel3": 40, "intel4": 55, "intel5": 60, "intel6": 80, "intel7": 90, "intel8": 125, "intel9": 140, "intel10": 160,
               "intel11": 175, "intel12": 235, "intel13": 280, "intel14": 310, "ultra": 380, "ryzen": 110, "ryzen1": 85, "ryzen2": 105, "ryzen3": 130, "ryzen4": 135,
               "ryzen5": 180, "ryzen7": 310, "ryzen8": 300, "ryzen9": 400, "bas": 25, "n100": 90,
               "mac_m1": 300, "mac_m2": 380, "mac_m4": 500, "mac_m5": 650}

RE_RAM = [re.compile(p) for p in (
    r"\b(\d{1,2})\s*(?:go|gb|g|giga)\s*(?:de\s+|di\s+)?(?:m[ée]moire\s*)?(?:ram|ddr|lpddr|m[ée]moire vive|arbeitsspeicher|werkgeheugen|memoria ram|di memoria ram|sdram)",
    r"\b(?:ram|m[ée]moire vive|arbeitsspeicher|werkgeheugen|mem[oó]ria ram|memory)\s*(?:de|di|von|van)?\s*[:=\-–]?\s*(\d{1,2})\s*(?:go|gb|g|giga)\b",
    r"\b(4|6|8|12|16|24|32|64)\s*(?:go|gb|g)?\s*[/|+]\s*(?:120|125|128|240|250|256|500|512|1000|1\s?t)",
    r"\b(4|6|8|12|16|24|32)\s*(?:go|gb)\b(?!\s*(?:ssd|hdd|emmc|de stockage|storage|vram))")]
TAILLES_DISQUE = r"(32|60|64|120|125|128|160|180|200|220|230|232|238|240|250|256|300|320|465|476|480|500|512|640|700|750|931|953|1000|1024)"
RE_DISQUE = re.compile(rf"\b(?:{TAILLES_DISQUE}\s*(?:go|gb|g|giga)|([12])\s*(?:to|tb|t|tera))\b")
RE_TAILLE = re.compile(r"\b(1[0-7](?:[.,]\d)?)\s*(?:\"|''|”|″|pouces?|po\b|inch|zoll|pollici|pulgadas|\-?zoll|\-?inch|p\b)")
RE_GPU = re.compile(r"\b(rtx|gtx|mx|quadro|rx)[\s\-™®]*([a-z]?\d{3,4})(m\b)?[\s\-]*(ti super|ti|super|xtx|xt)?\b")

MARQUES = ("lenovo", "hp", "dell", "asus", "acer", "apple", "msi", "toshiba", "dynabook", "fujitsu", "huawei", "honor", "samsung", "microsoft",
           "sony", "medion", "lg", "xiaomi", "packard bell", "razer", "gigabyte", "thomson")
RE_MODELE_PC = re.compile(
    r"\b(thinkpad\s+(?:x1\s*(?:carbon|yoga|nano|extreme)?|[a-z]{1,2}\s?\d{2,3}\w?)|thinkbook\s*\w+|ideapad\s*\w*\s?\d*|yoga\s*\w*\s?\d*|legion\s*\w*|"
    r"elite\s?book\s*(?:folio\s*)?(?:x360\s*)?\d*(?:[pwmsu]\b)?(?:\s*g\d{1,2})?|pro\s?book\s*\d*(?:[pbms]\b)?(?:\s*g\d{1,2})?|zbook\s*\w*|hp\s*2[45]\d(?:\s*g\d{1,2})?|pavilion\s*\w*|envy\s*\w*|omen\s*\w*|spectre\s*\w*|victus\s*\w*|stream\s+\d+|"
    r"latitude\s*e?\s?\d{4}|precision\s*\w?\d{4}|inspiron\s*\w*|vostro\s*\w*|xps\s*\d*|"
    r"vivobook\s*\w*|zenbook\s*\w*|tuf\s*\w*|rog\s*\w*|expertbook\s*\w*|aspire\s*\w*(?:-\w+)?|swift\s*\w*|nitro\s*\w*|travelmate\s*\w*|"
    r"surface\s*(?:pro|laptop|book|go)\s*\d?|matebook\s*\w*(?:\s*1\d)?|galaxy book\s*\w*|lifebook\s*\w*|portege\s*\w*|satellite\s*\w*|tecra\s*\w*|mac\s?book\s*(?:air|pro|neo)?)", re.I)


def lire_specs(titre: str, modele_vinted: str = "", description: str = "", fixe: bool = False) -> Specs:
    t = AUTRE_APPAREIL.sub(" ", normaliser(f"{titre}\n{modele_vinted}\n{description}"))
    tete = normaliser(f"{titre} \n {modele_vinted}")
    s = Specs()
    s.mac = bool(RE_MAC.search(tete)) or (bool(RE_MAC.search(t)) and "apple" in tete)
    s.chromebook = bool(CHROMEBOOK.search(t)) and not s.mac

    # -- nom
    m = RE_MODELE_PC.search(tete) or RE_MODELE_PC.search(t)
    marque = next((x for x in MARQUES if re.search(rf"\b{x}\b", t)), "")
    joli = re.sub(r"\s+", " ", m.group(1)).strip() if m else ""
    joli = " ".join(w.upper() if any(c.isdigit() for c in w) or w in ("hp", "xps", "rog", "tuf", "x1") else w.capitalize() for w in joli.split())
    s.nom = (joli if marque and joli.lower().startswith(marque) else f"{marque.upper() if len(marque) <= 3 else marque.title()} {joli}".strip()) or "PC portable"

    # -- processeur
    if s.mac:
        s.nom = "Mac mini" if re.search(r"mac\s?mini", tete) else "MacBook " + next((g.title() for source in (normaliser(titre), tete)
                                                                                          for g in ("air", "pro") if re.search(rf"\b{g}\b", source)), "").strip()
        puce = RE_APPLE_M.search(t)
        ref = re.search(r"\ba\d{4}\b", t)
        annees = [int(a) for a in RE_ANNEE.findall(normaliser(titre))] or [int(a) for a in RE_ANNEE.findall(tete)]
        if not annees:  # dans la description : « acheté en 2021 » peut tromper, on prend la plus ancienne
            annees = [int(a) for a in RE_ANNEE.findall(t)]
        vieux = bool(re.search(r"core\s*m|\bintel\b|\bi[357]\b|\b12\s*(?:\"|''|pouces|zoll|inch)", t)) or (
            (m := RE_ANNEE.search(normaliser(modele_vinted))) and int(m.group(1)) < 2020 and puce and int(puce.group(1)) > 2)
        ref_mac = ref.group(0) if ref and ref.group(0) in A_MAC else "a1534" if RE_MAC_12.search(t) else ""
        if ref_mac:  # la référence sous le Mac est plus fiable que l'année choisie dans le formulaire de Vinted
            vieux = True
            annees = [a for a in annees if A_MAC[ref_mac] <= a <= A_MAC_FIN.get(ref_mac, A_MAC[ref_mac])] or [A_MAC[ref_mac]]
            if ref_mac == "a1534":
                s.nom = 'MacBook 12"'
        if ref and ref.group(0) in A_MAC_M:
            s.classe, s.cpu = f"mac_m{A_MAC_M[ref.group(0)]}", f"M{A_MAC_M[ref.group(0)]}"
        elif puce and not vieux:
            s.classe, s.cpu = f"mac_m{puce.group(1)}", f"M{puce.group(1)}"
        elif re.search(r"mac\s?book\s*neo", tete):
            s.classe, s.nom = "mac_neo", "MacBook Neo"
        else:
            a = min(annees) if annees else A_MAC.get(ref.group(0)) if ref else None
            # depuis 2021, l'année donne la puce (la plus ancienne possible)
            puce_annee = ({2022: 2, 2023: 2, 2024: 3, 2025: 4, 2026: 5} if "Air" in s.nom else {2021: 1, 2022: 2, 2023: 2, 2024: 4, 2025: 5}).get(a)
            if puce_annee and "Mac mini" not in s.nom:
                s.classe, s.cpu, s.deduit = f"mac_m{puce_annee}", f"M{puce_annee}", True
            elif a and a <= 2020:
                s.classe, s.gen, s.cpu = f"mac{a}", a, "Intel"
                s.nom = f"{s.nom} {a}".replace("  ", " ")
        if s.classe.startswith("mac_m"):
            s.nom += f" {s.cpu}"
    else:
        _processeur(t, tete, s)

    # -- mémoire, disque, taille, carte graphique
    for motif in RE_RAM:
        valeurs = [_nb(m.group(1)) for m in motif.finditer(t)
                   if not (int(m.group(1)) <= 12 and not re.search(r"\bram\b", m.group(0))  # « RTX 3060 6 Go » : mémoire de la carte
                           and re.search(r"(?:gtx|rtx|\brx|geforce|radeon|grafik|graphique|gr[áa]fica|nvidia|vram|\bmx\s?\d)[^.;,|/+\n]{0,28}$", t[max(0, m.start() - 40):m.start()]))
                   and not re.match(r"[^.;,\n]{0,8}?(?:vram|gddr|d[ée]di|video|vid[ée]o)", t[m.end():m.end() + 24])]
        valeurs = [v for v in valeurs if v in (2, 3, 4, 6, 8, 12, 16, 20, 24, 32, 40, 48, 64)]
        if valeurs:
            s.ram = valeurs[0]
            break
    disques = []
    for m in RE_DISQUE.finditer(t):
        autour = t[max(0, m.start() - 18):m.end() + 14]
        if re.search(r"cl[ée] usb|carte (micro)?\s?sd|externe", autour):
            continue
        go = _nb(m.group(1)) or _nb(m.group(2), 0) * 1000
        disques.append((bool(re.search(r"ssd|nvme|\bm\.?2\b", autour)), go, autour))
    if disques:
        ssd, go, autour = max(disques, key=lambda d: (d[0], d[1] if d[0] else 0))
        s.stockage = {238: 256, 232: 240, 230: 240, 476: 512, 465: 500, 931: 1000, 953: 1000, 1024: 1000, 125: 128}.get(go, go)
        s.disque = "SSD" if ssd else "eMMC" if "emmc" in autour or go in (32, 64) else "HDD" if re.search(r"hdd|disque dur|hard|festplatte|disco", autour) else ""
    if s.stockage and s.stockage == s.ram and s.stockage <= 64 and s.disque != "eMMC":  # « 32 Go RAM | SSD » : les 32 Go sont la RAM, pas le disque
        s.stockage = None
    if not s.disque:
        s.disque = "SSD" if re.search(r"\bssd\b|\bnvme\b", t) else "HDD" if re.search(r"\bhdd\b", t) else ""
    if s.mac and not s.disque:
        s.disque = "SSD"
    if (m := RE_TAILLE.search(t)):
        s.taille = float(m.group(1).replace(",", "."))
    if s.nom.lower() in ("pc portable", *MARQUES) and (g := RE_SERIE.search(tete)):
        s.nom = f"{'' if s.nom == 'PC portable' else s.nom + ' '}{g.group(1).upper() if len(g.group(1)) <= 4 else g.group(1).title()}"
    s.fixe = fixe or bool(FIXE.search(normaliser(titre)))
    if not SANS_CARTE.search(t) and not re.search(r"no gpu|without (?:gpu|graphics)|ohne (?:grafikkarte|gpu)|sin (?:tarjeta )?gr[áa]fica|senza (?:scheda video|gpu)", t):
        if (m := RE_GPU.search(tete) or RE_GPU.search(t)):
            s.gpu = f"{m.group(1).upper()} {m.group(2).upper()}{'M' if m.group(3) else ''}{' ' + m.group(4).title().replace('Xt', 'XT').replace('XTx', 'XTX') if m.group(4) else ''}"
    if s.fixe and s.nom == "PC portable":
        s.nom = "PC fixe"
    serie = RE_SERIE.search(tete)
    s.serie = serie.group(1) if serie and not s.mac else ""
    titre_seul = normaliser(titre)
    if s.serie and s.serie not in titre_seul and RE_MODELE_PC.search(titre_seul) and not RE_SERIE.search(normaliser(f"{titre}\n{description}")):
        s.serie = ""  # « Dell Latitude 3590 » coché « Alienware m17 » par son vendeur : le modèle écrit dans le titre gagne
    s.douteuse = bool(s.serie and not RE_SERIE.search(normaliser(f"{titre}\n{description}")) and not s.jeu)
    if s.deduit and not s.mac and not s.serie and generation_du_modele(tete) and not generation_du_modele(normaliser(f"{titre}\n{description}")):
        s.douteuse = True  # « Dell Laptop » classé Latitude 7340 (2023) par son vendeur : c'était un E7270 de 2016
    ecrit = normaliser(f"{titre}\n{description}")
    if s.mac and s.deduit and not RE_ANNEE.search(ecrit) and not RE_APPLE_M.search(ecrit):
        s.douteuse = True  # « Macbook pro » à 90 € classé « MacBook Pro 2024 » : c'était un modèle de 2007
    s.prisee = bool(s.serie or RE_PRISE.search(tete) or s.gpu.startswith("RTX") or s.classe.startswith("mac_m"))
    return s


def _processeur(t: str, tete: str, s: Specs):
    for texte in (tete, t):  # le titre d'abord
        if RE_ULTRA.search(texte):
            s.classe, s.cpu, s.gen = "ultra", "Core Ultra", 15
            return
        for m in RE_INTEL.finditer(texte):
            n = m.group(2)
            gen = _nb(n[:2]) if len(n) == 5 or (len(n) == 4 and n[0] == "1") else 1 if len(n) == 3 else _nb(n[0])
            if gen and 1 <= gen <= 14:
                s.gamme, s.gen, s.classe = _nb(m.group(1)), gen, f"intel{gen}"
                s.cpu = f"i{m.group(1)}-{n}{m.group(3).upper()}"
                return
        if (m := RE_RYZEN.search(texte)):
            serie = _nb((m.group(2) or "")[:1])
            s.gamme = _nb(m.group(1), 5)
            s.gen = serie
            s.classe = f"ryzen{serie}" if serie else "ryzen"
            s.cpu = " ".join(filter(None, ["Ryzen", m.group(1), m.group(2)]))
            return
    gamme = RE_INTEL_GAMME.search(tete) or RE_INTEL_GAMME.search(t)
    if RE_N100.search(t) and not gamme:
        s.classe, s.cpu = "n100", RE_N100.search(t).group(0).upper()
        return
    if RE_COREM.search(t) and not gamme:
        s.classe, s.cpu = "corem", "Core M"
        return
    if RE_BAS.search(t) and not gamme:
        s.classe, s.cpu = "bas", RE_BAS.search(t).group(0).strip().title()
        return
    if RE_ARM.search(t) and not gamme:
        s.classe, s.cpu = "arm", "Snapdragon"
        return
    if gamme:
        s.gamme = _nb(gamme.group(1))
    ecrite = next((g for motif in (RE_GEN_COURTE, RE_GEN) for m in motif.finditer(t)
                   if (g := _nb(m.group(1))) and 1 <= g <= 14), None) if gamme else None
    du_modele = generation_du_modele(tete) or generation_du_modele(t)
    if du_modele in ("ryzen", "bas"):
        s.classe, s.deduit = du_modele, True
        return
    # les deux se suivent (Latitude 5580 : 6e ou 7e) : on garde la plus ancienne ; sinon le modèle décide
    s.gen = min(ecrite, du_modele) if ecrite and du_modele and abs(ecrite - du_modele) <= 1 else du_modele or ecrite
    if s.gen:
        s.classe, s.deduit = f"intel{s.gen}", True
        s.cpu = f"i{s.gamme} {s.gen}e gén." if gamme else ""
        if s.gen >= 7 and s.deduit and re.search(r"(?<!lp)\bddr3\b", t):  # la DDR3 classique s'arrête à la 5e/6e génération
            s.gen, s.classe = 5, "intel5"
            s.cpu = f"i{s.gamme} (ancien, DDR3)" if gamme else "ancien (DDR3)"
    elif gamme:
        s.cpu = f"i{s.gamme} (génération ?)"


# ---------------------------------------------------------------------------
# Pannes et risques
# ---------------------------------------------------------------------------

# « Vendue sans RTX 3080 », « carte graphique non incluse »
SANS_CARTE = re.compile(
    r"\b(?:sans|without|ohne|sin|senza) (?:(?:la|le|sa|une?|ma|the|die) )?(?:cartes? graphiques?|cg\b|gpu\b|(?:nvidia |amd |geforce |radeon |carte )*(?:rtx|gtx|rx) ?\d)"
    r"|(?:cartes? graphiques?|\bgpu|\b(?:rtx|gtx|rx) ?\d{3,4}\w*(?: ?(?:ti|super|xt))?) (?:est |a [ée]t[ée] )?(?:non (?:inclu|fourni|comprise)|pas (?:inclu|fourni|comprise)|retir[ée]e|enlev[ée]e|vendue? (?:[àa] part|s[ée]par[ée]ment)|not included)"
)

# clé -> (libellé, coût par défaut en €, pièces d'occasion ou compatibles)
COUTS_PC = {"ecran": ("Écran", 55), "ecran_mac": ("Écran de MacBook", 180), "ecran_mac_m": ("Écran de MacBook récent", 350), "batterie": ("Batterie", 30), "clavier": ("Clavier / touches", 30),
            "charniere": ("Charnière", 30), "chargeur": ("Chargeur manquant", 16), "ssd": ("Disque à remettre", 35),
            "ram": ("RAM à remettre", 43), "touchpad": ("Pavé tactile", 25), "ventilateur": ("Ventilateur", 20), "alim": ("Alimentation", 40), "wifi": ("Carte Wi-Fi", 15)}
SANS = r"(?:sans|pas de|no|without|ohne|kein(?:e|en)?|sin|senza|zonder|geen|manque|il manque)\s+(?:le |la |l'|son |sa |les |any |a |the |un |une |el |il )?"
HS = r"(?:\bhs\b|cass|bris|fissur|d[ée]fect|ab[îi]m|ne (?:marche|fonctionne|va)|marche (?:pas|plus)|fonctionne (?:pas|plus)|broken|not work|doesn'?t work|damaged|defekt|kaputt|gebrochen|rot[oa]\b|rott[oa]\b|no funciona|non funziona|kapot|werkt niet)"
PANNES_PC = [
    ("chargeur", _c(SANS + r"(?:chargeur|c[âa]ble d'alimentation|alimentation|charger|power (?:supply|adapter|cable)|netzteil|ladeger[äa]t|ladekabel|cargador|caricabatterie|caricatore|alimentatore|oplader|lader)\b",
                    r"(?:chargeur|charger|netzteil|ladeger[äa]t|cargador|caricatore|oplader)[^.,;!\n]{0,12}?(?:non (?:inclus|fourni|compris|incluso)|pas (?:inclus|fourni|compris)|manquant|not included|nicht (?:dabei|enthalten)|no incluido|niet (?:inbegrepen|bij))")),
    ("ssd", _c(SANS + r"(?:disque(?: dur)?|ssd|hdd|stockage|hard ?(?:drive|disk)|disk|storage|festplatte|disco(?: duro)?|harde schijf|opslag)\b",
               r"(?:disque(?: dur)?|ssd|hdd|hard ?(?:drive|disk)|festplatte|disco(?: duro)?)[^.,;!\n]{0,12}?(?:retir|manquant|enlev|absent|\bhs\b|\bmort\b|d[ée]fect|removed|missing|ausgebaut|fehlt|defekt|quitado|mancante)")),
    ("ram", _c(SANS + r"(?:ram|m[ée]moire vive|barrettes?|memory|arbeitsspeicher|memoria)\b", r"\bram\s+(?:retir|manquant|enlev|removed|missing|fehlt)")),
    ("batterie", _c(rf"(?:batterie|battery|akku|bater[ií]a|batteria|batterij|accu)[^.,;!\n]{{0,25}}?(?:{HS}|\bmorte?\b|faible|us[ée]e|[àa] (?:changer|remplacer|pr[ée]voir)|dead|weak|bad\b|schwach|schlecht|agotad|cambiar|esaust|da (?:cambiare|sostituire)|slecht|ne tient|ne (?:se )?charge (?:plus|pas)|tient plus longtemps la charge|doesn'?t hold|h[äa]lt nicht|no (?:dura|aguanta)|non tiene|\bva (?:un p\w+ )?(?:mal|male|fatal)\b|marche mal)",
                    r"ne tient (?:pas|plus) (?:la )?charge|(?:fonctionne|marche|works?|l[äa]uft|funktioniert|funciona|funziona|werkt)[^.,;!\n]{0,20}?(?:que |uniquement |seulement |only |nur |solo |alleen )[^.,;!\n]{0,28}?(?:branch|secteur|plugged|charger|netz|strom|enchufad|cargador|collegat|corrente|stroom|oplader)",
                    r"(?:batterie|battery|akku|bater[ií]a|batteria|batterij|accu)[^.,;!\n]{0,20}?(?:loopt snel leeg|snel leeg|se d[ée]charge (?:vite|rapidement)|drains|schnell leer|se descarga r[áa]pido|si scarica (?:subito|velocemente|in fretta))|(?:changer|remplacer|vervangen van|replace|wechsel[nt]?|cambiar|cambiare|sostituire) (?:de |la |the |den |der )?(?:batterie|battery|akku|bater[ií]a|batteria|batterij)",
                    r"\b(?:tient|dure|tenir)\b[^.,;!\n]{0,15}?\b(?:[1-5]?\d) ?min(?:utes?)?\b(?! (?:pour|de charge))|\b(?:[1-5]?\d) ?min(?:utes?)? d'autonomie",
                    r"\bsans batterie|no battery\b|ohne akku|sin bater[ií]a|senza batteria|zonder (?:batterij|accu)")),
    ("clavier", _c(rf"(?:clavier|touches?|keyboard|keys?|tastatur|tasten?|teclado|teclas?|tastiera|tast[oi]|toetsenbord|toetsen?)\b[^.,;!\n]{{0,30}}?(?:{HS}|manqu|absent|missing|fehl|falta|manca|ontbre)",
                   r"(?:manque|il manque|missing|fehl(?:t|en)|faltan?|manca(?:no)?|ontbre\w+)\s+(?:\w+\s+){0,2}(?:touches?|keys?|tasten?|teclas?|tast[oi]|toets\w*)")),
    ("charniere", _c(rf"(?:charni[èe]res?|hinges?|scharniere?|bisagras?|cernier[ae])[^.,;!\n]{{0,30}}?(?:{HS}|crack|loose|\bjeu\b|fragil|locker|los\b|suelt)",
                     rf"(?:cass|bris|broken|gebrochen|rot[oa]|rott[oa])\w*[^.,;!\n]{{0,15}}?(?:charni[èe]re|hinge|scharnier|bisagra|cerniera)")),
    ("wifi", _c(rf"(?:wi-?fi|carte r[ée]seau|tarjeta de red|network (?:card|adapter)|wlan|scheda di rete|netzwerkkarte)[^.;!\n]{{0,40}}?(?:{HS}|\berror\b|erreur|\bfehler|\bfall[ao]\b|errore|probl[èe]m)")),
    ("touchpad", _c(rf"(?:touch\s?pad|track\s?pad|pav[ée] tactile)[^.,;!\n]{{0,20}}?{HS}")),
    ("ventilateur", _c(rf"(?:ventilateur|ventilo|\bfan\b|l[üu]fter|ventilador|ventola)[^.,;!\n]{{0,20}}?(?:{HS}|bruyant|noisy|laut)")),
]
ALIM_FIXE = _c(SANS + r"(?:alimentation|alim|power supply|psu|netzteil|fuente|alimentatore|voeding)\b", r"(?:alimentation|alim|psu|netzteil|fuente|alimentatore)[^.,;!\n]{0,15}?(?:\bhs\b|d[ée]fect|mort|dead|defekt)")
MOTIFS_ECRAN = [m for cle, _, motifs, _ in PANNES if cle == "ecran" for m in motifs] + _c(
    r"(?:cracked|broken|damaged)\s+(?:lcd|screen|display|panel)|(?:display|bildschirm|screen|schermo|pantalla|scherm)[^.,;!\n]{0,20}?(?:kaputt|defekt|gesprungen|broken|cracked|rott[oa]|rot[oa]\b|kapot|lines?\b|streifen|strich)",
    r"t[âa]ches?[^.,;!\n]{0,10}? sur (?:la |une partie de la )?dalle|[ée]cran[^.,;!\n]{0,20}?(?:\bhs\b|d[ée]f(?:ect|aut)|ne s'allume)|d[ée]faut[^.,;!\n]{0,12}?[ée]cran|pantalla[^.,;!\n]{0,20}?(?:est[áa] rota|no (?:se )?enciende)")

_OTE = r"(?:est |a [ée]t[ée] |bien |was |wurde |[èe] stata |is )?(?:retir|supprim|enlev|effac|d[ée]sactiv|remov|cleared|rimoss|eliminad|quitad|entfernt|gel[öo]scht|verwijderd)"  # mot de passe déjà ôté
RISQUES_PC = [
    ("Pièces manquantes (carte mère)", _c(r"\b(?:sans|manque|senza|ohne|without|missing|sin|zonder)\s+(?:(?:la|the|le|une?)\s)?(?:carte m[èe]re|scheda madre|mainboard|motherboard|logic ?board|placa (?:base|madre)|moederbord)\b")),
    ("Ne s'allume pas", _c(r"\bveut (?:pas|plus) (?:s'allumer|d[ée]marrer)|\brefuse de (?:s'allumer|d[ée]marrer)|\b(?:plus|pas|aucun) (?:aucun )?signe de vie|\bne r[ée]agit (?:pas|plus)|(?:^|[.,;!\n(] ?|\b(?:pc|ordinateur|portable|il) (?:est )?)morte?\b",
                          r"(?:bloqu[ée]e?|fig[ée]e?|coinc[ée]e?|reste|s'arr[êe]te) (?:bloqu[ée]e? |fig[ée]e? )?(?:sur|[àa]) (?:le |l'|la )?(?:logo|[ée]cran (?:de d[ée]marrage|d'accueil|noir)|page de d[ée]marrage)|bloqu[ée]e? au d[ée]marrage|ne d[ée]passe pas le (?:logo|bios|d[ée]marrage)|stuck (?:on|at) (?:the )?(?:\w+ )?(?:logo|boot)",
                          r"n[ãa]o (?:liga|arranca|acende)|ne s'allume (?:plus|pas)|s'allume (?:plus|pas)|ne d[ée]marre (?:plus|pas)|d[ée]marre (?:plus|pas)|(?:won'?t|doesn'?t|does not|not) (?:turn(?:ing)? on|boot|start|power)",
                           r"geht nicht (?:mehr )?an|startet nicht|no (?:enciende|arranca|prende)|non si (?:accende|avvia)|gaat niet (?:meer )?aan|start niet")),
    ("Pas d'envoi (à aller chercher)", _c(r"nur abholung|abholung (?:bitte|nur|in\b)|(?:nur )?selbstabhol|kein versand|only (?:local )?pick ?up|pick ?up only|(?:solo|soltanto) (?:ritiro|consegna) (?:a mano|in zona)|non spedisco|no spedizion|"
                                           r"s[óo]lo (?:entrega )?en mano|no (?:hago |realizo )?env[íi]os?|alleen ophalen|(?:uniquement|seulement) (?:en |la )?(?:remise en )?mains? propres?|pas d'envoi|mains? propres? (?:uniquement|seulement)")),
    ("Batterie gonflée (danger)", _c(r"(?:batterie|battery|akku|bater[ií]a|batteria|batterij|accu)(?:(?!\b(?:non|pas|jamais|not|nicht|sin)\b)[^.,;!\n]){0,20}?(?:,\s?(?:tr[èe]s |un peu |l[ée]g[èe]rement )?)?(?:gonfl(?!eur)|swollen|bloated|aufgebl|hinchad|gonfi|opgezwollen)|(?:swollen|bloated) battery")),
    ("Mot de passe BIOS", _c(r"\bmot de passe (?:au|de|du) d[ée]marrage|demande un mot de passe (?:au d[ée]marr|[àa] l'allum)|(?:\bverrou\w*|\bbloqu\w*|\blocked) (?:par |sur |dans )?(?:le |un |by )?(?:bios|uefi|efi)\b|\b(?:firmware|efi|uefi)[ -](?:password|lock|passwort)|\bcode efi\b|"
                                                       r"bios(?:(?!\b(?:non|pas|sans|aucun)\b)[^.;!\n]){0,30}?(?:\bverrou|\bbloqu|\block|prot[ée]g|(?:mot de passe|password|passwort|contrase[ñn]a|wachtwoord|senha|has[łl]o)(?! " + _OTE + r")|gesperrt|\bbloccat)|\bmots? de passe (?:\w+ )?(?:oubli|inconnu|perdu)\w*|(?:mot de passe|password|passwort|contrase[ñn]a|wachtwoord|senha|palavra[- ]passe)(?:(?!" + _OTE + r")[^.;!\n]){0,15}?bios\b(?!:? (?:" + _OTE + r"|[àa] jour))|computrace")),
    ("Dégât des eaux", _c(r"\bpris (?:un peu )?l'eau|\btomb[ée]e? dans l'eau|\bcontact avec (?:de )?(?:l'eau|un liquide|du liquide)|(?:pris|re[çc]u) (?:un |du |de l')(?:verre|caf[ée]|eau|coca|soda|bi[èe]re|th[ée]|jus)\b|oxyd|renvers|d[ée]g[âa]ts? des eaux|(?<!cooling )(?<!refroidissement )(?<!refroidissement [àa] )(?<!refroidissement par )(?<!m[ée]tal )(?<!cristaux )\bliquides?\b(?! de refroid)|water damage|\bliquid\b(?! ?-?(?:cool|metal))|spill|wasserschaden|nass|mojad|humedad|acqua|waterschade")),
    ("Pas d'image au démarrage (carte mère ou carte graphique ?)", _c(r"(?:s'allume|d[ée]marre|\btourne)[^.;!\n]{0,20}?(?:[ée]cran (?:reste )?noir|pas d'(?:image|affichage)|rien (?:ne s'affiche|[àa] l'[ée]cran))|\bbipe?s?\b[^.;!\n]{0,30}?(?:d[ée]marr|allum)|(?:d[ée]marr|allum)\w*[^.;!\n]{0,20}?\bbips?\b|artefacts?\b")),
    PAS_TESTE,
    ("Carte mère", _c(r"court[- ]circuit|short[- ]?circuit|kurzschluss|\bne (?:d[ée]tecte|reconna[iî]t) (?:pas|plus) (?:la |le |les )?(?:ram|m[ée]moire|disque|ssd|barrette)|carte m[èe]re[^.,;!\n]{0,25}?(?:\bhs\b|mort|d[ée]fect|probl|grill|en panne|ne (?:marche|fonctionne) (?:pas|plus)|[àa] (?:changer|remplacer))|motherboard[^.,;!\n]{0,25}?(?:dead|fault|bad|defect)|mainboard[^.,;!\n]{0,20}?defekt")),
    ("Surchauffe", _c(r"\bchauffe (?:beaucoup|[ée]norm[ée]ment|trop|anormalement|tr[èe]s (?:fort|vite))|(?<!ne )(?<!pas de )surchauff\w*(?! pas)|[üu]berhitzt|overheat|se (?:sobre)?calienta (?:mucho|demasiado)|surriscald")),
    ("Système impossible à installer (disque ou carte mère)", _c(
        # le début avale « … do not work and » : cette négation-là ne concerne pas l'installation
        r"(?:[^.,;!\n]{0,40}\b(?:and|et|und|y|e)\s+)?\b(?:os ?x|mac ?os|windows|system|syst[èe]me|betriebssystem)\b[^.;!\n]{0,25}?(?:unable to|can ?not|can'?t|impossible|ne s'installe|nicht|no se puede|non si)[^.;!\n]{0,15}?(?:\binstall)",
        r"(?:unable to|can ?not|can'?t|impossible (?:de|d')|no se puede|nicht)\s*(?:be )?(?:r[ée]|re)?-?install\w*[^.;!\n]{0,25}?\b(?:os ?x|mac ?os|windows|system|syst[èe]me)")),
    ("Carte graphique HS", _c(r"(?:carte graphique|\bgpu\b|graphics card|grafikkarte|scheda video|gr[áa]fica)[^.,;!\n]{0,25}?(?:\bhs\b|morte?\b|d[ée]fect|en panne|dead|broken|defekt|kaputt|rott[ao]|da[ñn]ad)")),
    ("Bug / plantage", _c(r"[ée]cran bleu|blue ?screen|bluescreen|plante (?:souvent|tout)|s'[ée]teint (?:tout seul|sans|au bout|brusquement|d'un coup|apr[èe]s (?:\d|quelques|un moment))|chauffe[^.,;!\n]{0,12}? et (?:s'[ée]teint|se coupe|plante)|(?:s'[ée]teint|se coupe|plante) (?:quand|d[èe]s qu'|lorsqu'|si|en cas de)[^.,;!\n]{0,15}?chauff|\bse coupe (?:tout seul|sans|au bout|r[ée]guli)|red[ée]marre (?:tout seul|en boucle|sans (?:cesse|arr[êe]t)|constamment)|\bfreezes?\b|kernel panic|si spegne (?:da sol[oa]|spesso|dopo)|se apaga (?:sol[oa]|a los|cada)|desliga(?:-se)? sozinh|\bgeht (?:immer |st[äa]ndig |pl[öo]tzlich |einfach |von selbst |nach \w+ \w+ )aus\b|\bgeht aus (?:nach|wenn|sobald)|schaltet sich (?:(?!nicht|nie|kein)\w+ ){0,3}(?:ab|aus)\b|valt (?:steeds |vanzelf |zomaar )?uit\b|(?:shuts?|turns?|switches|powers?) (?:down|off) (?:by itself|on its own|random|after|sudden)")),
    ("Verrouillé par un compte ou une entreprise", _c(r"\b(?:compte|pc|ordinateur|portable)\b[^.,;!\n]{0,25}?(?<!d[ée])\b(?:verrouill[ée]|bloqu[ée])\b(?! (?:sur|[àa]|en|au)\b)")),
    ("Volé", _c(r"(?:^|[.,;!\n(]|\b(?:pc|ordinateur|portable|go|gb)) ?(?:est )?vol[ée]\b")),
    ("Ne charge plus (prise ou carte mère)", _c(r"(?<!batterie )(?<!batterie qui )\bne (?:se )?charge (?:plus|pas)|\b(?:port|prise|connecteur) (?:de charge|d'alimentation|d'alim)\b[^.,;!\n]{0,15}?(?:\bhs\b|cass|ab[îi]m|d[ée]fect|ressoud|dessoud|faux contact|[àa] (?:changer|remplacer|refaire))")),
    ("Vendu pour pièces", _c(r"(pour|en|que pour) (les )?pi[èe]ces?\b(?! de (monnaie|collection))|pi[èe]ces d[ée]tach[ée]es|for (?:spare )?parts|for spares|spares? (?:or|and) repair|ersatzteil|bastler|per (?:pezzi|ricambi)|(?:para|por) (?:piezas|repuestos|despiece|pe[çc]as|partes)|\bdespiece\b|voor onderdelen|donatore")),
    ("Ne fonctionne pas (panne non précisée)", _c(r"(?:^|[.,;!\n(:]|\b(?:il|mais|pc|ordinateur|portable|go|gb|tour|macbook))\s*(?:il )?" + MARCHE_PAS, r"\bhs\b(?![^.,;!\n]{0,3}\w)|hors service|\ben panne\b|not working|\bfaulty\b|\bdefective\b|\bdefekt\b|no funciona|non funzionante|werkt niet|averiad|guasto|da riparare|[àa] r[ée]parer|pour r[ée]paration|for repair")),
]
POUR_PIECES_PC, INCONNUE_PC = "Vendu pour pièces", "Ne fonctionne pas (panne non précisée)"
RE_FRANCAIS = re.compile(r"\b(vends?|avec|tr[èe]s|bon [ée]tat|ordinateur|fonctionne|chargeur|je|pour|azerty|[ée]cran|disque)\b")
RE_ETRANGER = re.compile(r"qwertz|qwerty|\b(vendo|perfett|funziona|funciona|perfecto|portátil|portatile|verkaufe|zustand|gebraucht|werkt|goede|te koop|geheugen|schijf|inclusief|oplader|scherm|staat|selling|works|condition|ohne|und|con|muy|molto)\b")


@dataclass
class DiagPC:
    reparations: list[tuple[str, str]] = field(default_factory=list)  # (clé, libellé)
    risques: list[str] = field(default_factory=list)
    arnaques: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    clavier_etranger: bool = False
    batterie_pourcent: int | None = None


def diagnostiquer_pc(texte: str, s: Specs) -> DiagPC:
    t = normaliser(texte)
    d = DiagPC()
    if _cherche(MOTIFS_ECRAN, t, True):
        cle = "ecran_mac_m" if s.mac and s.classe.startswith("mac_m") else "ecran_mac" if s.mac else "ecran"  # sur un Mac, c'est tout le capot qui se change
        d.reparations.append((cle, COUTS_PC[cle][0]))
    if s.fixe:
        d.reparations.clear()  # l'écran est à part
        if _cherche(ALIM_FIXE, t, False):
            d.reparations.append(("alim", COUTS_PC["alim"][0]))
    for cle, motifs in PANNES_PC:
        if s.fixe and cle not in ("ssd", "ram", "ventilateur"):
            continue
        # « sans chargeur » : la négation fait partie du motif, donc on ne la filtre pas dedans
        if _cherche(motifs, t, False):
            d.reparations.append((cle, COUTS_PC[cle][0]))
    usure = [int(m.group(1)) for motif in BATTERIE_POURCENT for m in motif.finditer(t) if 20 <= int(m.group(1)) <= 100]
    if usure:
        d.batterie_pourcent = min(usure)
        if d.batterie_pourcent < 55 and not any(c == "batterie" for c, _ in d.reparations):
            d.reparations.append(("batterie", COUTS_PC["batterie"][0]))
        elif d.batterie_pourcent < 75:
            d.notes.append(f"Batterie à {d.batterie_pourcent} % : elle tient moins longtemps, dis-le à la revente")
    if (m := re.search(r"\b(\d{3,4})\s*(?:cycles?|ciclos|cicli|zyklen|ladezyklen|cycli)\b", t)) and int(m.group(1)) >= 700:
        d.notes.append(f"Batterie très utilisée : {m.group(1)} cycles")
    for libelle, motifs in RISQUES_PC:
        if _cherche(motifs, t, False):
            d.risques.append(libelle)
    bloque = telephone_bloque(t)
    if bloque and (s.mac or any("iCloud" in b or "MDM" in b for b in bloque)):
        d.risques += bloque
    elif bloque:
        d.notes.append("Mot de passe Windows oublié ? Une réinstallation règle ça, sauf si c'est le mot de passe du BIOS : demande-le")
    # une panne claire explique « pour pièces » / « en panne »
    vraies = [l for c, l in d.reparations if c not in ("chargeur", "batterie")]
    if vraies and d.risques and set(d.risques) <= {POUR_PIECES_PC, INCONNUE_PC}:
        d.risques.clear()
        d.notes.append("Vendu en panne ou pour pièces : fais confirmer que le seul problème, c'est " + " + ".join(v.lower() for v in vraies))
    elif d.risques == [INCONNUE_PC] and any(c != "chargeur" for c, _ in d.reparations):  # un chargeur absent n'explique pas une panne
        d.risques.clear()
    for libelle, motifs in ARNAQUES:
        if _cherche(motifs, t, False):
            d.arnaques.append(libelle)
    if "azerty" not in t and not s.fixe and (re.search(r"qwert[yz]", t) or (RE_ETRANGER.search(t) and not RE_FRANCAIS.search(t))):
        d.clavier_etranger = True
        d.notes.append("Clavier sûrement pas AZERTY (annonce étrangère) : déjà compté dans la valeur")
    return d


# ---------------------------------------------------------------------------
# Valeur de revente
# ---------------------------------------------------------------------------

# Point de départ : PC en bon état, i5, 8 Go de RAM, SSD 256 Go, vendu entre particuliers. Remplacé par les
# prix vus sur Vinted dès qu'il y en a assez (voir moteur_pc.py).
VALEUR_BASE = {
    "intel1": 25, "intel2": 35, "intel3": 50, "intel4": 65, "intel5": 75, "intel6": 95, "intel7": 110, "intel8": 150, "intel9": 160,
    "intel10": 185, "intel11": 225, "intel12": 270, "intel13": 330, "intel14": 370, "ultra": 450,
    "ryzen": 150, "ryzen2": 130, "ryzen3": 150, "ryzen4": 200, "ryzen5": 230, "ryzen6": 280, "ryzen7": 280, "ryzen8": 380,
    "bas": 40, "n100": 110, "corem": 65, "arm": 120,
    "mac_m1": 330, "mac_m2": 450, "mac_m3": 600, "mac_m4": 720, "mac_m5": 850, "mac_neo": 450,
}
VALEUR_MAC = {2009: 40, 2010: 45, 2011: 55, 2012: 75, 2013: 95, 2014: 110, 2015: 125, 2016: 125, 2017: 130, 2018: 170, 2019: 230, 2020: 260}
FACTEUR_GAMME = {3: 0.82, 5: 1.0, 7: 1.12, 9: 1.3}
BONUS_GPU = (("rtx", 90), ("gtx 1", 40), ("quadro", 25), ("rx", 25), ("gtx", 12), ("mx", 12))  # cartes absentes des tables


def valeur_base(s: Specs) -> float | None:
    if s.fixe:
        v = VALEUR_FIXE.get(s.classe)
        return v + GPU_FIXE.get(s.jeu, 0) if v else None
    if s.classe_prix.startswith("jeu "):
        return float(GPU_PORTABLE[s.jeu])
    if s.classe_prix.startswith("serie "):
        return float(SERIES[s.serie])
    if s.classe.startswith("mac2"):
        return float(VALEUR_MAC.get(max(2009, min(2020, s.gen or 0)), 0)) or None
    return VALEUR_BASE.get(s.classe)


def ajuster(valeur: float, s: Specs, etat: str = "", clavier_etranger: bool = False) -> tuple[float, list[str]]:
    """Valeur d'un PC « standard » (i5, 8 Go, SSD 256) -> valeur de CE PC, avec le détail."""
    detail = []

    def plus(x: float, quoi: str):
        nonlocal valeur
        valeur += x
        detail.append(f"{quoi} {x:+.0f} €")

    gamer = not s.fixe and s.classe_prix.startswith(("jeu ", "serie "))
    if not s.mac and s.classe.startswith(("intel", "ryzen")) and s.gamme != 5:
        part = VALEUR_FIXE.get(s.classe, valeur) if s.fixe else valeur * 0.5 if gamer else valeur  # la carte compte plus que le processeur
        plus(part * (FACTEUR_GAMME.get(s.gamme, 1) - 1), f"i{s.gamme}" if s.classe.startswith("intel") else f"Ryzen {s.gamme}")
    plafond = valeur * 0.35  # la RAM et le disque ne triplent pas la valeur d'un vieux PC
    if gamer:  # un portable gamer standard a 16 Go et 512 Go
        if s.ram and s.ram != 16:
            plus({4: -60, 6: -45, 8: -30, 12: -12, 24: 25, 32: 45, 64: 90}.get(s.ram, 0), f"{s.ram} Go RAM")
        if s.stockage and s.stockage < 400:
            plus(-18, f"{s.stockage} Go")
        elif s.stockage and s.stockage >= 1000:
            plus(20, f"{s.stockage // 1000} To")
        if clavier_etranger:
            plus(-20, "clavier étranger")
        if etat.lower().startswith("satisfaisant"):
            plus(-valeur * 0.15, "état satisfaisant")
        return max(valeur, 0), detail
    ram = s.ram or (4 if s.classe in ("bas", "intel1", "intel2", "intel3", "corem") else 8)
    dr = {2: -25, 3: -25, 4: -20, 6: -10, 8: 0, 12: 12, 16: 35, 20: 40, 24: 50, 32: 80, 40: 90, 48: 100, 64: 130}.get(ram, 0)
    if dr:
        plus(max(-plafond, min(plafond, dr)), f"{ram} Go RAM")
    if s.disque == "HDD":
        plus(-min(25, plafond), "disque dur lent")
    elif s.disque == "eMMC" or (s.stockage and s.stockage <= 64):
        plus(-min(20, plafond), "petit stockage")
    elif s.stockage and s.stockage >= 480:
        plus(min(plafond, 40 if s.stockage >= 1000 else 18), f"{s.stockage} Go")
    elif s.stockage and s.stockage <= 128:
        plus(-min(8, plafond), f"{s.stockage} Go")
    if s.gpu and not s.jeu and (b := next((v for k, v in BONUS_GPU if s.gpu.lower().startswith(k)), 0)):
        plus(b, s.gpu)
    if clavier_etranger and not s.fixe:
        plus(-min(20, valeur * 0.15), "clavier étranger")
    if etat.lower().startswith("satisfaisant"):
        plus(-valeur * 0.15, "état satisfaisant")
    return max(valeur, 0), detail


# « Boite vide MacBook Pro 16 » à 20 € : la boîte sans l'ordinateur
BOITE_VIDE = re.compile(r"\bbo[iî]tes? (?:d'origine |originale )?(?:vides?|seules?)\b|\b(?:juste|seulement|uniquement|que) (?:la |une )?bo[iî]te\b|\bbo[iî]te sans (?:le |l')?(?:pc|mac|ordi)"
                        r"|\bempty box\b|\bbox only\b|\bonly (?:the )?box\b|\bscatola vuota\b|\bsolo (?:la )?(?:scatola|caja)\b|\bcaja vac[ií]a\b|\bcaixa vazia\b"
                        r"|\b(?:leere?[rs]?|nur (?:die )?)\s?(?:karton|verpackung|box|ovp)\b|\bnur ovp\b|\blege doos\b|\balleen (?:de )?doos\b")


# « Pac ordinateur » à 50 € : un clavier, une batterie et un radiateur
COMPOSANTS = re.compile(r"\b(?:tous? )?(?:ces|les|des|lot de|divers|plusieurs) (?:composants?|pi[èe]ces?(?: d[ée]tach[ée]es)?) (?:d'|de |pour )(?:ordi\w*|pc|laptop)|\bcomposants? d'ordi\w*"
                        r"|\b(?:laptop|pc|computer|notebook) (?:parts|spares)\b|\bcomponenti (?:per |di |da )?(?:pc|computer|notebook)|\bcomponentes (?:de |para )(?:pc|ordenador|port[áa]til)|\b(?:pc|laptop|notebook)[- ]?teile\b")


def pas_un_pc(titre: str, texte: str = "") -> bool:
    n = normaliser(titre)
    if BOITE_VIDE.search(normaliser(f"{titre}\n{texte}")) or COMPOSANTS.search(normaliser(f"{titre}\n{texte}")) or annonce_achat(titre, texte):
        return True
    return bool(service_reparation(titre, texte) or PAS_UN_PC.search(n) or TABLETTE.search(n) or _cherche(PAS_UN_PC_TITRE, n, False)
                or _cherche(PAS_UN_PC_TEXTE, normaliser(f"{titre}\n{texte}"), False))
