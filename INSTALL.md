# Install Artiport with an agent

Use this procedure when the user asks you to install Artiport. Installing is
separate from publishing an artifact. Start from the user's chosen checkout
location; keep that checkout because the CLI and skill link to it.

## Requirements

- macOS or Linux; on Windows use WSL2 for the host CLI.
- [uv](https://docs.astral.sh/uv/getting-started/installation/). It supplies Python
  3.12+ when needed; do not install Python packages with system pip.
- A running Linux Docker engine with
  [Docker Compose](https://docs.docker.com/compose/install/). Docker Desktop,
  Docker Engine and Colima work. Use the operator's existing engine/context;
  no VM name is required. Do not create a second engine if one is available.

Check `uv --version`, `docker info`, and `docker compose version`. If a tool is
missing or the engine is stopped, resolve that prerequisite using its official
instructions and the user's platform. Do not guess a Colima profile or change
the global Docker context. Default ports 18765 and 18766 must be free.

## Install and verify

From the checkout:

```sh
uv run --locked artiport setup
```

Default skill discovery uses `~/.agents/skills`. To install the same skill for
other harnesses, pass their skills directories; repeat the option as needed:

```sh
uv run --locked artiport setup --skill-dir ~/.agents/skills --skill-dir ~/.claude/skills
```

The command uses the bundled `compose.yaml`, existing `.env` if present, and
Docker's selected engine. It builds the containers, waits for healthy services,
initializes a recovery password only on a new instance, installs the CLI with
uv, configures a local task-token issuer, and links the shared publishing skill.
The issuer records the selected Docker endpoint/context and Compose project, so
future tasks use the same deployment. It tests publishing, archiving, revival,
read-back and deletion using its own disposable artifact. The deleted check
leaves only a provenance record.

Setup prints a JSON receipt with the portal URL, CLI path, client configuration,
skill locations and recovery-password file path. **It never prints the password
or task token.** The generated password is in `.artiport/setup/recovery-password`
with owner-only permissions. Do not include its contents in a chat, command
argument, log, screenshot or commit. Setup's task session is private too.

Rerunning the same command preserves the recovery password, passkeys, artifacts
and matching client configuration. It refuses to replace another installation's
configuration or skill. For a separate client configuration, set `ARTIPORT_CONFIG`
to a private file path and keep that setting for later CLI commands.

## Human handoff

Return the receipt's portal URL as a clickable link and full copyable URL. Tell
the user where their recovery-password file is. On first use, the user opens
**Can't use a passkey?**, signs in with that password, then registers their own
passkey in Settings. Do not enroll an agent/test passkey or read the password
to perform a human sign-in. If the CLI directory is outside PATH, use the
receipt's absolute CLI path or let the user add its directory to PATH.

Localhost is the default. No Tailscale or cloud account is required. Only enable
remote access when requested; follow [remote access](docs/deployment.md#remote-access-optional).
Configure working HTTPS origins/proxy before running setup for a remote origin.
Passkeys must be registered at the intended hostname.

## If setup fails

Keep the error and fix its cause, then rerun. `docker compose ps` and
`docker compose logs --tail=100` show container state. A failed content-origin
check means the second origin/proxy must be fixed too. For occupied ports, choose
unused loopback ports and matching origins in the Compose configuration; do not
stop an unrelated service. Never use `docker compose down -v`, remove a volume,
disable TLS checks, replace credentials, or bypass an ownership refusal to
make the check pass. Existing installations initialized manually may have no
generated password file; setup leaves their credentials unchanged.
