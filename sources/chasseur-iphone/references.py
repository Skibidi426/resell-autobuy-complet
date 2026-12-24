"""
Décodeur d'étiquettes de RAM : la référence du fabricant dit tout (type, format, capacité, vitesse).

« M471A1K43DB1-CWE » = Samsung, DDR4, PC portable, 8 Go, 3200 MHz. Beaucoup d'annonces ne donnent que ça : un autocop qui cherche
« DDR4 16 Go » ne les voit pas. Code pur, aucune requête.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class Reference:
    code: str
    marque: str
    type: int      # 3, 4, 5
    format: str    # portable, fixe, serveur
    unite: int     # Go par barrette (0 = pas su lire)
    nb: int = 1    # kits Crucial et Kingston
    mhz: int = 0


FORMATS_SAMSUNG = {"471": "portable", "378": "fixe", "391": "serveur", "393": "serveur", "386": "serveur", "425": "portable", "323": "fixe", "321": "serveur", "324": "serveur", "329": "serveur"}
VITESSES_SAMSUNG = {"PB": 2133, "RC": 2400, "TD": 2666, "VF": 2933, "WE": 3200, "QK": 4800, "WM": 5600, "K0": 1600, "MA": 1866, "H9": 1333}
VITESSES_HYNIX = {"TF": 2133, "UH": 2400, "VK": 2666, "WM": 2933, "XN": 3200, "PB": 1600, "H9": 1333, "RD": 1866, "AE": 4800, "AF": 4800, "EB": 5600, "EA": 4800}
# « 1G64 », « 51264 » : profondeur × 64 bits -> capacité
PROFONDEUR = {"25664": 2, "51264": 4, "1G64": 8, "2G64": 16, "4G64": 32, "8G64": 64, "3G64": 24, "6G64": 48}
VITESSES_MICRON = {"2G1": 2133, "2G3": 2400, "2G4": 2400, "2G6": 2666, "2G9": 2933, "3G2": 3200, "1G6": 1600, "1G4": 1333, "1G9": 1866, "4G8": 4800, "48B": 4800, "56B": 5600}


def _samsung(m: re.Match) -> Reference:
    forme, gen, org, fin = m["forme"], {"A": 4, "B": 3, "R": 5}[m["gen"]], m["org"], m["fin"] or ""
    if gen == 5:
        unite = {"1G": 8, "2G": 16, "4G": 32, "6G": 48, "3G": 24}.get(org[:2], 0)
    elif org[0] == "5":
        unite = 2 if org[1] in "67" else 4   # 5644, 5773 = 2 Go ; 5143, 5173, 5244, 5273 = 4 Go
    else:
        unite = {"1": 8, "2": 16, "4": 32, "8": 64}.get(org[0], 0) if org[1] in "GK" else 0
    v = re.search(r"- ?[CY]([A-Z0-9]{2})", fin) or re.search(r"[CY]([A-Z0-9]{2})$", fin)
    return Reference(m[0], "Samsung", gen, FORMATS_SAMSUNG.get(forme, ""), unite, 1, VITESSES_SAMSUNG.get(v[1], 0) if v else 0)


def _hynix(m: re.Match) -> Reference:
    gen, org, forme = {"A": 4, "T": 3}[m["gen"]], m["org"], m["forme"]
    unite = {"851": 4, "451": 4, "351": 4, "325": 2, "425": 2, "81G": 8, "41G": 8, "82G": 16, "42G": 16, "84G": 32, "A1G": 8, "A2G": 16, "A4G": 32, "A51": 4}.get(org, 0)
    return Reference(m[0], "SK Hynix", gen, {"S": "portable", "U": "fixe", "R": "serveur", "L": "serveur"}.get(forme, ""), unite, 1, VITESSES_HYNIX.get(m["v"] or "", 0))


def _hynix5(m: re.Match) -> Reference:
    unite = {"66": 8, "78": 16, "88": 32, "94": 32, "70": 16, "72": 16}.get(m["org"], 0)
    return Reference(m[0], "SK Hynix", 5, {"S": "portable", "U": "fixe", "R": "serveur"}.get(m["forme"], ""), unite)


def _micron(m: re.Match) -> Reference:
    gen = {"ATF": 4, "KTF": 3, "JTF": 3, "JSF": 3, "KSF": 3, "JTC": 3, "JTG": 3}.get(m["gen"], 0) or (5 if m["gen"].endswith("TC") else 0)
    return Reference(m[0], "Micron", gen, {"H": "portable", "A": "fixe", "P": "serveur"}.get(m["forme"], ""), PROFONDEUR.get(m["org"], 0), 1, VITESSES_MICRON.get(m["v"] or "", 0))


def _crucial(m: re.Match) -> Reference:
    gen, mhz = int(m["gen"] or 0), 0
    if not gen:  # DDR5 : CT16G48C40S5
        gen, mhz = 5, int(m["v5"]) * 100
        forme = m["f5"]
    else:
        forme = m["f4"]
        if (v := re.search(r"(2133|24A?|2400|266|2666|32A|3200|1339|160B?|186)", m["fin"] or "")):
            mhz = {"24A": 2400, "24": 2400, "266": 2666, "32A": 3200, "160": 1600, "160B": 1600, "186": 1866, "1339": 1333}.get(v[1]) or int(v[1])
    return Reference(m[0], "Crucial", gen, {"S": "portable", "D": "fixe", "U": "fixe", "R": "serveur", "B": "portable" if gen == 3 else "fixe"}.get(forme, ""), int(m["go"]), int(m["kit"] or 1), mhz)


def _kingston(m: re.Match) -> Reference:
    v = int(m["v"])
    mhz = {13: 1333, 16: 1600, 18: 1866, 21: 2133, 24: 2400, 26: 2666, 29: 2933, 32: 3200, 48: 4800, 52: 5200, 56: 5600}.get(v, 0)
    total, nb = int(m["go"]), int(m["kit"] or 1)
    return Reference(m[0], "Kingston", 5 if v >= 48 else 4 if v >= 21 else 3, {"S": "portable", "N": "fixe", "U": "fixe", "E": "serveur", "R": "serveur", "L": "fixe"}.get(m["forme"], ""), total // nb, nb, mhz)


MOTIFS = [
    (re.compile(r"\bM(?P<forme>471|378|39[13]|386|425|32[1349])(?P<gen>[ABR])(?P<org>[1248356][GK][A-Z0-9]\d?|5\d{3})(?P<fin>[A-Z0-9]{0,3}(?: ?- ?[CY][A-Z0-9]{2,5}|[CY][A-Z0-9]{2})?)"), _samsung),
    (re.compile(r"\bHM(?P<gen>[AT])(?P<org>[348A][1245][1G5])(?P<forme>[SURL])\d[A-Z0-9]{0,6}(?:-?(?P<v>TF|UH|VK|WM|XN|PB|H9|RD))?"), _hynix),
    (re.compile(r"\bHMCG(?P<org>\d\d)[A-Z0-9]{3}(?P<forme>[SUR])[A-Z0-9]*"), _hynix5),
    (re.compile(r"\b(?:MTA?)?\d{1,2}(?P<gen>ATF|KTF|JTF|JSF|KSF|C\dTC)(?P<org>25664|51264|[1-8]G64)(?P<forme>[HAP])[A-Z](?:-?(?P<v>\dG\d|\d\dB))?"), _micron),
    (re.compile(r"\bCT(?:(?P<kit>\d)K)?(?P<go>\d{1,2})G(?:(?P<gen>[34])(?P<f4>[SDRUB])(?P<fin>[A-Z0-9.]*)|(?P<v5>4[48]|5[26]|60|64)C\d\d(?P<f5>[SUD])\w*)"), _crucial),
    (re.compile(r"\bK(?:VR|CP|SM|F)-?(?:\d)?(?P<v>13|16|18|21|24|26|29|32|48|52|56)L?(?P<forme>[SNUERL])\w*?(?:K(?P<kit>\d))?/(?P<go>\d{1,3})(?!\d)"), _kingston),
]


def decoder(texte: str) -> Reference | None:
    """La première référence de barrette lue dans un texte (titre, description, étiquette recopiée)."""
    t = re.sub(r"[‐‑–—]", "-", (texte or "").upper())
    for motif, lire in MOTIFS:
        for m in motif.finditer(t):
            r = lire(m)
            if r.type and r.format:
                return r
    return None


def resume(r: Reference) -> str:
    go = f"{r.nb}×{r.unite} Go" if r.nb > 1 else f"{r.unite} Go" if r.unite else "capacité pas lue"
    return f"{r.marque} DDR{r.type} {go} · {'PC portable (SODIMM)' if r.format == 'portable' else 'PC fixe (DIMM)' if r.format == 'fixe' else 'serveur, ne va pas dans un PC normal'}" + (f" · {r.mhz} MHz" if r.mhz else "")
