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
window.addEventListener('message', event => {
  if (window.parent === window || event.data?.type !== 'artiport-open-pdf') return;
  if (!Array.from(window.frames).includes(event.source)) return;
  window.parent.postMessage(event.data, '*');
});
window.addEventListener('click', event => {
  if (window.parent === window) return;
  const link = event.target.closest?.('a[href]');
  if (!link || link.hasAttribute('download') || event.defaultPrevented) return;
  const path = link.pathname.replace(/%([0-9a-f]{2})/gi, (_, hex) => String.fromCharCode(parseInt(hex, 16)));
  if (!['http:', 'https:'].includes(link.protocol) || !/\.pdf$/i.test(path)) return;
  event.preventDefault();
  window.parent.postMessage({type:'artiport-open-pdf', url:link.href}, '*');
});
