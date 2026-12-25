"""Contrôle qualité technique iPhone (14 points) et certificat de revente.

Enregistre un diagnostic avant publication : modèle, IMEI / n° de série
optionnel, santé batterie, état cosmétique et 14 points de contrôle.
Calcule le statut (prêt revente / à reprendre), le grade A+→C, un
paragraphe Vinted et une fiche HTML imprimable hors-ligne, échappée
anti-XSS. JSON atomique, fuseau Europe/Paris avec repli sans tzdata.
Aucun secret, aucun appel réseau.
"""
from __future__ import annotations

import html
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path

from fichiers import ecrire_json, lire_json
from securite_vinted import FUSEAU

FICHIER_DEFAUT = Path("simulation") / "diagnostics_iphone.json"

POINTS = (
    "face_id",
    "true_tone",
    "ecran_tactile",
    "cameras",
    "micros_hp",
    "reseau_sim",
    "wifi_bt",
    "charge_port",
    "boutons",
    "vibreur",
    "batterie_ok",
    "icloud_off",
    "etancheite_joint",
    "nettoyage_complet",
)

LIBELLES_POINTS = {
    "face_id": "Face ID / Touch ID",
    "true_tone": "True Tone",
    "ecran_tactile": "Écran et tactile",
    "cameras": "Caméras avant / arrière",
    "micros_hp": "Micros et haut-parleurs",
    "reseau_sim": "Réseau et SIM",
    "wifi_bt": "Wi-Fi et Bluetooth",
    "charge_port": "Port de charge",
    "boutons": "Boutons",
    "vibreur": "Vibreur",
    "batterie_ok": "Batterie fonctionnelle",
    "icloud_off": "iCloud / Localiser désactivé",
    "etancheite_joint": "Joint d'étanchéité",
    "nettoyage_complet": "Nettoyage complet",
}

# Points dont l'échec interdit la mise en vente.
POINTS_BLOQUANTS = frozenset(
    {"icloud_off", "charge_port", "ecran_tactile", "face_id", "reseau_sim"}
)

# Points non bloquants : l'échec n'empêche pas la vente, mais l'annonce le dit.
DEFAUTS_ANNONCE = {
    "true_tone": "True Tone absent",
    "cameras": "défaut sur une caméra",
    "micros_hp": "défaut de micro ou de haut-parleur",
    "wifi_bt": "défaut Wi-Fi ou Bluetooth",
    "boutons": "un bouton répond mal",
    "vibreur": "vibreur hors service",
    "batterie_ok": "batterie à remplacer",
    "etancheite_joint": "étanchéité non garantie",
}

# Une fonction en panne se vend, mais jamais avec une note A dans l'annonce.
FONCTIONS_NOTE_A = ("cameras", "micros_hp", "wifi_bt", "boutons", "vibreur", "batterie_ok")

STATUTS = ("pret_revente", "a_reprendre")
GRADES = ("A+", "A", "B", "C")
COSMETIQUES = ("excellent", "tres_bon", "bon", "correct", "use")

MODELES = (
    "iPhone 11",
    "iPhone 11 Pro",
    "iPhone 11 Pro Max",
    "iPhone 12",
    "iPhone 12 mini",
    "iPhone 12 Pro",
    "iPhone 12 Pro Max",
    "iPhone 13",
    "iPhone 13 mini",
    "iPhone 13 Pro",
    "iPhone 13 Pro Max",
    "iPhone 14",
    "iPhone 14 Plus",
    "iPhone 14 Pro",
    "iPhone 14 Pro Max",
    "iPhone 15",
    "iPhone 15 Plus",
    "iPhone 15 Pro",
    "iPhone 15 Pro Max",
)

_ALIAS_MODELE = {m.lower(): m for m in MODELES}
_ALIAS_COSMETIQUE = {
    "excellent": "excellent",
    "comme_neuf": "excellent",
    "comme neuf": "excellent",
    "a+": "excellent",
    "parfait": "excellent",
    "tres_bon": "tres_bon",
    "très_bon": "tres_bon",
    "tres bon": "tres_bon",
    "très bon": "tres_bon",
    "tb": "tres_bon",
    "bon": "bon",
    "correct": "correct",
    "moyen": "correct",
    "use": "use",
    "usé": "use",
    "abime": "use",
    "abîmé": "use",
}
_VRAI = frozenset(
    {"1", "true", "oui", "ok", "pass", "conforme", "bon", "fonctionnel", "vrai"}
)
_FAUX = frozenset(
    {"0", "false", "non", "ko", "fail", "hs", "nok", "echec", "échec", "faux"}
)
_IMEI_CHIFFRES = re.compile(r"^\d{15}$")
_SERIE_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ /-]{1,62}$")
_ID_OK = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

_VERROU = threading.Lock()


class DiagnosticIntrouvable(ValueError):
    """Diagnostic demandé introuvable."""


def maintenant_paris(maintenant=None):
    if maintenant is None:
        return datetime.now(FUSEAU)
    if isinstance(maintenant, datetime):
        if maintenant.tzinfo is None:
            return maintenant.replace(tzinfo=FUSEAU)
        return maintenant.astimezone(FUSEAU)
    try:
        ts = float(maintenant)
    except (TypeError, ValueError):
        return datetime.now(FUSEAU)
    if ts > 1e12:
        ts = ts / 1000.0
    return datetime.fromtimestamp(ts, FUSEAU)


def _iso(maintenant=None):
    return maintenant_paris(maintenant).isoformat()


def _texte(valeur, maxi=180):
    return " ".join(str(valeur or "").split())[:maxi]


def _esc(valeur):
    return html.escape(str(valeur if valeur is not None else ""), quote=True)


def luhn_valide(numero):
    texte = str(numero or "")
    if not texte.isdigit() or not texte:
        return False
    total = 0
    for i, ch in enumerate(reversed(texte)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def valider_imei(valeur):
    chiffres = re.sub(r"\D", "", str(valeur or ""))
    if not _IMEI_CHIFFRES.fullmatch(chiffres):
        raise ValueError("IMEI : 15 chiffres requis")
    if not luhn_valide(chiffres):
        raise ValueError("IMEI invalide (formule de Luhn)")
    return chiffres


def valider_serie(valeur):
    texte = " ".join(str(valeur or "").split())
    if not texte:
        return ""
    if any(c in texte for c in "<>\"'`\\;{}[]"):
        raise ValueError("Numéro de série invalide")
    if not _SERIE_OK.fullmatch(texte):
        raise ValueError("Numéro de série / référence invalide")
    return texte


def normaliser_modele(valeur):
    texte = " ".join(str(valeur or "").split())
    if not texte:
        raise ValueError("Modèle iPhone requis")
    trouve = _ALIAS_MODELE.get(texte.lower())
    if trouve:
        return trouve
    # Tolère "iphone13" / "iPhone 13 128Go". Plus long d'abord (Pro Max avant Pro).
    compact = texte.lower().replace(" ", "")
    for modele in sorted(MODELES, key=lambda m: len(m), reverse=True):
        cle = modele.lower().replace(" ", "")
        if compact.startswith("iphone") and (cle in compact or compact == cle):
            return modele
    raise ValueError("Modèle iPhone 11–15 requis")


def normaliser_cosmetique(valeur, defaut="bon"):
    if valeur in (None, ""):
        return defaut
    brut = str(valeur).strip().lower().replace("-", "_")
    brut_espace = " ".join(brut.replace("_", " ").split())
    if brut in _ALIAS_COSMETIQUE:
        return _ALIAS_COSMETIQUE[brut]
    if brut_espace in _ALIAS_COSMETIQUE:
        return _ALIAS_COSMETIQUE[brut_espace]
    raise ValueError("État cosmétique inconnu")


def _batterie_pct(valeur):
    if valeur in (None, ""):
        raise ValueError("Santé batterie (%) requise")
    try:
        n = int(round(float(str(valeur).strip().replace(",", ".").replace("%", ""))))
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Santé batterie invalide") from exc
    if n < 0 or n > 100:
        raise ValueError("Santé batterie hors bornes (0–100 %)")
    return n


def point_ok(valeur):
    """True si le point de contrôle est réussi."""
    if valeur in (True, 1):
        return True
    if valeur in (False, 0, None, ""):
        return False
    if isinstance(valeur, dict):
        if "ok" in valeur:
            return point_ok(valeur.get("ok"))
        if "statut" in valeur:
            return point_ok(valeur.get("statut"))
        if "present" in valeur:
            return point_ok(valeur.get("present"))
    texte = str(valeur).strip().lower()
    if texte in _VRAI:
        return True
    if texte in _FAUX:
        return False
    return False


def normaliser_points(brut):
    brut = brut if isinstance(brut, dict) else {}
    out = {}
    for cle in POINTS:
        out[cle] = bool(point_ok(brut.get(cle)))
    return out


def points_bloquants_echoues(points):
    points = points or {}
    return [cle for cle in POINTS if cle in POINTS_BLOQUANTS and not points.get(cle)]


def statut_qualite(points):
    """pret_revente, ou a_reprendre si un point bloquant échoue."""
    if points_bloquants_echoues(points):
        return "a_reprendre"
    return "pret_revente"


def calculer_grade(points, batterie_pct, cosmetique):
    """Grade A+ / A / B / C selon points, batterie et cosmétique."""
    points = points or {}
    batterie_pct = int(batterie_pct or 0)
    cosmetique = str(cosmetique or "bon")
    if statut_qualite(points) == "a_reprendre":
        return "C"
    nb_fail = sum(1 for cle in POINTS if not points.get(cle))
    if (
        nb_fail == 0
        and batterie_pct >= 90
        and cosmetique == "excellent"
        and points.get("batterie_ok")
    ):
        return "A+"
    if (
        nb_fail <= 1
        and batterie_pct >= 85
        and cosmetique in ("excellent", "tres_bon")
        and all(points.get(cle) for cle in FONCTIONS_NOTE_A)
    ):
        return "A"
    if nb_fail <= 3 and batterie_pct >= 80:
        return "B"
    return "C"


def _id_diagnostic(valeur):
    texte = str(valeur or "").strip()
    if not texte:
        return uuid.uuid4().hex[:16]
    if not _ID_OK.fullmatch(texte):
        raise ValueError("Identifiant de diagnostic invalide")
    return texte


def _identifiant_optionnel(data):
    imei = data.get("imei")
    serie = data.get("numero_serie") or data.get("serial") or data.get("sn")
    ident = data.get("identifiant") or data.get("imei_sn")
    if imei not in (None, ""):
        return valider_imei(imei), "imei"
    if ident not in (None, ""):
        chiffres = re.sub(r"\D", "", str(ident))
        if _IMEI_CHIFFRES.fullmatch(chiffres) and len(str(ident).strip()) <= 20:
            return valider_imei(ident), "imei"
        return valider_serie(ident), "serie"
    if serie not in (None, ""):
        return valider_serie(serie), "serie"
    return "", ""


def texte_annonce_vinted(fiche):
    """Paragraphe français naturel, prêt à coller dans l'annonce Vinted."""
    fiche = fiche or {}
    modele = fiche.get("modele") or "iPhone"
    batterie = int(fiche.get("batterie_pct") or 0)
    grade = fiche.get("grade") or "C"
    cosmetique = fiche.get("etat_cosmetique") or "bon"
    points = fiche.get("points") or {}
    statut = fiche.get("statut") or statut_qualite(points)
    libelle_cosmo = {
        "excellent": "comme neuf, sans marque visible",
        "tres_bon": "très bon, micro-traces d'usage seulement",
        "bon": "bon état général, traces légères possibles",
        "correct": "correct, traces d'usage visibles",
        "use": "usé, traces d'usage marquées",
    }.get(cosmetique, "bon état général")
    if statut != "pret_revente":
        bloques = points_bloquants_echoues(points)
        noms = ", ".join(LIBELLES_POINTS.get(c, c) for c in bloques) or "un point bloquant"
        return (
            f"{modele} contrôlé en atelier : la revente est suspendue. "
            f"Point(s) à reprendre avant publication : {noms}. "
            "L'annonce ne sera publiée qu'après un nouveau contrôle qualité complet."
        )
    details = []
    if points.get("face_id"):
        details.append("Face ID opérationnel")
    if points.get("true_tone"):
        details.append("True Tone actif")
    if points.get("icloud_off"):
        details.append("iCloud et Localiser désactivés")
    if points.get("charge_port"):
        details.append("charge testée")
    if points.get("cameras"):
        details.append("caméras vérifiées")
    suite = ", ".join(details) if details else "fonctions essentielles vérifiées"
    defauts = [texte for cle, texte in DEFAUTS_ANNONCE.items() if not points.get(cle)]
    conclusion = (
        f"À savoir avant l'achat : {', '.join(defauts)}. "
        if defauts
        else "Téléphone prêt à l'emploi, testé pour un usage quotidien serein. "
    )
    return (
        f"{modele} réparé et contrôlé en atelier, grade {grade}. "
        f"Santé de batterie mesurée à {batterie} %. État cosmétique : {libelle_cosmo}. "
        f"Contrôle technique en 14 points effectué avant mise en vente : {suite}. "
        f"{conclusion}"
        "N'hésitez pas si vous souhaitez une précision avant l'achat."
    )


def fiche_html(fiche, maintenant=None):
    """Certificat qualité HTML imprimable, échappement strict, 100 % hors-ligne."""
    fiche = enrichir_diagnostic(fiche, maintenant=maintenant)
    quand = maintenant_paris(maintenant)
    horo = quand.strftime("%d/%m/%Y %H:%M:%S")
    points = fiche.get("points") or {}
    lignes = []
    for cle in POINTS:
        ok = bool(points.get(cle))
        etat = "conforme" if ok else "à reprendre"
        bloquant = "oui" if cle in POINTS_BLOQUANTS else "non"
        lignes.append(
            "<tr>"
            f"<td>{_esc(LIBELLES_POINTS[cle])}</td>"
            f"<td>{_esc(etat)}</td>"
            f"<td>{_esc(bloquant)}</td>"
            "</tr>"
        )
    ident = fiche.get("identifiant") or "non renseigné"
    texte = fiche.get("texte_vinted") or texte_annonce_vinted(fiche)
    statut_lib = (
        "Prêt à la revente" if fiche.get("statut") == "pret_revente" else "À reprendre"
    )
    return (
        "<!DOCTYPE html>\n"
        '<html lang="fr">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>Certificat qualité {_esc(fiche.get('id') or '')}</title>\n"
        "<style>\n"
        "body{font-family:Georgia,serif;margin:24px;color:#111;background:#fff;}\n"
        "h1{font-size:1.4rem;margin:0 0 8px;}\n"
        "table{border-collapse:collapse;width:100%;margin:12px 0;}\n"
        "th,td{border:1px solid #ccc;padding:6px 8px;text-align:left;vertical-align:top;}\n"
        "th{background:#f4f4f4;}\n"
        "pre{white-space:pre-wrap;border:1px solid #ddd;padding:12px;background:#fafafa;}\n"
        ".meta{color:#444;font-size:0.95rem;}\n"
        ".grade{font-size:1.6rem;font-weight:bold;}\n"
        "@media print{body{margin:12px;} pre{border:none;padding:0;}}\n"
        "</style>\n"
        "</head>\n"
        "<body>\n"
        "<h1>Certificat qualité iPhone</h1>\n"
        f'<p class="meta">Édité le {_esc(horo)} (Europe/Paris) · hors-ligne · '
        f"diagnostic {_esc(fiche.get('id') or '')}</p>\n"
        f'<p class="grade">Grade {_esc(fiche.get("grade") or "C")} · {_esc(statut_lib)}</p>\n'
        "<table>\n"
        "<tbody>\n"
        f"<tr><th>Modèle</th><td>{_esc(fiche.get('modele') or '')}</td></tr>\n"
        f"<tr><th>IMEI / S/N</th><td>{_esc(ident)}</td></tr>\n"
        f"<tr><th>Santé batterie</th><td>{_esc(fiche.get('batterie_pct') or 0)} %</td></tr>\n"
        f"<tr><th>État cosmétique</th><td>{_esc(fiche.get('etat_cosmetique') or '')}</td></tr>\n"
        f"<tr><th>Statut qualité</th><td>{_esc(fiche.get('statut') or '')}</td></tr>\n"
        f"<tr><th>Grade</th><td>{_esc(fiche.get('grade') or '')}</td></tr>\n"
        f"<tr><th>Contrôlé le</th><td>{_esc(fiche.get('controle_at') or '')}</td></tr>\n"
        "</tbody>\n"
        "</table>\n"
        "<h2>Contrôle technique 14 points</h2>\n"
        "<table>\n"
        "<thead><tr><th>Point</th><th>Résultat</th><th>Bloquant</th></tr></thead>\n"
        "<tbody>\n"
        + "\n".join(lignes)
        + "\n</tbody>\n"
        "</table>\n"
        "<h2>Texte annonce Vinted</h2>\n"
        f"<pre>{_esc(texte)}</pre>\n"
        "</body>\n"
        "</html>\n"
    )


def enrichir_diagnostic(fiche, maintenant=None):
    fiche = dict(fiche or {})
    points = normaliser_points(fiche.get("points") or fiche)
    fiche["points"] = points
    fiche["statut"] = statut_qualite(points)
    try:
        batterie = int(fiche.get("batterie_pct") or 0)
    except (TypeError, ValueError):
        batterie = 0
    cosmetique = fiche.get("etat_cosmetique") or "bon"
    fiche["grade"] = calculer_grade(points, batterie, cosmetique)
    fiche["points_bloquants_echoues"] = points_bloquants_echoues(points)
    fiche["nb_points_ok"] = sum(1 for cle in POINTS if points.get(cle))
    fiche["texte_vinted"] = texte_annonce_vinted(fiche)
    fiche["fuseau"] = "Europe/Paris"
    if maintenant is not None and not fiche.get("controle_at"):
        fiche["controle_at"] = _iso(maintenant)
    return fiche


def valider_diagnostic(data, precedent=None, maintenant=None):
    if not isinstance(data, dict):
        raise ValueError("Diagnostic iPhone invalide")
    precedent = precedent if isinstance(precedent, dict) else {}
    fusion = dict(precedent)
    for cle, valeur in data.items():
        if valeur is not None:
            fusion[cle] = valeur
    modele = normaliser_modele(fusion.get("modele") or fusion.get("titre"))
    identifiant, type_id = _identifiant_optionnel(fusion)
    batterie = _batterie_pct(
        fusion.get("batterie_pct", fusion.get("sante_batterie", fusion.get("batterie")))
    )
    cosmetique = normaliser_cosmetique(
        fusion.get("etat_cosmetique") or fusion.get("cosmetique") or fusion.get("etat")
    )
    source_points = fusion.get("points")
    if not isinstance(source_points, dict):
        source_points = {cle: fusion.get(cle) for cle in POINTS if cle in fusion}
        if precedent.get("points") and not source_points:
            source_points = precedent.get("points")
    # batterie_ok : si absent, déduit de la santé (>= 80 %).
    if "batterie_ok" not in source_points and "batterie_ok" not in fusion:
        source_points = dict(source_points)
        source_points["batterie_ok"] = batterie >= 80
    points = normaliser_points(source_points)
    maintenant_iso = _iso(maintenant)
    fiche = dict(
        id=_id_diagnostic(fusion.get("id") or precedent.get("id")),
        modele=modele,
        identifiant=identifiant,
        type_identifiant=type_id,
        batterie_pct=batterie,
        etat_cosmetique=cosmetique,
        points=points,
        notes=_texte(fusion.get("notes") or "", 400),
        reference_lot=_texte(
            fusion.get("reference_lot") or fusion.get("lot") or fusion.get("article_crm_id") or "",
            64,
        ),
        cree_at=precedent.get("cree_at") or maintenant_iso,
        controle_at=maintenant_iso,
        maj_at=maintenant_iso,
        fuseau="Europe/Paris",
    )
    return enrichir_diagnostic(fiche, maintenant=maintenant)


def chemin_stockage(root=None, chemin=None):
    if chemin:
        return Path(chemin)
    if root is None:
        return FICHIER_DEFAUT
    return Path(root) / FICHIER_DEFAUT


def _vide():
    return {"version": 1, "diagnostics": []}


def charger_diagnostics(root=None, chemin=None):
    cible = chemin_stockage(root, chemin)
    if not cible.is_file():
        return _vide()
    try:
        data = lire_json(cible)
    except FileNotFoundError:
        return _vide()
    except (OSError, ValueError, TypeError):
        return _vide()
    if not isinstance(data, dict):
        return _vide()
    diagnostics = data.get("diagnostics")
    if not isinstance(diagnostics, list):
        diagnostics = []
    propres = [d for d in diagnostics if isinstance(d, dict)]
    return {"version": int(data.get("version") or 1), "diagnostics": propres}


def sauver_diagnostics(data, root=None, chemin=None):
    cible = chemin_stockage(root, chemin)
    cible.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "diagnostics": list((data or {}).get("diagnostics") or []),
    }
    ecrire_json(cible, payload, indent=2)
    return payload


def enregistrer_diagnostic(data, root=None, chemin=None, maintenant=None):
    """Crée ou met à jour un diagnostic. Écriture JSON atomique."""
    if not isinstance(data, dict):
        raise ValueError("Corps JSON attendu")
    with _VERROU:
        stock = charger_diagnostics(root, chemin)
        ident = str(data.get("id") or "").strip()
        precedent = None
        if ident:
            for fiche in stock["diagnostics"]:
                if str(fiche.get("id")) == ident:
                    precedent = fiche
                    break
        fiche = valider_diagnostic(data, precedent=precedent, maintenant=maintenant)
        restants = [d for d in stock["diagnostics"] if str(d.get("id")) != fiche["id"]]
        restants.append(fiche)
        restants.sort(key=lambda d: str(d.get("maj_at") or ""), reverse=True)
        sauver_diagnostics({"diagnostics": restants}, root=root, chemin=chemin)
    return fiche


def trouver_diagnostic(ident, root=None, chemin=None):
    ident = str(ident or "").strip()
    if not ident:
        raise ValueError("Identifiant de diagnostic requis")
    for fiche in charger_diagnostics(root, chemin).get("diagnostics") or []:
        if str(fiche.get("id")) == ident:
            return dict(fiche)
    raise DiagnosticIntrouvable("Diagnostic iPhone introuvable")


def lister_diagnostics(root=None, chemin=None, maintenant=None):
    stock = charger_diagnostics(root, chemin)
    fiches = [enrichir_diagnostic(d, maintenant=maintenant) for d in stock.get("diagnostics") or []]
    prets = [d for d in fiches if d.get("statut") == "pret_revente"]
    reprendre = [d for d in fiches if d.get("statut") == "a_reprendre"]
    grades = {g: 0 for g in GRADES}
    for fiche in fiches:
        grade = fiche.get("grade")
        if grade in grades:
            grades[grade] += 1
    return dict(
        ok=True,
        diagnostics=fiches,
        nb=len(fiches),
        nb_prets=len(prets),
        nb_a_reprendre=len(reprendre),
        prets=prets,
        a_reprendre=reprendre,
        grades=grades,
        fuseau="Europe/Paris",
        fichier=str(chemin_stockage(root, chemin)),
    )


def payload_diagnostics(root, cfg=None, query=None, chemin=None, maintenant=None):
    cfg = cfg or {}
    payload = lister_diagnostics(root, chemin=chemin, maintenant=maintenant)
    payload["modeles"] = list(MODELES)
    payload["cosmetiques"] = list(COSMETIQUES)
    payload["points_controle"] = [
        dict(cle=cle, libelle=LIBELLES_POINTS[cle], bloquant=cle in POINTS_BLOQUANTS) for cle in POINTS
    ]
    payload["dry_run"] = bool(cfg.get("dry_run", True))
    payload["source_annonces"] = str(cfg.get("source_annonces", "dossier"))
    payload["autocop"] = bool(cfg.get("autocop", False))
    return payload


def payload_fiche_html(root, ident, chemin=None, maintenant=None):
    fiche = trouver_diagnostic(ident, root=root, chemin=chemin)
    return fiche_html(fiche, maintenant=maintenant)
