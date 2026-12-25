/* Applique le thème avant le premier rendu (évite le flash clair/sombre). */
(function () {
  var t = null;
  try { t = localStorage.getItem('crm-theme'); } catch (e) { /* stockage bloqué */ }
  if (t !== 'light' && t !== 'dark') {
    t = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }
  document.documentElement.dataset.theme = t;
})();
