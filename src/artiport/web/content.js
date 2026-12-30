if (window.parent !== window) {
  const reportLocation = () => window.parent.postMessage({type:'artiport-location', url:location.href}, '*');
  for (const type of ['DOMContentLoaded', 'pageshow', 'hashchange', 'popstate']) window.addEventListener(type, reportLocation);
  for (const method of ['pushState', 'replaceState']) {
    const original = history[method];
    history[method] = function(...args) {
      const result = original.apply(this, args);
      reportLocation();
      return result;
    };
  }
}
window.addEventListener('click', event => {
  if (window.parent === window) return;
  const link = event.target.closest?.('a[href]');
  if (!link || link.hasAttribute('download') || event.defaultPrevented) return;
  const href = link.getAttribute('href');
  if (!URL.canParse(href, document.baseURI)) return;
  const url = new URL(href, document.baseURI);
  if (!['http:', 'https:'].includes(url.protocol)) return;
  const packageURL = location.href.split('/', 5).join('/') + '/';
  const path = url.pathname.replace(/%([0-9a-f]{2})/gi, (_, hex) => String.fromCharCode(parseInt(hex, 16)));
  // The portal frame can show only this package's pages, and a sandboxed frame cannot show PDFs.
  if (!url.href.startsWith(packageURL) || /\.pdf$/i.test(path)) link.setAttribute('target', '_blank');
});
// Capture loadstart for packaged and dynamically created videos, including muted previews.
document.addEventListener('loadstart', event => {
  if (event.target instanceof HTMLVideoElement) event.target.playsInline = true;
}, true);
