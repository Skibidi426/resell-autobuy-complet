"""Badge « Paiement hors Vinted » : demandes réelles, refus du vendeur, textes neutres."""
from __future__ import annotations

import pytest

from score_vendeur import attacher_evaluation, autorise_achat_auto, evaluer_vendeur

FIABLE = dict(titre="RAM DDR5 16 Go", vendeur="alice_fiable", note_vendeur=4.9, nb_avis=80,
              nb_ventes=120, anciennete_jours=800, prix_vs_marche=0.95)


@pytest.mark.parametrize("texte", [
    "Paiement par virement",
    "Virements acceptés",
    "PayPal",
    "Pay Pal possible",
    "PayPal entre proches",
    "Paiement entre proches uniquement",
    "Paiement Lydia",
    "Merci, Lydia accepté",
    "Wero accepté",
    "Paylib ou Revolut",
    "Envoyez-moi votre RIB",
    "Possible sans passer par Vinted",
    "Paiement hors de la plateforme",
    # Une négation qui vise autre chose n'efface pas la demande.
    "Prix non négociable paiement par virement",
    "Pas de souci pour un virement",
    "Pas de PayPal, virement uniquement",
    "Pas de PayPal et virement possible",
    "Pas de PayPal sauf entre proches",
    "Je n'accepte que PayPal",
    "Vinted ne marche pas paiement par PayPal",
    # Déjà reconnus avant : ils le restent.
    "Virement bancaire",
    "PayPal amis",
    "Paiement hors Vinted",
    "N'hésitez pas, PayPal",
    "Pourquoi pas PayPal",
    "Paiement directement par PayPal",
])
def test_demande_hors_vinted_signalee_et_bloquee(texte):
    annonce = dict(FIABLE, description=f"Fonctionne parfaitement. {texte}.")
    ev = evaluer_vendeur(annonce)
    assert ev["paiement_hors_vinted"] is True
    assert ev["bloquer_autocop"] is True and ev["score"] <= 18
    assert autorise_achat_auto(annonce) is False
    assert attacher_evaluation(dict(annonce))["blocage_autocop"] is True


@pytest.mark.parametrize("texte", [
    "Pas de PayPal",
    "Je n'accepte pas les virements",
    "Je n’accepte plus les virements",
    "Paiement uniquement via Vinted, pas de virement",
    "Pas de paiement par virement",
    "Pas de PayPal, Lydia ou virement",
    "Ni PayPal ni Lydia ni Wero",
    "PayPal et virement refusés",
    "Je refuse les paiements PayPal",
    "Virement non accepté",
    "PayPal : non",
    "Aucune vente hors de la plateforme",
    # Neutres
    "Fonctionne parfaitement",
    "Paiement sécurisé par Vinted",
    "Remise en main propre possible",
    "Merci, Lydia",
    "Je m'appelle Lydia",
    "J'attends le virement de Vinted",
    "Barrette noire, carte mère compatible",
    "Pas de PayPal ni virement",
    "Paiement directement sur Vinted",
    "Pas de virement, uniquement via Vinted",
])
def test_refus_ou_texte_neutre_non_signale(texte):
    ev = evaluer_vendeur(dict(FIABLE, description=f"Très bon état. {texte}."))
    assert ev["paiement_hors_vinted"] is False
    assert ev["bloquer_autocop"] is False


@pytest.mark.parametrize("texte", ["Pas de virement bancaire", "Je ne vends pas hors Vinted"])
def test_refus_deja_bloque_avant_reste_en_achat_manuel(texte):
    annonce = dict(FIABLE, description=f"Très bon état. {texte}.")
    ev = evaluer_vendeur(annonce)
    assert ev["paiement_hors_vinted"] is False and ev["niveau"] != "suspect"
    assert ev["bloquer_autocop"] is True and autorise_achat_auto(annonce) is False


def test_pseudo_du_vendeur_non_signale():
    assert evaluer_vendeur(dict(FIABLE, vendeur="lydia"))["paiement_hors_vinted"] is False


def test_message_du_vendeur_lu():
    assert evaluer_vendeur(dict(FIABLE, message_vendeur="Plutôt par PayPal ?"))["paiement_hors_vinted"] is True
