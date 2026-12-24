from articles_autop import analyser,correspond


def test_articles():
    rules=analyser("iPhone 14 Pro parfait état en dessous de 200 ou batterie à changer en dessous de 180")
    assert len(rules)==2 and rules[1]["produit"]=="iphone 14 pro"
    for titre,etat,prix,attendu in [
     ("iPhone 14 Pro","parfait état",19999,True),
     ("iPhone 14 Pro","parfait état",20000,False),
     ("iPhone 14 Pro","batterie à changer",17999,True),
     ("iPhone 14 Pro","batterie à changer",18000,False),
     ("iPhone 14 Pro","parfait état mais batterie à changer",18500,False),
     ("iPhone 14 Pro","pas en parfait état",12000,False),
     ("iPhone 14 Pro Max","parfait état",12000,False),
     ("coque iPhone 14 Pro","parfait état",12000,False),
     ("iPhone 14","parfait état",12000,False),
     ("iPhone 14 Pro","",10000,False),
     ("iPhone 14 Pro","batterie à remplacer",12000,True),
     ("iPhone 14 Pro","batterie à changer",0,False)]:
        result=correspond(dict(titre=titre,description=etat,prix=prix),rules)
        assert bool(result)==attendu,(titre,etat,prix,result)
    assert analyser("Switch OLED sous 149,99 €")[0]["limite"]==14999
    print("OK 13 cas articles")


if __name__ == "__main__":
    test_articles()
