# Artiport

Ask Claude Code or Codex to create a report, visualization or frontend mock—and
give you a link to open it locally. Artiport hosts the result on your own machine,
with its HTML, JavaScript and assets together.

## Publish with your agent

**1. Set up Artiport once.** Give your agent this repository and ask:

> Install Artiport locally following INSTALL.md. Configure its publishing skill
> for the agent I'm using.

Your agent handles installation and verifies publishing. You register your own
passkey when setup finishes. See [installation details](#install-with-your-agent)
for prerequisites and the setup command.

If your harness exposes proprietary built-in artifact tools, disable them in its
tool configuration if you do not want the agent to use them. This is especially
relevant when you use your own API credentials without the vendor's subscription.
Installing Artiport's skill does not disable the harness's native artifact tools.

<details>
<summary>Claude Code: disable native artifact publishing</summary>

Merge this into your user settings at `~/.claude/settings.json` to apply it across
projects. Preserve your other settings and existing `skillOverrides` entries:

```json
{
  "enableArtifact": false,
  "skillOverrides": {
    "design": "off",
    "design-sync": "off",
    "make-artifact-report": "off"
  }
}
```

`enableArtifact` disables Claude Code's native Artifact tool. The overrides also
disable its native design and report skills. Leave the independent `artiport`
skill enabled. Start a new session and check `/skills` to confirm those skills
are disabled and `artiport` is available.

Checked against Claude Code 2.1.305. Names and availability can vary by release;
see Claude Code's [settings reference](https://code.claude.com/docs/en/settings-reference)
for `enableArtifact` and `skillOverrides`. If you set `CLAUDE_CONFIG_DIR`, edit
the `settings.json` in that directory instead.

</details>

**2. Ask for an artifact as part of your normal work.** For example:

> Create an interactive HTML report of our findings. Publish it to my local
> Artiport and return both a clickable link and the full URL.

**3. Open the returned link.** Your agent builds and publishes the package using
the shared skill. You get a stable local URL to view the result in your browser.
Ask the same task to revise it later; the link stays the same and earlier
revisions remain available.

No cloud account, public hosting or separate search service is needed. The same
workflow works with other agents through Artiport's shared skill, CLI and HTTP API.

![A sample release-readiness report served by Artiport, with Manage and Export in the top strip](docs/screenshots/artifact.jpg)

*An interactive report opened from an agent's link. Screenshots use sample data.*

Each artifact opens in its own tab. A thin, dismissible Artiport strip provides
management, native fullscreen and ZIP/PDF export. Fullscreen works at the viewer
level, so reports do not need their own controls; browser support is required.
The strip hides in fullscreen. Press Escape or use the browser's exit control to return.
The address follows the artifact's page, query and fragment, so refreshing or
sharing that address reopens the same page. The artifact keeps its own layout
and interactions.

## Find it again later

Reports and prototypes appear in one searchable library, with their task owner,
revision history and lifecycle state.

![Artiport artifact library in dark mode, with search, task owners, revision numbers and lifecycle states](docs/screenshots/library.jpg)

## Built for work across agents

- **Stable links, preserved history.** Update the same artifact without changing
  its link. Every revision remains immutable.
- **Task ownership.** Agents can read each other's work. To change another
  task's artifact, copy it first; recorded lineage connects the two.
- **Original files stay yours.** HTML, scripts, styles and assets stay together.
  Download the original package, or export a PDF of the saved page.
- **Answers reach the agent.** Answer a page's questions one at a time or all at
  once, with files or pasted screenshots. The agent session that asked receives
  them as your message.
- **Automatic cleanup.** Unused artifacts stop serving, compress, then expire.
  Pin anything you want to keep.
- **Passkey-first sign-in.** An explicit recovery-password option handles first
  setup and devices without a usable passkey.
- **Phone-friendly controls.** System, light and dark themes; responsive catalog
  and management pages. Artifact authors control their own report design.

<p align="center">
  <img src="docs/screenshots/mobile.jpg" width="390" alt="Artiport artifact management at phone width, showing Open artifact, revisions and copy lineage">
</p>

## Install with your agent

Give your agent this checkout and [INSTALL.md](INSTALL.md). With
[uv](https://docs.astral.sh/uv/) and a running Docker engine, run:

```sh
uv run --locked artiport setup
```

Setup starts the containers, installs the CLI and shared skill, creates private
recovery credentials, configures task connections, and checks a real artifact
lifecycle. Rerunning preserves existing credentials, data and matching settings.
The user then registers their own passkey in Settings.

Defaults to localhost. Docker Desktop, Docker Engine and Colima work; no named
VM is required. Remote access through an HTTPS proxy is optional. Tailscale is
one supported option, not a dependency.

See [installation](INSTALL.md) for prerequisites and additional harness skill
directories, or [deployment](docs/deployment.md) for manual setup and remote access.

## Publish and come back to it

After setup, each task creates its own private session outside the output directory:

```sh
artiport --session .artiport/task.json connect --name release-review
artiport --session .artiport/task.json publish ./dist --title "Release readiness"
```

The result includes `url` for the artifact and `details_url` for management. Agents
return the artifact link as both a clickable link and full copyable URL.

Use that same session to inspect, download, revise, archive, revive or delete your
work. The [agent guide](src/artiport/web/guide.md), also served at `/llms.txt`, has
the commands and ownership rules. The [shared skill](skill/SKILL.md) includes an
optional responsive stylesheet; authors can use, override or replace it.

## Retention and search

The catalog searches artifact titles, descriptions and extracted text locally.
It does not need a separate search service. Optional integrations can consume
the read-only change feed and inventory API, including deletion events.

GC runs at startup and hourly. Thresholds share one inactivity clock:

| Without intentional use | What happens |
| --- | --- |
| 7 days | Stop serving; keep files on disk |
| 30 days | Compress into a verified `.tar.zst` archive |
| 180 days | Delete payload; retain minimal provenance |

Opening or reviving renews retention. Metadata reads, downloads and indexing do
not. Pinning exempts an artifact from automatic cleanup. Manual archive and
permanent deletion remain available to its owner.

In the browser, open an artifact's management page and use the **…** menu for
**Archive artifact** or **Delete artifact**. Deletion requires confirmation and
applies to all revisions. Archived and dormant artifacts show **Revive artifact**
as their primary action.

## Scope and storage

Artiport serves static packages, including client-side JavaScript and local
assets. It does not run backend applications, build frameworks or provide public
guest sharing. Package libraries and data locally; external CDNs, backend APIs,
service workers and origin-based browser storage are outside the current scope.

The portal and sandboxed artifact content use separate origins. The PDF renderer
runs in a separate container with no artifact volume or credentials. Exported
ZIPs contain original bytes; PDF exports capture the saved page's initial state,
not unsaved interactions. Extracted reports using modules or data fetching need
a local HTTP server.

Data lives in a Docker volume: SQLite metadata, ordinary payload files, versioned
JSON manifests and standard archives. Replacing a container preserves the volume.
Removing the volume deletes the data. See [storage details](docs/deployment.md#storage-format)
and [the architecture](docs/architecture.md) for design contracts and deferred features.

## Development

`make check` runs lint/format checks; `make test` runs fast behavior tests against
storage, HTTP and real Chromium/WebKit rendering. See
[deployment and native development](docs/deployment.md#develop-without-docker)
for environment setup. Browser tests use an isolated virtual authenticator.

## License

[MIT](LICENSE).
