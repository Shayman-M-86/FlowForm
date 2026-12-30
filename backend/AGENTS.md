# Backend agent guide

Read [the backend conventions](CLAUDE.md) for the architecture enforced by
FlowCheck. Run application and package commands from `backend/`. Use `just flowcheck` from any checkout directory.

- Start focused lookups with `just flowcheck query locate NAME`, `query callers NAME`,
  `query effects NAME`, or `query outline app/path.py`. Inspect the source when
  inference is partial. Run the domain tests for the affected behaviour.
- Use `just flowcheck diff` for new findings, `just flowcheck diff --staged --providers none`
  to reproduce the Git hook, and `just flowcheck check --full` to rebuild the index.
  Full reports include pre-existing findings. A baseline for `--base` must
  contain this API under `backend/`.
- Review `just flowcheck contracts` after changes to guards or failure translations.
  Check the implementation and update its semantic model and drift tests before
  replacing a reviewed fingerprint. Never repin automatically.
- Changes to the analyser require `uv run --locked pytest ../tools/flowcheck/tests`.
  Test the editor separately from `../tools/flowcheck-vscode/` with `npm test`.
  Keep caches, generated graphs, VSIX packages and virtual environments local.
