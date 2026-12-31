# Deployment and operation

For the automated installation path, start with [INSTALL.md](../INSTALL.md).
The sections below cover manual setup and operating an existing instance.

## Manual setup

Requires Docker with Compose. Docker Engine, Docker Desktop, or Colima can supply
the engine; no named VM or Docker context is required. Commands use Docker's
normal context and environment selection. Start your engine before running:

```sh
cp .env.example .env
docker compose up -d --build artiport
docker compose exec artiport /app/.venv/bin/artiport admin init
```

Choose a recovery password of at least 16 characters when prompted and save it
privately. Open `http://localhost:18765`,
choose **Can't use a passkey?**, sign in with that password, then add a passkey in
Settings. Content uses the separate `http://localhost:18766` origin. Both ports
bind only to loopback. `make build` builds using the same Docker configuration.

## Remote access (optional)

Artiport runs locally by default and does not require Tailscale or a cloud service.
For remote access, put an HTTPS reverse proxy in front of both loopback ports and
set `ARTIPORT_ORIGIN` and `ARTIPORT_CONTENT_ORIGIN` to their respective external
origins. Use distinct origins for the portal and artifact content; these may be
different hostnames or ports. Passkeys require HTTPS outside localhost.

Changing the configured origins changes where the service accepts requests;
the loopback addresses are not an alternate login origin afterward. `/health`
stays available for container checks and reports lifecycle worker failures.

Artiport data uses a native Docker volume. Container replacement preserves it;
removing that volume or resetting its Docker engine's storage does not. There
is no Docker socket mounted in the Artiport container.

### Private access with Tailscale (opt-in)

Install Tailscale on the server and clients. Set `.env` to your server's two
HTTPS origins, for example:

```dotenv
ARTIPORT_ORIGIN=https://YOUR-HOST.YOUR-TAILNET.ts.net:8443
ARTIPORT_CONTENT_ORIGIN=https://YOUR-HOST.YOUR-TAILNET.ts.net:8444
```

The origins must differ. Check that these HTTPS ports are unused with
`tailscale serve status`, then apply:

```sh
docker compose up -d artiport
tailscale serve --bg --https=8443 http://127.0.0.1:18765
tailscale serve --bg --https=8444 http://127.0.0.1:18766
```

Open the configured portal origin to sign in and register a passkey for that
hostname. Passkeys registered on localhost do not work on the remote hostname.
Tailscale Serve handles private HTTPS using the server's existing identity.
Keep Funnel disabled. The server, Docker engine and Tailscale must be running.
Tailscale identity and Serve configuration remain on the server.

## Develop without Docker

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/). From the checkout:

```sh
uv sync
uv run playwright install --with-deps --only-shell chromium
uv run artiport admin init
ARTIPORT_CONTENT_ORIGIN=http://127.0.0.1:8765 make serve
```

Open `http://localhost:8765`. This uses two distinct loopback hostnames for the
portal and content origins on one process. The CLI reads environment variables,
not `.env`; that file configures Compose. Keep the data directory private.
For PDF exports, run `make renderer` in a second terminal on macOS or Linux.
It listens only on loopback; `ARTIPORT_RENDERER_URL` selects a different worker.

## Agent configuration and artifact rendering

For agents on an operator-controlled machine, configure a token issuer once in
`~/.config/artiport/client.json`. This is trusted local configuration: the CLI
executes its argument array directly, appending a newly generated task owner.
No shell evaluation or harness-specific integration is involved. For a
Compose deployment, use its public origin and absolute checkout path. If you
use a non-default Docker context, select it using Docker's standard configuration
or add `--context` and its name to this local argument array:

```json
{
  "url": "https://YOUR-ARTIPORT-HOST:8443",
  "token_command": ["docker", "compose", "--project-directory", "/ABSOLUTE/PATH/artiport", "exec", "-T", "artiport", "/app/.venv/bin/artiport", "admin", "token"]
}
```

Each task then runs these commands from its own working directory:

```
artiport --session .artiport/task.json connect --name quarterly-report
artiport --session .artiport/task.json publish ./dist --title "Quarterly report"
```

Keep the session in a git-ignored directory outside the publish directory. The
CLI saves its token privately and returns only connection metadata. Reuse the
file when resuming that task. A new task creates a new file and namespace.
Machines without local issuer access use the environment credentials documented
in the [agent guide](../src/artiport/web/guide.md#task-connection);
`connect` does not bypass authentication or an ownership denial.

Never reuse another task's identity. To adapt its work, use `artiport copy`, then
download and edit your copy. See the agent guide for revision conflict handling,
request IDs, lineage, packaged-asset requirements, and the browser sandbox limits.
Use the returned `url` for the standalone artifact. `details_url` opens its
management page. Open artifact launches a new tab; each revision also has a
stable direct-view URL. Never share the temporary content capability URL.

Artifact tabs show a thin dismissible Artiport band with a Manage artifact link.
The report fills its own isolated viewport below the band; dismissing the band
expands that viewport. Report scripts, styles and page navigation cannot change
the management controls. The address bar keeps the stable direct-view URL.
Stored files and downloads retain their original bytes. Settings offers System
(the default), Light, and Dark; the portal and band share the preference, saved
in that browser.

PDF links and links outside the package open in a separate browser tab without
an opener. Publishers do not need a special link format. Artiport
adds a navigation helper before the page's script policy while preserving its
doctype and head. Links between HTML pages stay inside the artifact view.

The band's Export menu downloads the viewed revision as original HTML with its
assets in a ZIP, or as a rendered PDF without the band. PDF uses the saved
revision's entry page and initial state, with print CSS; live form selections and
unsaved interactions are not captured. Scrollable tables and code wrap for paper.
Exports include paper margins by default. An artifact's `@page` rules take
precedence, including custom paper sizes and intentional full-bleed layouts.
Chromium runs only during PDF export,
one export at a time, from a request-private snapshot of the packaged assets. Exports
do not renew retention or change stored files. Docker includes the PDF runtime;
native installations need the Chromium setup command above.
Serve an extracted ZIP over local HTTP to run JavaScript modules and data fetches.
Compose runs the renderer in a separate container with no artifact volume or
credentials, an internal network, and its own CPU/memory limits. The renderer
supervises the entire job, including browser startup and shutdown, and terminates
its processes on timeout. The portal stays available when a render fails.

The shared [Artiport skill](../skill/SKILL.md) points to this contract. Install it as
a symlink in each harness's skills directory; Claude Code and Codex can share
the same file. It contains no credential and does not depend on either harness.

The skill includes an optional [responsive starter stylesheet](../src/artiport/web/artifact.css),
also downloadable from `/artifact.css`. Copy it into a report's output directory
and link it locally when no custom design is supplied. Authors can override or
replace it; the server never injects it. The agent guide describes its use.
Artifact delivery includes both a clickable link and the full copyable URL for
remote clients that cannot open Markdown hyperlinks.

## Check a package before it is published (optional)

If some pages need a review of your own before anybody sees them, name the check in
`client.json`:

```json
{
  "check_command": ["/ABSOLUTE/PATH/check-page"]
}
```

`artiport publish` runs it before every upload, for new artifacts and revisions, with the
package directory as its last argument and a JSON object on standard input: `title`,
`description`, `project` and `entry`, for a revision also `artifact_id` and `expected`.
If it exits 0, the package is uploaded. Otherwise nothing is, and `publish` fails with
its standard error. A check that is missing, crashes or takes over a minute also stops
the upload, so let it pass quickly whatever it does not know. It guards the CLI on this
machine; the HTTP API does not run it.

## Send answers back to agents (optional)

A page can [ask the user questions](../src/artiport/web/guide.md#ask-the-user-questions).
Artiport saves the answers. To hand them to the agent session that asked, add two
argument arrays to `client.json` on the machine the agents run on:

```json
{
  "address_command": ["agent-msg", "--whoami"],
  "deliver_command": ["/ABSOLUTE/PATH/deliver-answers"]
}
```

`address_command` prints the address of the agent session that runs it, and fails
outside one. `publish` stores that address with the artifact. `deliver_command` runs
with the address as its last argument and a JSON object on standard input: `id`, `title`,
`number` and `text`. It exits 0 once the session has the text. Otherwise its standard
error is shown on the page and Artiport tries again, at most
five minutes later. The person sent the text while signed in, so deliver it as
their message.

Create the relay's own session once, then keep the relay running with your service manager:

```sh
artiport --session ~/.config/artiport/relay.json connect --name relay --scope relay
artiport --session ~/.config/artiport/relay.json relay
```

A relay token can read artifacts and deliver answers. It cannot publish or answer.

A person can attach files of up to 25 MB to an answer. Up to 200 MB per artifact may
wait unsent; Artiport deletes unsent files after 7 days, and sent ones with the artifact.

## Storage format

`catalog.sqlite` is the transactional catalog. `manifests/ID.json` describes every
revision, its original file hashes and relative payload path, plus its archive
path and parent revision. The catalog alone holds the answers people sent;
`attachments/ID/FILE` holds the files attached to them. `payloads/ID/SNAPSHOT/` contains original files;
`archives/ID.tar.zst` contains all the artifact's snapshots after archival.
Manifests declare `schema_version`. Payload formats do not depend on the Python
object model. Future instance-export tooling can copy original bytes without running old
versions of Artiport. A deleted artifact retains only minimal provenance.

## Verify

`make check` runs Ruff; `make test` runs fast behavior tests against storage,
HTTP, real Chromium and WebKit rendering, and WebAuthn. On macOS the browser check uses
installed Google Chrome; install WebKit with `uv run playwright install webkit`; elsewhere install
both browsers with `uv run playwright install chromium webkit`. It checks relative JS modules/data, standalone links, new tabs, the dismissible
band, theme persistence, interaction, reloading,
and passkey registration/sign-in using an isolated virtual authenticator. It
does not enroll a usable human passkey. No tests inspect implementation text.

## Agent browser access

An enrolled Ed25519 key signs a browser in read-only, without a passkey. The
private key stays in the client's macOS Keychain; the server stores the public key.
Enroll once per client machine:

```sh
artiport key create     # prints public_key; uses the URL in client.json
docker compose exec artiport /app/.venv/bin/artiport admin key add PUBLIC_KEY --name laptop
```

Then `artiport browse [ID[@REVISION]]` prints a single-use sign-in link.
`admin key list` shows enrolled keys; `admin key remove PUBLIC_KEY` revokes a key
and ends its sessions. Every enrolled key can read every artifact. Keychain
encrypts the key at rest, but processes running as the same user can read it.

