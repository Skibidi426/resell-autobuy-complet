
(function () {
  const hote = document.getElementById("view-regles");
  if (!hote || document.getElementById("grille-iphone")) return;
  const box = document.createElement("div");
  box.id = "grille-iphone";
  box.className = "card";
  box.innerHTML = "<div class='card-head'><div class='card-title'><h2>Grille iPhone AutoCop</h2></div></div><p class='muted'>Case cochée = achat autorisé si le prix est inférieur ou égal au max de la case. Tout est décoché par défaut.</p><div class='table-wrap'><table class='table' id='grille-iphone-table'></table></div><div class='actions'><button type='button' class='btn primary sm' id='grille-iphone-save'>Enregistrer la grille</button><output id='grille-iphone-msg'></output></div>";
  hote.insertBefore(box, hote.children[1] || null);
  const lib = {parfait:"Parfait", batterie:"Batterie à remplacer", face_id:"Face ID HS", ecran:"Écran cassé", vitre_arriere:"Vitre arrière", camera:"Caméra", charge_autre:"Charge / autre", bloque_icloud:"Bloqué / iCloud"};
  let etat = null;
  function rendre() {
    const table = document.getElementById("grille-iphone-table");
    const conds = etat.conditions;
    let html = "<thead><tr><th>Modèle</th>" + conds.map(c => "<th>" + (lib[c]||c) + "<br><button type='button' data-col='" + c + "'>Tout cocher</button></th>").join("") + "<th></th></tr></thead><tbody>";
    for (const m of etat.modeles) {
      html += "<tr><th>" + m + " <button type='button' data-row='" + m + "'>Tout cocher</button></th>";
      for (const c of conds) {
        const cell = etat.cellules[m][c];
        html += "<td><input type='checkbox' data-m='" + m + "' data-c='" + c + "' " + (cell.acheter ? "checked" : "") + "> <input type='number' min='0' step='0.01' style='width:4.5em' data-pm='" + m + "' data-pc='" + c + "' value='" + cell.prix_max + "'></td>";
      }
      html += "<td><button type='button' data-copy='" + m + "'>Copier le prix</button></td></tr>";
    }
    table.innerHTML = html + "</tbody>";
  }
  function lire() {
    document.querySelectorAll("#grille-iphone-table input[type=checkbox]").forEach(el => {
      etat.cellules[el.dataset.m][el.dataset.c].acheter = el.checked;
    });
    document.querySelectorAll("#grille-iphone-table input[type=number]").forEach(el => {
      etat.cellules[el.dataset.pm][el.dataset.pc].prix_max = Number(el.value || 0);
    });
  }
  box.addEventListener("click", (ev) => {
    const b = ev.target.closest("button");
    if (!b || !etat) return;
    lire();
    if (b.dataset.col) {
      const c = b.dataset.col;
      const allOn = etat.modeles.every(m => etat.cellules[m][c].acheter);
      etat.modeles.forEach(m => { etat.cellules[m][c].acheter = !allOn; });
      rendre();
    } else if (b.dataset.row) {
      const m = b.dataset.row;
      const allOn = etat.conditions.every(c => etat.cellules[m][c].acheter);
      etat.conditions.forEach(c => { etat.cellules[m][c].acheter = !allOn; });
      rendre();
    } else if (b.dataset.copy) {
      const m = b.dataset.copy;
      const prix = etat.cellules[m][etat.conditions[0]].prix_max;
      etat.conditions.forEach(c => { etat.cellules[m][c].prix_max = prix; });
      rendre();
    }
  });
  document.getElementById("grille-iphone-save").addEventListener("click", async () => {
    lire();
    const rep = await fetch("/api/autocop/grille-iphone", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({cellules: etat.cellules})});
    document.getElementById("grille-iphone-msg").textContent = rep.ok ? "Grille enregistrée" : "Enregistrement refusé";
  });
  fetch("/api/autocop/grille-iphone").then(r => r.json()).then(d => { etat = d; rendre(); }).catch(() => {});
})();
