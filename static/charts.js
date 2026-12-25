/* Resell CRM · graphiques SVG/HTML sans dépendance.
   Règles : marques fines, extrémités arrondies 4 px ancrées à la ligne de base,
   2 px d'espace entre segments empilés, grille discrète, survol avec infobulle,
   texte toujours dans les encres de texte (jamais la couleur de série). */
(function () {
  'use strict';
  var NS = 'http://www.w3.org/2000/svg';

  function svg(tag, attrs) {
    var e = document.createElementNS(NS, tag);
    for (var k in attrs || {}) if (attrs[k] !== undefined && attrs[k] !== null) e.setAttribute(k, attrs[k]);
    return e;
  }
  function h(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }

  /* ---------- Infobulle partagée ---------- */
  var tipEl = null;
  function tip() { return tipEl || (tipEl = document.getElementById('tip')); }
  function showTip(evt, title, rows) {
    var t = tip(); if (!t) return;
    t.replaceChildren();
    if (title) t.append(h('b', '', title));
    (rows || []).forEach(function (r) {
      var line = h('div', 'row'), k = h('span', '');
      if (r.cls) { var sw = h('i', ''); sw.style.background = 'var(--' + r.cls + ')'; k.append(sw); }
      k.append(document.createTextNode(r.label));
      line.append(k, h('span', '', r.value));
      t.append(line);
    });
    t.hidden = false;
    moveTip(evt);
  }
  function moveTip(evt) {
    var t = tip(); if (!t || t.hidden) return;
    var pad = 14, w = t.offsetWidth, hh = t.offsetHeight;
    var x = evt.clientX + pad, y = evt.clientY + pad;
    if (x + w > window.innerWidth - 8) x = evt.clientX - w - pad;
    if (y + hh > window.innerHeight - 8) y = evt.clientY - hh - pad;
    t.style.left = Math.max(8, x) + 'px';
    t.style.top = Math.max(8, y) + 'px';
  }
  function hideTip() { var t = tip(); if (t) t.hidden = true; }

  /* Rectangle à coins supérieurs arrondis (extrémité de donnée), base droite. */
  function topRounded(x, y, w, hgt, r) {
    r = Math.max(0, Math.min(r, w / 2, hgt));
    return 'M' + x + ',' + (y + hgt) + 'V' + (y + r) + 'Q' + x + ',' + y + ' ' + (x + r) + ',' + y +
      'H' + (x + w - r) + 'Q' + (x + w) + ',' + y + ' ' + (x + w) + ',' + (y + r) + 'V' + (y + hgt) + 'Z';
  }

  function niceMax(v) {
    if (!(v > 0)) return 1;
    var p = Math.pow(10, Math.floor(Math.log10(v))), n = v / p;
    var s = n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10;
    return s * p;
  }

  /* ---------- Barres verticales empilées ----------
     opts: { buckets:[{label, title, values:[...] }], series:[{name, cls}], height, fmt, axisEvery } */
  function bars(container, opts) {
    container.replaceChildren();
    var buckets = opts.buckets || [], series = opts.series || [];
    var W = Math.max(280, container.clientWidth || 600), H = opts.height || 180;
    var m = { t: 8, r: 4, b: 22, l: 34 };
    var iw = W - m.l - m.r, ih = H - m.t - m.b;
    var max = niceMax(Math.max.apply(null, buckets.map(function (b) { return b.values.reduce(function (a, c) { return a + c; }, 0); }).concat([0])));
    var fmt = opts.fmt || function (v) { return String(Math.round(v)); };
    var root = svg('svg', { viewBox: '0 0 ' + W + ' ' + H, height: H, role: 'img', 'aria-label': opts.label || 'Graphique' });
    var axis = svg('g', { class: 'axis' });
    var nt = [4, 5, 2, 1].find(function (t) { return Number.isInteger(+(max / t).toFixed(6)); }) || 1;
    for (var i = 0; i <= nt; i++) {
      var v = max * i / nt, y = m.t + ih - ih * i / nt;
      root.append(svg('line', { class: i ? 'gridline' : 'baseline', x1: m.l, x2: W - m.r, y1: y, y2: y }));
      var tx = svg('text', { x: m.l - 8, y: y + 3.5, 'text-anchor': 'end' }); tx.textContent = fmt(v); axis.append(tx);
    }
    var n = Math.max(1, buckets.length), slot = iw / n, bw = Math.max(2, Math.min(28, slot * 0.62));
    var every = opts.axisEvery || Math.ceil(n / Math.max(1, Math.floor(iw / 64)));
    buckets.forEach(function (b, bi) {
      var x0 = m.l + bi * slot, cx = x0 + slot / 2, x = cx - bw / 2;
      var g = svg('g', {});
      var hit = svg('rect', { class: 'hit', x: x0, y: m.t, width: slot, height: ih });
      var band = svg('rect', { class: 'hover-band', x: x0 + 1, y: m.t, width: Math.max(0, slot - 2), height: ih, rx: 4 });
      g.append(band);
      var base = m.t + ih, total = 0;
      var visibles = b.values.map(function (val, si) { return { val: val, si: si }; }).filter(function (s) { return s.val > 0; });
      visibles.forEach(function (s, k) {
        var hh = ih * s.val / max, top = base - hh;
        var gap = k < visibles.length - 1 ? 0 : 0;
        var last = k === visibles.length - 1;
        var hDraw = Math.max(1, hh - (k > 0 ? 2 : 0));
        var p = last ? topRounded(x, top, bw, hDraw, 4) : 'M' + x + ',' + top + 'h' + bw + 'v' + hDraw + 'h' + (-bw) + 'Z';
        g.append(svg('path', { d: p, class: series[s.si] ? series[s.si].cls : 's1' }));
        base = top - gap; total += s.val;
      });
      g.append(hit);
      hit.addEventListener('mouseenter', function (e) {
        band.classList.add('on');
        showTip(e, b.title || b.label, series.map(function (s, si) { return { label: s.name, value: fmt(b.values[si] || 0), cls: s.var }; }));
      });
      hit.addEventListener('mousemove', moveTip);
      hit.addEventListener('mouseleave', function () { band.classList.remove('on'); hideTip(); });
      root.append(g);
      if (bi % every === 0) {
        var t = svg('text', { x: cx, y: H - 6, 'text-anchor': 'middle' }); t.textContent = b.label; axis.append(t);
      }
    });
    root.append(axis);
    container.append(root);
    if (!buckets.length) container.append(h('p', 'empty', opts.empty || 'Pas encore de données.'));
  }

  /* ---------- Sparkline ---------- */
  function spark(values, w, hgt) {
    w = w || 72; hgt = hgt || 26;
    var el = svg('svg', { class: 'spark', viewBox: '0 0 ' + w + ' ' + hgt, 'aria-hidden': 'true', preserveAspectRatio: 'none' });
    var vals = (values || []).filter(function (v) { return isFinite(v); });
    if (vals.length < 2) return el;
    var max = Math.max.apply(null, vals), min = Math.min.apply(null, vals), span = (max - min) || 1;
    var pts = vals.map(function (v, i) { return [(i / (vals.length - 1)) * w, hgt - 2 - ((v - min) / span) * (hgt - 4)]; });
    var d = pts.map(function (p, i) { return (i ? 'L' : 'M') + p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join('');
    el.append(svg('path', { class: 'spark-area', d: d + 'L' + w + ',' + hgt + 'L0,' + hgt + 'Z' }), svg('path', { class: 'spark-line', d: d }));
    return el;
  }

  /* ---------- Barres horizontales (HTML) ---------- */
  function hbars(rows, opts) {
    opts = opts || {};
    var wrap = h('div', 'hbars');
    var max = Math.max.apply(null, rows.map(function (r) { return Math.abs(r.value) || 0; }).concat([opts.max || 0, 1e-9]));
    rows.forEach(function (r) {
      var row = h('div', 'hbar'), track = h('span', 'track'), fill = h('i', '');
      fill.style.width = (100 * Math.abs(r.value || 0) / max).toFixed(2) + '%';
      if (r.color) fill.style.background = r.color;
      if (r.value) track.append(fill);  // zéro : pas de petit trait
      var lab = h('span', '', r.label); lab.title = r.label;
      row.append(lab, track, h('b', '', r.display !== undefined ? r.display : String(r.value)));
      if (r.tip) {
        row.addEventListener('mouseenter', function (e) { showTip(e, r.label, r.tip); });
        row.addEventListener('mousemove', moveTip);
        row.addEventListener('mouseleave', hideTip);
      }
      wrap.append(row);
    });
    return wrap;
  }

  /* ---------- Barres divergentes (marges +/-) en SVG ---------- */
  function diverging(container, rows, opts) {
    opts = opts || {};
    container.replaceChildren();
    if (!rows.length) { container.append(h('p', 'empty', opts.empty || 'Aucune donnée.')); return; }
    var W = Math.max(280, container.clientWidth || 520), rowH = 24, labelW = Math.min(180, W * 0.36), valW = 72;
    var H = rows.length * rowH + 6;
    var iw = W - labelW - valW - 8;
    var maxPos = Math.max(0, Math.max.apply(null, rows.map(function (r) { return r.value; })));
    var maxNeg = Math.max(0, -Math.min.apply(null, rows.map(function (r) { return r.value; })));
    var tot = (maxPos + maxNeg) || 1, zero = labelW + iw * (maxNeg / tot);
    var root = svg('svg', { viewBox: '0 0 ' + W + ' ' + H, height: H, role: 'img', 'aria-label': opts.label || 'Marges' });
    root.append(svg('line', { class: 'baseline', x1: zero, x2: zero, y1: 0, y2: H }));
    rows.forEach(function (r, i) {
      var y = 3 + i * rowH, bh = 12, by = y + (rowH - bh) / 2 - 1;
      var len = iw * Math.abs(r.value) / tot;
      var lab = svg('text', { class: 'label', x: 0, y: y + rowH / 2 + 3 });
      var nom = String(r.label || '—');
      lab.textContent = nom.length > 28 ? nom.slice(0, 27) + '…' : nom;
      root.append(lab);
      var x = r.value >= 0 ? zero + 1 : zero - len - 1;
      if (len >= 1) {
        // Extrémité arrondie côté donnée, base plate contre l'axe zéro.
        var rr = Math.min(4, len / 2, bh / 2), d;
        if (r.value >= 0) d = 'M' + x + ',' + by + 'H' + (x + len - rr) + 'Q' + (x + len) + ',' + by + ' ' + (x + len) + ',' + (by + rr) + 'V' + (by + bh - rr) + 'Q' + (x + len) + ',' + (by + bh) + ' ' + (x + len - rr) + ',' + (by + bh) + 'H' + x + 'Z';
        else d = 'M' + (x + len) + ',' + by + 'H' + (x + rr) + 'Q' + x + ',' + by + ' ' + x + ',' + (by + rr) + 'V' + (by + bh - rr) + 'Q' + x + ',' + (by + bh) + ' ' + (x + rr) + ',' + (by + bh) + 'H' + (x + len) + 'Z';
        root.append(svg('path', { d: d, class: r.value >= 0 ? 'pos-bar' : 'neg-bar' }));
      }
      var val = svg('text', { class: 'label strong', x: W, y: y + rowH / 2 + 3, 'text-anchor': 'end' });
      val.textContent = r.display; root.append(val);
      var hit = svg('rect', { class: 'hit', x: 0, y: y, width: W, height: rowH });
      hit.addEventListener('mouseenter', function (e) { showTip(e, r.label, r.tip || [{ label: 'Marge', value: r.display }]); });
      hit.addEventListener('mousemove', moveTip);
      hit.addEventListener('mouseleave', hideTip);
      root.append(hit);
    });
    container.append(root);
  }

  /* ---------- Barre segmentée (part d'un tout) ---------- */
  function stack(segments) {
    var wrap = h('div', 'stack');
    var tot = segments.reduce(function (a, s) { return a + Math.max(0, s.value || 0); }, 0);
    if (!tot) return wrap;
    segments.forEach(function (s) {
      if (!(s.value > 0)) return;
      var seg = h('i', '');
      seg.style.width = (100 * s.value / tot).toFixed(2) + '%';
      seg.style.background = s.color;
      seg.addEventListener('mouseenter', function (e) { showTip(e, s.label, s.tip || []); });
      seg.addEventListener('mousemove', moveTip);
      seg.addEventListener('mouseleave', hideTip);
      wrap.append(seg);
    });
    return wrap;
  }

  /* Pas « rond » pour une graduation (1, 2, 2,5, 5 × 10^n). */
  function niceStep(v) {
    if (!(v > 0)) return 1;
    var p = Math.pow(10, Math.floor(Math.log10(v))), n = v / p;
    return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p;
  }

  /* ---------- Courbe de projection (série unique + bande d'incertitude) ----------
     opts: { x:[jours], line:[valeurs], lo:[…], hi:[…], ref: valeur de départ,
             height, fmt(v), xfmt(x), title(i), rows(i), label, empty }
     Une seule échelle Y, ligne 2 px, bande discrète, réticule + infobulle au survol,
     seule la valeur finale est étiquetée directement. */
  function projection(container, opts) {
    container.replaceChildren();
    var xs = opts.x || [], line = opts.line || [], n = Math.min(xs.length, line.length);
    if (n < 2) { container.append(h('p', 'empty', opts.empty || 'Pas assez de points pour tracer la projection.')); return; }
    var lo = opts.lo && opts.lo.length >= n ? opts.lo : null, hi = opts.hi && opts.hi.length >= n ? opts.hi : null;
    var fmt = opts.fmt || function (v) { return String(Math.round(v)); };
    var xfmt = opts.xfmt || function (x) { return 'J' + x; };
    var W = Math.max(280, container.clientWidth || 640), H = opts.height || 240;
    var tous = line.slice(0, n).concat(lo ? lo.slice(0, n) : [], hi ? hi.slice(0, n) : []);
    if (isFinite(opts.ref)) tous.push(opts.ref);
    var vmin = Math.min.apply(null, tous), vmax = Math.max.apply(null, tous);
    if (vmax - vmin < 1e-9) { vmax = vmin + 1; }
    var pas = niceStep((vmax - vmin) / 4);
    var y0 = Math.floor(vmin / pas) * pas, y1 = Math.ceil(vmax / pas) * pas;
    if (y0 < 0 && vmin >= 0) y0 = 0;
    var finalTxt = fmt(line[n - 1]);
    var m = { t: 12, r: Math.max(48, finalTxt.length * 7 + 14), b: 24, l: Math.max(44, fmt(y1).length * 6.6 + 12) };
    var iw = W - m.l - m.r, ih = H - m.t - m.b;
    var x0v = xs[0], x1v = xs[n - 1];
    var X = function (v) { return m.l + iw * (v - x0v) / ((x1v - x0v) || 1); };
    var Y = function (v) { return m.t + ih - ih * (v - y0) / ((y1 - y0) || 1); };
    var root = svg('svg', { viewBox: '0 0 ' + W + ' ' + H, height: H, role: 'img', 'aria-label': opts.label || 'Projection' });
    var axis = svg('g', { class: 'axis' });
    for (var v = y0; v <= y1 + pas / 2; v += pas) {
      var y = Y(v);
      root.append(svg('line', { class: Math.abs(v - y0) < 1e-9 ? 'baseline' : 'gridline', x1: m.l, x2: W - m.r, y1: y, y2: y }));
      var ty = svg('text', { x: m.l - 8, y: y + 3.5, 'text-anchor': 'end' }); ty.textContent = fmt(v); axis.append(ty);
    }
    var span = x1v - x0v, pasX = [1, 2, 5, 7, 10, 15, 30, 60, 90, 120].find(function (p) { return span / p <= Math.max(3, Math.floor(iw / 70)); }) || 120;
    for (var xv = x0v; xv <= x1v; xv += pasX) {
      var tx = svg('text', { x: X(xv), y: H - 6, 'text-anchor': xv === x0v ? 'start' : 'middle' }); tx.textContent = xfmt(xv); axis.append(tx);
    }
    var chemin = function (vals) {
      var d = '';
      for (var i = 0; i < n; i++) d += (i ? 'L' : 'M') + X(xs[i]).toFixed(1) + ',' + Y(vals[i]).toFixed(1);
      return d;
    };
    if (lo && hi) {
      var bande = chemin(hi);
      for (var j = n - 1; j >= 0; j--) bande += 'L' + X(xs[j]).toFixed(1) + ',' + Y(lo[j]).toFixed(1);
      root.append(svg('path', { class: 'proj-band', d: bande + 'Z' }));
      root.append(svg('path', { class: 'proj-edge', d: chemin(hi) }), svg('path', { class: 'proj-edge', d: chemin(lo) }));
    }
    if (isFinite(opts.ref)) {
      var yr = Y(opts.ref);
      root.append(svg('line', { class: 'refline', x1: m.l, x2: W - m.r, y1: yr, y2: yr }));
    }
    root.append(svg('path', { class: 'proj-line', d: chemin(line) }));
    var xe = X(xs[n - 1]), ye = Y(line[n - 1]);
    root.append(svg('circle', { class: 'proj-dot', cx: xe, cy: ye, r: 4 }));
    var fin = svg('text', { class: 'label strong', x: xe + 8, y: ye + 4 }); fin.textContent = finalTxt; root.append(fin);
    root.append(axis);
    /* Réticule */
    var cross = svg('line', { class: 'crosshair', x1: 0, x2: 0, y1: m.t, y2: m.t + ih, visibility: 'hidden' });
    var dot = svg('circle', { class: 'proj-dot', r: 4.5, visibility: 'hidden' });
    var hit = svg('rect', { class: 'hit', x: m.l, y: m.t, width: Math.max(0, iw), height: ih });
    root.append(cross, dot, hit);
    function survol(e) {
      var box = root.getBoundingClientRect();
      var sx = (e.clientX - box.left) * (W / (box.width || W));
      var cible = x0v + (sx - m.l) / (iw || 1) * span, idx = 0, best = Infinity;
      for (var k = 0; k < n; k++) { var dd = Math.abs(xs[k] - cible); if (dd < best) { best = dd; idx = k; } }
      var cx = X(xs[idx]);
      cross.setAttribute('x1', cx); cross.setAttribute('x2', cx); cross.setAttribute('visibility', 'visible');
      dot.setAttribute('cx', cx); dot.setAttribute('cy', Y(line[idx])); dot.setAttribute('visibility', 'visible');
      showTip(e, opts.title ? opts.title(idx) : xfmt(xs[idx]), opts.rows ? opts.rows(idx) : [{ label: 'Valeur', value: fmt(line[idx]) }]);
    }
    hit.addEventListener('mouseenter', survol);
    hit.addEventListener('mousemove', survol);
    hit.addEventListener('mouseleave', function () { cross.setAttribute('visibility', 'hidden'); dot.setAttribute('visibility', 'hidden'); hideTip(); });
    container.append(root);
  }

  /* ---------- Jauge de plafond (HTML) ----------
     opts : { label, value (en %), display, marks [70, 90], tone, badge (nœud), foot [gauche, droite], tip [lignes] }.
     Remplissage borné à 100 %, repères de seuil, rôle ARIA meter, état aussi porté par le texte (jamais la couleur seule). */
  function gauge(opts) {
    var v = Math.max(0, Number(opts.value) || 0), marks = opts.marks || [70, 90];
    var niveau = opts.tone !== undefined ? opts.tone : (v >= marks[marks.length - 1] ? 'bad' : v >= marks[0] ? 'warn' : '');
    var root = h('div', 'gauge' + (niveau ? ' ' + niveau : ''));
    var head = h('div', 'gauge-head');
    head.append(h('span', 'gauge-label', opts.label));
    if (opts.badge) head.append(opts.badge);
    head.append(h('b', '', opts.display || (v.toFixed(1) + ' %')));
    var track = h('div', 'gauge-track');
    track.setAttribute('role', 'meter');
    track.setAttribute('aria-label', opts.label);
    track.setAttribute('aria-valuemin', '0');
    track.setAttribute('aria-valuemax', '100');
    track.setAttribute('aria-valuenow', String(Math.min(100, Math.round(v * 10) / 10)));
    track.setAttribute('aria-valuetext', opts.display || (v.toFixed(1) + ' %'));
    var fill = h('i', '');
    fill.style.width = Math.min(100, v).toFixed(2) + '%';
    track.append(fill);
    marks.forEach(function (m) { var t = h('span', 'gauge-mark'); t.style.left = m + '%'; track.append(t); });
    root.append(head, track);
    if (opts.foot) {
      var f = h('div', 'gauge-foot');
      opts.foot.forEach(function (txt) { f.append(h('span', '', txt)); });
      root.append(f);
    }
    if (opts.tip) {
      track.addEventListener('mouseenter', function (e) { showTip(e, opts.label, opts.tip); });
      track.addEventListener('mousemove', moveTip);
      track.addEventListener('mouseleave', hideTip);
    }
    return root;
  }

  /* ---------- Heatmap séquentielle (une teinte, clair → foncé) ----------
     cells : [{ label, value, title, rows }] ; opts : { cols, label, unit }.
     Intensité = mélange de --series-1 dans --surface-3 ; la valeur reste lisible
     au survol (infobulle) et pour les lecteurs d'écran (aria-label par cellule). */
  function heatmap(cells, opts) {
    opts = opts || {};
    var max = Math.max.apply(null, cells.map(function (c) { return Number(c.value) || 0; }).concat([0]));
    var root = h('div', 'heatmap');
    root.setAttribute('role', 'list');
    if (opts.label) root.setAttribute('aria-label', opts.label);
    root.style.setProperty('--cols', String(opts.cols || cells.length || 1));
    cells.forEach(function (c) {
      var v = Number(c.value) || 0, ratio = max ? v / max : 0;
      var cell = h('div', 'heat-cell' + (v ? '' : ' zero') + (max && v === max ? ' peak' : ''));
      cell.setAttribute('role', 'listitem');
      cell.setAttribute('aria-label', (c.title || c.label) + ' : ' + v + (opts.unit ? ' ' + opts.unit : ''));
      var sw = h('i', '');
      // 12 % minimum pour qu'une cellule non nulle se distingue d'une cellule vide.
      if (v) sw.style.background = 'color-mix(in srgb, var(--series-1) ' + Math.round(12 + 88 * ratio) + '%, var(--surface-3))';
      cell.append(sw, h('span', '', c.label));
      cell.addEventListener('mouseenter', function (e) { showTip(e, c.title || c.label, c.rows || [{ label: opts.unit || 'Valeur', value: String(v) }]); });
      cell.addEventListener('mousemove', moveTip);
      cell.addEventListener('mouseleave', hideTip);
      root.append(cell);
    });
    return root;
  }

  window.Charts = { bars: bars, spark: spark, hbars: hbars, diverging: diverging, stack: stack, projection: projection, gauge: gauge, heatmap: heatmap, showTip: showTip, moveTip: moveTip, hideTip: hideTip };
})();
