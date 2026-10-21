# Working on Artiport

For installation requests, read [INSTALL.md](INSTALL.md) and use the setup command.
For artifact tasks, read [skill/SKILL.md](skill/SKILL.md) and its shared contract.
For implementation, read [the architecture](docs/architecture.md), the Makefile
and pyproject.toml.

Use the operator's Docker engine. Localhost is the default; remote access is
opt-in. Do not assume Tailscale, a named VM, host credentials, or another task's
session. Preserve existing configuration, data and unrelated services. Never
reset a Docker volume to resolve a setup failure.

Write only fast behavior tests for observable outcomes and real failure modes.
Run `make check` and `make test` before committing code. Keep credentials and
task sessions outside published packages and version control.
