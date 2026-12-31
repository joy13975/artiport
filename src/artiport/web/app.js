const $ = id => document.getElementById(id);
const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const date = seconds => new Intl.DateTimeFormat(undefined, {month:'short', day:'numeric', year:'numeric'}).format(new Date(seconds * 1000));
let queryVersion = 0;
let shown = 0;
let currentArtifact;

function showError(error) {
  const dialog = document.querySelector('dialog[open]');
  const anchor = dialog ? dialog.querySelector('.dialog-heading') : document.querySelector('.topbar');
  anchor.after($('error'));
  $('error').textContent = error.message;
  $('error').hidden = false;
  $('error').scrollIntoView({block:'nearest'});
}
async function api(path, options = {}) {
  const response = await fetch(path, {credentials:'same-origin', ...options, headers:{'Content-Type':'application/json', ...options.headers}});
  const body = await response.json();
  if (!response.ok) throw Object.assign(new Error(body.error?.message || body.detail?.[0]?.msg || `Request failed (${response.status})`), {status:response.status});
  return body;
}
function action(id, callback) {
  $(id).addEventListener('click', async () => {
    const trigger = $(id).closest('.dropdown')?.querySelector('summary');
    trigger?.focus();
    document.querySelectorAll('.dropdown[open]').forEach(menu => menu.open = false);
    $('action-status').textContent = '';
    $('error').hidden = true;
    $(id).disabled = true;
    try { await callback(); } catch (error) { showError(error); }
    finally {
      if ($(id)) {
        $(id).disabled = false;
        if (trigger && !trigger.isConnected) $(id).closest('.dropdown').querySelector('summary').focus();
      }
    }
  });
}
function stateLabel(artifact) {
  return `<span class="state ${escapeHTML(artifact.state)}">${escapeHTML(artifact.state)}${artifact.pinned ? ' · pinned' : ''}</span>`;
}
async function loadLibrary(append = false) {
  const version = ++queryVersion;
  const params = new URLSearchParams({q:$('search').value, offset:append ? shown : 0, limit:100});
  if ($('state').value) params.set('state', $('state').value);
  const result = await api(`/api/artifacts?${params}`);
  if (version !== queryVersion) return;
  const rows = result.items.map(artifact => `<a class="artifact-row" href="/a/${artifact.id}">
    <div><div class="artifact-title">${escapeHTML(artifact.title)}<span class="revision">r${artifact.latest}</span></div><div class="artifact-description">${escapeHTML(artifact.description || (artifact.parent_id ? 'Derived artifact' : 'Static web artifact'))}</div></div>
    <div><div class="owner">${escapeHTML(artifact.owner)}</div><div class="project">${escapeHTML(artifact.project || 'No project')}</div></div>
    ${stateLabel(artifact)}<span class="date">${date(artifact.updated)}</span></a>`).join('');
  if (append) $('artifact-list').insertAdjacentHTML('beforeend', rows);
  else $('artifact-list').innerHTML = rows;
  shown = append ? shown + result.items.length : result.items.length;
  if (!result.total) $('artifact-list').innerHTML = `<div class="empty"><h2>${$('search').value || $('state').value ? 'No artifacts match' : 'No artifacts yet'}</h2><p>${$('search').value || $('state').value ? 'Try another search or lifecycle state.' : 'Publish a static report or prototype to add it to this library.'}</p><a href="/llms.txt" target="_blank" rel="noopener">Read the publishing guide ↗</a></div>`;
  $('count').textContent = `${shown} of ${result.total} artifact${result.total === 1 ? '' : 's'}`;
  $('more').hidden = shown >= result.total;
}
async function loadDetail(id, selected) {
  const [artifact, lineage] = await Promise.all([api(`/api/artifacts/${id}`), api(`/api/artifacts/${id}/lineage`)]);
  currentArtifact = artifact;
  const revision = selected || artifact.latest;
  const selectedRevision = artifact.revisions.find(item => item.number === revision);
  if (!selectedRevision) throw new Error('This revision does not exist.');
  document.title = `${artifact.title} · Artiport`;
  const ancestors = [...lineage.ancestors].reverse().map(item => `<li><a href="/a/${item.id}/r/${item.source_revision}">${escapeHTML(item.title)}</a><div class="muted">${escapeHTML(item.owner)} · r${item.source_revision}${item.state === 'deleted' ? ' · deleted' : ''}</div></li>`).join('');
  const children = lineage.children.map(item => `<li><a href="/a/${item.id}">${escapeHTML(item.title)}</a><div class="muted">${escapeHTML(item.owner)}</div></li>`).join('');
  $('detail').innerHTML = `<a class="back" href="/">← All artifacts</a>
    <div class="detail-heading"><div class="eyebrow">${escapeHTML(artifact.project || 'ARTIFACT')}</div><h1>${escapeHTML(artifact.title)}</h1>
    <div class="detail-state">${stateLabel(artifact)}<span class="muted">Revision ${revision}</span></div>
    ${artifact.description ? `<p class="detail-description">${escapeHTML(artifact.description)}</p>` : ''}</div>
    <div class="actions">${artifact.state === 'active' ? `<a class="primary button" id="open-artifact" href="${escapeHTML(selectedRevision.url)}" target="_blank" rel="noopener">Open artifact <span aria-hidden="true">↗</span></a>` : artifact.state !== 'deleted' ? '<button class="primary" id="revive-artifact">Revive artifact</button>' : ''}
    <details class="dropdown"><summary role="button" aria-label="Artifact actions"><svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/></svg></summary><div class="menu">
    <button id="copy-link">Copy permanent link</button>${artifact.state !== 'deleted' ? `<button id="copy-artifact">Make my copy</button><button id="pin-artifact">${artifact.pinned ? 'Unpin' : 'Pin to keep'}</button>${artifact.state !== 'archived' ? '<button id="archive-artifact">Archive artifact</button>' : ''}<button id="delete-artifact" class="destructive">Delete artifact</button>` : ''}</div></details></div>
    <dl class="metadata"><div><dt>Owner</dt><dd>${escapeHTML(artifact.owner)}</dd></div><div><dt>Published</dt><dd>${date(artifact.created)}</dd></div><div><dt>Last opened</dt><dd>${date(artifact.last_used)}</dd></div></dl>
    ${artifact.state === 'deleted' ? '<p class="notice">This artifact was deleted. Its provenance remains, and copies have their own lifecycle.</p>' : ''}
    <div class="detail-grid"><section><h3>Revisions</h3><ul class="version-list">${artifact.revisions.map(item => `<li><a href="/a/${id}/r/${item.number}"><span>Revision ${item.number}${item.number === artifact.latest ? ' · latest' : ''}</span><span class="muted">${date(item.created)}</span></a></li>`).join('')}</ul></section>
    <section><h3>Lineage</h3><ul class="lineage-list">${ancestors}<li><strong>${escapeHTML(artifact.title)}</strong><div class="muted">This artifact · ${escapeHTML(artifact.owner)}</div></li>${children}</ul></section></div>`;
  if ($('revive-artifact')) action('revive-artifact', async () => { await api(`/api/artifacts/${id}/revive`, {method:'POST'}); await loadDetail(id, revision); $('open-artifact').focus(); });
  if ($('pin-artifact')) action('pin-artifact', async () => { await api(`/api/artifacts/${id}/pin`, {method:'POST', body:JSON.stringify({pinned:!artifact.pinned})}); await loadDetail(id, revision); });
  if ($('archive-artifact')) action('archive-artifact', async () => { await api(`/api/artifacts/${id}/archive`, {method:'POST'}); await loadDetail(id, revision); $('revive-artifact').focus(); $('action-status').textContent = 'Artifact archived'; });
  if ($('delete-artifact')) action('delete-artifact', async () => { $('delete-artifact-name').textContent = artifact.title; $('delete-dialog').showModal(); $('cancel-delete').focus(); });
  if ($('copy-artifact')) action('copy-artifact', async () => { const copy = await api(`/api/artifacts/${id}/copy`, {method:'POST', body:JSON.stringify({revision, title:`${artifact.title} — my copy`})}); location.href = `/a/${copy.id}`; });
  action('copy-link', async () => { await navigator.clipboard.writeText(selectedRevision.url); $('action-status').textContent = 'Link copied'; $('copy-link').textContent = 'Link copied'; });
}
function fromBase64(value) {
  return Uint8Array.from(atob(value.replace(/-/g,'+').replace(/_/g,'/')), char => char.charCodeAt(0));
}
function toBase64(value) {
  return btoa(String.fromCharCode(...new Uint8Array(value))).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
}
function credentialJSON(credential) {
  const response = {};
  for (const key of ['clientDataJSON','attestationObject','authenticatorData','signature','userHandle']) {
    if (credential.response[key]) response[key] = toBase64(credential.response[key]);
  }
  if (credential.response.getTransports) response.transports = credential.response.getTransports();
  return {id:credential.id, rawId:toBase64(credential.rawId), type:credential.type, response,
    authenticatorAttachment:credential.authenticatorAttachment,
    clientExtensionResults:credential.getClientExtensionResults()};
}
async function passkey(register = false) {
  if (!window.PublicKeyCredential) throw new Error('Passkeys are unavailable in this browser. Use the explicit recovery password option.');
  const prefix = `/api/auth/passkey${register ? '/register' : ''}`;
  const request = await api(`${prefix}/options`, {method:'POST'});
  const options = request.publicKey;
  options.challenge = fromBase64(options.challenge);
  if (options.user) options.user.id = fromBase64(options.user.id);
  for (const key of ['allowCredentials','excludeCredentials']) {
    if (options[key]) options[key] = options[key].map(item => ({...item, id:fromBase64(item.id)}));
  }
  const credential = register ? await navigator.credentials.create({publicKey:options}) : await navigator.credentials.get({publicKey:options});
  await api(`${prefix}/verify`, {method:'POST', body:JSON.stringify({challenge_id:request.challenge_id, credential:credentialJSON(credential)})});
}
// Safari drops a click if the pressed button's text node is replaced before the release.
function setText(element, text) { if (element.textContent !== text) element.textContent = text; }
function fileSize(bytes) {
  return bytes < 1024 ? `${bytes} bytes` : bytes < 1048576 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1048576).toFixed(1)} MB`;
}
function answersText(artifact, revision, number, sending) {
  const title = `${sending.length === 1 ? 'My answer' : `My ${sending.length} answers`} to “${artifact.title}”, revision ${revision}\n${artifact.url}`;
  const answers = sending.map(item => [`[${item.id}] ${item.question}${item.isChanged ? ' (changed answer)' : ''}`, ...item.choices.map(choice => `→ ${choice}`), item.notes,
    ...item.files.map(file => `📎 ${file.name}, ${fileSize(file.size)}`)].filter(Boolean).join('\n'));
  const files = sending.some(item => item.files.length) ? [`To save the attached files: artiport attachments ${artifact.id} ${number}`] : [];
  return [title, ...answers, ...files].join('\n\n');
}
function showAnswers(artifact, revision, saved, isReadonly, frame) {
  const bar = $('answers-bar'), send = $('send-answers');
  const draftKey = `artiport-drafts:${artifact.id}`, path = `/api/artifacts/${artifact.id}/answers`, filesPath = `/api/artifacts/${artifact.id}/attachments`;
  const drafts = JSON.parse(localStorage.getItem(draftKey) ?? '{}');
  const asked = new Map(), sent = new Map(), restored = new Set(), attaching = new Set(), notAttached = new Map();
  const valueOf = answer => ({fields:answer?.fields ?? {}, files:answer?.files ?? []});
  const key = answer => JSON.stringify([Object.entries(valueOf(answer).fields).sort(), valueOf(answer).files.map(file => file.id)]);
  const same = (left, right) => key(left) === key(right);
  const isAnswered = item => Object.keys(item.fields).length > 0 || item.files.length > 0;
  const isSent = item => sent.has(item.id) && same(sent.get(item.id), item);
  const isUnsent = item => isAnswered(item) && !isSent(item);
  const tell = message => frame.contentWindow.postMessage(message, '*');
  let submissions = [], sending = [], problem, timer;
  function take(result) {
    if (result.items.length < submissions.length) return; // An older reply that arrived late.
    const unedited = [...asked.values()].filter(item => !isUnsent(item)), known = new Map(sent);
    submissions = result.items;
    for (const submission of submissions) for (const answer of submission.answers) sent.set(answer.id, answer);
    // Without this, a page would offer to send back the answer that another window has replaced.
    const replaced = unedited.map(item => sent.get(item.id)).filter(answer => answer && !same(answer, known.get(answer.id)));
    for (const answer of replaced) asked.set(answer.id, answer);
    if (replaced.length) tell({type:'artiport-fill', answers:Object.fromEntries(replaced.map(answer => [answer.id, valueOf(answer)]))});
    clearTimeout(timer);
    if (submissions.some(item => !item.delivered) && artifact.reply_to) timer = setTimeout(refresh, submissions.some(item => item.error) ? 10000 : 1000);
  }
  async function refresh() {
    try { take(await api(path)); draw(); }
    catch (error) { $('answers-status').textContent = `Delivery state unknown: ${error.message}`; }
  }
  function delivery() {
    if (isReadonly) return 'Only the signed-in person can answer.';
    if (problem) return problem.message;
    if (!submissions.length) return '';
    const waiting = submissions.filter(item => !item.delivered);
    if (!waiting.length) return 'Sent. Your agent has it.';
    if (!artifact.reply_to) return 'Saved. No agent session is linked to this page.';
    const failure = waiting.find(item => item.error);
    return failure ? `Saved, not delivered yet. Trying again: ${failure.error}` : 'Saved. Delivering…';
  }
  function draw() {
    const items = [...asked.values()], unsent = items.filter(isUnsent);
    if (problem && !problem.ids.some(id => isUnsent(asked.get(id)))) problem = undefined;
    bar.hidden = !items.length;
    $('answers-count').textContent = `${items.filter(isAnswered).length} of ${items.length} answered`;
    $('answers-status').textContent = delivery();
    $('answers-status').classList.toggle('problem', Boolean(problem));
    $('view-sent').hidden = !submissions.length;
    setText(send, sending.length ? 'Sending…' : unsent.length > 1 ? `Send all ${unsent.length} answers` : unsent.length ? 'Send 1 answer' : 'Send answers');
    send.disabled = isReadonly || !unsent.length || sending.length > 0;
    tell({type:'artiport-states', states:Object.fromEntries(items.map(item => [item.id, {
      send:sending.includes(item.id) ? 'Sending…' : isSent(item) ? 'Sent' : sent.has(item.id) ? 'Send the change' : 'Send this answer', canSend:!isReadonly && isUnsent(item) && !sending.length,
      choose:attaching.has(item.id) ? 'Attaching…' : 'Attach files', canChoose:!isReadonly && !attaching.has(item.id),
      problem:notAttached.get(item.id) ?? (problem?.isBeside && problem.ids.includes(item.id) ? problem.message : ''),
      undo:isSent(item) ? '' : sent.has(item.id) ? 'Undo the change' : isAnswered(item) ? 'Clear' : ''}]))});
  }
  async function post(ids) {
    const items = ids.map(id => asked.get(id)).filter(isUnsent), expected = submissions.length;
    if (!items.length) return;
    const answers = items.map(({id, question, choices, notes, fields, files}) => ({id, question, choices, notes, fields, files}));
    const text = answersText(artifact, revision, expected + 1, items.map(item => ({...item, isChanged:sent.has(item.id)})));
    try { take(await api(path, {method:'POST', body:JSON.stringify({revision, expected, text, answers})})); }
    catch (error) {
      if (error.status !== 409) throw error;
      take(await api(path));
      if (submissions.length === expected) throw error;
      await post(ids);
    }
  }
  async function submit(ids, isBeside) {
    if (isReadonly || sending.length) return;
    sending = ids;
    problem = undefined;
    draw();
    try {
      await post(ids);
      saveDrafts();
    } catch (error) {
      problem = {ids, isBeside, message:error.status ? `Not sent: ${error.message}` : `No reply from Artiport: ${error.message}. Press Send again. Nothing is sent twice.`};
    } finally {
      sending = [];
      draw();
    }
  }
  async function attach(id, files) {
    attaching.add(id);
    notAttached.delete(id);
    draw();
    const stored = [];
    try {
      if (isReadonly) throw new Error('only the signed-in person can attach files');
      for (const file of files) {
        stored.push(await api(`${filesPath}?${new URLSearchParams({name:file.name || 'file'})}`,
          {method:'POST', body:file, headers:{'Content-Type':file.type || 'application/octet-stream'}}));
      }
    } catch (error) {
      notAttached.set(id, `Not attached: ${error.message}`);
    } finally {
      attaching.delete(id);
      if (stored.length) tell({type:'artiport-attached', id, files:stored});
      draw();
    }
  }
  send.onclick = () => submit([...asked.values()].filter(isUnsent).map(item => item.id), false);
  $('view-sent').onclick = () => {
    $('sent-text').textContent = submissions.map(item => item.text).reverse().join('\n\n———\n\n');
    $('sent-dialog').showModal();
  };
  function saveDrafts() {
    for (const item of asked.values()) {
      if (isUnsent(item)) drafts[item.id] = valueOf(item);
      else delete drafts[item.id];
    }
    localStorage.setItem(draftKey, JSON.stringify(drafts));
  }
  window.addEventListener('message', event => {
    if (event.source !== frame.contentWindow) return;
    if (event.data?.type === 'artiport-questions') {
      if (event.data.loaded) restored.clear();
      const fresh = event.data.questions.filter(item => !restored.has(item.id));
      for (const item of event.data.questions) { asked.set(item.id, item); restored.add(item.id); }
      const kept = fresh.filter(item => !isAnswered(item)).map(item => [item.id, drafts[item.id] ?? sent.get(item.id)]).filter(([, answer]) => answer);
      if (kept.length) { tell({type:'artiport-fill', answers:Object.fromEntries(kept.map(([id, answer]) => [id, valueOf(answer)]))}); return; }
      if (!isReadonly) saveDrafts();
      draw();
    }
    if (event.data?.type === 'artiport-send' && asked.has(event.data.id)) {
      // Any script in the page can post this message, but only a person can activate the window.
      if (navigator.userActivation?.isActive) submit([event.data.id], true);
      else {
        problem = {ids:[event.data.id], isBeside:true, message:'Not sent: the page asked without your click. To send, use the button at the top.'};
        draw();
      }
    }
    if (event.data?.type === 'artiport-undo' && asked.has(event.data.id)) tell({type:'artiport-fill', answers:{[event.data.id]:valueOf(sent.get(event.data.id))}});
    const files = event.data?.files;
    if (event.data?.type === 'artiport-attach' && asked.has(event.data.id) && !attaching.has(event.data.id) && Array.isArray(files) && files.every(file => file instanceof File)) attach(event.data.id, files);
  });
  document.addEventListener('visibilitychange', () => { if (!document.hidden && asked.size) refresh(); });
  take(saved);
}
function showViewer(artifact, revision, view, saved, isReadonly) {
  const selected = artifact.revisions.find(item => item.number === (revision || artifact.latest));
  const initialURL = new URL(view.view_url);
  initialURL.search = location.search;
  initialURL.hash = location.hash;
  document.title = artifact.title;
  document.body.className = 'artifact-view';
  document.body.innerHTML = `<nav class="artifact-band" aria-label="Artiport"><span>Artiport</span><a href="${escapeHTML(selected.details_url)}">Manage artifact</a><details class="dropdown artifact-export"><summary role="button" aria-label="Export artifact">Export <span aria-hidden="true">⌄</span></summary><div class="menu"><button data-export="download">HTML + assets (.zip)</button><button data-export="pdf">PDF (.pdf)</button><p id="export-status" role="status" hidden></p><p id="export-error" role="alert" hidden></p></div></details><button class="band-fullscreen" aria-label="Enter fullscreen" title="Enter fullscreen"><svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M6 2H2v4m8-4h4v4M2 10v4h4m8-4v4h-4"/></svg></button><button class="band-dismiss" aria-label="Dismiss Artiport bar" title="Dismiss"><svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="m2 2 8 8M10 2l-8 8" stroke="currentColor" stroke-width="1.5"/></svg></button></nav><section id="answers-bar" class="answers-bar" aria-label="Your answers" hidden><div><strong id="answers-count"></strong><span id="answers-status" role="status"></span><button id="view-sent" aria-label="View what was sent" hidden>View</button></div><button class="primary" id="send-answers" disabled>Send answers</button></section><p id="viewer-error" class="error" role="alert" hidden></p><iframe class="artifact-frame" title="${escapeHTML(artifact.title)}" allow="fullscreen *" sandbox="${escapeHTML(view.sandbox)}" src="${escapeHTML(initialURL.href)}"></iframe><dialog id="sent-dialog" aria-labelledby="sent-title"><form method="dialog" class="dialog-heading"><h2 id="sent-title">What you sent</h2><button class="quiet" aria-label="Close">×</button></form><pre id="sent-text" tabindex="0" aria-labelledby="sent-title"></pre></dialog>`;
  document.querySelector('.band-dismiss').onclick = () => document.querySelector('.artifact-band').remove();
  // Sandboxed WebKit ignores the child's AudioSession setter. Choose the music
  // route here before any package script runs. This does not start playback.
  try {
    if (navigator.audioSession) {
      navigator.audioSession.type = 'playback';
      if (navigator.audioSession.type !== 'playback') throw new Error('The browser denied media mode.');
    }
  } catch (error) {
    $('viewer-error').textContent = `Audio may be silent in Silent Mode. ${error.message}`;
    $('viewer-error').hidden = false;
  }
  const frame = document.querySelector('.artifact-frame');
  showAnswers(artifact, selected.number, saved, isReadonly, frame);
  const packageURL = new URL(view.package_url).href;
  const viewerPath = location.pathname.slice(0, location.pathname.indexOf('/open') + 5) + '/';
  const syncAddress = url => history.replaceState(null, '', viewerPath + url.href.slice(packageURL.length));
  syncAddress(initialURL);
  window.addEventListener('message', event => {
    if (event.source !== frame.contentWindow || typeof event.data?.url !== 'string' || !URL.canParse(event.data.url)) return;
    const url = new URL(event.data.url);
    if (!url.href.startsWith(packageURL)) return;
    if (event.data.type === 'artiport-location') syncAddress(url);
  });
  const fullscreen = document.querySelector('.band-fullscreen');
  const updateFullscreen = () => {
    const active = Boolean(document.fullscreenElement);
    fullscreen.disabled = !document.fullscreenEnabled;
    fullscreen.setAttribute('aria-pressed', String(active));
    fullscreen.setAttribute('aria-label', active ? 'Exit fullscreen' : 'Enter fullscreen');
    fullscreen.title = fullscreen.disabled ? 'Fullscreen is unavailable in this browser' : fullscreen.getAttribute('aria-label');
  };
  fullscreen.onclick = async () => {
    $('viewer-error').hidden = true;
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    } catch (error) {
      $('viewer-error').textContent = `Could not change fullscreen: ${error.message}`;
      $('viewer-error').hidden = false;
    }
  };
  document.addEventListener('fullscreenchange', updateFullscreen);
  updateFullscreen();
  const menu = document.querySelector('.artifact-export');
  window.addEventListener('blur', () => menu.open = false);
  document.querySelectorAll('[data-export]').forEach(button => button.onclick = async () => {
    const buttons = document.querySelectorAll('[data-export]');
    const status = $('export-status'), errorMessage = $('export-error');
    buttons.forEach(item => item.disabled = true);
    errorMessage.hidden = true;
    status.textContent = 'Preparing download…';
    status.hidden = false;
    try {
      const response = await fetch(`/api/artifacts/${artifact.id}/${button.dataset.export}?revision=${selected.number}`, {credentials:'same-origin'});
      if (!response.ok) throw new Error((await response.json()).error.message);
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = `${artifact.id}-r${selected.number}.${button.dataset.export === 'pdf' ? 'pdf' : 'zip'}`;
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
      menu.open = false;
      menu.querySelector('summary').focus();
    } catch (error) {
      errorMessage.textContent = error.message;
      errorMessage.hidden = false;
    } finally {
      buttons.forEach(item => item.disabled = false);
      status.hidden = true;
    }
  });
}
async function start() {
  const status = await api('/api/auth/status');
  $('login').hidden = status.authenticated;
  $('account').hidden = !status.authenticated;
  document.documentElement.classList.toggle('readonly', status.readonly);
  if (!status.authenticated) {
    $('login-help').textContent = !status.initialized ? 'Server setup is incomplete. An operator must initialize the recovery password.' : !status.passkeys ? 'Use your recovery password, then add a passkey in Settings.' : 'Use a registered passkey to sign in.';
    $('passkey-login').disabled = !status.initialized || !status.passkeys;
    return;
  }
  const match = location.pathname.match(/^\/a\/([a-f0-9]+)(?:\/r\/(\d+))?(\/open(?:\/(.*))?)?\/?$/);
  if (match) {
    const revision = match[2] ? Number(match[2]) : undefined;
    if (match[3]) {
      const artifact = await api(`/api/artifacts/${match[1]}`);
      if (artifact.state === 'active') {
        const selected = revision || artifact.latest;
        const params = new URLSearchParams({revision:selected});
        if (match[4]) params.set('path', decodeURIComponent(match[4]));
        const [view, saved] = await Promise.all([api(`/api/artifacts/${match[1]}/open?${params}`, {method:'POST'}), api(`/api/artifacts/${match[1]}/answers`)]);
        showViewer(artifact, selected, view, saved, status.readonly);
        return;
      }
    }
    $('detail').hidden = false;
    await loadDetail(match[1], revision);
  }
  else { $('library').hidden = false; await loadLibrary(); }
}
action('passkey-login', async () => { await passkey(); location.reload(); });
action('logout', async () => { await api('/api/auth/logout', {method:'POST'}); location.href = '/'; });
action('settings-button', async () => $('settings-dialog').showModal());
action('publish-help', async () => $('publish-dialog').showModal());
action('add-passkey', async () => { await passkey(true); $('passkey-status').textContent = 'Passkey added. You can use it on your next sign-in.'; });
action('more', async () => loadLibrary(true));
action('copy-token', async () => { await navigator.clipboard.writeText($('token-value').value); $('copy-token').textContent = 'Token copied'; });
action('cancel-delete', async () => $('delete-dialog').close());
action('confirm-delete', async () => {
  const controls = ['cancel-delete', 'close-delete'];
  controls.forEach(id => $(id).disabled = true);
  try { await api(`/api/artifacts/${currentArtifact.id}`, {method:'DELETE'}); location.href = currentArtifact.details_url; }
  finally { controls.forEach(id => $(id).disabled = false); }
});
$('delete-dialog').addEventListener('cancel', event => { if ($('confirm-delete').disabled) event.preventDefault(); });
$('delete-dialog').addEventListener('close', () => $('delete-artifact')?.closest('.dropdown').querySelector('summary').focus());
$('password-form').addEventListener('submit', async event => {
  event.preventDefault();
  try { await api('/api/auth/password', {method:'POST', body:JSON.stringify({password:$('password').value})}); location.reload(); }
  catch (error) { showError(error); }
});
$('token-form').addEventListener('submit', async event => {
  event.preventDefault();
  try {
    const result = await api('/api/tokens', {method:'POST', body:JSON.stringify({owner:$('owner').value, scope:$('scope').value})});
    $('token-value').value = result.token; $('token-result').hidden = false;
  } catch (error) { showError(error); }
});
$('settings-dialog').addEventListener('close', () => { $('token-value').value = ''; $('token-result').hidden = true; });
$('theme').value = document.documentElement.dataset.theme;
$('theme').addEventListener('change', () => {
  document.documentElement.dataset.theme = $('theme').value;
  localStorage.setItem('artiport-theme', $('theme').value);
});
let searchTimer;
$('search').addEventListener('input', () => { clearTimeout(searchTimer); searchTimer = setTimeout(() => loadLibrary().catch(showError), 180); });
$('state').addEventListener('change', () => loadLibrary().catch(showError));
document.addEventListener('click', event => {
  document.querySelectorAll('.dropdown[open]').forEach(menu => {
    if (!menu.contains(event.target)) menu.open = false;
  });
});
document.addEventListener('keydown', event => {
  if (event.key !== 'Escape') return;
  document.querySelectorAll('.dropdown[open]').forEach(menu => {
    menu.open = false;
    menu.querySelector('summary').focus();
  });
});
start().catch(showError);
