"""Vérifie le projet sans réseau ni données réelles.

    python -X utf8 outils/verifier.py              tout
    python -X utf8 outils/verifier.py atelier crm  seulement les tests dont le nom contient un de ces mots

Contrôle la syntaxe Python et JavaScript, l'absence de secrets dans Git, puis lance chaque fichier de tests
dans son propre processus. Code de sortie 0 si tout passe.
"""
import ast
import builtins
import os
import re
import shutil
import subprocess
import symtable
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
CODE = RACINE / "chasseur-iphone"
LIMITE_S = 300
SECRET = re.compile(
    r"[MNO][\w-]{23,27}\.[\w-]{6}\.[\w-]{27,}|ghp_\w{30,}|AKIA\w{16}|autobuy-[0-9a-f]{24,}"
)


def noms_inconnus(source, nom):
    """Import ou variable oubliés : Python ne s'en plaint qu'en passant sur la ligne, souvent en pleine nuit."""
    module = symtable.symtable(source, nom, "exec")
    zones, connus = [module], set(dir(builtins)) | {"__file__", "__class__"}
    for z in zones:
        zones += z.get_children()
    connus |= {s.get_name() for s in module.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}
    connus |= {s.get_name() for z in zones for s in z.get_symbols() if s.is_declared_global() and s.is_assigned()}
    return sorted({s.get_name() for z in zones for s in z.get_symbols()
                   if s.is_referenced() and (s.is_global() or z is module) and s.get_name() not in connus})


def syntaxe():
    erreurs = []
    for f in [*CODE.glob("*.py"), *(RACINE / "outils").rglob("*.py"), *(RACINE / "atelier").glob("*.py")]:
        try:
            source = f.read_text(encoding="utf-8-sig")
            ast.parse(source, str(f))
            erreurs += [f"{f.name} : « {n} » n'existe pas" for n in noms_inconnus(source, f.name)]
        except SyntaxError as e:
            erreurs.append(f"{f.name}:{e.lineno} {e.msg}")
    node = shutil.which("node")
    for f in CODE.glob("atelier*.js") if node else []:
        r = subprocess.run([node, "--check", str(f)], capture_output=True, encoding="utf-8", errors="replace")
        if r.returncode:
            erreurs.append(f"{f.name} : {r.stderr.strip()[:300]}")
    return erreurs


def secrets():
    r = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=RACINE, capture_output=True,
    )
    noms = [n for n in r.stdout.decode("utf-8", "replace").split("\0") if n]
    trouves = []
    for n in noms:
        p = RACINE / n
        if Path(n).name in ("config.toml", "config.js", "donnees.db"):
            trouves.append(n)
        elif p.is_file() and SECRET.search(p.read_text(encoding="utf-8", errors="ignore")):
            trouves.append(n)
    return trouves


def lancer(nom):
    dossier = CODE if (CODE / f"{nom}.py").exists() else RACINE / "outils"
    env = dict(
        os.environ, PYTHONPATH=str(RACINE / "outils" / "garde"), PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8"
    )
    debut = time.monotonic()
    try:
        r = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "unittest", nom], cwd=dossier, env=env,
            capture_output=True, encoding="utf-8", errors="replace", timeout=LIMITE_S,
        )
        texte, ok = r.stdout + r.stderr, r.returncode == 0
    except subprocess.TimeoutExpired:
        texte, ok = f"arrêté après {LIMITE_S} s", False
    m = re.search(r"Ran (\d+) tests?", texte)
    n = int(m[1]) if m else 0
    return nom, ok and n > 0, n, time.monotonic() - debut, texte


def main(mots):
    noms = sorted(p.stem for d in (CODE, RACINE / "outils") for p in d.glob("tests_*.py"))
    if mots:
        noms = [n for n in noms if any(m in n for m in mots)]
    if not noms:
        print("Aucun test ne correspond.")
        return 1
    if not (CODE / "config.toml").exists():
        print("Copie d'abord chasseur-iphone/config.exemple.toml en config.toml.")
        return 1
    mauvais = [f"syntaxe {e}" for e in syntaxe()] + [f"secret dans Git : {e}" for e in secrets()]
    with ThreadPoolExecutor(max_workers=4) as pool:
        resultats = list(pool.map(lancer, noms))
    for nom, ok, n, duree, texte in resultats:
        print(f"{'OK   ' if ok else 'ÉCHEC'} {nom:22} {n:3} tests  {duree:5.1f} s")
        if not ok:
            mauvais.append(nom)
            print("\n".join(texte.strip().splitlines()[-25:]))
    print(f"\n{sum(r[2] for r in resultats)} tests, {len(mauvais)} problème(s)")
    for m in mauvais:
        print(" -", m)
    return bool(mauvais)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main(sys.argv[1:]))
