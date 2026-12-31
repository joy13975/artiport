---
name: artiport
description: Publish, read back, view in a browser, revise, archive, revive, and delete static web artifacts in Artiport, and ask the user questions on a page whose answers come back to your session by themselves. Use when opening an Artiport link or its sign-in page, when Artiport is the destination for reports, visualizations, or frontend mocks, or when you want the user to answer several questions, confirm a list or fill in a ledger; backend apps are outside this service.
---

Use Artiport as the canonical home for static web deliverables when configured by the operator.

Read [the agent contract](../src/artiport/web/guide.md) before managing artifacts.
Resolve this skill's symlink before resolving that relative path. It covers task
sessions, reading back, revision updates, copying, lifecycle, and sandbox constraints. The
installed `artiport` CLI works from any directory; no harness integration needed.

Keep one session per task outside the built output directory, in a git-ignored
location. Create it once with `artiport --session PATH connect --name TASK`, then
reuse `--session PATH` for every command. Operator setup belongs
in `~/.config/artiport/client.json`; do not read or print session credentials.
If setup is missing, surface the error. When the user asks to install Artiport,
follow [installation](../INSTALL.md); publishing alone does not authorize installation.
Do not borrow another task's session or bypass a permission error with admin access.

Publish the completed output, inspect the receipt, and check the rendered result
and any interactions. A successful upload alone does not prove a working report.

## Questions for the user

A page that asks the user anything uses the contract's question form ("Ask the user
questions"). Copy the [question template](../src/artiport/web/questions.html) and the
[starter stylesheet](../src/artiport/web/artifact.css) (as `artiport.css`) and replace
the questions. The user sends one answer or all of them from the page, and they reach
your session as the user's own message, with any files or screenshots they attached.
Never build a copy button or ask the user to paste answers into the terminal. This also holds when another tool publishes for you.

## Viewing in a browser

Never use the passkey or recovery password. Run `artiport browse ID` and open the
returned one-time link; it signs your browser in read-only. No task session is
needed. The contract's "View in a browser" section has the limits.

## Existing artifacts

Reuse the original task session. `inspect` reads metadata and revisions;
`download` retrieves the original HTML and assets. The contract has the exact
read-back and update commands. Updating uses the same artifact ID and stable
link, requires the latest revision number, and preserves older revisions.
Another task must copy first; never switch credentials to edit its source.

Archive your artifact to stop serving and compress it; revive before reading
its payload or revising it. Archiving preserves revisions and does not restart
the retention clock. Delete only when the user requests permanent removal:
`delete ID --yes` removes every revision and cannot be undone. Deleting a source
does not remove copies. Routine cleanup uses automatic GC, not agent deletion.

## Optional default styling

If you are not preparing your own stylesheet, use the ready-made
[responsive artifact CSS](../src/artiport/web/artifact.css). The publishing
contract's “Optional default styling” section explains copying it into the
package, semantic HTML, keyboard access, and customization. This is a starter:
use it as supplied, override it, or replace/omit it for your own design.
Artiport never injects it or changes an existing artifact's styling.

## Deliver the artifact

Return the canonical `url` from the publish result twice in the final response:
a clickable Markdown link, and the same full URL on its own plain-text line.
Remote clients may not support hyperlink clicks; the full URL must be copyable.
An agent can use the same contract remotely at the portal's `/llms.txt` endpoint.
