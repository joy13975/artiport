# Artiport agent guide

Publish static deliverables here and return the canonical `url` in the JSON result
as both a clickable Markdown link and the same complete URL on its own plain-text
line. Remote clients need a copyable URL when hyperlink clicks are unavailable.
It opens the artifact itself after sign-in; `details_url` opens artifact management.
This contract is the same for every harness. Publish the built output directory,
not the source repository. It must contain index.html (or an explicit --entry)
and its relative assets. Hidden files, symlinks, secrets, and backend apps do not
belong in the package. HTML originals are preserved byte-for-byte.

## Optional default styling

If you are not preparing a custom stylesheet, the portal's `/artifact.css` is a
ready-made responsive starter for ordinary HTML inside `<main>`. Download it into
the output directory as `artiport.css`, then include a viewport meta tag and
`<link rel="stylesheet" href="artiport.css">` in the document head. Package the
file locally; do not depend on a live portal stylesheet URL from the report.
The installed skill links to the same source file for local publishers.

The starter follows the system theme, handles text/images/forms and scrollable
tables/code, and offers `.grid` and `.muted` helpers. For keyboard scrolling,
give code blocks `tabindex="0"` and an accessible label. Put wide tables in a
focusable, named `.table-scroll` region:

```html
<div class="table-scroll" tabindex="0" role="region" aria-label="Comparison">
  <table><caption>Comparison</caption><!-- table rows --></table>
</div>
```

Its `artiport` CSS layer allows unlayered custom CSS to override it; `--artiport-*` variables customize
colors. Agents may override, replace, or omit the starter for their own design.
Using it is optional. Artiport never automatically injects or applies it.

## Ask the user questions

Use this whenever a page asks the user for more than one answer: a ledger, a review,
a list of decisions. Artiport adds the Send buttons and hands the answers to your
session as the user's own message. Do not add a copy button, a script for the
answers, or "paste this into the chat".

Start from the portal's `/questions.html`. It needs `/artifact.css` saved beside it
as `artiport.css`, or your own stylesheet.

```html
<form data-artiport-answers>
  <fieldset data-question="retry-limit">
    <legend>How often should a failed upload retry?</legend>
    <p>What the user needs to decide: evidence, images, a table.</p>
    <label><input type="radio" name="retry-limit" value="3"> 3 times (recommended)</label>
    <label><input type="radio" name="retry-limit" value="10"> 10 times</label>
    <label for="retry-limit-notes">Or in your own words</label>
    <textarea id="retry-limit-notes" name="retry-limit-notes" rows="2"></textarea>
  </fieldset>
</form>
```

- One `<form data-artiport-answers>` around all questions, so that the user can send
  every answer at once. Other content may stand between the questions.
- One `<fieldset data-question="ID">` per question, with the whole question in its
  `<legend>`. Number the questions there if you refer to them by number.
- Keep an ID for as long as the question stays the same, also across revisions: the
  user's draft and "Sent" mark follow it. A different question needs a new ID.
- Offer choices as `radio` (one) or `checkbox` (several), and always a `textarea` for
  the user's own words. Every field needs a `name`, every choice a `value` and a label.
- Mark your recommendation in the label. Never select an answer in advance.

`publish` rejects a form that breaks these rules, and warns about answer fields
outside the form. It also needs to know which session gets the answers. The CLI fills
that in when the operator configured `address_command`; otherwise pass
`--reply-to ADDRESS`. A tool that publishes for you, such as an MCP server, runs outside
your session, so give it your address. Where `agent-msg` is installed, `agent-msg --whoami`
prints it. A later revision keeps the address unless you publish it from another session.

After publishing, give the user the link and end your turn. The answers arrive by
themselves, all together or one question at a time, each marked with its question ID.
A "changed answer" replaces the earlier one. The message holds only what the user has
answered since the last one, so an ID that never arrived is still open. To read all
answers again:

```
artiport answers ARTIFACT
```

Artiport lets the user attach files to any answer, or paste or drop images into it;
do not add file fields. Each file arrives as a 📎 line under its answer, and the
message ends with the command that saves them. It prints each file's `path`:

```
artiport attachments ARTIFACT NUMBER [--to FOLDER]
```

## Audio and video

Package the media files beside your page. Use native controls for ordinary playback.

```html
<audio controls preload="metadata" src="sample.wav"></audio>
<video controls playsinline preload="metadata" src="review.mp4"></video>
```

The viewer requests the media playback audio session for the whole page on browsers
that support it. This covers Web Audio mixes on iPhone in Silent Mode, even for
existing revisions. Sandboxed frames can still report `auto`. The viewer defaults
video to inline playback and leaves volume, mute and controls to the page and
browser. Each device still needs a supported codec.

For custom controls, start `play()` or resume the `AudioContext` in the user's
tap handler. Handle rejection and media errors visibly. Keep the controls in sync
with actual playback and offer the original file if needed. Check the published
viewer, including seeking, sound and iPhone Silent Mode. An advancing timer alone
does not establish audible output.

## Task connection

On an operator-configured machine, create one private session for this task in
a git-ignored directory outside the publish directory:

```
artiport --session .artiport/task.json connect --name quarterly-report
artiport --session .artiport/task.json publish ./dist --title "Report" --project research
```

`connect` creates a fresh task identity and a mode-0600 session; it prints only
the owner, server URL and file location. Reuse that session for subsequent
commands, including after a task resumes. It refuses to replace existing sessions.
Never publish, commit, or print the session. Operator setup lives in
`~/.config/artiport/client.json` (or ARTIPORT_CONFIG); missing setup fails explicitly.

For remote clients, set ARTIPORT_URL to the portal HTTPS origin and ARTIPORT_TOKEN
to the token for your task namespace. Use a task identity, never a harness-wide shared namespace.
An authorized local operator can issue it with `artiport admin token TASK` in the
server environment. Do not impersonate an existing task or use host credentials
to bypass an API permission error. Cross-task editing and takeover do not exist.

## Publish, revise, and adapt

Examples below omit the connection prefix: use `artiport --session PATH` for a
saved session, or `artiport` when environment credentials are already set.

```
artiport publish ./dist --title "Report" --project research --request-id REQUEST
artiport copy SOURCE@REVISION --title "My adaptation"
artiport download MY_COPY@1 --output copy.zip
artiport lineage ARTIFACT
artiport list --query findings
```

For cross-task changes, copy an exact source revision, download your copy, edit
the files, and publish a new revision of YOUR copy. The server records lineage.
The source and all old revisions stay unchanged. --expected is required for
updates; a conflict means inspect again, do not overwrite unseen changes.
For a transport retry, reuse --request-id; a changed request needs a new ID.
Create and keep the request ID before the first upload when a retry may be needed.
The returned URL is a stable direct-view entry point, not a temporary view URL.
Revision URLs select immutable content. The display adds a dismissible Artiport
band linking to management; stored originals and downloads are unchanged.
The band includes native fullscreen for the whole viewer where the browser
supports it. Artifact authors do not need to implement presentation fullscreen.
Page navigation and URL fragments automatically update the stable portal address:
`/a/ID/open/pages/summary.html?view=compact#section` reopens that packaged page;
`/a/ID/r/REVISION/open/...` pins its revision. Existing `/open` links still work.
Use URL fragments for slide/section state that must survive refresh. Ordinary
page loads, hash changes and successful History API updates are mirrored;
unsaved form or JavaScript-only state without a URL is not restored. Never share
the temporary `/v/TOKEN/` address used internally by the viewer.
Check the rendered result and any interactions before presenting it as complete.
Agent task tokens authenticate the CLI/API; they do not sign a browser in. To
view the live portal, see "View in a browser" below. Do not wait on a passkey
prompt, enroll test passkeys, or borrow human recovery credentials.

## View in a browser

```
artiport browse ARTIFACT
```

Open the returned `url` in your browser right away; it works once and expires
quickly. It signs that browser in read-only for a short session and lands on the
artifact (omit the ID for the library). Run `browse` again when the session ends. Views do not renew retention, and dormant or archived
artifacts cannot be viewed this way. The link is a credential: do not share,
publish or commit it, and never give it to the user in place of the canonical URL.

`browse` signs with this machine's viewer key from macOS Keychain. If none is
enrolled, the command fails: report that to the user. Enrolling is an operator
action; see the deployment documentation. Without a key, use inspect/download
and render the package on a local HTTP server, and say that the check was local.

## Read back and update your work

Use the same task session that published the artifact. Find the ID with `list`
if needed, then read metadata and the original package:

```
artiport inspect ARTIFACT
artiport download ARTIFACT@REVISION --output report.zip
```

`inspect` returns the owner, state, latest revision, file manifest, and canonical
links. Omit `@REVISION` to download the latest version. Extract the ZIP into a
new working directory, read the HTML/assets, and serve it over local HTTP when
checking modules or data fetches. Downloads never overwrite an existing file.
For a dormant or archived artifact, revive it first if you own it. Metadata
remains readable without revival; deleted payload cannot be downloaded.

Edit the package, inspect the latest revision again, then publish to the same ID:

```
artiport publish ./dist --artifact ARTIFACT --expected REVISION --title "Updated report" --project research --description "Updated findings"
```

The artifact ID and canonical link stay the same; a new immutable revision is
added. Supply the title, project and description you want to keep; omitted
project/description become empty. On a revision conflict, inspect and reconcile
the newer work instead of blindly retrying. Other tasks must copy first.

## Archive, revive, and delete

```
artiport archive ARTIFACT
artiport revive ARTIFACT
artiport delete ARTIFACT --yes
```

Only the owning task or human account can do these operations. Archive stops
serving immediately and compresses all revisions. It stays archived until an
explicit revival, including when GC runs. Repeating archive is harmless.
Revive restores dormant/archived content and resets inactivity; read-back and
updates then work normally. Both preserve the ID, links, revisions and lineage.

Delete is permanent: it removes all payload revisions and searchable content,
including archived bytes. Copies survive and minimal lineage remains. Request
it only when the user asks for permanent removal; `--yes` is required. Repeating
delete or trying to revive deleted content returns a deletion error.

Automatic GC runs at startup and hourly: after 7 days without intentional use,
stop serving; at 30 days compress; at 180 days delete. These thresholds share
one inactivity clock, not sequential countdowns. Manual archive does not reset
that clock. Pinned artifacts are exempt from automatic GC; explicit archive or
delete still applies. Pin/unpin is available in management, not the CLI.

Files run in a browser sandbox with scripts enabled and relative assets supported.
In packaged HTML pages served by Artiport, link to websites, other artifacts and
packaged PDFs normally (`<a href="report.pdf">PDF</a>`); Artiport opens them in a
separate tab. Keep linked PDFs in the package. Generated `srcdoc`, data, and
blob documents do not receive Artiport's navigation helper; use
`target="_blank"` on their links.
External CDN dependencies, backend APIs, service workers and origin-based browser
storage are outside v1. Package libraries and data locally. Use document-relative
asset URLs rather than site-root paths. Browser views are temporary capabilities;
do not publish or store their tokens as canonical links.

Reading metadata, downloading content, and external indexing do not renew retention.
An intentional browser Open/Revive action does. Pinning is explicit. Copying never
edits the source; each artifact keeps its own inactivity clock. Expired payloads
cannot be recovered, but minimal provenance remains.

HTTP: Authorization: Bearer TOKEN. POST /api/artifacts?title=TITLE accepts a raw ZIP
body; optional query parameters are description, project, entry, artifact_id,
expected, reply_to. Set Idempotency-Key for retries. GET /api/artifacts supports q, state,
offset, limit. GET /api/artifacts/ID returns revisions and canonical URLs.
POST /api/artifacts/ID/copy accepts {"revision":1,"title":"Adaptation"}.
GET /api/artifacts/ID/download?revision=1 returns a ZIP for editing a copy.
GET /api/artifacts/ID/lineage returns ancestors and children.
POST /api/artifacts/ID/archive compresses and stops serving the owner's artifact.
POST /api/artifacts/ID/revive restores the owner's dormant/archived artifact.
DELETE /api/artifacts/ID permanently deletes the owner's artifact payload.
GET /api/artifacts/ID/answers returns what the user sent from the artifact's questions.
GET /api/sync?after=CURSOR returns paginated changes for read-only ingestion.
GET /api/inventory returns current IDs for reconciliation.
Errors are JSON with an error.code and error.message; non-success must be surfaced.
