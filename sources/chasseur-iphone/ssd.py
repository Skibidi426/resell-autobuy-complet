"""
Lecture des annonces de SSD : NVMe (M.2) ou SATA, capacité, modèle, usure. Tout vient du texte : aucune requête ici.

Les pièges du marché : les faux SSD (« 16 To » à 20 €), les disques durs classiques, les boîtiers vides et les disques très usés.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from analyse import ARNAQUES, MARCHE_PAS, PAS_TESTE, _c, _cherche, annonce_achat
from ram import BLESSURES
from analyse import normaliser as _normaliser

TAILLES = (128, 256, 512, 1000, 2000, 4000, 8000)

# -- modèles connus : (motif, type, gamme). Gamme : 2 = haut de gamme, 1 = bonne marque, 0 = pièce d'origine de PC portable, -1 = premier prix
MODELES = [
    (r"\b(?:samsung )?(?:990|9100) ?(?:pro|evo)(?: plus)?\b", "nvme", 2), (r"\bspatium s\d+\b", "sata", 1), (r"\b980 ?pro\b", "nvme", 2), (r"\b970 ?(?:evo ?plus|pro)\b", "nvme", 2), (r"\b(?:960|970) ?(?:evo|pro)\b|\bsamsung 980\b|\b980 (?:nvme|m\.?2)\b", "nvme", 1),
    (r"\b8[4-7]0 ?pro\b", "sata", 2), (r"\b8[4-7]0 ?(?:evo|qvo)\b", "sata", 1), (r"\bpm ?(?:9[5-9]1|9a1|9b1|9c1|991)\w*\b|\bmz-?v[l7a-z]\w+", "nvme", 0), (r"\bpm ?8[3-9]1\w*\b|\bmz-?7\w+", "sata", 0),
    (r"\bsn ?(?:850|8100|7100)x?\b", "nvme", 2), (r"\bsn ?(?:350|550|570|580|700|750|770|5000|3000)\b", "nvme", 1), (r"\bsn ?(?:520|530|720|730|740|810)\b", "nvme", 0), (r"\bsa ?(?:500|510)\b|\bwds\d+g\d[a-z]0a\b", "sata", 1),
    (r"\b(?:t500|t700|t705|t710|p5 ?plus|p510|p310)\b", "nvme", 2), (r"\bcrucial (?:p[1235]|e100)\b|\bp[35] ?(?:plus )?(?:nvme|crucial)\b", "nvme", 1), (r"\b[mb]x ?[1-5]00\b", "sata", 1),
    (r"\b(?:kc3000|fury renegade|renegade)\b", "nvme", 2), (r"\b(?:kc2[05]00|a2000|a1000|nv[123])\b", "nvme", 1), (r"\b(?:a400|uv[45]00|kc[46]00|ssdnow|hyperx savage|sa400\w*|v300)\b", "sata", 1),
    (r"\bfirecuda ?5[1-4]0\b|\bmp ?(?:600|700)\b|\brocket ?(?:4|5|nvme 4)\b|\bnm ?(?:790|800|1090)\b|\bplatinum p41\b|\bs70\b", "nvme", 2),
    (r"\bmp ?(?:400|510|44)\b|\bnm ?6[1-9]0\b|\bnm ?7[1-6]0\b|\bgold p31\b|\bexceria\b|\bsx8[12]00\b|\bgammix\b|\blegend ?\d{3}\b|\bvp4\d00\b|\bviper\b|\bp[34][01]0\b|\b(?:660|670|760)p\b|\bspatium\b|\baorus\b", "nvme", 1),
    (r"\bbc ?[57]\d\d\w?\b|\bpc ?(?:401|601|611|711|801)\b|\bhfs\w+|\bkxg\w+|\bkbg\w+|\bbg[3-6]\b|\bmtfd\w+(?=.*nvme)|\b(?:2200|2210|2300|2450|2500|3400|3460) ?nvme\b|\bca[56]-8d\d+\b", "nvme", 0),
    (r"\bultra 3d\b|\bsandisk (?:ssd )?plus\b|\bssd plus sandisk\b|\bsu ?[6-9][035]0\b|\bburst\b|\bns100\b|\b54[05]s\b|\bnq100\b|\bcs900\b|\btr\d00\b|\bq300\b", "sata", 1),
]
MODELES = [(re.compile(m), t, g) for m, t, g in MODELES]
BONNES = ("samsung", "crucial", "western digital", "wd", "sandisk", "kingston", "sabrent", "corsair", "seagate", "kioxia", "toshiba", "sk hynix", "hynix", "solidigm", "intel", "micron", "adata", "xpg",
          "lexar", "pny", "gigabyte", "msi", "teamgroup", "patriot", "transcend", "verbatim", "emtec", "integral", "silicon power")
PREMIER_PRIX = ("kingspec", "kingdian", "goldenfir", "xraydisk", "fikwot", "netac", "walram", "somnambulist", "kingchuxing", "ediloca", "fanxiang", "acer", "orico", "intenso", "gigastone", "dogfish", "reletech",
                "ovation", "vaseky", "tcsunbow", "kston", "juhor", "bory", "twinmos", "apacer", "goodram", "hikvision", "hiksemi", "lenovo sl700", "aiffro", "timetec", "dato")

SEULEMENT_SSD = re.compile(r"\b(?:kingspec|kingdian|goldenfir|xraydisk|fikwot|walram|somnambulist|kingchuxing|ediloca|fanxiang|reletech|vaseky|tcsunbow)\b")  # ces marques ne font que ça
NVME = re.compile(r"\bn\.?v\.?m\.?e?\b|\bnvem\b|\bpci-? ?e\b|\bgen ?-?[345](?:x4)?\b|\bm\.? ?2 ?(?:22[348][02]|pcie)\b")
M2 = re.compile(r"\bm\.? ?-?2\b|\b22(?:80|30|42|60)\b|\bngff\b")
SATA = re.compile(r"\bs-?ata\b|\b2 ?[.,] ?5\b|\b2[.,]5 ?(?:\"|''|pouces?|inch|zoll|pollici|pulgadas)|\bmsata\b")
EXTERNE = re.compile(r"\bexterne?s?\b|\bexternal\b|\besterno\b|\bexterno\b|\bextern\b|\bportable ssd\b|\bssd portable\b|\bssd port[áa]til\b|\bsamsung t[13579]\b|\bt[579] shield\b|\bextreme (?:pro )?portable\b|\bcrucial x[689]0?\b|\bmy passport ssd\b|\busb[- ]?c?\b(?=.*\bssd\b)")
EST_SSD = re.compile(r"\bs\.?s\.?d\b|\bnvm?e\b|\bnvem\b|\bflash interne\b|\bm\.? ?2\b|\bsolid ?state\b")
HDD = re.compile(r"\bhdd\b|\bsshd\b|\bdisques? durs?\b|\bhard ?-?dis[ck]s?\b|\bhard ?drives?\b|\bfestplatten?\b|\bdiscos? duros?\b|\bdischi? rigid[oi]\b|\bharde schij\b|\bhd\b|\b3 ?[.,] ?5\b|\b(?:5400|5900|7200|10000|15000) ?(?:rpm|tr|t/m|tours|upm|giri)?\b"
                 r"|\bbarracuda\b|\bironwolf\b|\bskyhawk\b|\bwd ?(?:red|purple|gold)\b|\bcaviar\b|\bsas\b|\btravelstar\b|\bmomentus\b|\bide\b|\bpata\b")

# -- ce qui n'est pas un SSD seul ----------------------------------------------------------
PAS_UN_SSD = re.compile(
    r"\bbo[îi]tiers?\b|\benclosures?\b|\bbox esterno\b|\bcaja externa\b|\bgeh[äa]use\b|\bcarcasa\b|\bbehuizing\b|\badapt(?:ateu|e|ato|ado)r\w*|\badattator\w*|\bconvert\w+\b|\bc[âa]bles?\b|\bkabel\b|\bcavo\b"
    r"|\bdissipat\w*|\bheat ?sinks?\b|\bradiateurs?\b|\bk[üu]hlk[öo]rper\b|\bcaddy\b|\bracks?\b|\btiroirs?\b|\bdocks?\b|\bstation d'accueil\b|\bsupports?\b(?=.*\b(?:ssd|disque)\b)|\bberceau\b|\bvis\b|\bscrews?\b"
    r"|\bcl[ée]s? usb\b|\busb stick\b|\bpendrive\b|\bmicro ?sd\b|\bcartes? sd\b|\bcartes? m[èe]re\b|\bmotherboard\b|\bscheda madre\b|\bplaca base\b|\bprocesseur\b|\bcpu\b|\bcartes? graphiques?\b|\bgpu\b|\brtx\b|\bgtx\b|\balim(?:entation)?\b"
    r"|\bserveurs?\b|\bnas\b|\bsas\b|\bram\b|\bddr[345]\b|\bowc aura\b|\blecteurs?\b|\bgraveurs?\b|\boptane\b|\bbo[îi]tes? vides?\b|\bempty box\b|\b(?:solo|only|juste la) (?:scatola|box|bo[îi]te)\b|\bcl[ée] windows\b|\blicen[cs]e\b|\breproduction\b|\bautocollants?\b|\bstickers?\b")
AVEC_DISSIPATEUR = re.compile(r"(?:avec|with|con|mit|\+|et|\bw/) ?(?:son |un |le |a |il |ein )?(?:dissipat\w*|radiateur|heat ?sink|k[üu]hlk[öo]rper)(?: thermique)?|(?:dissipat\w*|radiateur|heat ?sink) (?:inclus|compris|include[ds]?|int[ée]gr[ée]|offert)")
# un ordinateur entier (« PC portable i5 SSD 512 »), sauf si le SSD est « pour PC portable »
ORDINATEUR = re.compile(r"(?<!pour )(?<!pour un )(?<!pour ton )(?<!for )(?<!per )(?<!para )(?<!f[üu]r )(?<!sur )(?<!de mon )(?<!d'un )\b(?:pc (?:portable|gamer|fixe|bureau|gaming)|ordinateur|laptop|notebook|macbook(?: (?:pro|air))?|imac|mac mini|thinkpad|ideapad|elitebook|probook|latitude|optiplex|inspiron|xps|chromebook|tour gamer|unit[ée] centrale)\b")
PROCESSEUR = re.compile(r"\bi[3579][ -]\d{3,5}\w?\b|\bcore i[3579]\b|\bi[3579]\b(?=.*\b(?:ram|go|gb)\b)|\bryzen ?[3579]\b")
APPLE = re.compile(r"\bssd\b.{0,25}\b(?:macbook|imac|apple|mac pro)\b|\b(?:macbook|imac|apple|mac pro)\b.{0,25}\bssd\b|\bssuax\b|\bssubx\b")
AUTRE_OBJET = re.compile(
    r"^\W*(?:[ée]change|troc|scambio|cambio|tausche|swap) (?!ou\b|possible|o\b|or\b|oder\b)|\bfactices?\b|\bdummy\b|\bu\.2\b|\bpm9a3\b"
    r"|^\W*(?:console|tablettes?|mini ?-?pc|surface (?:pro|go|laptop)|steam ?deck|rog ally|nintendo|switch)\b|^\W*(?:ps[345]|playstation|xbox)\b[^\n]*\b(?:avec|with|con|mit|\+)\b[^\n]*\bssd\b")
CONSOLE = re.compile(r"\bxbox\b.*\b(?:extension|expansion|storage|stockage|carte|card)\b|\b(?:extension|expansion|carte|card)\b.*\bxbox\b|\bcfexpress\b")

RISQUES = [
    ("Pas testé", PAS_TESTE[1] + _c(r"vendue?s? (?:en l'|dans l')[ée]tat|non test[ée]e?s?|pas (?:pu |encore |[ée]t[ée] )?test[ée]?\w*|jamais test[ée]|untested|not tested|ungetestet|nicht getestet|non testat\w*|sin (?:probar|testear)|niet getest|non so se|je ne sais pas si|sans garantie de fonctionnement|aucune id[ée]e si")),
    ("En panne", _c(r"\bhs\b|hors service|en panne|d[ée]fectueu\w*|not working|\bfaulty\b|\bdefekt\b|\bdefect\b|\bdead\b|non funzion\w*|no funciona\w*|" + MARCHE_PAS + r"|\bhors (?:d')?usage\b|\bpour bricoleu|\bne (?:marche|fonctionne) que (?:une?|\d|sur une?|dans une?)\b|(?:^|[.,;!\n(] ?)(?:cass[ée]e?s?|fissur[ée]e?s?)\b|(?<!0 )(?<!z[ée]ro )\berreurs? (?:au|aux|lors du|pendant le) tests?\b|\bplante\b(?! (?:jamais|pas|plus))|\bbloqu[ée] en lecture|\btomb[ée] (?:par terre|de haut)|\bil clique\b|(?:^|[.,;!\n(] ?)clique\b|(?:^|[.,;!\n(] ?|\b(?:ssd|disque|il) (?:est )?)morts?\b|\billisibles?\b|\bfait (?:du |un )(?:petit |gros |l[ée]ger )?(?:bruit|claquement)|\b(?:plein|beaucoup|pas mal) d'erreurs|ne (?:fonctionne|marche)\w* (?:pas|plus)|pour pi[èe]ces?\b|for parts|werkt niet|n[ãa]o (?:funciona|liga)|(?:funktioniert|geht) nicht|(?:doesn'?t|does not|don'?t) work|nie dzia[łl]a|\bguast[oaie]\b|\brott[oaie]\b|\brot[oa]s?\b|\bavariad[oa]s?\b|\baveriad[oa]s?\b|\bkaputt\b|\bkapot\b|\bfallan?\b|"
                    r"(?:non|pas|plus|not|nicht|no) (?:est |es |[èe] )?(?:reconnue?|d[ée]tect[ée]e?|detected|recognized|erkannt|rilevato|riconosciuto|reconocido|detectado)|secteurs? (?:d[ée]fectueux|r[ée]allou[ée]s?|hs)|bad sectors?|"
                    r"lecture seule|read[- ]?only|(?:erreurs?|[ée]checs?) (?:de lecture|smart)|smart (?:error|fail|bad|hs|ko)",
                    r"\b(?:se|s'est) d[ée]connecte?|(?:^|[.,\n] ?|ssd |disque |il est |devenu )tr[èe]s lent\b|ne (?:s'installe|se formate|s'initialise) (?:pas|plus)|impossible (?:de l[ea] |de l'|de |d'|[àa] )(?:formater|installer|initialiser|[ée]crire|copier|enregistrer|lire)|[ée]criture impossible(?! (?:[àa] |de ))|n'[ée]crit (?:pas|plus)|(?:erreurs?|[ée]checs?) d'[ée]criture|prot[ée]g[ée] en [ée]criture|write (?:error|protect|fail)\w*"
                    r"|\btbw d[ée]pass|\bdessoud[ée]e?s?\b", *BLESSURES)),
    ("Annonce qui ne vend pas le disque attendu", _c(r"\b[ée]tiquettes? seules?\b|s'affiche[^.\n]{0,20}\bmais\b|\bfactices?\b|\bdummy\b")),
    ("Verrouillé", _c(r"bitlocker(?! (?:est |a [ée]t[ée] )?(?:d[ée]sactiv|retir|supprim|enlev|off\b))|mots? de passe (?:oubli|inconnu)|verrouill[ée]|password[- ]?(?:locked|protected)|\blocked\b")),
    ("Pas d'envoi", _c(r"mains? propres? (?:uniquement|seulement)|nur abholung|kein versand|only pick ?up|pick ?up only|solo (?:ritiro|consegna) a mano|s[óo]lo en mano|pas d'envoi")),
]

# -- capacité et usure -----------------------------------------------------------------------
RE_TO = re.compile(r"(?<![\d.,])(\d{1,3}(?:[.,]\d{1,2})?)\s?(?:to|tb|teras?|t[ée]ra ?(?:octets?|bytes?)?|t)\b")
RE_GO = re.compile(r"(?<![\d.,])(\d{2,4})\s?(?:go|gb|gigas?|giga ?octets?|g)\b(?!/s|\s?/\s?s|ps)")
RE_NU = re.compile(r"(?<![\w.,/-])(120|128|240|250|256|480|500|512|960|1000|1024|2000|2048)\b(?!\s?(?:mhz|m[bo]\b|m[bo]/s|€|euros?|h\b|heures?|hours?|tbw|[.,]\d))")
VOIES = re.compile(r"\b(?:pci-? ?(?:e(?:xpress)?)?|gen(?:eration)?|[345][.,]0)[ -]?(?:[1-5](?:[.,]0)?)? ?x ?[1248]\b(?! ?\d{3})|\bnvme ?x ?4\b|\bx4 ?(?=nvme|m\.? ?2|pci)")  # « PCIe 4.0 x4 » : la vitesse, pas 4 disques
CHIFFRES = {"deux": 2, "trois": 3, "quatre": 4, "cinq": 5}
# « Prix par disque », « un seul SSD inclus » : le prix ne paie qu'un disque du lot
UN_SEUL = re.compile(r"€ ?/ ?(?:u\b|unit|pi[èe]ce|disque|ssd)|(?:prix|€|euros?) ?(?:par |/ ?|à l'|a l'|l'|du |le |pour un )(?:seul )?(?:disque|ssd|unit[ée]|pi[èe]ce)|\bl'unit[ée]\b|\bun seul (?:ssd|disque|exemplaire)\b|\bper piece\b"
                     r"|\bpro st[üu]ck\b|\bvendus? (?:s[ée]par[ée]ment|individuellement|un par un)\b|(?:prix|€|euros?)[^.;\n]{0,12}(?:chacun|chaque|each|cadauno|cada uno)\b")
RIEN_DEDANS = re.compile(r"\b(?:bo[îi]tes?|emballages?|blisters?|cartons?) (?:d'origine )?(?:vides?|seule?s?)\b|\bempty box\b|\bbox only\b|\bscatol[ae] vuot[ae]\b|\bcajas? vac[íi]as?\b|\bleere (?:verpackung|ovp|box)\b"
                         r"|\bsans le (?:ssd|disque)\b|\b(?:ssd|disque) (?:non |pas )(?:inclus|fourni|compris)")
RE_NB_LETTRES = re.compile(r"\b(deux|trois|quatre|cinq) (?:ssd|nvme|disques?)\b")
# « 250 ou 500 Go », « 250/500 Go » : la première capacité est écrite sans unité
RE_CHOIX = re.compile(r"(?<![\w.,/-])(\d{3,4}) ?(?:go|gb)? ?(?:ou|or|/) ?(?:\d{3,4} ?(?:go|gb)|\d ?(?:to|tb))\b")
RE_REELLE = re.compile(r"(?:capacit[ée] r[ée]elle|vraie capacit[ée]|en r[ée]alit[ée]|real capacity)[^.\d\n]{0,20}(\d{1,4}(?:[.,]\d{1,2})?) ?(to|tb|go|gb)\b")
RE_NB = re.compile(r"^\W*([2-9]|1\d|20) ?[x×] ?(?=[a-z])|\b(?:lot|lotto|lote|set|pack|kit|paire) (?:de |di |of |mit )?([2-9]|1\d|20)\b(?! ?(?:to|tb|t|tera\w*|t[ée]ra\w*|go|gb|g)\b)|\b([2-9]|1\d|20) ?x ?(?=(?:ssd|nvme|\d{3} ?g|\d ?t))|\b(?:x|×) ?([2-9])\b(?! ?\d)|(?<![\d.,] )(?<![\d.,])\b([2-9]) (?:ssd|disques|dischi|discos|drives|festplatten)\b|\b([2-9]|1\d|20) ?(?:pi[èe]ces?|pezzi|st[üu]cke?|unit[ée]s|unidades|pcs)\b")
# « 8 Avexir E100 SSD 120 GB » : huit disques. Mais pas « 2 To SSD » ni « 4 tera ssd »
RE_NB_DEVANT = re.compile(r"^\W*([2-9]|1\d|20) (?!(?:to|tb|t|tera\w*|go|gb|g|pouces?|inch|zoll|in|en|et|x)\b)(?=[a-z][a-z-]+ .*\bssd\b)")
RE_SANTE = re.compile(r"(?:sant[ée]|health|[ée]tat|vie|life|salute|salud|vida|vita|zustand|gesundheit|smart|crystal ?disk\w*)(?![^%\d\n]{0,40}(?:remise|r[ée]duc|rabais|offert|sconto|descuento|rabatt|discount))[^%\d\n,;.]{0,24}(?<![-−–])(?<![-−–] )(\d{1,3}) ?%(?! ?(?:d'|de )?(?:usure|utilis|us[ée]|wear))|(?<![\d.,])\b(\d{1,3}) ?% ?(?:de |of |di |dur[ée]e de )*(?:sant[ée]|health|vie|life|salute|salud|vida|vita|bon [ée]tat|healthy|good|restante?s?|remaining)\b(?! (?:utilis|us[ée]|consomm))")
RE_USE = re.compile(r"(?:usure|usage|wear|used|utilis[ée])[^%\d\n]{0,12}(100|\d{1,2}) ?%|(?<![\d.,])\b(100|\d{1,2}) ?% ?(?:d'|de )?(?:usure|utilis[ée]e?s?\b|used\b|wear\b)")
RE_HEURES = re.compile(r"(?<![\d.,])(\d{1,3}(?:[ .']\d{3})|\d{1,6}) ?(?:h\b|hrs?\b|heures?\b|hours?\b|ore\b|horas?\b|stunden\b|std\b|betriebsstunden\b)")


@dataclass
class Ssd:
    type: str = ""            # « nvme », « sata », « externe » ("" = pas précisé)
    capacite: int = 0         # Go, ramenée à une taille standard (465, 480, 500 -> 512) : pour comparer les prix
    annoncee: int = 0         # Go, telle qu'elle est écrite : pour rédiger une annonce honnête (480 reste 480)
    nb: int = 1
    marque: str = ""
    modele: str = ""
    gamme: int = 1            # 2 haut de gamme, 1 bonne marque, 0 pièce d'origine, -1 premier prix, -2 sans marque
    sante: int | None = None  # % de vie restante annoncé
    heures: int | None = None
    type_deduit: bool = False
    faux: bool = False        # capacité impossible : faux SSD

    @property
    def classe(self) -> str:
        """Ce qui se compare : « nvme 1000 ». Vide si on a dû deviner."""
        return f"{self.type} {self.capacite}" if self.type and self.capacite and not self.type_deduit else ""

    @property
    def nom(self) -> str:
        t = {"nvme": "SSD NVMe", "sata": "SSD SATA", "externe": "SSD externe"}.get(self.type, "SSD")
        c = nom_capacite(self.capacite) if self.capacite else "?"
        return " ".join(filter(None, [f"{self.nb}×" if self.nb > 1 else "", t, c, self.modele or self.marque]))


def nom_capacite(c: int) -> str:
    return f"{c // 1000} To" if c >= 1000 else f"{c} Go"


def normaliser(texte: str) -> str:
    return _normaliser((texte or "").replace("_", " "))


def _standard(go: float) -> int:
    """465 -> 512, 931 -> 1000. 0 si ça ne ressemble à aucune taille de SSD."""
    for t, bas, haut in ((128, 110, 130), (256, 230, 260), (512, 440, 525), (1000, 900, 1030), (2000, 1800, 2060), (4000, 3600, 4100), (8000, 7200, 8200)):
        if bas <= go <= haut:
            return t
    return 0


# modèles que Samsung n'a jamais faits : typiques des contrefaçons qui mentent sur leur capacité
FAUX_MODELE = re.compile(r"\bsamsung\b.*\b(?:1080|1090|1980|2080) ?(?:pro|evo)\b|\b(?:1080|1090) ?pro\b.*\b(?:ssd|nvme|m\.?2|\d ?t[ob])\b")


def _annoncee(t: str, standard: int) -> int:
    """La capacité telle qu'elle est écrite (480), pour la taille standard retenue (512)."""
    vues = [round(float(x.replace(",", ".")) * 1000) for x in RE_TO.findall(t)] + [int(x) for x in RE_GO.findall(t)] + [int(x) for x in RE_NU.findall(t)]
    return next((v for v in vues if _standard(v) == standard), standard)


def _capacite(t: str) -> tuple[int, bool]:
    """(capacité standard, faux SSD). La plus petite si plusieurs capacités sont proposées."""
    tera = [float(x.replace(",", ".")) for x in RE_TO.findall(t)]
    if FAUX_MODELE.search(t) or any(10 <= x <= 999 for x in tera):  # « SSD 16 To », « 64TB » : n'existe pas à ce prix, le disque ment sur sa taille
        return 0, True
    vues = [_standard(x * 1000) for x in tera] + [_standard(float(x)) for x in RE_GO.findall(t)]
    vues += [_standard(float(x)) for x in RE_CHOIX.findall(t)]
    vues = [v for v in vues if v]
    if not vues:
        vues = [_standard(float(x)) for x in RE_NU.findall(t)]
    return (min(vues) if vues else 0), False


def lire_ssd(titre: str, description: str = "") -> Ssd:
    tete, t = normaliser(titre), normaliser(f"{titre}\n{description}")
    s = Ssd()
    s.capacite, s.faux = _capacite(tete)
    if not s.capacite and not s.faux:
        s.capacite, s.faux = _capacite(normaliser(description))
    s.annoncee = _annoncee(t, s.capacite) if s.capacite else 0

    modele = next(((m.group(0).strip(), ty, g) for motif, ty, g in MODELES for m in [motif.search(tete)] if m), None) \
        or next(((m.group(0).strip(), ty, g) for motif, ty, g in MODELES for m in [motif.search(t)] if m), None)
    if modele:
        s.modele, s.type, s.gamme = modele[0].upper() if len(modele[0]) <= 6 else modele[0].title(), modele[1], modele[2]
    s.marque = next((x.title().replace("Wd", "WD").replace("Sk ", "SK ").replace("Pny", "PNY").replace("Msi", "MSI").replace("Xpg", "XPG") for x in BONNES + PREMIER_PRIX if re.search(rf"\b{re.escape(x)}\b", t)), "")
    if not modele:
        s.gamme = -1 if any(re.search(rf"\b{re.escape(x)}\b", t) for x in PREMIER_PRIX) else 1 if s.marque else -2

    if EXTERNE.search(tete):
        s.type = "externe"
    elif not s.type:
        for zone in (tete, t):
            if SATA.search(zone):  # « M.2 SATA » : le format de l'un, la vitesse et le prix de l'autre
                s.type = "sata"
            elif NVME.search(zone) or M2.search(zone):
                s.type = "nvme"
            if s.type:
                break
        else:
            if s.capacite:
                s.type, s.type_deduit = "sata", True  # pas précisé : on compte le moins cher
    if (m := RE_NB.search(VOIES.sub(" ", tete)) or RE_NB_DEVANT.search(tete)):
        s.nb = int(next(g for g in m.groups() if g))
    elif (m := RE_NB_LETTRES.search(tete)):
        s.nb = CHIFFRES[m.group(1)]
    if s.nb > 1 and UN_SEUL.search(t):
        s.nb = 1
    if (m := RE_REELLE.search(t)) and s.capacite:
        vraie = float(m.group(1).replace(",", ".")) * (1000 if m.group(2)[0] == "t" else 1)
        s.faux = s.faux or vraie < s.capacite * 0.85
    if (m := RE_SANTE.search(t)):
        v = int(m.group(1) or m.group(2))
        s.sante = v if v <= 100 else None
    elif (m := RE_USE.search(t)):
        s.sante = 100 - int(m.group(1) or m.group(2))
    if (m := RE_HEURES.search(t)):
        h = int(re.sub(r"\D", "", m.group(1)))
        s.heures = h if 72 < h < 100_000 else None  # « envoi sous 24 h » n'est pas une durée d'utilisation
    return s


def pas_un_ssd(titre: str, description: str = "") -> str:
    """Raison d'écarter l'annonce, ou « »."""
    t, tout = AVEC_DISSIPATEUR.sub(" ", normaliser(titre)), normaliser(f"{titre}\n{description}")
    if annonce_achat(titre, description):
        return "quelqu'un qui cherche à acheter, pas à vendre"
    if RIEN_DEDANS.search(tout):
        return "emballage seul, sans le disque"
    if PAS_UN_SSD.search(t):
        return "pas un SSD seul (boîtier, adaptateur, composant...)"
    if ORDINATEUR.search(t) and not re.search(r"^\W*(?:disque |mémoire |lot de \d )?(?:ssd|nvme)", t) or PROCESSEUR.search(t):
        return "un ordinateur, pas un SSD"
    if APPLE.search(t):
        return "SSD Apple : ne va que dans un Mac précis"
    if AUTRE_OBJET.search(t):
        return "pas un SSD seul (console, tablette, échange, format de serveur...)"
    if CONSOLE.search(t):
        return "carte d'extension de console"
    if HDD.search(t) and not EST_SSD.search(t):
        return "disque dur classique, pas un SSD"
    if not EST_SSD.search(tout) and not any(m.search(tout) for m, _, _ in MODELES) and not SEULEMENT_SSD.search(t) and not NVME.search(t):
        return "rien ne dit que c'est un SSD"
    if re.search(r"\bsshd\b|\bhybride?\b", t):
        return "disque hybride, pas un SSD"
    return ""


@dataclass
class DiagSsd:
    risques: list[str] = field(default_factory=list)
    arnaques: list[str] = field(default_factory=list)


# « 0 secteur défectueux », « secteurs réalloués : 0 » : un bilan sain, pas une panne
_SECTEURS = r"(?:secteurs? (?:d[ée]fectueux|r[ée]allou[ée]s?|hs)|(?:bad|reallocated) sectors?)"
SECTEURS_SAINS = re.compile(rf"(?<![\d.,])(?:0|z[ée]ro|aucuns?|sans|pas de|no) {_SECTEURS}|{_SECTEURS} ?[:=]? ?(?:0|z[ée]ro|aucun)\b(?![.,]?\d)")


def diagnostiquer_ssd(texte: str) -> DiagSsd:
    t = SECTEURS_SAINS.sub(" ", normaliser(texte))
    return DiagSsd([l for l, motifs in RISQUES if _cherche(motifs, t, False)], [l for l, motifs in ARNAQUES if _cherche(motifs, t, False)])


# ---------------------------------------------------------------------------
# Valeur : seulement un point de départ. Pas d'alerte tant que le marché n'a pas été appris (moteur_ssd.APPRIS_MIN).
# ---------------------------------------------------------------------------
VALEURS = {
    "nvme": {128: 10, 256: 18, 512: 44, 1000: 95, 2000: 135, 4000: 340},   # relevé du 23/12/2026
    "sata": {128: 10, 256: 22, 512: 40, 1000: 70, 2000: 135, 4000: 260},
    "externe": {256: 25, 512: 45, 1000: 75, 2000: 125, 4000: 230},
}
GAMMES = {2: (1.15, "haut de gamme"), 1: (1.0, ""), 0: (0.92, "pièce d'origine de PC portable"), -1: (0.8, "marque premier prix"), -2: (0.75, "marque pas indiquée")}


def valeur_base(s: Ssd) -> float | None:
    return VALEURS.get(s.type, {}).get(s.capacite)


def ajuster(valeur: float, s: Ssd) -> tuple[float, list[str]]:
    """Ajuste selon la gamme et l'usure. Renvoie (valeur pour UN disque, détails lisibles)."""
    detail, facteur = [], 1.0
    f, texte = GAMMES[s.gamme]
    if f != 1:
        facteur *= f
        detail.append(f"{texte} {'+' if f > 1 else '−'}{abs(round((f - 1) * 100))} %")
    if s.sante is not None and s.sante < 95:
        f = 0.95 if s.sante >= 90 else 0.85 if s.sante >= 80 else 0.65
        facteur *= f
        detail.append(f"santé {s.sante} % −{round((1 - f) * 100)} %")
    elif s.heures and s.heures > 20_000:
        facteur *= 0.9
        detail.append(f"{s.heures} heures −10 %")
    return round(valeur * facteur, 2), detail
