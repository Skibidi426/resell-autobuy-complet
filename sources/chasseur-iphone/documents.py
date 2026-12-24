"""
Refait tous les documents à partager à partir du code actuel : les notes Obsidian, le ZIP du code et le fichier unique.
Rien de secret n'y entre : token vide, code de l'autobuy vide, pas de base ni de journal.

    python documents.py
"""
from __future__ import annotations

import re
import subprocess
import sys
import zipfile
from datetime import date
from pathlib import Path

import moteur

ICI = Path(__file__).parent
SORTIE = ICI.parent
NOTES = SORTIE / "pour_ton_obsidian" / "06 Resell bot"
JOUR = f"{date.today():%d/%m/%Y}"

FAMILLES = {
    "Le cœur": ["bot.py", "moteur.py", "vinted.py", "discord_bot.py", "eclair.py", "autobuy.py", "simulation.py", "lecture_vinted.py", "autocop.py", "chrome_local.py", "config.toml"],
    "iPhone": ["analyse.py", "pieces.py", "graphique.py"],
    "RAM": ["ram.py", "references.py", "moteur_ram.py", "ram_discord.py"],
    "SSD": ["ssd.py", "moteur_ssd.py", "ssd_discord.py"],
    "PC": ["pc.py", "moteur_pc.py", "pc_discord.py"],
    "Vendre et négocier": ["ventes.py", "ventes_discord.py", "annonce.py", "brouillons.py", "brouillons_discord.py", "brouillons_pc.py", "questions.py", "nego.py", "nego_x2.py", "nego_ia.py", "nego_envoi.py", "nego_suite.py", "nego_scripts.json", "nego_discord.py", "tableau.py", "tableau_modele.html"],
    "CRM et expert": ["crm_local.py", "crm_stock.py", "crm_flux.py", "crm_conseil.py", "crm_lecture.py", "crm_depenses.py", "crm_export.py", "crm_corbeille.py", "crm_seul.py", "expert_mobile.py", "expert_discord.py", "discord_brouillons_seuls.py",
                      "atelier.html", "atelier.css", "atelier.js", "atelier_flux.js", "modeles_atelier.json", "service.py", "service.bat", "ouvrir_crm.bat", "crm_demo.py", "demo_crm.bat"],
    "L'extension AUTOBUY": ["autobuy_extension/manifest.json", "autobuy_extension/fond.js", "autobuy_extension/config.js", "autobuy_extension/INSTALLER.txt"],
    "Outils": ["toutes_discord.py", "tri.py", "tri_regles.json", "veille.py", "alarme.py", "envoi.py", "sauvegarde.py", "documents.py"],
    "Essais et travaux de nuit": ["discord_essais.py", "essai_connexion_edge.py", "comparatif_essais.py", "nuit_crm.py", "relais_crm.py"],
    "Tests": sorted(p.name for p in ICI.glob("tests_*.py")),
    "Installation": ["LISEZMOI.md", "requirements.txt", "installer.bat", "lancer.bat", "arreter.bat", "relancer.sh"],
}
LANGAGES = {".py": "python", ".toml": "toml", ".js": "javascript", ".json": "json", ".html": "html", ".bat": "bat", ".sh": "bash", ".md": "markdown", ".txt": "text"}


def oublies() -> list[str]:
    ranges = {f for noms in FAMILLES.values() for f in noms}
    return sorted(p.name for motif in ("*.py", "*.js", "*.bat") for p in ICI.glob(motif) if p.name not in ranges)


def milliers(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def contenu(nom: str) -> str:
    """Le fichier, sans ses secrets."""
    t = (ICI / nom).read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    if nom == "config.toml":
        t = re.sub(r'(?m)^(\s*token_discord\s*=\s*).*$', r'\1""', t)
        t = re.sub(r"(?m)^(\s*admins\s*=\s*)\[.*\]", r"\1[]", t)
    if nom.endswith("autobuy_extension/config.js"):
        t = re.sub(r'self\.SUJET = ".*"', 'self.SUJET = ""', t)
    return t


def role(nom: str) -> str:
    if nom == "config.toml":
        return "Réglages de départ et modèles suivis (token vide)"
    t = contenu(nom)
    m = re.match(r'\s*(?:"""|/\*)\s*\**\s*(.+?)(?:\.\s|\n\s*\**\s*\n|"""|\*/)', t, re.S) if nom.endswith((".py", ".js")) else None
    return re.sub(r"\s*\n\s*\**\s*", " ", m[1]).strip(" .*") if m else {"manifest.json": "Carte d'identité de l'extension", "INSTALLER.txt": "Comment installer l'extension", "LISEZMOI.md": "Le mode d'emploi complet",
                                                                      "tableau_modele.html": "La page du site, que tableau.py remplit"}.get(nom.split("/")[-1], "")


def secrets() -> list[str]:
    """Tout ce qui ne doit apparaître nulle part."""
    b = moteur.Base(moteur.charger_config())
    with b.cnx() as db:
        l = [r[0] for r in db.execute("SELECT valeur FROM reglages WHERE cle LIKE '%sujet%'")] + [str(r[0]) for r in db.execute("SELECT user_id FROM abonnes")]
    return [s for s in [b.cfg.token, *l, *map(str, b.cfg.admins)] if s and len(s) > 6]


def commandes() -> tuple[str, int]:
    titres = {"général": "Générales", "recherche": "Recherches iPhone", "reglage": "Réglages", "mp": "Messages privés", "filtre": "Filtres", "suivi": "Suivi des achats et ventes", "ram": "RAM", "ssd": "SSD", "pc": "PC",
              "alarme": "Alarme", "nego": "À négocier", "ventes": "Revendre", "autobuy": "AUTOBUY"}
    groupes, n = {}, 0
    for p in ("discord_bot.py", "ram_discord.py", "ssd_discord.py", "pc_discord.py", "nego_discord.py", "toutes_discord.py", "ventes_discord.py", "autobuy.py"):
        s = contenu(p)
        g = {m[1]: m[2] for m in re.finditer(r'(\w+) = app_commands\.Group\(name="(\w+)"', s)}
        for m in re.finditer(r'@(\w+)\.command\(name="(\w+)", description="((?:[^"\\]|\\.)*)"', s):
            nom = "/" + (f"{g[m[1]]} {m[2]}" if m[1] in g else m[2])
            groupes.setdefault(g.get(m[1], "général"), []).append((nom, m[3].replace(" (admins)", "").replace("|", "/"), "(admins)" in m[3]))
    t = ""
    for k, l in groupes.items():
        t += f"\n## {titres.get(k, k)}\n| Commande | Effet |\n|---|---|\n" + "".join(f"| `{a}` {'🔒' if c else ''} | {b} |\n" for a, b, c in l)
        n += len(l)
    return t, n


def reglages() -> str:
    b, s = moteur.Base(moteur.charger_config()), contenu("moteur.py")
    roles = {m[1]: m[2].strip() for m in re.finditer(r'^\s*"(\w+)": \(\w+, [^)]*\),\s*#\s*(.+)$', s, re.M)}
    anciens = {m[1]: m[2].strip() for m in re.finditer(r"^\| `(\w+)` \| [^|]* \| ([^|]*) \|$", (NOTES / "Resell bot - Réglages.md").read_text(encoding="utf-8"), re.M)}
    ici = {"ssd_actif": "surveiller les SSD", "ssd_marge": "marge pour une alerte dans le salon", "ssd_prix_min": "prix affiché minimum", "ssd_intervalle": "secondes entre deux tours", "ssd_port": "port compté pour un SSD"}
    familles = [("iPhone et général", lambda k: not k.startswith(("pc_", "ram_", "ssd_", "nego_", "alarme_", "autobuy_", "ventes_"))), ("RAM", "ram_"), ("SSD", "ssd_"), ("PC", "pc_"),
                ("À négocier", "nego_"), ("Tracker", "ventes_"), ("AUTOBUY", "autobuy_"), ("Alarme", "alarme_")]

    def val(v):
        return ("oui" if v else "non") if isinstance(v, bool) else f"{v:g}" if isinstance(v, (int, float)) else str(v)
    t = ""
    for titre, f in familles:
        t += f"## {titre}\n| Réglage | Valeur | Rôle |\n|---|---|---|\n"
        for k in moteur.REGLAGES:
            if (f(k) if callable(f) else k.startswith(f)) and "salon" not in k and k != "role":
                t += f"| `{k}` | {val(b.get(k))} | {(roles.get(k) or anciens.get(k) or ici.get(k, '')).replace('|', '/')} |\n"
        t += "\n"
    return t


def remplacer(nom: str, paires: list[tuple[str, str]]):
    p = NOTES / nom
    t = p.read_text(encoding="utf-8")
    for motif, neuf in paires:
        t, n = re.subn(motif, lambda m, neuf=neuf: neuf, t, count=1, flags=re.S)
        if not n:
            print("  pas trouvé dans", nom, ":", motif[:60])
    p.write_text(t, encoding="utf-8", newline="\n")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    fichiers = [f for l in FAMILLES.values() for f in l if (ICI / f).exists()]
    if manquants := oublies():
        sys.exit(f"Fichiers à ranger dans FAMILLES : {manquants}")
    lignes = sum(contenu(f).count("\n") + 1 for f in fichiers)
    tests = sum(len(re.findall(r"^    (?:async )?def test_", contenu(f), re.M)) for f in FAMILLES["Tests"])

    # une note par fichier, et le sommaire
    dossier = NOTES / "Code source"
    for vieux in dossier.glob("Code - *.md"):
        vieux.unlink()
    index = (f"---\ntags: [resell, bot, code]\ndate: {date.today().isoformat()}\n---\n# Resell bot : tout le code source\n*Une note par fichier, pour lire et chercher directement dans Obsidian. Version du {JOUR}, sans token.*\n\n"
             "Retour : [[Resell bot - Vue d'ensemble]]\n\n> [!warning] Pour lire, pas pour modifier\n> Changer une de ces notes ne change pas le bot. Pour modifier le code : [[Resell bot - Tuto modifier le code]] et [[Resell_bot_code.zip]].\n")
    un = [f"# Resell bot : code source complet\n\nVersion du {JOUR}. Le token et le code de l'autobuy sont vides : mets les tiens dans `config.toml` et `autobuy_extension/config.js`.\n\n## Sommaire\n"]
    un += [f"{i}. `{f}` ({contenu(f).count(chr(10)) + 1} lignes)" for i, f in enumerate(fichiers, 1)]
    for famille, noms in FAMILLES.items():
        index += f"\n## {famille}\n| Fichier | Lignes | Rôle |\n|---|---|---|\n"
        for f in noms:
            if f not in fichiers:
                continue
            t, titre = contenu(f), f"Code - {f.replace('autobuy_extension/', 'ext ')}"  # court : Windows refuse les chemins de plus de 260 caractères
            cloture = "`" * max(3, *(len(x) + 1 for x in re.findall(r"`{3,}", t)), 3)
            langage = LANGAGES.get(Path(f).suffix, "text")
            (dossier / f"{titre}.md").write_text(f"---\ntags: [resell, bot, code]\n---\nRetour : [[Resell bot - Code source]]\n\n# {f}\n" + (f"*{role(f)}*\n" if role(f) else "") + f"\n{cloture}{langage}\n{t.rstrip()}\n{cloture}\n",
                                                encoding="utf-8", newline="\n")
            index += f"| [[{titre}]] | {t.count(chr(10)) + 1} | {role(f).replace('|', '/')} |\n"
            un.append(f"\n\n---\n\n## {f}\n\n{cloture}{langage}\n{t.rstrip()}\n{cloture}")
    (NOTES / "Resell bot - Code source.md").write_text(index, encoding="utf-8", newline="\n")
    (SORTIE / "Resell_bot_code_complet.md").write_text("\n".join(un) + "\n", encoding="utf-8", newline="\n")

    # notes générées
    t, n = commandes()
    (NOTES / "Resell bot - Commandes Discord.md").write_text(
        f"---\ntags: [resell, bot, discord, commandes]\ndate: {date.today().isoformat()}\n---\n# Resell bot : toutes les commandes\n*🔒 = réservé aux administrateurs*\n\nRetour : [[Resell bot - Vue d'ensemble]]\n\n"
        "Est administrateur : le propriétaire du bot, les personnes avec « Gérer le serveur » **sur ton serveur**, et celles ajoutées dans `config.toml`. L'AUTOBUY et `/site` ne répondent qu'au propriétaire.\n" + t, encoding="utf-8", newline="\n")
    ancien = (NOTES / "Resell bot - Réglages.md").read_text(encoding="utf-8")
    fin = ancien[ancien.index("> [!info] Mode calme"):]
    (NOTES / "Resell bot - Réglages.md").write_text(
        f"---\ntags: [resell, bot, reglages]\ndate: {date.today().isoformat()}\n---\n# Resell bot : tous les réglages\n*Valeurs du {JOUR}. Elles se changent sur Discord, voir [[Resell bot - Commandes Discord]].*\n\nRetour : [[Resell bot - Vue d'ensemble]]\n\n"
        + reglages() + fin, encoding="utf-8", newline="\n")
    b = moteur.Base(moteur.charger_config())
    with b.cnx() as db:
        c = {k: db.execute(f"SELECT count(*) FROM {k}").fetchone()[0] for k in ("annonces", "pc", "ram", "ssd", "devenir")}
    remplacer("Resell bot - Vue d'ensemble.md", [
        (r"## En chiffres \([^)]*\)", f"## En chiffres ({JOUR})"),
        (r"\| Taille \|[^\n]*", f"| Taille | {len(fichiers)} fichiers, environ {milliers(round(lignes, -2))} lignes, {tests} tests |"),
        (r"\| Annonces vues \|[^\n]*", "| Annonces vues | " + ", ".join(f"~{milliers(round(c[k], -1))} {l}" for k, l in (("annonces", "iPhone"), ("pc", "PC"), ("ram", "RAM"), ("ssd", "SSD"))) + f" · {c['devenir']} suivies par le tracker |"),
    ])

    # le ZIP du code, prêt à lancer
    with zipfile.ZipFile(NOTES / "Resell_bot_code.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for f in fichiers:
            z.writestr(f"Resell_bot/{f}", contenu(f).replace("\n", "\r\n") if f.endswith((".bat", ".txt")) else contenu(f))
        for f in ("icone_serveur.png", "autobuy_extension/icone.png"):
            z.write(ICI / f, f"Resell_bot/{f}")
    with zipfile.ZipFile(SORTIE / "Obsidian_Resell_bot.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(NOTES.rglob("*")):
            if f.is_file():
                z.write(f, f"06 Resell bot/{f.relative_to(NOTES).as_posix()}")

    # contrôle : aucun secret nulle part
    fuites = []
    for f in [*NOTES.rglob("*.md"), SORTIE / "Resell_bot_code_complet.md"]:
        fuites += [f.name for s in secrets() if s in f.read_text(encoding="utf-8")]
    for nom in (NOTES / "Resell_bot_code.zip",):
        with zipfile.ZipFile(nom) as z:
            fuites += [f"{nom.name}/{i}" for i in z.namelist() for s in secrets() if s.encode() in z.read(i)]
    print(f"{len(fichiers)} fichiers, {lignes} lignes, {tests} tests, {n} commandes | secrets trouvés : {fuites or 'aucun'}")
    if fuites:
        sys.exit("NE RIEN ENVOYER : un secret est dans les documents")


if __name__ == "__main__":
    main()
