"""Un seul parcours, appelé exclusivement depuis le bouton du propriétaire."""

import asyncio
import json
import re
import time
from urllib.parse import urlsplit

from controles import CONTROLE, FICHE
from searcher import cents, database

CHECKOUT = re.compile(r"^https://www\.vinted\.fr/checkout(?:[/?#]|$)")
VERIFY = (
    r"""arg => {
  const read = """
    + FICHE
    + r""";
  if(location.origin!=='https://www.vinted.fr' ||
     !new RegExp('^/items/'+arg.id+'(?:-[^/]+)?/?$').test(location.pathname)) return false;
  const buttons=document.querySelectorAll('button[data-testid="item-buy-button"]');
  const b=buttons[0];
  if(buttons.length!==1||!b.checkVisibility()||b.matches(':disabled,[aria-disabled=true]')||
     !/^acheter(?: maintenant)?$/i.test(b.innerText.trim())||
     JSON.stringify(read(arg.id))!==JSON.stringify(arg.snapshot)) return false;
  b.click();return true
}"""
)
READY = (
    """id=>{const read="""
    + FICHE
    + """;const f=read(id);
return f?.connecte && f.protege && document.querySelector('[data-testid="item-buy-button"]') ? f : false}"""
)
SUMMARY = """a=>{const check=""" + CONTROLE + """;return check(a)||false}"""


# GardeAffichage : champ de saisie de carte visible = paiement manuel uniquement.
CARTE_VISIBLE = r"""() => {
 const visible=e=>e&&e.getClientRects().length&&e.checkVisibility({opacityProperty:true,visibilityProperty:true});
 return [...document.querySelectorAll('input,iframe')].some(e=>{
  const a=((e.autocomplete||'')+' '+(e.name||'')+' '+(e.id||'')+' '+(e.title||'')+' '+(e.src||''));
  const champ=visible(e)&&/card|credit|cvv|cvc|expir/i.test(a);
  const iframeCarte=visible(e)&&e.tagName==='IFRAME'&&/payment|card|mangopay|kwixo|stripe|adalene/i.test(a);
  return champ||iframeCarte;
 });
}"""

# Point relais : liste blanche (normalisée sans accents, comparaison souple).
RELAIS_OK = r"""liste=>{
 const n=s=>(s||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
 const t=n(document.body ? document.body.innerText : '');
 return liste.some(x=>{const k=n(String(x));return k&&(t.includes(k)||k.slice(0,12)&&t.includes(k.slice(0,12)))});
}"""

# Détection d'une authentification bancaire (3DS) : le bot s'arrête, la validation reste manuelle.
ALERTE_3DS = r"""() => {
 const t = (document.body?.innerText || '').normalize('NFD').replace(/[\u0300-\u036f]/g,'').replace(/\s+/g,' ');
 return /(?:validez|confirmez|autorisez|approuvez|authentifiez|valider|confirmer|approve|confirm|authorize).{0,110}(?:application bancaire|votre banque|appli bancaire|banking app|bank app)|(?:ouvrez|ouvrez votre|open).{0,50}(?:application bancaire|appli bancaire|application de votre banque|banking app)|(?:3[- ]?d[- ]?secure|authentification forte|authentification bancaire).{0,50}(?:requise?|necessaire|en cours|required|challenge)|(?:saisissez|entrez|enter).{0,35}(?:code de securite|code de verification|one.time password|code recu par sms)/i.test(t)
 || [...document.querySelectorAll('iframe')].some(f=> f.getClientRects().length && /3[- ]?d[- ]?s(?:ecure)?|acs[-_ ]?challenge/i.test(f.title+' '+f.name));
}"""


def latest(root, item, reserve=False, total_centimes=None, auto=None):
    """Marque/réserve une annonce.

    reserve=False : simple vérification de fraîcheur (aucune écriture d'ordre).
    reserve=True  : enregistre l'ordre avec total RÉEL en centimes + mode auto
                    (migration additive idempotente, même transaction)."""
    with database(root) as db:
        db.execute("BEGIN IMMEDIATE" if reserve else "BEGIN")
        db.execute(
            "CREATE TABLE IF NOT EXISTS orders("
            "url TEXT PRIMARY KEY, version INTEGER, ts REAL, "
            "total_centimes INTEGER, auto INTEGER)"
        )
        cols = {r[1] for r in db.execute("PRAGMA table_info(orders)")}
        if "total_centimes" not in cols:
            db.execute("ALTER TABLE orders ADD COLUMN total_centimes INTEGER")
        if "auto" not in cols:
            db.execute("ALTER TABLE orders ADD COLUMN auto INTEGER")
        row = db.execute(
            "SELECT id,data FROM events WHERE url=? ORDER BY id DESC LIMIT 1",
            (item["url"],),
        ).fetchone()
        if not row or row[0] != item["id"]:
            return False
        stored = json.loads(row[1])
        if auto and stored.get("motif") == "Prix hors budget" and stored.get("auto_eligible"):
            stored = stored["auto_eligible"]
        if stored["motif"]:
            return False
        if db.execute("SELECT 1 FROM orders WHERE url=?", (item["url"],)).fetchone():
            return False
        if reserve and auto:
            import pilote as P
            state = P.charger(root)
            if not (state.get("arme") and state.get("confirme")) or not total_centimes:
                return False
            start = time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))
            spent, unknown = db.execute(
                "SELECT coalesce(sum(total_centimes),0), count(*)-count(total_centimes) "
                "FROM orders WHERE ts>=? AND (auto=1 OR auto IS NULL)", (start,)
            ).fetchone()
            if unknown or spent + total_centimes > P.budget_centimes(state):
                return False
            if "plafond_euros" in state and total_centimes > cents(state["plafond_euros"]):
                return False
        if reserve:
            db.execute(
                "INSERT INTO orders(url,version,ts,total_centimes,auto) VALUES(?,?,?,?,?)",
                (
                    item["url"],
                    item["id"],
                    time.time(),
                    total_centimes,
                    1 if auto else 0,
                ),
            )
    return True


def permitted(cfg):
    return cfg["dry_run"] is False and cfg.get("autorisation_plateforme") is True


class Achat:
    def __init__(self, root, cfg, page=None):
        self.root, self.cfg, self.page = root, cfg, page
        self.lock = asyncio.Lock()
        self.pending = False
        self.pw_context = None
        self.trace = None
        self.mode_auto = False
        self.panneaux = None
        self.mode_auto = False

    def relais_autorises(self):
        r = self.cfg.get("point_relais")
        return [x for x in (r or []) if isinstance(x, str) and x.strip()]

    def autocop_actif(self):
        return bool(self.cfg.get("autocop"))

    def alerte_3ds(self):
        return bool(self.cfg.get("alerte_bancaire", True))

    @staticmethod
    def _migrer_orders(db):
        """Migration additive compatible : colonnes total_centimes et auto.
        Idempotent, ne touche jamais aux lignes existantes."""
        db.execute(
            "CREATE TABLE IF NOT EXISTS orders("
            "url TEXT PRIMARY KEY, version INTEGER, ts REAL, "
            "total_centimes INTEGER, auto INTEGER)"
        )
        cols = {r[1] for r in db.execute("PRAGMA table_info(orders)")}
        if "total_centimes" not in cols:
            db.execute("ALTER TABLE orders ADD COLUMN total_centimes INTEGER")
        if "auto" not in cols:
            db.execute("ALTER TABLE orders ADD COLUMN auto INTEGER")

    def depense_journaliere(self):
        """Somme des totaux réels des ordres AUTO du jour, en centimes.

        Renvoie None (blocage prudent) si une ligne auto du jour a un montant
        inconnu (ligne antérieure à la migration) : on n'extrapole jamais."""
        import time as _t

        with database(self.root) as db:
            self._migrer_orders(db)
            jour = _t.strftime("%Y-%m-%d", _t.localtime())
            debut = _t.mktime(_t.strptime(jour, "%Y-%m-%d"))
            inconnus = db.execute(
                "SELECT COUNT(*) FROM orders WHERE ts>=? AND (auto=1 OR auto IS NULL) "
                "AND total_centimes IS NULL",
                (debut,),
            ).fetchone()[0]
            if inconnus:
                return None
            auto_existe = db.execute(
                "SELECT COUNT(*) FROM orders WHERE ts>=? AND auto=1", (debut,)
            ).fetchone()[0]
            if not auto_existe:
                return 0
            return db.execute(
                "SELECT COALESCE(SUM(total_centimes),0) FROM orders "
                "WHERE ts>=? AND auto=1",
                (debut,),
            ).fetchone()[0]

    def budget_autocop_disponible(self):
        """Limite QUOTIDIENNE restante : budget pilote − dépense auto du jour.

        (Le plafond PAR COMMANDE reste config.plafond_euros, appliqué dans
        valid()/checkout(). Ce sont deux bornes distinctes et cumulatives.)
        Renvoie None si la dépense du jour est incertaine (blocage prudent)."""
        import pilote as P

        depense = self.depense_journaliere()
        if depense is None:
            return None
        etat = P.charger(self.root)
        if not (etat.get("arme") and etat.get("confirme")):
            return 0
        # Budget QUOTIDIEN indépendant (etat['budget_euros']).
        budget_quotidien = P.budget_centimes(etat)
        # Plafond PAR COMMANDE auto : etat['plafond_euros'] sinon config.
        plafond_cmd = P.centimes(etat["plafond_euros"]) if "plafond_euros" in etat else cents(self.cfg["plafond_euros"])
        if plafond_cmd is None:
            plafond_cmd = cents(self.cfg["plafond_euros"])
        # Deux bornes distinctes et cumulatives.
        return max(0, min(plafond_cmd, budget_quotidien - depense))

    async def executer_autocop(self, x, regle=None, etat=None, panneaux=None):
        """Achat 100 % automatique. Revalidations DERNIÈRE minute :
        - armement + confirmation du pilote (sinon refus) ;
        - panneaux privés présents (sinon refus : pas d'achat sans traçabilité) ;
        - règle re-vérifiée sur l'annonce ;
        - garde préliminaire sur le prix nu (le TOTAL réel est revalidé dans
          checkout juste avant l'enregistrement de l'ordre) ;
        - plafond dur de la config inchangé (plafond PAR COMMANDE).
        Renvoie le texte moteur, ou None si le déclenchement n'a pas lieu."""
        if self.lock.locked() or self.pending:
            return None
        if etat is None or not (etat.get("arme") and etat.get("confirme")):
            return None
        if panneaux is None:
            return None  # pas de traçabilité => pas d'achat automatique
        import pilote as P

        if regle is None:
            regle = next(
                (r for r in etat.get("regles", []) if P.correspond(x, r, P.budget_centimes(etat))),
                None,
            )
        if not regle or not P.correspond(x, regle, P.budget_centimes(etat)):
            return None
        dispo = self.budget_autocop_disponible()
        if dispo is None or dispo <= 0:
            return None
        estimation_total = x["prix"]
        if estimation_total > dispo:
            return None
        self.regle_auto = regle
        self.mode_auto = True
        try:
            return await self.execute(x)
        finally:
            self.mode_auto = False

    def plafond_actuel(self):
        if self.mode_auto:
            import pilote
            state = pilote.charger(self.root)
            if not (state.get("arme") and state.get("confirme")):
                return 0
            return cents(state.get("plafond_euros", self.cfg["plafond_euros"]))
        return cents(self.cfg["plafond_euros"])

    def valid(self, x):
        return (
            not (self.root / "STOP").exists()
            and 0 <= time.time() - x["ts"] <= 90
            and not x["motif"]
            and x["disponible"] is True
            and x["format"] in self.cfg["formats"]
            and x["go"] in self.cfg["capacites"]
            and 0 < x["prix"] <= self.plafond_actuel()
        )

    async def execute(self, x):
        if self.lock.locked() or self.pending:
            return "Une commande est déjà en cours. Aucun ordre en attente."
        async with self.lock:
            if not self.valid(x) or not await asyncio.to_thread(latest, self.root, x, auto=self.mode_auto):
                return "Annonce expirée, modifiée ou déjà traitée."
            if self.cfg["dry_run"]:
                return "Simulation uniquement. Aucun accès à Vinted ni achat."
            if not permitted(self.cfg) or self.page is None:
                return "Achat désactivé."
            async with asyncio.timeout(150):
                return await self.checkout(x)

    async def checkout(self, x):
        p = self.page
        if p.is_closed() or urlsplit(p.url).path.startswith(("/checkout", "/payment")):
            return "Vérifie la fenêtre Edge avant tout achat."
        ident = x["url"].rsplit("/", 1)[1]
        cap = self.plafond_actuel()
        response = await p.goto(x["url"], wait_until="domcontentloaded", timeout=7000)
        if not response or response.status != 200:
            return "Annonce inaccessible. Aucun nouvel essai."
        f = await (
            await p.wait_for_function(READY, arg=ident, polling=40, timeout=4000)
        ).json_value()
        if (
            f["titre"] != x["titre"]
            or f["description"] != x["description"]
            or f["etat"].lower()
            not in (
                "bon état",
                "très bon état",
                "neuf avec étiquette",
                "neuf sans étiquette",
            )
            or cents(f["prix"]) != x["prix"]
            or cents(f["affiche"]) != x["prix"]
            or not x["prix"] <= cents(f["protege"]) <= cap
        ):
            return "La fiche ou le prix diffère de l’alerte. Arrêt."
        if not await asyncio.to_thread(latest, self.root, x, auto=self.mode_auto) or not self.valid(x):
            return "Alerte révoquée."
        self.pending = True
        if not await p.evaluate(VERIFY, dict(id=ident, snapshot=f)):
            self.pending = False
            return "Fiche non vérifiable."
        # Checkout : même onglet ou nouvel onglet (Vinted 2026, parfois ~70 s).
        # Réaction rapide : wait_for_url (événement) + scrutation 0,2 s du contexte.
        checkout_page = None
        try:
            await p.wait_for_url(CHECKOUT, wait_until="commit", timeout=8000)
            checkout_page = p
        except Exception:
            ctx = getattr(self, "pw_context", None)
            for i in range(600):
                await asyncio.sleep(0.2)
                if CHECKOUT.match(p.url):
                    checkout_page = p
                    break
                if ctx is not None:
                    for q in ctx.pages:
                        if CHECKOUT.match(q.url):
                            checkout_page = q
                            break
                    if checkout_page:
                        break
                if i % 25 == 24 and p.is_closed():
                    break
        if not checkout_page:
            self.pending = False
            return "Le récapitulatif ne s'est pas ouvert. Aucun paiement."
        p = checkout_page
        # Empreinte d'identité : posée APRÈS vérification de la fiche, sur la page de
        # checkout (sessionStorage survit à la navigation dans le même onglet).
        # Best-effort : certains documents refusent sessionStorage ; l'identité reste
        # alors assurée par le lien /items/ visible du checkout.
        try:
            await p.evaluate("id=>sessionStorage.setItem('__autobuyIdentity', String(id))", ident)
        except Exception:
            pass
        args = dict(id=ident, prix=x["prix"], max=cap, payer=False, attendu=None, titre=f["titre"])
        # Total stable : lectures rapprochées (0,25 s) bornées à ~20 s de rendu.
        total = None
        prev = None
        for i in range(80):
            v = await p.evaluate(CONTROLE, args)
            if v and v == prev:
                total = v
                break
            prev = v
            await asyncio.sleep(0.25)
        if not total:
            self.pending = False
            return "Récapitulatif non vérifiable. Aucun paiement."
        if await p.evaluate(CONTROLE, args) != total or not self.valid(x):
            return "Total instable ou arrêt demandé. Aucun paiement."
        # Point relais : vérifier la liste blanche avant tout paiement.
        relais = self.relais_autorises()
        if relais and not await p.evaluate(RELAIS_OK, relais):
            return "Point relais absent de la liste blanche. Aucun paiement."
        # Aucun paiement si un champ de carte bancaire apparaît : validation manuelle uniquement.
        if await p.evaluate(CARTE_VISIBLE):
            return "Champ de carte bancaire demandé : paiement manuel. Aucun clic du bot."
        # ORDRE AUTOMATIQUE (autocop) : revalidation du VRAI total frais compris
        # contre la limite quotidienne indépendante, panneaux valides obligatoires,
        # dans la même transaction d'enregistrement que l'ordre lui-même.
        if self.mode_auto:
            import pilote as P

            etat = P.charger(self.root)
            if not (etat.get("arme") and etat.get("confirme")):
                return "Pilote désarmé en cours de parcours. Aucun paiement."
            if self.regle_auto not in etat.get("regles", []) or not P.correspond(x, self.regle_auto, P.budget_centimes(etat)):
                return "Règle modifiée. Aucun paiement."
            depense = self.depense_journaliere()
            if depense is None:
                return "Dépense du jour incertaine. Blocage prudent. Aucun paiement."
            budget_quotidien = P.budget_centimes(etat)
            # Plafond PAR COMMANDE auto : etat['plafond_euros'] sinon config.
            plafond_cmd = (
                P.centimes(etat["plafond_euros"])
                if "plafond_euros" in etat
                else cents(self.cfg["plafond_euros"])
            )
            if plafond_cmd is None:
                plafond_cmd = cents(self.cfg["plafond_euros"])
            reste = min(plafond_cmd, budget_quotidien - depense)
            if total > reste:
                return "Total au-dessus du budget quotidien restant. Aucun paiement."
            if hasattr(self, "panneaux") and self.panneaux is not None:
                try:
                    # valide() est SYNCHRONE sans paramètre : False = refus.
                    if not self.panneaux.valide():
                        return "Validation des panneaux refusée. Aucun paiement."
                except Exception:
                    return "Panneaux injoignables. Blocage prudent. Aucun paiement."
            else:
                return "Aucun canal de traçabilité. Aucun paiement automatique."
        if not await asyncio.to_thread(
            latest, self.root, x, True, total, self.mode_auto
        ) or not self.valid(x):
            return "Ordre bloqué ou déjà enregistré."
        if (
            await p.evaluate(CONTROLE, {**args, "attendu": total, "payer": True})
            != total
        ):
            return "Contrôle final refusé. Vérifie Edge."
        if self.alerte_3ds():
            # Suivi 3DS : si la page demande une validation bancaire, prévenir puis s'arrêter.
            async def _alerte():
                for _ in range(8):
                    if p.is_closed():
                        return
                    try:
                        if await p.evaluate(ALERTE_3DS):
                            return
                    except Exception:
                        return
                    await asyncio.sleep(0.5)
            asyncio.create_task(_alerte())
        return f"Paiement demandé pour {total / 100:.2f} € livré. Vérifie Edge et ta banque. Achat non confirmé."
