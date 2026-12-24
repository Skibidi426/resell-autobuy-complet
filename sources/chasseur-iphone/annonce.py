"""
Écrit l'annonce de revente à ta place : titre avec les mots que les gens cherchent, description honnête, prix, photos à faire.

Rien n'est inventé : ce que le bot ne peut pas savoir est entre [crochets], à toi de le remplir ou de l'enlever.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class Annonce:
    titre: str
    description: str
    afficher: float
    accepter: float
    photos: list[str] = field(default_factory=list)
    a_verifier: list[str] = field(default_factory=list)


def _go(c: int) -> str:
    return f"{c / 1000:g} To".replace(".", ",") if c >= 1000 else f"{c} Go"


def de_ram(r, valeur: float) -> Annonce:
    kit = f"{r.total} Go ({r.composition or f'{r.nb}x{r.unite} Go'})" if r.nb > 1 else f"{r.total} Go"
    pour = "SODIMM PC portable" if r.format == "portable" else "DIMM PC fixe" if r.format == "fixe" else ""
    vitesse = f" {r.mhz} MHz" if r.mhz else ""
    titre = " ".join(f"RAM {kit} DDR{r.type}{vitesse} {pour} {r.marque}".split())
    lignes = [f"{'Kit de ' + str(r.nb) + ' barrettes' if r.nb > 1 else 'Barrette'} de RAM {r.marque} DDR{r.type}{vitesse}, {kit}.".replace("  ", " ").replace("RAM  ", "RAM "),
              "Format SODIMM : pour PC portable, mini PC ou certains tout-en-un. Ne va pas dans une tour." if r.format == "portable" else "Format DIMM : pour PC fixe. Ne va pas dans un PC portable." if r.format == "fixe" else "[format : SODIMM ou DIMM]",
              f"[Testée{'s' if r.nb > 1 else ''} : le PC démarre et reconnaît toute la mémoire, capture en photo.]",
              "Envoi rapide et bien protégé."]
    return Annonce(titre, "\n".join(lignes), round(valeur * 1.08), round(valeur),
                   ["L'étiquette, nette et lisible : c'est ce que les acheteurs regardent en premier", "Les deux côtés de la barrette", "La capture d'écran du PC qui affiche la capacité"],
                   ["Teste chaque barrette seule, puis le kit ensemble", "Lance « Diagnostic de mémoire Windows » et garde la capture"])


def de_ssd(s, valeur: float) -> Annonce:
    type_ = "[NVMe ou SATA : regarde l'étiquette]" if s.type_deduit else {"nvme": "NVMe M.2", "sata": "SATA", "externe": "externe"}[s.type]
    taille = _go(s.annoncee or s.capacite)  # 480 Go reste 480 Go : l'acheteur doit recevoir ce qui est écrit
    nom = " ".join(x for x in (s.marque if s.marque.lower() not in s.modele.lower() else "", s.modele) if x)
    lot = f"Lot de {s.nb} SSD" if s.nb > 1 else "SSD"
    lignes = [f"{lot} {nom} {taille}{' chacun' if s.nb > 1 else ''}, {type_}.".replace("  ", " "), f"Santé : {s.sante if s.sante is not None else '[..]'} % et {s.heures or '[..]'} heures sur CrystalDiskInfo (capture en photo).",
              "[Effacé et formaté, prêt à l'emploi.]", "Envoi rapide et bien protégé."]
    return Annonce(" ".join(f"{lot} {taille} {'' if s.type_deduit else type_} {nom}".split()), "\n".join(lignes), round(valeur * 1.08), round(valeur),
                   ["L'étiquette du SSD", "La capture CrystalDiskInfo (santé et heures) : c'est elle qui fait vendre", "Le connecteur"],
                   ["Efface tes données avant : clic droit sur LE BON disque, « Formater », et décoche « Formatage rapide »", "Vérifie la vraie capacité dans la gestion des disques"])


def de_pc(s, valeur: float, defauts=()) -> Annonce:
    """defauts : ce que tu as noté, écrit tel quel dans l'annonce (« Batterie », « Chargeur manquant »...)."""
    disque = s.disque or "[SSD ou disque dur ?]"
    bouts = [s.nom, s.cpu if s.cpu.lower() not in s.nom.lower() else "", f"{s.ram} Go RAM" if s.ram else "[RAM]", f"{disque} {_go(s.stockage)}" if s.stockage else "[stockage]", s.gpu]
    a_reparer = [d[0].lower() + d[1:] if d[1:2].islower() else d for d in defauts if d != "Chargeur manquant"]
    chargeur = "Vendu sans chargeur." if "Chargeur manquant" in defauts else "Chargeur [fourni ou non]."
    lignes = [" · ".join(b for b in bouts if b),
              "[macOS réinitialisé, sans compte iCloud ni gestion d'entreprise.]" if s.mac else "[Chromebook réinitialisé, sans compte Google.]" if s.chromebook
              else "[Windows installé, réinitialisé, sans mot de passe BIOS.]",
              *(["À réparer ou à remplacer : " + ", ".join(a_reparer) + ". Le prix en tient compte."] if a_reparer else []),
              "Câble d'alimentation [fourni ou non]." if s.fixe else chargeur if "Batterie" in defauts else f"Batterie : tient environ [..] heures. {chargeur}",
              "État : [décris chaque rayure, avec une photo].", "Envoi soigné et rapide."]
    fin = f" · {a_reparer[0]} à remplacer" if len(a_reparer) == 1 else " · à réparer" if a_reparer else ""  # dit dès le titre : pas de litige
    return Annonce(" ".join(b for b in bouts if b and "[" not in b)[:100 - len(fin)].strip() + fin, "\n".join(lignes), round(valeur * 1.1), round(valeur),
                   ["Le Mac allumé sur « À propos de ce Mac »" if s.mac else "Le PC allumé sur la page « Informations système » (processeur et RAM visibles)",
                    "Chaque face, l'intérieur et les branchements" if s.fixe else "Clavier, écran allumé, dessous, côtés avec les ports", "Chaque défaut de près : ça évite les litiges"],
                   ["Déconnecte ton compte iCloud, puis « Effacer contenu et réglages »" if s.mac else "Retire ton compte Google, puis « Powerwash »" if s.chromebook
                    else "Déconnecte ton compte Microsoft, puis « Réinitialiser ce PC »",
                    "Teste les ports, le son et le Wi-Fi" if s.fixe else "Teste webcam, son, Wi-Fi, toutes les touches"])


def ecrire(type_: str, objet, valeur: float, defauts=()) -> Annonce:
    return de_pc(objet, valeur, defauts) if type_ == "pc" else {"ram": de_ram, "ssd": de_ssd}[type_](objet, valeur)


def message(a: Annonce) -> str:
    """Prêt à copier dans Discord."""
    desc = re.sub(r"\n{2,}", "\n", a.description)
    suite = "\n-# Ce qui est entre [crochets] : garde-le seulement si c'est vrai, et enlève les crochets."
    return (f"**Titre**\n```\n{a.titre}\n```**Description**\n```\n{desc}\n```**Prix** : affiche {a.afficher:.0f} €, accepte {a.accepter:.0f} €.\n"
            "**Photos** :\n" + "\n".join(f"• {p}" for p in a.photos) + "\n**Avant de publier** :\n" + "\n".join(f"• {p}" for p in a.a_verifier) + suite)
