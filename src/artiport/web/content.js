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
  const questionOf = target => target.closest?.('form[data-artiport-answers] fieldset[data-question]');
  const fieldsOf = question => [...question.elements].filter(field =>
    field.name && field.matches('input, select, textarea') && !['hidden', 'button', 'submit', 'reset', 'image', 'file'].includes(field.type));
  // Files the portal has stored, by question.
  const attached = {};
  const read = question => {
    const id = question.dataset.question;
    const answer = {id, question:clean(question.querySelector('legend')?.textContent), choices:[], notes:'', fields:{}, files:attached[id] ?? []};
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
  const attach = (question, files) => { if (files.length) post({type:'artiport-attach', id:question.dataset.question, files}); };
  let isFilling = false;
  const fill = (question, {fields, files}) => {
    for (const field of fieldsOf(question)) {
      const values = fields[field.name] ?? [];
      if (isToggle(field)) field.checked = values.includes(field.value);
      else field.value = values[0] ?? '';
    }
    attached[question.dataset.question] = files;
    showFiles(question);
    // The page's own script may show what is chosen.
    question.dispatchEvent(new Event('input', {bubbles:true}));
  };
  const controls = question => {
    const present = question.querySelector('[data-artiport-controls]');
    if (present) return present.parts;
    const box = document.createElement('div');
    box.dataset.artiportControls = '';
    const list = document.createElement('ul');
    Object.assign(list.style, {listStyle:'none', padding:'0', margin:'12px 0 0', display:'flex', flexWrap:'wrap', gap:'8px'});
    const row = document.createElement('div');
    Object.assign(row.style, {display:'flex', flexWrap:'wrap', gap:'8px', marginTop:'12px'});
    const button = onclick => Object.assign(document.createElement('button'), {type:'button', onclick});
    const ask = action => button(() => post({type:`artiport-${action}`, id:question.dataset.question}));
    const picker = document.createElement('input');
    picker.type = 'file';
    picker.multiple = true;
    picker.hidden = true;
    picker.onchange = () => { attach(question, [...picker.files]); picker.value = ''; };
    const choose = button(() => picker.click());
    const hint = Object.assign(document.createElement('span'), {textContent:'or drop or paste them here'});
    Object.assign(hint.style, {alignSelf:'center', opacity:'0.7'});
    const problem = document.createElement('span');
    problem.role = 'alert';
    box.parts = {list, send:ask('send'), undo:ask('undo'), choose, hint, problem};
    row.append(box.parts.send, box.parts.undo, choose, hint, picker, problem);
    box.append(list, row);
    question.append(box);
    return box.parts;
  };
  function showFiles(question) {
    const {list} = controls(question), id = question.dataset.question;
    list.replaceChildren(...(attached[id] ?? []).map((file, index) => {
      const item = document.createElement('li');
      Object.assign(item.style, {display:'flex', alignItems:'center', gap:'4px', border:'1px solid currentColor', borderRadius:'6px', padding:'2px 4px 2px 8px'});
      const remove = Object.assign(document.createElement('button'), {type:'button', textContent:'×', ariaLabel:`Remove ${file.name}`,
        onclick:() => { attached[id] = attached[id].toSpliced(index, 1); showFiles(question); report(false); }});
      item.append(file.name, remove);
      return item;
    }));
  }
  document.addEventListener('DOMContentLoaded', () => report(true));
  for (const type of ['input', 'change']) document.addEventListener(type, () => { if (!isFilling && questions().length) report(false); });
  document.addEventListener('paste', event => {
    const question = questionOf(event.target), files = [...(event.clipboardData?.files ?? [])];
    if (!question || !files.length) return;
    event.preventDefault();
    attach(question, files);
  });
  const dropStyle = Object.assign(document.createElement('style'), {
    textContent:'[data-artiport-drop]{outline:2px dashed currentColor;outline-offset:4px}[data-artiport-drop=over]{outline-style:solid}'});
  let dragEnd;
  // Marks every question that takes files, the one under the pointer solid; none when `over` is undefined.
  const showDrop = over => {
    if (!dropStyle.isConnected) document.head.append(dropStyle);
    for (const question of questions()) {
      if (over === undefined || controls(question).choose.disabled) delete question.dataset.artiportDrop;
      else question.dataset.artiportDrop = question === over ? 'over' : '';
    }
  };
  document.addEventListener('dragover', event => {
    if (!event.dataTransfer.types.includes('Files')) return;
    const question = questionOf(event.target);
    if (question) event.preventDefault();
    showDrop(question ?? null);
    // Browsers repeat dragover at least every 550 ms while a drag stays over the page.
    clearTimeout(dragEnd);
    dragEnd = setTimeout(() => showDrop(), 700);
  });
  document.addEventListener('drop', event => {
    clearTimeout(dragEnd);
    showDrop();
    const question = questionOf(event.target);
    if (!question || !event.dataTransfer.files.length) return;
    event.preventDefault();
    attach(question, [...event.dataTransfer.files]);
  });
  window.addEventListener('message', event => {
    if (event.source !== window.parent) return;
    const {type, answers, states, id, files} = event.data;
    if (type === 'artiport-fill') {
      isFilling = true;
      for (const question of questions()) if (answers[question.dataset.question]) fill(question, answers[question.dataset.question]);
      isFilling = false;
      report(false);
    }
    const question = questions().find(item => item.dataset.question === id);
    if (type === 'artiport-attached' && question) {
      attached[id] = [...(attached[id] ?? []), ...files];
      showFiles(question);
      report(false);
    }
    if (type === 'artiport-states') for (const question of questions()) {
      const state = states[question.dataset.question];
      if (!state) continue;
      const {send, undo, choose, hint, problem} = controls(question);
      setText(send, state.send);
      send.disabled = !state.canSend;
      setText(undo, state.undo);
      undo.style.display = state.undo ? '' : 'none';
      setText(choose, state.choose);
      choose.disabled = !state.canChoose;
      hint.hidden = !state.canChoose;
      setText(problem, state.problem);
    }
  });
}
