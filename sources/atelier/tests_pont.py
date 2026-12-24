"""Tests de pont.py avec un faux codex : aucun appel à ChatGPT, et le vrai journal n'est pas touché.

    python -m unittest tests_pont        (depuis le dossier atelier)
"""
import contextlib
import ctypes
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import pont

# Le faux codex : son premier argument dit ce qu'il doit jouer, le reste est la vraie commande de pont.py.
FAUX = r'''
import json, os, re, subprocess, sys, time, urllib.request
jeu, _, detail = sys.argv[1].partition("=")
args = sys.argv[2:]
def dire(**e): sys.stdout.buffer.write(json.dumps(e, ensure_ascii=False).encode("utf-8") + b"\n"); sys.stdout.buffer.flush()
def objet(etape="completed", **o): dire(type="item." + etape, item=o)
def message(t): objet(type="agent_message", text=t)
def fin(): dire(type="turn.completed", usage={"input_tokens": 11, "output_tokens": 7})
if args[:2] == ["features", "list"]:
    print("shell_tool  stable  true\nenable_request_compression  stable  true"); sys.exit()
if args[:2] == ["debug", "models"]:
    print(json.dumps({"models": [{"slug": "gpt-6.3-astra", "shell_type": "unified_exec"}]})); sys.exit()
adresse = re.search(r'base_url="([^"]+)"', " ".join(args))
if adresse:                                     # vérification : on parle au faux serveur de pont.py
    if jeu == "verif_muette": sys.exit("Error: unknown configuration field")
    outils = [{"type": "namespace", "name": "web", "tools": [{"type": "function", "name": "run"}]}]
    if jeu == "verif_outil": outils.append({"type": "function", "name": "nouveau_terminal"})
    def envoyer(*suite):
        corps = json.dumps({"input": [{"type": "additional_tools", "tools": outils}, *suite]}).encode()
        return urllib.request.urlopen(urllib.request.Request(adresse[1] + "/responses", corps)).read().decode()
    premier = envoyer()
    chemin = json.loads(re.search(r'"name": "view_image".*?"arguments": ("(?:[^"\\]|\\.)*")', premier)[1])
    lu = open(json.loads(chemin)["path"]).read() if jeu == "verif_fuite" else "unsupported call"
    envoyer({"type": "function_call_output", "output": lu}); message("fin"); fin(); sys.exit()
if jeu == "ne_lit_pas": message("ok"); fin(); sys.exit()
if jeu == "lent":
    enfant = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]) if detail.endswith("+enfant") else None
    with open(detail.removesuffix("+enfant") + ".tmp", "w") as f: f.write(f"{os.getpid()} {enfant.pid if enfant else 0}")
    os.replace(detail.removesuffix("+enfant") + ".tmp", detail.removesuffix("+enfant")); time.sleep(60)
recu = sys.stdin.buffer.read().decode("utf-8")
dire(type="thread.started"); dire(type="turn.started")
if jeu == "erreur": dire(type="error", message=detail); dire(type="turn.failed", error={"message": detail}); sys.exit(1)
if jeu == "stderr": sys.exit(detail)
if jeu == "plante": os._exit(3)
if jeu == "infos": message(json.dumps({"args": args, "env": sorted(os.environ), "dossier": os.listdir()}))
if jeu == "echo": message(recu)
if jeu == "bruit":
    sys.stdout.buffer.write(b"pas du json\n\xff\xfe\x00\n[1, 2]\n\n"); sys.stdout.buffer.flush(); message("ok")
if jeu == "reste": message("ok"); fin(); time.sleep(60)
if jeu == "outil": objet("started", type="command_execution", command="dir"); time.sleep(60)
if jeu == "bizarre": dire(type="item.completed", item=[1]); time.sleep(60)
if jeu == "enfant":
    try: subprocess.run([sys.executable, "-c", "pass"], check=True); message("lancé")
    except (OSError, subprocess.CalledProcessError): message("refusé")
if jeu == "controle": message("a\x1b[31mb\x07\r\nc\td")
if jeu == "reflexion":
    objet(type="reasoning", text="**Un**\n\npremière étape\n**Deux**\n\nsuite\x1b"); objet(type="reasoning", text="")
    objet(type="web_search", query="a ...", action={"type": "search", "queries": ["prix été", "prix été", "RAM"]})
    objet(type="web_search", query="", action={"type": "open_page", "url": "https://exemple.fr/p"})
    objet(type="web_search", query="'mot'", action={"type": "find_in_page", "pattern": "mot"})
    objet(type="reasoning", text="**Trois**"); objet(type="tool_call", tool="exec")
    message("je cherche"); message("Voir [a](https://exemple.fr/x_(y)), https://b.fr/z. Et https://b.fr/z")
if jeu == "chrono":
    a = time.time(); time.sleep(1); open(detail, "a").write(f"{a} {time.time()}\n"); message("ok")
fin()
'''


def enfant(dossier: str, jeu: str) -> None:
    """Un autre programme qui se sert du pont (lancé par les tests du verrou)."""
    preparer(Path(dossier), jeu)
    print(pont.demander("question", limite_s=60).type_erreur or "ok")


def preparer(dossier: Path, jeu: str) -> None:
    pont.JOURNAL, pont.VERROU, pont.INTERNE = dossier / "j.jsonl", dossier / "v.lock", dossier / "i"
    pont._codex = lambda: [sys.executable, str(dossier / "faux.py"), jeu]
    pont._preparer = lambda codex, modele: (dossier / "fiche.json", ["shell_tool"])


def vivant(pid: int) -> bool:
    k32 = ctypes.WinDLL("kernel32")
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    k32.CloseHandle.argtypes = (ctypes.c_void_p,)
    poignee = k32.OpenProcess(0x100000, False, pid)
    if not poignee:
        return False
    try:
        return k32.WaitForSingleObject(poignee, 0) == 258
    finally:
        k32.CloseHandle(poignee)


def attendre(condition, secondes: float = 30) -> bool:
    limite = time.monotonic() + secondes
    while not condition() and time.monotonic() < limite:
        time.sleep(0.1)
    return condition()


class Base(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="_t", dir=pont.ICI))
        self.addCleanup(self.effacer)
        for nom in ("JOURNAL", "VERROU", "INTERNE", "_codex", "_preparer", "PROCESSUS_MAX", "PLAFOND_5H"):
            self.addCleanup(setattr, pont, nom, getattr(pont, nom))
        (self.d / "faux.py").write_text(FAUX, "utf-8")
        self.vrai_preparer = pont._preparer
        self.jouer("echo")

    def effacer(self):
        attendre(lambda: shutil.rmtree(self.d, ignore_errors=True) or not self.d.exists(), 10)
        self.assertFalse(self.d.exists(), "un programme tient encore le dossier de test")

    def jouer(self, jeu: str):
        preparer(self.d, jeu)

    def journal(self) -> list[dict]:
        return [json.loads(x) for x in pont.JOURNAL.read_text("utf-8").splitlines()] if pont.JOURNAL.exists() else []

    def echoue(self, type_: str, *mots: str, **options) -> pont.Reponse:
        r = pont.demander(options.pop("consigne", "question"), **options)
        self.assertEqual((r.ok, r.type_erreur, r.texte), (False, type_, ""), r)
        for mot in mots:
            self.assertIn(mot, r.erreur)
        return r


class Reponses(Base):
    def test_accents_guillemets_et_grande_taille(self):
        question = "Été à Noël : « œuf » \"cité\" 'l’âge' €uro 😀 %PATH% & | > <b> \\ `x` $y"
        contexte = ("ligne é😀 " * 30_000)[:300_000]
        r = pont.demander(question, contexte)
        self.assertTrue(r.ok, r)
        self.assertEqual(r.texte, f"{question}\n\n<contexte>\n{contexte}\n</contexte>")
        self.assertEqual((r.jetons_entree, r.jetons_sortie, r.erreur), (11, 7, ""))

    def test_commande_et_environnement(self):
        self.jouer("infos")
        with mock.patch.dict(os.environ, {"CLE_BIDON": "x", "OPENAI_API_KEY": "x", "RUST_LOG": "trace"}):
            infos = json.loads(pont.demander("MOTREPERE", web=False, effort="low").texte)
        a = " ".join(infos["args"])
        self.assertNotIn("MOTREPERE", a)
        for attendu in ("--ephemeral", "--ignore-user-config", "--ignore-rules", "-s read-only", "--web-search disabled",
                        "--effort low", "--reasoning-summary detailed", "--disable shell_tool", "-m gpt-6.3-astra"):
            self.assertIn(attendu, a)
        self.assertFalse({"CLE_BIDON", "OPENAI_API_KEY", "RUST_LOG"} & set(infos["env"]))
        self.assertEqual(infos["dossier"], [])
        self.assertIn("--web-search live", " ".join(json.loads(pont.demander("q").texte)["args"]))

    def test_raisonnement_recherches_et_sources(self):
        self.jouer("reflexion")
        r = pont.demander("q")
        self.assertEqual(r.raisonnement, "**Un**\n\npremière étape\n\n**Deux**\n\nsuite\n\n**Trois**")
        self.assertEqual(r.recherches, ["prix été", "RAM", "https://exemple.fr/p"])
        self.assertEqual(r.sources, ["https://exemple.fr/x_(y)", "https://b.fr/z"])
        self.assertTrue(r.texte.startswith("Voir"))         # le dernier message, pas l'annonce

    def test_caracteres_de_controle_enleves(self):
        self.jouer("controle")
        self.assertEqual(pont.demander("q").texte, "a[31mb\nc\td")

    def test_lignes_illisibles_ignorees(self):
        self.jouer("bruit")
        self.assertEqual(pont.demander("q").texte, "ok")

    def test_codex_qui_ne_lit_pas_l_entree(self):
        self.jouer("ne_lit_pas")
        self.assertTrue(pont.demander("q", "x" * 300_000).ok)

    def test_journal_sans_contenu(self):
        self.jouer("reflexion")
        pont.demander("QUESTIONSECRETE", "CONTEXTESECRET", effort="low")
        debut, fin = self.journal()
        self.assertEqual((debut["etape"], fin["etape"], fin["resultat"], fin["effort"]), ("debut", "fin", "ok", "low"))
        self.assertEqual((fin["jetons_entree"], fin["recherches"], fin["outils_refuses"]), (11, 3, 1))
        brut = pont.JOURNAL.read_text("utf-8")
        for mot in ("SECRET", "étape", "prix", "exemple.fr", "Voir"):
            self.assertNotIn(mot, brut)


class Erreurs(Base):
    def test_codex_introuvable_ou_abime(self):
        vrai = _VRAI_CODEX
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.d)}):
            pont._codex = vrai
            self.echoue("introuvable", "codex.exe est introuvable")
            for i, nom in enumerate(("neuf", "vieux")):
                exe = self.d / "OpenAI" / "Codex" / "bin" / nom / "codex.exe"
                exe.parent.mkdir(parents=True)
                exe.write_bytes(b"incomplet")
                os.utime(exe, (time.time() + 100 - i * 50,) * 2)
            self.assertIn("neuf", vrai()[0])
            self.echoue("introuvable", "mise à jour")
        self.assertEqual(pont.usage()["appels_5h"], 0)

    def test_messages_de_codex(self):
        for message, type_, mot in (
            ("You’ve hit your usage limit. Upgrade to Pro (https://x) or try again at 3:08 PM.", "quota", "à 15 h 08"),
            ("You’ve hit your usage limit. … or try again at Dec 26th, 2026 12:48 AM.", "quota", "le 26/12/2026 à 0 h 48"),
            ("You’ve hit your usage limit. … or try again later.", "quota", "n'est pas donnée"),
            ("exceeded retry limit, last status: 429 Too Many Requests.", "quota", "trop de demandes"),
            ("unexpected status 401 Unauthorized: Please try signing in again.", "non_connecte", "reconnecte-toi"),
            ("Your access token could not be refreshed. Please log out and sign in again.", "non_connecte", "reconnecte"),
            ("Selected model is at capacity. Please try a different model.", "surcharge", "surchargé"),
            ("Codex ran out of room in the model's context window.", "trop_de_texte", "trop long"),
            ("stream disconnected: Incomplete response returned, reason: content_filter", "filtre", "refusé"),
            ("Reconnecting... 4/5 (Connection failed: error sending request)", "reseau", "internet"),
            ("The 'x' model is not supported when using Codex with a ChatGPT account.", "argument", "abonnement"),
            ("Une erreur inconnue", "autre", "Une erreur inconnue"), ("", "autre", "aucune explication")):
            with self.subTest(message):
                echec = pont._traduire(message)
                self.assertEqual(echec.type, type_)
                self.assertIn(mot, echec.message)

    def test_quota_et_connexion_ne_comptent_pas(self):
        self.jouer("erreur=You’ve hit your usage limit. Or try again at 3:08 PM.")
        self.echoue("quota", "15 h 08")
        self.jouer("stderr=Error: Not logged in. Run `codex login` or set CODEX_API_KEY.")
        self.echoue("non_connecte", "application Codex")
        self.assertEqual(pont.usage()["appels_5h"], 0)

    def test_reponse_vide_plantage_et_evenement_bizarre(self):
        self.jouer("rien")
        self.echoue("vide", "vide")
        self.jouer("plante")
        self.echoue("autre")
        self.jouer("bizarre")
        debut = time.monotonic()
        self.echoue("autre")
        self.assertLess(time.monotonic() - debut, 30)

    def test_arguments(self):
        self.echoue("argument", "vide", consigne="  \n")
        self.echoue("argument", "vide", consigne=None)
        self.echoue("argument", "Effort inconnu", effort="ultra")
        self.echoue("argument", "zéro", limite_s=0)
        self.echoue("trop_de_texte", "maximum", contexte="x" * pont.TAILLE_MAX)
        self.assertEqual({x["etape"] for x in self.journal()}, {"refus"})

    def test_dossier_de_depart_pas_vide(self):
        (pont.INTERNE / "vide").mkdir(parents=True)
        (pont.INTERNE / "vide" / "intrus").touch()
        self.echoue("autre", "doit rester vide")


class Arrets(Base):
    def test_limite_de_temps_arrete_codex_et_ses_enfants(self):
        pont.PROCESSUS_MAX = 5
        self.jouer(f"lent={self.d / 'pids'}+enfant")
        debut = time.monotonic()
        self.echoue("trop_long", "12 secondes", limite_s=12)
        self.assertLess(time.monotonic() - debut, 40)
        pids = [int(x) for x in (self.d / "pids").read_text().split()]
        self.assertTrue(all(pids))
        self.assertTrue(attendre(lambda: not any(map(vivant, pids)), 5), "un programme tourne encore")
        self.assertEqual(pont.usage()["appels_5h"], 1)

    def test_codex_ne_peut_lancer_aucun_programme(self):
        self.jouer("enfant")
        self.assertEqual(pont.demander("q").texte, "refusé")
        pont.PROCESSUS_MAX = 3      # contrôle : sans l'enfermement, le même faux codex y arrive
        self.assertEqual(pont.demander("q").texte, "lancé")

    def test_reponse_complete_mais_codex_ne_sort_pas(self):
        self.jouer("reste")
        r = pont.demander("q", limite_s=300)
        self.assertEqual((r.ok, r.texte), (True, "ok"))
        self.assertLess(r.secondes, 45)

    def test_outil_local_arrete_tout_de_suite(self):
        self.jouer("outil")
        r = self.echoue("outil_local", "command_execution", limite_s=300)
        self.assertLess(r.secondes, 30)


class Verrou(Base):
    def programme(self, jeu: str) -> subprocess.Popen:
        p = subprocess.Popen([sys.executable, "-c", f"import tests_pont; tests_pont.enfant({str(self.d)!r}, {jeu!r})"],
                             cwd=pont.ICI, stdout=subprocess.PIPE, text=True, creationflags=0x08000000)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        return p

    def test_deux_programmes_passent_l_un_apres_l_autre(self):
        programmes = [self.programme(f"chrono={self.d / 'temps'}") for _ in range(3)]
        self.assertEqual([p.communicate(timeout=120)[0].strip() for p in programmes], ["ok"] * 3)
        temps = sorted(tuple(map(float, x.split())) for x in (self.d / "temps").read_text().splitlines())
        self.assertEqual(len(temps), 3)
        self.assertTrue(all(a[1] <= b[0] for a, b in zip(temps, temps[1:])), temps)
        self.assertEqual(len(self.journal()), 6)

    def test_occupe(self):
        with pont._verrou(0, 0):
            self.echoue("occupe", "déjà en cours", limite_s=1)
        self.assertTrue(pont.demander("q").ok)

    def test_programme_tue_ne_bloque_rien(self):
        p = self.programme(f"lent={self.d / 'pids'}")
        self.assertTrue(attendre((self.d / "pids").exists))
        codex = int((self.d / "pids").read_text().split()[0])
        self.assertTrue(vivant(codex))
        p.kill()
        self.assertTrue(attendre(lambda: not vivant(codex), 10), "codex tourne encore après la mort du programme")
        self.assertTrue(pont.demander("q", limite_s=30).ok)
        self.assertEqual(pont.usage()["appels_5h"], 2)      # l'appel tué en route est compté


class Plafond(Base):
    def ecrire(self, *ages_h: float, resultat: str = "ok"):
        with open(pont.JOURNAL, "ab") as f:
            for i, age in enumerate(ages_h):
                heure, n = (datetime.now().astimezone() - timedelta(hours=age)).isoformat(timespec="seconds"), f"{resultat}{age}{i}"
                f.write(json.dumps({"heure": heure, "etape": "debut", "id": n}).encode() + b"\n")
                f.write(json.dumps({"heure": heure, "etape": "fin", "id": n, "jetons_entree": 100, "jetons_sortie": 10,
                                    "resultat": resultat}).encode() + b"\n")

    def test_plafond(self):
        self.assertEqual(pont.PLAFOND_5H, 40)
        self.ecrire(4.5, *[1] * 38, 5.1, 6, 200)
        self.ecrire(1, 1, resultat="quota")
        self.assertTrue(pont.demander("q").ok)              # le 40e passe
        libre = (datetime.now() + timedelta(minutes=30)).strftime("%H h")
        self.echoue("plafond", "40 appels", "Prochaine place à " + libre)
        u = pont.usage()
        self.assertEqual((u["appels_5h"], u["appels_7j"], u["reste_5h"]), (40, 42, 0))
        self.assertEqual((u["jetons_5h"], u["jetons_7j"]), (39 * 110 + 18, 41 * 110 + 18))

    def test_journal_abime(self):
        self.ecrire(1)
        with open(pont.JOURNAL, "ab") as f:
            f.write(b'5\n[]\n\xff\n{"etape": "debut"}\n{"heure": "2026-12-23T1')
        self.assertTrue(pont.demander("q").ok)
        self.assertEqual(pont.usage()["appels_5h"], 2)      # la ligne coupée n'a pas abîmé la suivante


class Filtre(Base):
    def test_secrets_refuses(self):
        a, n = "aB3dE6gH9k", "0123456789"
        for nom, secret in (
            ("jeton Discord", "MTA" + a * 2 + "x.Gh4_kZ." + a * 3), ("clé sk-", "sk-" + a * 4), ("clé sk-", "sk-proj-" + a * 4),
            ("clé sk-", "sk_live_" + a * 3), ("clé privée", "-----BEGIN " + "RSA PRIVATE KEY-----"), ("ntfy", "https://ntfy" + ".sh/mon-sujet"),
            ("ntfy", "ntfy" + ".sh/abc"), ("e-mail", "jean.dupont" + "@exemple.fr"), ("e-mail", "jean" + "%40exemple.fr"),
            ("e-mail", "jean\u200b" + "＠exemple.fr"), ("webhook", "https://discord.com/api/web" + f"hooks/{n}/{a}"),
            ("GitHub", "ghp_" + a * 3), ("session", "eyJ" + a + "." + a + "." + a), ("mot de passe", "mot de passe : chat1234"),
            ("jeton ou une clé", 'NTFY_TOKEN = "' + a + '12"')):
            for ou in ("consigne", "contexte"):
                with self.subTest(nom=nom, ou=ou):
                    textes = {"consigne": "question", "contexte": ""} | {ou: f"première ligne\nvoici {secret} fin"}
                    r = self.echoue("secret", nom, "ligne 2", "Rien n'a été envoyé", **textes)
                    self.assertNotIn(secret, r.erreur)
        self.assertEqual({(x["etape"], x["resultat"]) for x in self.journal()}, {("refus", "secret")})

    def test_textes_normaux_acceptes(self):
        for texte in ("https://www.vinted.fr/items/5712345678-ram-sk-hynix-16gb-2x8gb-ddr4-2666-sodimm-pc4",
                      "Lot SK-Hynix_HMA81GS6CJR8N-VK et clavier rk-61-mecanique-rgb-azerty-blanc", "logo@2x.png, @everyone",
                      "Mot de passe oublié ? Clique ici. Téléphone sans mot de passe : oui", "disk-0123456789abcdefghijklmnop",
                      "3 barrettes @ 12,50 € = 37,50 € le 23/12/2026 à 11:56:44", "jetons : 8975 en sortie, secret de fabrication",
                      "https://docs.ntfy.sh/publish/ explique le service"):
            with self.subTest(texte):
                self.assertIsNone(pont._chercher_secret(texte))

    def test_filtre_rapide_sur_un_gros_texte(self):
        debut = time.monotonic()
        for motif in ("a", "a.", "a-", "é ", "token=", "mdp:", "sk-a-", "begin ", "a@a.", "eyJa.", "token "):
            pont._chercher_secret((motif * 400_000)[:400_000])
        self.assertLess(time.monotonic() - debut, 60)


class NouvelleVersion(Base):
    def setUp(self):
        super().setUp()
        self.jouer_verification("verif_sure")

    def jouer_verification(self, jeu: str):
        self.jouer(jeu)
        pont._preparer = self.vrai_preparer

    def verifications(self) -> list[str]:
        return [x["resultat"] for x in self.journal() if x["etape"] == "verification"]

    def test_verifiee_une_seule_fois_puis_a_chaque_changement(self):
        for _ in range(2):
            r = pont.demander("q")
            self.assertEqual((r.ok, r.type_erreur), (False, "vide"), r)     # la demande est bien partie
        self.assertEqual(self.verifications(), ["ok"])
        fiche = pont.INTERNE / "gpt-6.3-astra.json"
        self.assertEqual(json.loads(fiche.read_text("utf-8"))["models"][0]["shell_type"], "disabled")
        fiche.write_text(fiche.read_text("utf-8").replace("disabled", "unified_exec"), "utf-8")
        pont.demander("q")
        self.assertEqual(self.verifications(), ["ok", "ok"])                # fiche modifiée : refaite et vérifiée
        self.assertIn('"disabled"', fiche.read_text("utf-8"))
        self.assertEqual({p.name for p in pont.INTERNE.iterdir()}, {"vide", "gpt-6.3-astra.json", "gpt-6.3-astra.preuve"})

    def test_refus_si_la_version_n_est_pas_sure(self):
        for jeu, mot in (("verif_outil", "nouveau_terminal"), ("verif_fuite", "lecture de fichiers"),
                         ("verif_muette", "unknown configuration field")):
            with self.subTest(jeu):
                self.jouer_verification(jeu)
                self.echoue("verification", "Rien n'a été envoyé à ChatGPT", mot)
        self.assertEqual(pont.usage()["appels_5h"], 0)
        self.assertEqual(list(pont.INTERNE.glob("*.preuve")), [])

    def test_modele_inconnu(self):
        self.echoue("argument", "ne connaît pas", modele="gpt-9")
        self.echoue("argument", "incorrect", modele="../x")


class LigneDeCommande(Base):
    def lancer(self, *arguments: str) -> tuple[int, str, str]:
        flux = [io.TextIOWrapper(io.BytesIO(), encoding="cp1252") for _ in range(2)]
        with contextlib.redirect_stdout(flux[0]), contextlib.redirect_stderr(flux[1]):
            code = pont.principal(list(arguments))
        for f in flux:
            f.flush()
        return code, *(f.buffer.getvalue().decode("utf-8") for f in flux)

    def fichier(self, nom: str, texte: str, encodage: str = "utf-8") -> str:
        (self.d / nom).write_text(texte, encodage)
        return str(self.d / nom)

    def test_question_contexte_et_sortie(self):
        sortie = self.d / "r.json"
        code, texte, erreur = self.lancer("--consigne", self.fichier("a", "Où ça ? 😀", "utf-8-sig"), "--contexte",
                                          self.fichier("b", "été", "utf-16"), "--sans-web", "--sortie", str(sortie))
        attendu = "Où ça ? 😀\n\n<contexte>\nété\n</contexte>"
        self.assertEqual((code, texte.replace("\r\n", "\n"), erreur), (0, attendu + "\n", ""))
        r = json.loads(sortie.read_text("utf-8"))
        self.assertEqual((r["texte"], r["ok"]), (attendu, True))
        self.assertEqual(set(r), {"texte", "ok", "erreur", "secondes", "jetons_entree", "jetons_sortie", "sources",
                                  "raisonnement", "recherches", "type_erreur"})
        self.assertFalse(list(self.d.glob("*.tmp")))

    def test_echecs(self):
        sortie = self.d / "r.json"
        sortie.write_text('{"texte": "ancienne"}')
        code, texte, erreur = self.lancer("--consigne", str(self.d / "absent"), "--sortie", str(sortie))
        self.assertEqual((code, texte), (1, ""))
        self.assertIn("illisible", erreur)
        self.assertEqual(json.loads(sortie.read_text("utf-8"))["type_erreur"], "argument")
        latin = self.fichier("c", "été", "cp1252")
        self.assertIn("UTF-8", self.lancer("--consigne", latin)[2])
        self.assertEqual(self.lancer("--consigne", latin, "--sortie", str(self.d / "x" / "r.json"))[0], 1)
        for mauvais in ([], ["--effort", "ultra"], ["--bidon"]):
            self.assertEqual(self.lancer(*mauvais)[0], 1)
        self.assertEqual(pont.usage()["appels_5h"], 0)

    def test_usage(self):
        pont.demander("q")
        code, texte, _ = self.lancer("--usage")
        self.assertEqual(code, 0)
        self.assertIn("1 appels sur 40, 18 jetons", texte)


_VRAI_CODEX = pont._codex

if __name__ == "__main__":
    unittest.main()
