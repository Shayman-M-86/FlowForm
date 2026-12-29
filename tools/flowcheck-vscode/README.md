# Flowcheck for VS Code

Run **Flowcheck: Check Workspace** from the Command Palette to show FlowForm
architectural errors and warnings directly in Python files and the Problems
panel. Hover over an underline for the rule, explanation, evidence and suggested
action. Errors use the editor's error styling; warnings use its warning styling.

Checks run when requested. Editing a Python analysis input clears old results
throughout that workspace because another file's diagnostics may depend on it;
run the command again to refresh. External changes and configuration changes
also invalidate results. The extension never starts a check on save or typing.

Repeat checks reuse a Python backend while rebuilding the saved application on
every request. The backend retires after 20 checks or 60 idle seconds; the next
check starts it automatically. Changes to configuration, the interpreter, Flow
Check or cached dependencies also restart it. Cancellation discards the current
backend, and closing the workspace or extension stops it. Findings are never
reused from an earlier application snapshot.

## Route call-path hover

After **Flowcheck: Check Workspace**, hover over a mounted Python route's
function definition or decorator to see a compact graph image with short call
labels, DB/external counts and one partial-analysis indicator. A preview shows
up to three paths and three calls per path, followed by a continuation card
when needed. **View full graph** opens a separate panel with all returned
paths, complete names, branch conditions, source locations and analysis notes.

The backend's structured paths are unchanged. The extension renders them as
small SVG images cached in extension storage, with light and dark palettes.
Hovering launches no Python process or analysis. The details panel runs no
scripts; the hover enables only its own graph-opening command. Editing an
input clears the cached hover data and closes the details panel. Save and run
the check again to refresh.

The view covers the handler and its application helpers, stopping at existing
recognized database and integration/client boundaries. Authentication,
authorization and dependency phases are not included. Counts are recognized
boundary calls, not SQL statements or network round trips. Unknown calls are
shown as `?` and counts are labeled incomplete. Loops show zero or one iteration;
recursion, conditional expressions with calls, conservative exception dispatch
and path/delegation limits produce explicit partial-view notes. These are
syntactic alternatives, not a proof that all branch conditions are jointly
feasible. Implicit library failures are not enumerated.

## Install

First install the analyser in the FlowForm repository:

```sh
uv sync --directory backend --locked --group flowcheck
```

In VS Code or Cursor, run **Extensions: Install from VSIX...** and select
`tools/flowcheck-vscode/dist/flowcheck-0.1.1.vsix`. Open the repository folder,
then run **Flowcheck: Check Workspace**. If using Remote SSH, WSL or a container,
install the extension in that remote environment, alongside the repository and
its Python environment.

At the repository root the extension selects `backend/` for analysis, diagnostics and route hovers. It also accepts the backend folder directly. The Python executable defaults to `backend/.venv/bin/python` on Linux/macOS and
`backend/.venv/Scripts/python.exe` on Windows. Set `flowcheck.pythonPath` for a different
environment; `${workspaceFolder}` is supported. Set `flowcheck.providers` to
`ruff`, `pyrefly`, `pyright` or `ruff,pyrefly,pyright` to include FlowCheck's
allowlisted provider diagnostics. The default is
`none`, avoiding duplicate reports alongside their existing editor extensions.

The active editor selects the workspace in a multi-root window. With no active
workspace document, the command asks which folder to check.

## Commands and behavior

- **Flowcheck: Check Workspace** checks all saved application files and replaces
  that workspace's diagnostics. Modified analysis inputs require an explicit
  **Save and Check** choice. Unrelated unsaved files are left alone.
- **Flowcheck: Clear Diagnostics** removes Flowcheck findings and cancels running
  checks. Other extensions' diagnostics are unaffected.
- **Flowcheck: Show Output** displays the invocation, findings, coverage limits
  and failures.
- **Quick Fix** (the light bulb, or `Ctrl+.`) on a Flowcheck finding offers to
  suppress it with `# flowcheck: ignore[RULE] reason`, either at the end of the
  reported line or on its own line above it. The comment is inserted with
  `reason` selected: Flowcheck ignores a suppression without one. If a
  suppression already applies at that place, the rule is added to its list
  instead of adding a second comment. Editing the file clears the workspace's
  findings until the next check, as for any edit.

A nonzero analyser status caused by architectural errors still produces inline
diagnostics. Process, parsing and analysis failures produce an error notification;
they are never displayed as a successful clean check. Partial semantic coverage
appears in the completion message and Output, separately from code findings.
The reported source location is underlined through the end of its line. Results
are not persisted across editor reloads.

The extension runs the existing Python CLI as a subprocess in a trusted
workspace. It contains no analysis rules, runtime npm dependencies or language
server, and it changes the application only when you apply a quick fix.

## Task alternative

The repository also includes a task requiring no extension installation:
**Tasks: Run Task → FlowCheck: Check Backend**. Save your changes first. Its
problem matcher sends errors and warnings to the Problems panel and editor
underlines. Run it again after fixing findings to refresh them.

Use either the task or the extension command to avoid displaying the same
finding twice. The extension additionally provides detailed hover evidence,
explicit invalidation of stale results, cancellation and coverage reporting.

## Development

Node.js 22 or later is needed for development. The fast tests run without
installing npm dependencies. From this directory:

```sh
npm test
npm run package
```

To verify both paths in a real VS Code extension host:

```sh
npm ci --ignore-scripts
npm run test:editor
```

The editor test downloads an isolated VS Code instance under `.vscode-test/`
and uses a temporary application copy. On Linux without a display, run it with
`xvfb-run -a npm run test:editor`.

Packaging downloads the pinned official `@vscode/vsce` tool and writes the
installable VSIX under `dist/`. It does not publish to a marketplace. The
integration test runs the actual analyser on a temporary application copy,
verifies both the editor adapter and task matcher, fixes the violation, and
checks that the diagnostic disappears. The live checkout is not changed.

Open this directory in VS Code and press F5 to launch a development extension
host against the containing FlowForm repository.
