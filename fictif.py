ARTICLE = """<!doctype html><meta charset="utf-8"><header><a href="/inbox">Messages</a></header>
<h1>RAM DDR5 16 Go SO-DIMM</h1>
<script type="application/ld+json">{"@type":"Product","name":"RAM DDR5 16 Go SO-DIMM",
"description":"Fonctionne parfaitement","offers":{"availability":"https://schema.org/InStock","priceCurrency":"EUR","price":40}}</script>
<div data-testid="item-attributes-status">État<br>Bon état</div>
<div data-testid="item-sidebar-price-container">40,00 €<br>42,50 €<br>Frais Vinted inclus</div>
<button data-testid="item-buy-button">Acheter</button>
<script>let b=document.querySelector('button');b.__reactProps$test={onClick:()=>{}};
b.__reactFiber$test={memoizedProps:{itemId:42}};
b.onclick=()=>{sessionStorage.acheter='oui';location.href='/checkout?purchase_id=999'}</script>"""


def paiement(total="49,99", port="7,49", ident=42):
    return f"""<!doctype html><meta charset="utf-8"><main><a href="/items/{ident}-ram">RAM</a>
    <div data-testid="checkout-summary">Article 40,00 €<br>Livraison {port} €<br>
    Protection acheteurs 2,50 €<br>Total {total} €</div>
    <div data-testid="shipping-address">Point de retrait : Intermarché Le Val d'Hazey — 19 rue Charles de Gaulle</div>
    <button data-testid="checkout-pay-button" onclick="sessionStorage.payer='oui'">Payer {total} €</button></main>"""