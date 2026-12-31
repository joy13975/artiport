# Architecture and design contracts

Artiport hosts ready-to-serve static web packages. The portal, CLI and shared
agent guide provide the same publishing workflow across harnesses. Framework
builds and backend application execution are outside its scope.

For installation, use [INSTALL.md](../INSTALL.md). For commands and the HTTP API,
use [the agent guide](../src/artiport/web/guide.md). Deployment configuration and
the on-disk layout are documented in [deployment.md](deployment.md).

## Publishing, ownership and lineage

- A task owns its artifacts independently of the agent harness. The server
  checks ownership on every mutation; the human account can manage all artifacts.
- Publishing preserves the original HTML, CSS, JavaScript and assets. Updates
  append immutable revisions behind a stable artifact link. Failed or conflicting
  updates must not replace a working revision.
- Another task must copy an exact revision before editing it. There is no
  ownership transfer or cross-task editing. The copy records its source artifact
  and revision, has independent payloads and retention, and leaves the source intact.
- Deleting a source removes its payloads and searchable content while preserving
  independent copies and minimal lineage records.

## Browser and rendering boundaries

The authenticated portal and artifact content use separate origins. Artifact
scripts run in a browser sandbox. Package relative assets locally; external
libraries, backend APIs, service workers and origin-based browser storage are
outside the supported package contract.

The trusted, dismissible Artiport strip lives outside the artifact document so
report scripts and styles cannot alter its controls. Management and artifact
viewing have separate pages. The optional publisher stylesheet is an ordinary
package asset that authors may override or omit; the portal never applies it
automatically.

Answers to a page's questions leave through the portal, never through the page. The
page only reports what its form holds. Only the signed-in person's click sends it: task
tokens and viewer sessions cannot, and the portal refuses a page that asks without a
recent click. That is what lets a relay pass the text on as the person's own words. One
click sends, with no confirmation, so a page's own script could still send after any
click inside it, or report something other than it shows. The portal keeps the exact text
under View, outside the artifact document. Each send names the last one its page had seen, and Artiport refuses it if there
is a newer one, so neither a second window nor a retry can repeat an answer. Artiport
stores the answers and knows no agent harness; the operator's delivery command does.
Files the person attaches go to Artiport through the portal too, before they are sent,
and only the person can attach them. A page's script could attach files without a click,
so the unsent files an artifact may hold are bounded and expire. Artiport serves stored
files only as downloads, never as content of the portal's origin; the agent saves them
with the CLI command the message names.

ZIP export returns original files for the selected revision. PDF rendering uses
a separate service without the portal's data volume or credentials, on an
internal network with its own resource limits. It renders the saved entry page,
not unsaved browser interactions. Export must not alter originals or renew retention.

Browser sign-in is passkey-first with explicit recovery-password access. A canceled
passkey prompt must not automatically downgrade authentication. Agent task tokens
authenticate the API separately from the human browser session. Enrolled viewer
keys grant agents a short, read-only browser session that never renews retention;
it uses its own cookie so it cannot replace a human session. Strong defenses
against agents that already possess the operator's master credentials are deferred.

## Retention and storage compatibility

The [retention schedule](../README.md#retention-and-search) uses one cumulative
inactivity clock initialized at creation and renewed by deliberate open or revival.
Automated reads, indexing, downloads, filesystem access times and health checks
must not renew it. Pinned artifacts are exempt from automatic cleanup. Explicit
archival stays in effect until revival or deletion.

Publication, copying, revival and lifecycle transitions must be serialized to
avoid races. Failed archival must preserve original data. Revival must not need
an upstream build. Archived metadata remains searchable without extracting payloads;
optional indexers consume deletion events and reconcile through inventory.

Payloads use ordinary files and standard archives, with versioned manifests and
migration-safe metadata. Upgrades must not discard older payloads or make their
original bytes inaccessible because they predate a schema version. See the
[storage format](deployment.md#storage-format) for the actual layout.

## Deployment and deferred scope

Localhost is the default. HTTPS remote access is optional; Tailscale is one
supported proxy choice. The containers require no named VM, host credentials or
mounted Docker socket. Setup uses the operator's selected Linux Docker engine
and preserves existing configuration, credentials, data and unrelated services.

Full-instance backup/export UX, migration wizards, comprehensive disaster recovery,
hard inter-agent credential isolation, backend apps, public guest sharing,
clustering and advanced deduplication are deferred. Archive integrity and revival
remain part of the current lifecycle contract.
