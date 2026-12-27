
import json
from datetime import datetime

from embed_alerte_iphone import construire, embed

ANNONCE = {
    "niche": "iphone",
    "titre": "iPhone 13 128 Go",
    "description": "iPhone 13 128 Go en bon état, batterie 90 %, toujours protégé.",
    "prix": 12000,
    "url": "https://www.vinted.fr/items/555001-iphone-13",
    "vendeur": "lucas_tech",
    "note_vendeur": 4.8,
    "avis_vendeur": 21,
    "photo": "https://images1.vinted.net/t/abc/f800/x.webp",
    "rentabilite": {
        "statut": "confirmee", "profit": 75.0, "revente": 200.0, "prix": 120.0, "frais": 5.0,
        "reparations": 0.0, "detail_pieces": [], "pepite": True, "suspect": False,
        "modele": "iPhone 13", "stockage_go": 128, "motifs": ["bonne affaire confirmee"], "risques": [],
        "classification": {"pannes": [], "batterie_pct": 90, "etat_cosmetique": "bon etat", "stockage_go": 128},
    },
}


def test_mise_en_page_pepite():
    d = construire(ANNONCE, quand=datetime(2026, 12, 24, 15, 22))
    assert d["title"] == "🔥 PÉPITE iPhone 13 128 Go · 120 €"
    assert d["url"] == ANNONCE["url"]
    assert d["color"] == 0x2ECC71
    assert "💰 **Marge potentielle : ~75 €**" in d["description"]
    assert "*revente ~200 € − achat 120 € − port 5 €*" in d["description"]
    assert "> iPhone 13 128 Go en bon état" in d["description"]
    noms = [f["name"] for f in d["fields"]]
    assert noms[:3] == ["⚙️ Appareil", "📈 Revente", "👤 Vendeur"]
    assert all(f["inline"] for f in d["fields"][:3])
    vendeur = next(f["value"] for f in d["fields"] if f["name"] == "👤 Vendeur")
    assert "lucas_tech" in vendeur and "⭐ 4,8 · 21 avis" in vendeur
    assert "🔋 Batterie : 90 %" in d["fields"][0]["value"]
    assert d["image"] == ANNONCE["photo"]
    assert d["footer"] == "Vérifie avant d'acheter : Localiser désactivé · Face ID · IMEI. Marge = estimation. • 24/12/2026 15:22"
    assert "Prix demandé d'habitude" not in d["description"]


def test_bonne_affaire_et_donnees_inconnues_omises():
    x = dict(ANNONCE, vendeur="", note_vendeur=None, avis_vendeur=None, photo="")
    x["rentabilite"] = dict(ANNONCE["rentabilite"], pepite=False, profit=45.0,
                            detail_pieces=[{"piece": "batterie", "cout": 21.38}],
                            classification={"pannes": ["batterie"], "batterie_pct": 78})
    d = construire(x)
    assert d["title"].startswith("💸 BONNE AFFAIRE iPhone 13 128 Go")
    assert "pièces batterie 21,38 €" in d["description"]
    noms = [f["name"] for f in d["fields"]]
    assert "👤 Vendeur" not in noms
    assert d["image"] is None
    assert "batterie à changer" in d["fields"][0]["value"]


def test_suspect_et_verdict_ia_et_leboncoin():
    x = dict(ANNONCE, url="https://www.leboncoin.fr/ad/telephonie/123")
    x["rentabilite"] = dict(ANNONCE["rentabilite"], statut="revue", suspect=True, pepite=False,
                            motifs=["annonce suspecte"])
    d = construire(x, verdict={"grade": "pépite", "justification": "Bon prix"})
    savoir = next(f["value"] for f in d["fields"] if f["name"] == "⚠️ À savoir")
    assert "Prix suspect" in savoir and "Leboncoin" in savoir
    ia = next(f["value"] for f in d["fields"] if f["name"] == "🤖 Verdict IA (Grok)")
    assert "pépite" in ia and "Bon prix" in ia
    assert d["title"].startswith("🔥 PÉPITE")


def test_embed_discord_serialisable():
    e = embed(ANNONCE, verdict={"grade": "moyen", "justification": "Correct"})
    payload = e.to_dict()
    assert payload["title"].startswith("🔥 PÉPITE")
    assert payload["image"]["url"].startswith("https://")
    json.dumps(payload, ensure_ascii=False)

