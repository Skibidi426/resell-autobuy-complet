"""Sélection locale de photos sans démarrer le bot."""

import os
import subprocess
import time
import tkinter as tk
from pathlib import Path
from tkinter import Tk, filedialog, messagebox, simpledialog

import brouillons as local


class Formulaire(simpledialog.Dialog):
    def body(self, master):
        self.champs = []
        for i, label in enumerate(
            [
                "Prix en euros *",
                "Taille",
                "Titre (vide pour l’IA)",
                "Précisions et défauts",
            ]
        ):
            tk.Label(master, text=label).grid(
                row=i, column=0, sticky="w", padx=8, pady=6
            )
            entree = tk.Entry(master, width=46)
            entree.grid(row=i, column=1, padx=8)
            self.champs.append(entree)
        self.boost = tk.BooleanVar(master, value=False)
        tk.Checkbutton(
            master, text="Prévoir un boost (aucun paiement)", variable=self.boost
        ).grid(row=4, columnspan=2)
        tk.Label(
            master,
            text="OK envoie les photos réduites à Codex. La première sert de base à la couverture IA.",
        ).grid(row=5, columnspan=2, pady=8)
        return self.champs[0]

    def validate(self):
        prix, taille, titre, notes = [c.get() for c in self.champs]
        try:
            if len(notes) > local.MAX_NOTES:
                raise ValueError(f"Raccourcis tes précisions : {local.MAX_NOTES} caractères au maximum.")
            self.result = (local.options(prix, taille, self.boost.get(), titre), notes)
            return True
        except ValueError as exc:
            messagebox.showwarning("Vérifie le formulaire", str(exc), parent=self)
            return False


def nouveau():
    fichiers = filedialog.askopenfilenames(
        title="Photos d’un seul produit",
        filetypes=[("Photos", "*.jpg *.jpeg *.png *.webp")],
    )
    if not fichiers:
        return None
    photos = list(map(Path, fichiers))
    tailles = [p.stat().st_size for p in photos]
    if (
        len(photos) > local.MAX_PHOTOS
        or max(tailles) > local.MAX_OCTETS
        or sum(tailles) > 48 * 1024**2
    ):
        raise ValueError("Maximum 10 photos, 12 Mo par photo et 48 Mo au total.")
    saisie = Formulaire(None, "Créer une annonce • " + photos[0].name).result
    if not saisie:
        return None
    choix, notes = saisie
    ref = str(time.time_ns())
    local.creer(ref, [p.read_bytes() for p in photos], notes, choix)
    return ref


def main():
    fenetre = Tk()
    fenetre.withdraw()
    try:
        local.DOSSIER.mkdir(exist_ok=True)
        choix = messagebox.askyesnocancel(
            "Mes brouillons",
            "Créer une nouvelle annonce à partir de photos ?\n\nOui  •  Nouvelle annonce\nNon  •  Reprendre un brouillon avec Codex\nAnnuler  •  Fermer",
        )
        if choix is None:
            return
        if choix:
            ref = nouveau()
        else:
            fichier = filedialog.askopenfilename(
                initialdir=local.DOSSIER,
                title="Choisis le brouillon.json à reprendre avec Codex",
                filetypes=[("Brouillon", "brouillon.json")],
            )
            if not fichier:
                return
            ref = Path(fichier).parent.name
            if Path(fichier).resolve() != local.chemin(ref) / "brouillon.json":
                raise ValueError("Choisis un brouillon dans le dossier Brouillons.")
        if not ref:
            return
        print("Photos sauvegardées. Rédaction en cours…", flush=True)
        try:
            local.rediger(ref)
        except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
            messagebox.showwarning(
                "Rédaction en attente",
                f"Photos conservées dans le dossier {ref}. Vérifie ta connexion à Codex et reprends le brouillon.\n{type(exc).__name__}",
            )
            os.startfile(str(local.chemin(ref)))
            return
        try:
            fiche = local.generer_couverture(ref)
            if fiche.get("couverture") == "couverture.png":
                os.startfile(str(local.chemin(ref) / "couverture.png"))
        except (ValueError, RuntimeError, OSError, subprocess.SubprocessError):
            messagebox.showwarning(
                "Couverture en attente",
                "Texte sauvegardé. Reprends le brouillon pour réessayer la couverture.",
            )
        os.startfile(str(local.chemin(ref) / "annonce.txt"))
    except (ValueError, OSError, SyntaxError) as exc:
        messagebox.showerror("Brouillons", str(exc))
    finally:
        fenetre.destroy()


if __name__ == "__main__":
    main()
