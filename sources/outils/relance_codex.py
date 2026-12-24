"""Relance Codex tout seul, sans dépendre d'une session Claude ouverte.

La tâche planifiée « ResellBot - relance Codex » lance ce fichier à 3 h 36, puis toutes les 10 minutes jusqu'à 7 h.
Si le forfait est encore épuisé, le programme s'arrête et la tentative suivante a lieu 10 minutes plus tard.
Sinon, il confie à Codex les tâches de taches_codex.json, une par une :

1. la branche codex/nuit reçoit le dernier état de claude/nuit, où les tests passent ;
2. Codex travaille dans travaux/codex seulement, sans réseau, dans le bac à sable de Codex ;
3. outils/verifier.py relance tous les tests, et Codex a une chance de corriger ;
4. le résultat est enregistré sur codex/nuit. Rien n'est fusionné dans main : c'est relu avant.

Arrêter : créer le fichier outils/etat/STOP. Suivre : outils/etat/relance.log
"""
import argparse
import contextlib
import json
import msvcrt
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
FIN = datetime(2026, 12, 24, 7, 0)
BASE = "claude/nuit"  # les consignes sont lues dans cette branche, jamais dans des fichiers en cours d'écriture
MODELE, EFFORT = "gpt-6.3-astra", "high"
ESSAIS_MAX = 2
SANS_FENETRE = getattr(subprocess, "CREATE_NO_WINDOW", 0)
COUPEES = ("apps", "plugins", "browser_use", "computer_use", "hooks", "image_generation")
QUOTA = re.compile(r"usage limit|out of credits|quota|rate limit|429", re.I)


class Relance:
    def __init__(self, racine=RACINE, copie=None, fin=FIN, codex=None, quota=None, limite_s=2400):
        self.racine, self.fin, self.limite_s = Path(racine), fin, limite_s
        self.copie = Path(copie) if copie else self.racine / "travaux" / "codex"
        self.etat = self.racine / "outils" / "etat"
        self.etat.mkdir(parents=True, exist_ok=True)
        self.codex, self.lire_quota = codex or self.trouver_codex, quota or self.quota_reel

    # ---- outils

    def log(self, texte):
        with (self.etat / "relance.log").open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%d/%m %H:%M:%S} {texte}\n")

    def reste(self):
        return (self.fin - datetime.now()).total_seconds()

    def arret(self):
        return (self.etat / "STOP").exists() or self.reste() < 180

    @contextlib.contextmanager
    def verrou(self):
        """Une seule relance à la fois, même si la tâche planifiée se déclenche pendant un long travail."""
        with (self.etat / "relance.lock").open("a+") as f:
            f.seek(0)
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                yield False
                return
            try:
                yield True
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)

    @staticmethod
    def trouver_codex():
        exes = (Path(os.environ["LOCALAPPDATA"]) / "OpenAI/Codex/bin").glob("*/codex.exe")
        return [str(max(exes, key=lambda p: p.stat().st_mtime))]

    def quota_reel(self):
        sys.path.insert(0, str(self.racine / "atelier"))
        import quota

        return quota.lire(25)

    def git(self, *args, ok=True):
        r = subprocess.run(
            ["git", *args], cwd=self.copie, capture_output=True, encoding="utf-8", errors="replace",
            creationflags=SANS_FENETRE,
        )
        if ok and r.returncode:
            raise RuntimeError(f"git {args[0]} : {(r.stderr or r.stdout).strip()[:300]}")
        return r

    def suivi(self, ident=None, **valeurs):
        """Lit le suivi des tâches, et le complète pour `ident`."""
        f = self.etat / "codex.json"
        d = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        if ident:
            d.setdefault(ident, {}).update(valeurs, le=f"{datetime.now():%d/%m %H:%M}")
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(f)
        return d

    # ---- étapes

    def forfait_epuise(self):
        try:
            q = self.lire_quota()
        except Exception as e:  # la lecture du quota n'est qu'une aide : sans elle, on essaie quand même
            self.log(f"Quota illisible ({type(e).__name__}), essai direct")
            return False
        if not q.get("ok"):
            return False
        haut = max(q.get("pourcent") or 0, q.get("semaine") or 0)
        if haut < 100:
            return False
        retour = datetime.fromtimestamp((q.get("retour") or 0) / 1000)
        self.log(f"Codex limité, retour prévu à {retour:%H:%M}. Nouvel essai dans 10 minutes")
        return True

    def suivante(self):
        taches = json.loads(self.git("show", f"{BASE}:outils/taches_codex.json").stdout)
        suivi = self.suivi()
        for t in taches:
            e = suivi.get(t["id"], {})
            if e.get("statut") not in ("faite", "abandonnée") and e.get("essais", 0) < ESSAIS_MAX:
                return t
        return None

    def preparer(self):
        if self.git("status", "--porcelain").stdout.strip():
            self.enregistrer("Codex : travail interrompu, à relire")
        r = self.git("merge", "--no-edit", BASE, ok=False)
        if r.returncode:
            self.git("merge", "--abort", ok=False)
            raise RuntimeError("la fusion de claude/nuit dans codex/nuit est en conflit")

    def enregistrer(self, message):
        self.git("add", "-A")
        if not self.git("status", "--porcelain").stdout.strip():
            return ""
        self.git(
            "-c", "user.name=Codex", "-c", "user.email=codex@resell-bot.invalid", "commit", "-q", "-m", message
        )
        return self.git("rev-parse", "--short", "HEAD").stdout.strip()

    def demander(self, consigne):
        """Un tour de Codex. Rend (statut, dernier message) ; statut : ok, quota, delai ou erreur."""
        sortie = self.etat / "dernier_message.txt"
        sortie.unlink(missing_ok=True)
        commande = [
            *self.codex(), "exec", "--json", "--ephemeral", "--ignore-user-config", "--ignore-rules",
            "--no-subagents", "--no-read-memories", "--color", "never", "--web-search", "disabled",
            "-s", "workspace-write", "-c", 'approval_policy="never"', "-c", 'windows.sandbox="elevated"',
            "-c", "sandbox_workspace_write.network_access=false",
            "-C", str(self.copie), "-m", MODELE, "--effort", EFFORT, "-o", str(sortie),
        ]
        for f in COUPEES:
            commande += ["--disable", f]
        p = subprocess.Popen(
            [*commande, "-"], cwd=self.copie, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, encoding="utf-8", errors="replace", creationflags=SANS_FENETRE,
        )
        try:
            texte, _ = p.communicate(consigne, timeout=max(60, min(self.limite_s, self.reste() - 120)))
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, creationflags=SANS_FENETRE)
            p.communicate()
            return "delai", ""
        message = sortie.read_text(encoding="utf-8") if sortie.exists() else ""
        if p.returncode == 0 and message.strip():
            return "ok", message.strip()
        erreurs = []
        for ligne in texte.splitlines():
            with contextlib.suppress(ValueError, AttributeError):
                d = json.loads(ligne)
                if d.get("type") in ("error", "turn.failed"):
                    erreurs.append(d.get("message") or (d.get("error") or {}).get("message", ""))
        detail = " ".join(erreurs) or texte[-400:]
        return ("quota" if QUOTA.search(detail) else "erreur"), detail[:300]

    def verifier(self):
        r = subprocess.run(
            [sys.executable.replace("pythonw", "python"), "-X", "utf8", "outils/verifier.py"], cwd=self.copie,
            capture_output=True, encoding="utf-8", errors="replace", timeout=1200, creationflags=SANS_FENETRE,
        )
        return r.returncode == 0, (r.stdout + r.stderr)[-6000:]

    def consigne(self, t):
        return "\n\n".join([
            self.git("show", f"{BASE}:HANDOFF.md").stdout,
            f"# Ta tâche : {t['id']} · {t['titre']}",
            t["consigne"],
            "Fichiers que tu peux modifier : " + ", ".join(t["fichiers"]) + ". Ne touche à aucun autre fichier, "
            "Claude travaille dessus en ce moment. Si tu dois en changer un autre, explique-le dans ta réponse.",
            "N'utilise pas git : l'enregistrement est fait après toi, une fois tous les tests repassés. "
            "Termine par un résumé court en français : ce qui change, ce que tu as testé, ce qui reste.",
        ])

    def traiter(self, t):
        essais = self.suivi().get(t["id"], {}).get("essais", 0) + 1
        self.log(f"{t['id']} · {t['titre']} (essai {essais})")
        self.preparer()
        statut, message = self.demander(self.consigne(t))
        if statut == "quota":
            self.log(f"Codex limité : {message[:160]}")
            if self.git("status", "--porcelain").stdout.strip():
                self.enregistrer(f"Codex {t['id']} : travail interrompu par le quota")
            return False
        if statut != "ok":
            self.suivi(t["id"], statut=statut, essais=essais, message=message)
            self.log(f"{t['id']} : {statut} {message[:160]}")
            return True
        bon, rapport = self.verifier()
        if not bon and not self.arret():
            self.log(f"{t['id']} : des tests échouent, Codex corrige")
            suite, correction = self.demander(
                self.consigne(t) + "\n\nTon travail est déjà dans les fichiers, mais la vérification échoue. "
                "Corrige la cause, sans affaiblir les tests :\n" + rapport[-4000:]
            )
            message = correction if suite == "ok" else message
            bon, rapport = self.verifier()
        titre = f"Codex {t['id']} : {t['titre']}" + ("" if bon else " (tests en échec, ne pas fusionner)")
        commit = self.enregistrer(titre + "\n\n" + message[:3000])
        self.suivi(
            t["id"], statut="faite" if bon else "tests en échec", essais=essais, commit=commit, message=message[:3000]
        )
        with (self.etat / "codex_rapport.md").open("a", encoding="utf-8") as f:
            f.write(f"## {datetime.now():%H:%M} · {titre}\n\nCommit : {commit or 'aucun changement'}\n\n{message}\n\n")
        self.log(f"{t['id']} : {'terminé, tests OK' if bon else 'tests en échec'}, commit {commit or 'aucun'}")
        return True

    def lancer(self):
        with self.verrou() as libre:
            if not libre:
                return "déjà en cours"
            while True:
                if self.arret():
                    self.log("Arrêt : fin de la nuit ou fichier STOP")
                    return "fin"
                if self.forfait_epuise():
                    return "quota"
                t = self.suivante()
                if not t:
                    self.log("Aucune tâche en attente")
                    return "rien"
                try:
                    if not self.traiter(t):
                        return "quota"
                except Exception as e:
                    n = self.suivi().get(t["id"], {}).get("essais", 0) + 1
                    self.suivi(t["id"], statut="erreur", essais=n, message=f"{type(e).__name__} : {e}"[:300])
                    self.log(f"{t['id']} : {type(e).__name__} {e}"[:300])


if __name__ == "__main__":
    a = argparse.ArgumentParser(description="Relance Codex sur les tâches de la nuit.")
    a.add_argument("--etat", action="store_true", help="affiche où en sont les tâches, sans rien lancer")
    o = a.parse_args()
    r = Relance()
    if o.etat:
        sys.stdout.reconfigure(encoding="utf-8")
        for ident, e in r.suivi().items():
            print(ident, e.get("statut"), e.get("commit", ""), e.get("le"))
        journal = r.etat / "relance.log"
        print("\n".join(journal.read_text(encoding="utf-8").splitlines()[-15:]) if journal.exists() else "Journal vide")
    else:
        r.lancer()
