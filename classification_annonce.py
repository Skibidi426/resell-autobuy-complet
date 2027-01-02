"""Classification iPhone sans accès réseau. Une valeur None signifie « non renseigné »."""
import re

import filtre_iphone as filtre
from lecture_description import lire
from analyse_claude import analyser_annonce_claude, annonce_achat, pas_un_telephone


# Compléments linguistiques aux détecteurs communs, sans déduire un état du silence.
COMPOSANTS = {
    "ecran": (r"ecran|screen|display|pantalla|schermo", "ecran_casse"),
    "tactile": (r"tactile|touch(?:screen)?|tactil", "tactile_hs"),
    "face_id": (r"face\s*id", "face_id_hs"),
    "cameras": (r"cameras?|kameras?|camaras?|appareil photo|fotocamera", "camera_hs"),
    "chassis": (r"chassis|cadre|frame|rahmen|telaio|marco", "chassis_plie"),
    "port_charge": (r"port(?: de charge)?|connecteur de charge|charging port|ladebuchse|puerto de carga", "connecteur_charge"),
}
HS = (r"hs|casse\w*|fissure\w*|defectueux|broken|cracked|defekt|kaputt|rot[ao]|rott[ao]|"
      r"ne fonctionne (?:plus|pas)|doesn[ ']?t work|not working|no funciona|non funziona|"
      r"funktioniert nicht|plie|tordu|bent|verbogen|doblado|piegato")
OK = r"ok|intact\w*|fonctionnel\w*|fonctionne(?: bien)?|works|working|funciona|funziona|funktioniert"
REFUS = {
    "activation": r"activation lock(?:ed)?|activation bloquee|bloqueo de activacion|aktivierungssperre",
    "vole": r"stolen|gestohlen|robado|rubato",
    "carte_mere": r"(?:dead|fried) (?:motherboard|logic board)|carte mere (?:morte|grillee|hs)",
    "oxyde": r"oxydation|water damage|wasserschaden|danno da acqua|danos por agua",
    "clone": r"replica|fake|falschung|contrefacon",
}


def _texte(valeur):
    t = filtre.normaliser(valeur).replace("’", "'")
    t = re.sub(r"\b(battery|batteria|bateria|akku)(?: health|zustand| kapazitat)?\b", "batterie", t)
    t = re.sub(r"\b(pro)[- ]+max\b", "pro max", t)
    t = re.sub(r"(iphone\s*\d{2})\s*\+", r"\1 plus", t)
    t = re.sub(r"\b(iphone\s*\d{2})[- ]+(?=mini|pro|plus)", r"\1 ", t)
    return re.sub(r"\s+", " ", t)


def _unique(valeurs, champ, conflits):
    valeurs = list(dict.fromkeys(v for v in valeurs if v))
    if len(valeurs) > 1:
        conflits.append(champ)
    return valeurs[0] if len(valeurs) == 1 else None


def _identite(sources, conflits):
    modeles, capacites, batteries = [], [], []
    for t in sources:
        # Chercher toutes les mentions, pas seulement la première du titre.
        for m in re.finditer(r"\bi\s*phone\s*\d{2}\s*(?:pro\s*max|pro|plus|mini|max|air|se|e)?\b", t):
            modele = filtre.detecter_modele(m.group())
            if not modele or re.search(r"\d\s*max$", m.group()):
                conflits.append("variante incertaine")
            else:
                modeles.append(modele)
        for m in re.finditer(r"\b\d+\s*(?:go?|gb|to|tb)\b", t):
            capacites.append(filtre.detecter_stockage(m.group()))
        for fragment in re.split(r"(?=\bbatterie\b)", t):
            batteries.append(filtre.detecter_batterie(fragment))
        batteries.append(filtre.detecter_batterie(t))
    modele = _unique(modeles, "modele", conflits)
    stockage = _unique(capacites, "stockage_go", conflits)
    batterie = _unique(batteries, "batterie_pct", conflits)
    if modele == "iPhone 15 Pro Max" and stockage and stockage < 256:
        conflits.append("iPhone 15 Pro Max : minimum 256 Go")
    return modele, stockage, batterie


def _rejet(titre, description, titre_brut="", description_brut="", claude=None):
    if claude and claude.get("rejet"):
        return claude["rejet"]
    if annonce_achat(titre_brut or titre, description_brut or description):
        return "recherche"
    if pas_un_telephone(titre_brut or titre, description_brut or description):
        return "accessoire"
    texte = titre + " " + description
    if re.match(r"^(?:je |j )?(?:recherche|cherche|achete|looking for|wanted|suche|cerco|busco|compro)\b", titre):
        return "recherche"
    sans_negation = re.sub(
        r"\b(?:no|sans|pas de|kein|sin|senza) (?:blocage |blocco |bloqueo |sperre )?icloud(?: lock)?\b|"
        r"\bicloud (?:deconnecte|retire|unlocked|off|removed|libre|clean|debloque)\b", "", texte)
    flags = filtre.red_flags(sans_negation)
    for flag in flags:
        if flag in {"icloud", "activation", "compte_apple", "vole", "carte_mere", "oxyde", "clone"}:
            return flag
    for motif, expression in REFUS.items():
        for m in re.finditer(rf"\b(?:{expression})\b", texte):
            if not re.search(r"(?:no |not |sans |pas d[e'] ?|aucune |kein |sin |senza )$", texte[:m.start()]):
                return motif
    return None


def classifier(titre, description, attributs=None, seuil_batterie=82):
    """Renvoie le motif de rejet ou None, et un indicateur de revue humaine."""
    attrs = attributs or {}
    titre_brut, description_brut = str(titre or ""), str(description or "")
    claude = analyser_annonce_claude(titre_brut, description_brut, seuil_batterie=seuil_batterie)
    titre, description = _texte(titre_brut), _texte(description_brut)
    sources = [titre, description]
    if attrs.get("modele"):
        modele = _texte(attrs["modele"])
        sources.append(modele if "iphone" in modele else "iphone " + modele)
    for cle, unite in (("stockage_go", "go"), ("stockage", "go"), ("batterie_pct", "%")):
        if attrs.get(cle) is not None:
            v = _texte(attrs[cle])
            sources.append(("batterie " if unite == "%" else "") + v + (unite if v.isdigit() else ""))
    conflits = []
    modele, stockage, batterie = _identite(sources, conflits)
    texte = " ; ".join([titre, description] + [
        cle.replace("_", " ") + " " + _texte(attrs[cle]) for cle in COMPOSANTS if attrs.get(cle)
    ])
    if batterie is None and claude.get("batterie_pct") is not None:
        batterie = claude["batterie_pct"]
    lecture = lire(titre, description)
    rejet = _rejet(titre, description, titre_brut=titre_brut, description_brut=description_brut, claude=claude)
    pannes = set(lecture["defauts"]) | set(filtre.defauts_reparables(texte, batterie)) | set(claude.get("pannes") or ())
    composants = {}
    for cle, (organe, panne) in COMPOSANTS.items():
        prefixe = rf"\b(?:{organe})\b\s*[:=-]?\s*(?:(?:est|is|ist) )?"
        probleme = re.search(prefixe + rf"(?:{HS})\b", texte)
        sain = re.search(prefixe + rf"(?:{OK})\b(?! (?:nicht|pas|plus))", texte)
        if probleme:
            pannes.add(panne)
        if panne in pannes and sain:
            conflits.append(cle)
        composants[cle] = "hs" if panne in pannes else "ok" if sain else None

    # Les anciens barèmes regroupent tactile et dalle, châssis et dos.
    # Pour le diagnostic, ne compter le deuxième composant que s'il est cité.
    if "tactile_hs" in pannes and not re.search(r"\b(ecran|screen|display|vitre|schermo|pantalla)\b", texte):
        pannes.discard("ecran_casse")
        composants["ecran"] = None
    if "chassis_plie" in pannes and not re.search(r"\b(dos|arriere|back|retro|ruckseite|trasera)\b", texte):
        pannes.discard("dos_casse")
    if re.search(r"\b(?:ne s ?allume (?:pas|plus)|ne demarre (?:pas|plus)|won t turn on|"
                 r"non si accende|no enciende|geht nicht an|doesn t turn on)\b", texte):
        pannes.add("ne_demarre_plus")
    if re.search(r"\b(?:panne inconnue|probleme inconnu|pour pieces|unknown fault|a diagnostiquer)\b", texte):
        pannes.add("autre_panne")
    if batterie is not None and batterie < int(seuil_batterie):
        pannes.add("batterie_faible")
    # « Écran cassé, sinon tout fonctionne » n'est pas une contradiction : la casse est dite, le reste marche.
    if pannes and (re.search(r"\b(?:aucun defaut|no defects)\b", texte)
                   or (re.search(r"\btout fonctionne\b", texte) and pannes - {"ecran_casse", "batterie_faible"})):
        conflits.append("etat general")
    etat = attrs.get("etat_cosmetique") or attrs.get("etat")
    if not etat:
        m = re.search(r"\b(?:comme neuf|parfait etat|tres bon etat|bon etat|etat correct|"
                      r"mauvais etat|like new|very good condition|wie neu|come nuovo|como nuevo)\b", texte)
        etat = m.group() if m else None
    historique = None
    if re.search(r"\b(?:jamais repare\w*|never repaired|aucune reparation)\b", texte):
        historique = False
    if re.search(r"\b(?:ecran|batterie|screen|vitre|dos|camera)\s+(?:a ete )?"
                 r"(?:changee?|remplacee?|reparee?|replaced)\b", texte):
        if historique is False:
            conflits.append("historique_reparation")
        historique = True
    non_origine = None
    if re.search(r"\b(?:non (?:original\w*|officiel\w*|d origine)|pas d origine|aftermarket|non-original)\b", texte):
        non_origine = True
    elif claude.get("non_origine"):
        non_origine = True
    elif re.search(r"\b(?:tout d origine|toutes les pieces d origine|all original)\b", texte):
        non_origine = False
    resultat = dict(modele=modele, stockage_go=stockage, etat_cosmetique=etat,
                    batterie_pct=batterie, **composants, historique_reparation=historique,
                    pieces_non_originales=non_origine)
    manque = [k for k, valeur in resultat.items() if valeur is None]
    if not rejet:
        if "face_id_hs" in pannes:
            rejet = "face_id"
        elif "ne_demarre_plus" in pannes:
            rejet = "ne_demarre_plus"
        elif re.search(r"\b(?:whatsapp|telegram|western union|hors plateforme|hors vinted|paypal|virement|prix fictif)\b", texte):
            rejet = "arnaque"
    suspect = bool(claude.get("suspect") or re.search(r"\b(?:whatsapp|telegram|western union|hors plateforme|prix fictif)\b", texte))
    sensible = {"autre_panne", "face_id_hs", "chassis_plie", "ne_demarre_plus", "pour_pieces"}
    revue = bool(conflits or not modele or not stockage or suspect or sensible.intersection(pannes)
                 or claude.get("revue_signaux")
                 or (lecture["graves"] and not rejet) or (lecture["refus"] and not pannes and not rejet))
    score = 100 - 5 * len(manque) - 15 * len(conflits) - 15 * (not modele) - 10 * (not stockage)
    resultat.update(pannes=sorted(pannes), infos_manquantes=manque,
                    contradictions=list(dict.fromkeys(conflits)), confiance=max(0, score),
                    rejet=rejet, revue_manuelle=revue)
    return resultat
