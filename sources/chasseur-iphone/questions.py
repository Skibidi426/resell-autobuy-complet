"""
La question à poser au vendeur avant d'acheter, prête à copier, dans SA langue. C'est toujours toi qui l'envoies.

La bonne question évite les pièges les plus chers : iCloud pas retiré, barrette d'un autre type, SSD usé ou faux.
"""
from __future__ import annotations

import re

import pc

MOTS = {
    "fr": "je vends bonjour avec très bon état pour une les des est pas envoi fonctionne vendu cause neuf livraison acheté depuis taille écran batterie veste noir noire chargeur barrette barrettes ordinateur état occasion homme bon envoyer vends vend vitre casser légèrement coque",
    "it": "vendo ciao con perfetto stato per una gli delle è non spedizione funziona venduto nuovo comprato della sono causa perfettamente giacca taglia sostituire vetro schermo batteria usato buone condizioni originale uomo donna nera nero misure funzionante tutto tuta pantaloni caricatore scatola di il che caduto trapuntata ottimo ottime",
    "es": "vendo hola con buen estado para una los las es no envío funciona vendido nuevo comprado del está muy perfecto pantalla batería chaqueta talla hombre mujer funciona modelo oscuro solo pantalón cargador caja que portátil memoria incluye años negro usado cambiar tiene",
    "de": "verkaufe hallo mit sehr gut zustand für eine der die das ist nicht versand funktioniert verkauft neu gekauft und wurde keine größe jacke zustand akku ladegerät ich ist ein eine mein nur gebraucht funktionieren funktionstüchtig herren schwarz top",
    "nl": "verkoop hallo met zeer goede staat voor een het de is niet verzenden werkt verkocht nieuw gekocht en geen deze scherm batterij maat jas oplader doos meer nodig ik mijn hierbij goed zwart kapot achterkant",
    "pt": "vendo olá com bom estado para uma os das é não envio funciona vendido novo comprado está muito perfeito em tamanho caixa tem ecrã traseira bateria carregador casaco num preto usado memória telefone peças reparação deixou são",
    "en": "selling hello with very good condition for the and is not shipping works sold new bought it's in perfect used size condition jacket battery screen charger box men's black grey new used works laptop please to of",
}
MOTS = {k: set(v.split()) for k, v in MOTS.items()}
MOTS["nl"] -= {"de", "en", "is"}  # communs au français et à l'anglais
SIGNES = {"fr": r"[œ]|\bc'est\b|\bj'ai\b|\bqu'", "it": r"\bè\b|\bpiù\b|\bperché\b", "es": r"[ñ¿¡]|ción\b", "de": r"[ß]|\bü|ä", "pt": r"[ãõ]|ção\b", "nl": r"\bij|ij[kn]\b", "en": r"\bthe\b"}


def langue(texte: str) -> str:
    """Langue la plus probable d'une annonce. Français dans le doute : c'est le site français."""
    t = (texte or "").lower()
    mots = re.findall(r"[a-zà-ÿœß']+", t)
    notes = {k: sum(m in v for m in mots) + 2 * len(re.findall(SIGNES[k], t)) for k, v in MOTS.items()}
    k = max(notes, key=lambda x: (notes[x], x == "fr"))
    return k if notes[k] > notes["fr"] else "fr"


TEXTES = {
    "iphone": {
        "fr": "Bonjour, je suis intéressé par l'iPhone. Est-ce que le compte iCloud est bien retiré (Localiser désactivé) ? Il fait combien de % de batterie, et Face ID marche ? Merci !",
        "en": "Hi, I'm interested in the iPhone. Is the iCloud account removed (Find My turned off)? What is the battery health, and does Face ID work? Thanks!",
        "it": "Ciao, sono interessato all'iPhone. L'account iCloud è stato rimosso (Dov'è disattivato)? Quanto è la salute della batteria, e il Face ID funziona? Grazie!",
        "es": "Hola, me interesa el iPhone. ¿La cuenta de iCloud está quitada (Buscar desactivado)? ¿Qué % de batería tiene y funciona el Face ID? ¡Gracias!",
        "de": "Hallo, ich interessiere mich für das iPhone. Ist der iCloud-Account entfernt („Wo ist?“ ausgeschaltet)? Wie viel % hat der Akku, und funktioniert Face ID? Danke!",
        "nl": "Hallo, ik heb interesse in de iPhone. Is het iCloud-account verwijderd (Zoek mijn uitgeschakeld)? Hoeveel % is de batterij, en werkt Face ID? Bedankt!",
        "pt": "Olá, tenho interesse no iPhone. A conta iCloud foi removida (Encontrar desativado)? Qual é a % da bateria, e o Face ID funciona? Obrigado!"},
    "ram": {
        "fr": "Bonjour, je suis intéressé par la RAM. Vous pouvez m'envoyer une photo nette de l'étiquette ? Elle a été testée et fonctionne bien ? Merci !",
        "en": "Hi, I'm interested in the RAM. Could you send me a clear photo of the label? Has it been tested and does it work? Thanks!",
        "it": "Ciao, sono interessato alla RAM. Puoi mandarmi una foto nitida dell'etichetta? È stata testata e funziona? Grazie!",
        "es": "Hola, me interesa la RAM. ¿Me puedes enviar una foto nítida de la etiqueta? ¿Está probada y funciona bien? ¡Gracias!",
        "de": "Hallo, ich interessiere mich für den RAM. Können Sie mir ein scharfes Foto vom Etikett schicken? Wurde er getestet und funktioniert er? Danke!",
        "nl": "Hallo, ik heb interesse in het RAM-geheugen. Kun je een duidelijke foto van het etiket sturen? Is het getest en werkt het? Bedankt!",
        "pt": "Olá, tenho interesse na RAM. Pode enviar uma foto nítida da etiqueta? Foi testada e funciona bem? Obrigado!"},
    "ssd": {
        "fr": "Bonjour, je suis intéressé par le SSD. Vous pouvez m'envoyer une capture de CrystalDiskInfo (santé et heures) ? Merci !",
        "en": "Hi, I'm interested in the SSD. Could you send me a CrystalDiskInfo screenshot (health and hours)? Thanks!",
        "it": "Ciao, sono interessato all'SSD. Puoi mandarmi uno screenshot di CrystalDiskInfo (salute e ore)? Grazie!",
        "es": "Hola, me interesa el SSD. ¿Me puedes enviar una captura de CrystalDiskInfo (salud y horas)? ¡Gracias!",
        "de": "Hallo, ich interessiere mich für die SSD. Können Sie mir einen Screenshot von CrystalDiskInfo schicken (Zustand und Stunden)? Danke!",
        "nl": "Hallo, ik heb interesse in de SSD. Kun je een screenshot van CrystalDiskInfo sturen (gezondheid en uren)? Bedankt!",
        "pt": "Olá, tenho interesse no SSD. Pode enviar uma captura do CrystalDiskInfo (saúde e horas)? Obrigado!"},
    "pc": {
        "fr": "Bonjour, je suis intéressé par le PC. Il s'allume et arrive bien sur Windows ? Pas de mot de passe BIOS ? Le chargeur est fourni, et la batterie tient combien de temps ? Merci !",
        "en": "Hi, I'm interested in the PC. Does it turn on and boot into Windows? No BIOS password? Is the charger included, and how long does the battery last? Thanks!",
        "it": "Ciao, sono interessato al PC. Si accende e arriva a Windows? Nessuna password del BIOS? Il caricatore è incluso, e quanto dura la batteria? Grazie!",
        "es": "Hola, me interesa el PC. ¿Enciende y arranca Windows? ¿Sin contraseña de BIOS? ¿Incluye el cargador, y cuánto dura la batería? ¡Gracias!",
        "de": "Hallo, ich interessiere mich für den PC. Startet er bis Windows? Kein BIOS-Passwort? Ist das Ladegerät dabei, und wie lange hält der Akku? Danke!",
        "nl": "Hallo, ik heb interesse in de pc. Start hij op tot Windows? Geen BIOS-wachtwoord? Zit de oplader erbij, en hoe lang gaat de batterij mee? Bedankt!",
        "pt": "Olá, tenho interesse no PC. Liga e arranca no Windows? Sem senha na BIOS? O carregador está incluído, e quanto dura a bateria? Obrigado!"},
    "mac": {  # le piège le plus cher d'un MacBook : le compte du vendeur, ou celui de son entreprise, encore dessus
        "fr": "Bonjour, je suis intéressé par le MacBook. Est-ce que le compte iCloud est bien retiré (Localiser désactivé), et il n'est pas géré par une entreprise ou une école ? Il s'allume bien, et la batterie a combien de cycles ? Le chargeur est fourni ? Merci !",
        "en": "Hi, I'm interested in the MacBook. Is the iCloud account removed (Find My turned off), and is it free of any company or school management? Does it turn on fine, and how many battery cycles does it have? Is the charger included? Thanks!",
        "it": "Ciao, sono interessato al MacBook. L'account iCloud è stato rimosso (Dov'è disattivato) e non è gestito da un'azienda o una scuola? Si accende bene, e quanti cicli ha la batteria? Il caricatore è incluso? Grazie!",
        "es": "Hola, me interesa el MacBook. ¿La cuenta de iCloud está quitada (Buscar desactivado) y no está gestionado por una empresa o un colegio? ¿Enciende bien y cuántos ciclos tiene la batería? ¿Incluye el cargador? ¡Gracias!",
        "de": "Hallo, ich interessiere mich für das MacBook. Ist der iCloud-Account entfernt („Wo ist?“ ausgeschaltet) und wird es nicht von einer Firma oder Schule verwaltet? Startet es normal, und wie viele Ladezyklen hat der Akku? Ist das Ladegerät dabei? Danke!",
        "nl": "Hallo, ik heb interesse in de MacBook. Is het iCloud-account verwijderd (Zoek mijn uitgeschakeld) en wordt hij niet beheerd door een bedrijf of school? Start hij goed op, en hoeveel laadcycli heeft de batterij? Zit de oplader erbij? Bedankt!",
        "pt": "Olá, tenho interesse no MacBook. A conta iCloud foi removida (Encontrar desativado) e não é gerido por uma empresa ou escola? Liga bem, e quantos ciclos tem a bateria? O carregador está incluído? Obrigado!"},
    "tour": {
        "fr": "Bonjour, je suis intéressé par le PC. Il s'allume et arrive bien sur Windows ? Vous pouvez m'envoyer une photo de l'intérieur et une capture avec le processeur et la carte graphique ? Il a déjà eu une panne ? Merci !",
        "en": "Hi, I'm interested in the PC. Does it turn on and boot into Windows? Could you send me a photo of the inside and a screenshot showing the processor and graphics card? Has it ever had a fault? Thanks!",
        "it": "Ciao, sono interessato al PC. Si accende e arriva a Windows? Puoi mandarmi una foto dell'interno e uno screenshot con processore e scheda grafica? Ha mai avuto guasti? Grazie!",
        "es": "Hola, me interesa el PC. ¿Enciende y arranca Windows? ¿Me puedes enviar una foto del interior y una captura con el procesador y la tarjeta gráfica? ¿Ha tenido alguna avería? ¡Gracias!",
        "de": "Hallo, ich interessiere mich für den PC. Startet er bis Windows? Können Sie mir ein Foto vom Innenraum und einen Screenshot mit Prozessor und Grafikkarte schicken? Hatte er schon einen Defekt? Danke!",
        "nl": "Hallo, ik heb interesse in de pc. Start hij op tot Windows? Kun je een foto van de binnenkant en een screenshot met de processor en grafische kaart sturen? Heeft hij ooit een defect gehad? Bedankt!",
        "pt": "Olá, tenho interesse no PC. Liga e arranca no Windows? Pode enviar uma foto do interior e uma captura com o processador e a placa gráfica? Já teve alguma avaria? Obrigado!"},
    "vet": {
        "fr": "Bonjour, je suis intéressé par l'article. Vous pouvez m'envoyer une photo de l'étiquette intérieure et me dire s'il y a des défauts ? Merci !",
        "en": "Hi, I'm interested in the item. Could you send me a photo of the inside label and tell me if there are any flaws? Thanks!",
        "it": "Ciao, sono interessato all'articolo. Puoi mandarmi una foto dell'etichetta interna e dirmi se ci sono difetti? Grazie!",
        "es": "Hola, me interesa el artículo. ¿Me puedes enviar una foto de la etiqueta interior y decirme si tiene algún defecto? ¡Gracias!",
        "de": "Hallo, ich interessiere mich für den Artikel. Können Sie mir ein Foto vom Innenetikett schicken und sagen, ob es Mängel gibt? Danke!",
        "nl": "Hallo, ik heb interesse in het artikel. Kun je een foto van het binnenlabel sturen en zeggen of er gebreken zijn? Bedankt!",
        "pt": "Olá, tenho interesse no artigo. Pode enviar uma foto da etiqueta interior e dizer se tem algum defeito? Obrigado!"},
}
NOMS = {"fr": "français", "en": "anglais", "it": "italien", "es": "espagnol", "de": "allemand", "nl": "néerlandais", "pt": "portugais"}


def categorie(base, annonce_id: int) -> tuple[str, str]:
    """(« ram », texte de l'annonce) d'après la table où le bot l'a rangée."""
    with base.cnx() as db:
        presentes = {x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ("ram", "ssd", "pc", "vet"):
            if table in presentes and (r := db.execute(f"SELECT titre, details FROM {table} WHERE id=?", (annonce_id,)).fetchone()):
                return table, f"{r['titre']} {(r['details'] or '').split('|')[-1]}"
        r = db.execute("SELECT titre, details FROM annonces WHERE id=?", (annonce_id,)).fetchone()
    return "iphone", f"{r['titre']} {(r['details'] or '').split('|')[-1]}" if r else ""


def question(base, annonce_id: int) -> str:
    type_, texte = categorie(base, annonce_id)
    l = langue(texte)
    if type_ == "pc":
        s = pc.lire_specs(texte)
        type_ = "mac" if s.mac else "tour" if s.fixe else "pc"
    m = f"💬 À copier et envoyer au vendeur ({NOMS[l]}) :\n```\n{TEXTES[type_][l]}\n```"
    return m if l == "fr" else m + f"-# En français : {TEXTES[type_]['fr']}"
