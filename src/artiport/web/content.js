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
// The page's question form. Only the portal can send it; this reports it and shows its state.
if (window.parent === window.top && window !== window.top) {
  const post = message => window.parent.postMessage(message, '*');
  const isToggle = field => ['radio', 'checkbox'].includes(field.type);
  const clean = text => (text ?? '').replace(/\s+/g, ' ').trim();
  // Safari drops a click if the pressed button's text node is replaced before the release.
  const setText = (element, text) => { if (element.textContent !== text) element.textContent = text; };
  const questions = () => [...document.querySelectorAll('form[data-artiport-answers] fieldset[data-question]')];
  const fieldsOf = question => [...question.elements].filter(field =>
    field.name && field.matches('input, select, textarea') && !['hidden', 'button', 'submit', 'reset', 'image', 'file'].includes(field.type));
  const read = question => {
    const answer = {id:question.dataset.question, question:clean(question.querySelector('legend')?.textContent), choices:[], notes:'', fields:{}};
    for (const field of fieldsOf(question)) {
      if (isToggle(field) ? !field.checked : !field.value.trim()) continue;
      (answer.fields[field.name] ??= []).push(field.value);
      if (isToggle(field)) answer.choices.push(clean(field.labels[0]?.textContent) || field.value);
      else if (field.matches('select')) answer.choices.push(clean(field.selectedOptions[0].textContent));
      else answer.notes += (answer.notes && '\n') + field.value.trim();
    }
    return answer;
  };
  const report = loaded => post({type:'artiport-questions', loaded, questions:questions().map(read)});
  let isFilling = false;
  const fill = (question, fields) => {
    for (const field of fieldsOf(question)) {
      const values = fields[field.name] ?? [];
      if (isToggle(field)) field.checked = values.includes(field.value);
      else field.value = values[0] ?? '';
    }
    // The page's own script may show what is chosen.
    question.dispatchEvent(new Event('input', {bubbles:true}));
  };
  const controls = question => {
    const present = question.querySelector('[data-artiport-controls]');
    if (present) return present;
    const row = document.createElement('div');
    row.dataset.artiportControls = '';
    Object.assign(row.style, {display:'flex', flexWrap:'wrap', gap:'8px', marginTop:'12px'});
    for (const action of ['send', 'undo']) {
      const button = document.createElement('button');
      button.type = 'button';
      button.onclick = () => post({type:`artiport-${action}`, id:question.dataset.question});
      row.append(button);
    }
    const problem = document.createElement('span');
    problem.role = 'alert';
    row.append(problem);
    question.append(row);
    return row;
  };
  document.addEventListener('DOMContentLoaded', () => report(true));
  for (const type of ['input', 'change']) document.addEventListener(type, () => { if (!isFilling && questions().length) report(false); });
  window.addEventListener('message', event => {
    if (event.source !== window.parent) return;
    const {type, fields, states} = event.data;
    if (type === 'artiport-fill') {
      isFilling = true;
      for (const question of questions()) if (fields[question.dataset.question]) fill(question, fields[question.dataset.question]);
      isFilling = false;
      report(false);
    }
    if (type === 'artiport-states') for (const question of questions()) {
      const state = states[question.dataset.question];
      if (!state) continue;
      const [send, undo, problem] = controls(question).children;
      setText(send, state.send);
      send.disabled = !state.canSend;
      setText(undo, state.undo);
      undo.style.display = state.undo ? '' : 'none';
      setText(problem, state.problem);
    }
  });
}
