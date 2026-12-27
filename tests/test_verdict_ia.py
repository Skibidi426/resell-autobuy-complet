from verdict_ia import parser, est_candidat, evaluer_candidat, action, defauts, sauver, charger, message, quota_bloque


def test_parser_grades():
    assert parser('{"grade":"pépite","justification":"bon prix"}')["grade"] == "pépite"
    assert parser('texte {"grade":"pepite 100%","justification":"sur"}')["grade"] == "pépite 100%"
    assert parser('{"grade":"moyen","justification":"bof"}')["grade"] == "moyen"
    assert parser('{"grade":"achète pas","justification":"cher"}')["grade"] == "achète pas"
    assert parser("pas du json") is None
    assert parser('{"grade":"acheter"}') is None


def test_candidat_seuil():
    cfg = defauts()
    assert cfg["seuil_ia"] == 30
    assert cfg["achat_auto_pepite_100"] is True
    assert est_candidat({"statut": "revue", "profit": 35}, cfg)
    assert not est_candidat({"statut": "confirmee", "profit": 70}, cfg)
    assert not est_candidat({"statut": "revue", "profit": 20}, cfg)
    assert not est_candidat({"statut": "rejet", "profit": 40, "motifs": ["rejet : icloud"]}, cfg)
    assert est_candidat({"statut": "rejet", "profit": 40, "motifs": ["profit 40.00 € sous le minimum 50 €"]}, cfg)


def test_cache_et_quota(tmp_path):
    annonce = {"url": "https://www.vinted.fr/items/55-iphone", "titre": "iPhone 13", "description": "ok"}
    rent = {"statut": "revue", "profit": 36, "prix": 90, "modele": "iPhone 13", "stockage_go": 128}
    appels = []
    def appel(prompt, timeout):
        appels.append(prompt)
        assert "AutoCop" not in prompt and "autobuy" not in prompt.lower()
        return {"grade": "pépite", "justification": "correct"}
    a = evaluer_candidat(tmp_path, annonce, rent, appel=appel)
    b = evaluer_candidat(tmp_path, annonce, rent, appel=appel)
    assert a["grade"] == "pépite" and b["cache"] is True
    assert len(appels) == 1
    assert action(a, defauts()) == "ping"
    assert action({"grade": "pépite 100%"}, defauts()) == "achat_et_ping"
    assert action({"grade": "moyen"}, defauts()) == "journal"
    assert action({"erreur": "timeout"}, defauts()) == "aucune"


def test_quota_reporte(tmp_path):
    annonce = {"url": "https://www.vinted.fr/items/77-iphone", "titre": "iPhone 14"}
    rent = {"statut": "revue", "profit": 33}
    def appel(prompt, timeout):
        return {"erreur": "quota"}
    r = evaluer_candidat(tmp_path, annonce, rent, appel=appel)
    assert r["erreur"] == "quota"
    assert quota_bloque(tmp_path)
    autre = {"url": "https://www.vinted.fr/items/78-iphone", "titre": "iPhone 14 Pro"}
    r2 = evaluer_candidat(tmp_path, autre, rent, appel=appel)
    assert r2.get("reporte") is True


def test_reglages_ia(tmp_path):
    sauver(tmp_path, {"seuil_ia": 35, "ia_actif": False})
    cfg = charger(tmp_path)
    assert cfg["seuil_ia"] == 35
    assert cfg["ia_actif"] is False


def test_message_format():
    txt = message({"grade": "pépite", "justification": "marge"}, {"modele": "iPhone 13", "stockage_go": 128, "prix": 80, "revente": 200, "profit": 70.6, "roi": 61, "prix_max": 100, "score": 71, "confiance": 65}, {"url": "https://www.vinted.fr/items/1"})
    assert "🔥 Pépite" in txt
    assert "Profit prevu" in txt
    assert "https://www.vinted.fr/items/1" in txt
