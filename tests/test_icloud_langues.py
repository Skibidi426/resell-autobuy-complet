"""« Sans compte iCloud » dans les langues de Vinted : plus lu comme un téléphone bloqué. Textes inventés."""
import pytest

import niches
from analyse_claude import icloud_sain
from searcher import clean

LIBRES = [
    "Ripristinato, libero da iCloud e pronto all'uso", "Sbloccato e libero da account iCloud.", "iCloud libero",
    "Telefono privo di account iCloud", "Consegnato senza account iCloud", "Scollegato da iCloud",
    "Volledig gewist, vrij van iCloud", "Zonder account iCloud", "Phone is iCloud free and reset", "Free of iCloud",
    "The phone is signed out of iCloud, factory reset", "Livre de iCloud", "Sem conta iCloud",
    "Se entrega sin cuenta iCloud y restaurado", "Libre de iCloud", "Ohne Konto iCloud, frei von iCloud",
    "Zurückgesetzt und aus iCloud („Mein iPhone suchen“) abgemeldet",
]
DOUTEUX = [
    "Non libero da iCloud", "Not iCloud free", "Nicht frei von iCloud", "Niet vrij van iCloud", "No libre de iCloud",
    "Will be signed out of iCloud before sending", "Verrà scollegato da iCloud prima della consegna",
    "Wird aus iCloud abgemeldet", "iCloud free if you pay first", "Será entregue sem conta iCloud",
    "Libero da iCloud?", "Tiene bloqueo de iCloud", "Bloccato iCloud", "iCloud locked", "iCloud free storage 5 GB",
    "Noch nicht aus iCloud abgemeldet", "Libero da iCloud. Poi bloccato iCloud", "iCloud",
]


@pytest.mark.parametrize("texte", LIBRES)
def test_sans_compte(texte):
    assert icloud_sain("iPhone 13 128 GB. " + texte)


@pytest.mark.parametrize("texte", DOUTEUX)
def test_dans_le_doute_bloque(texte):
    assert not icloud_sain("iPhone 13 128 GB. " + texte)


@pytest.mark.parametrize("texte,bloque", [
    ("Very good condition, locked to 3 network", True), ("Locked to EE", True), ("locked to one network", True),
    ("Not locked to a network", False), ("Unlocked to all networks", False), ("Unlocked, works on EE and O2", False),
])
def test_bloque_operateur_en_anglais(texte, bloque):
    assert niches._blocage_dur(clean("iPhone 13 " + texte)) is bloque


def test_annonce_entiere():
    from searcher import analyse, config

    cfg = dict(config(), niches_actives=["ddr5", "iphone"])
    fiche = dict(url="https://www.vinted.fr/items/1234567890", titre="iPhone 13 128 GB", prix="100.00", disponible=True,
                 description="Het toestel werkt perfect en is vrij van iCloud.")
    assert "bloqué" not in analyse(fiche, cfg)["motif"] and "iCloud" not in analyse(fiche, cfg)["motif"]
    assert "bloqué" in analyse(dict(fiche, description="Werkt perfect, niet vrij van iCloud."), cfg)["motif"]
