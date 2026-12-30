---
paths: tools/mcp/**
---

# tools/mcp/

_Last updated: 2026-05-27 by /repomap_

Use `bash tools/mcp/run.sh tools` for read-only discovery of `backend/openapi.yaml`. See `tools/mcp/README.md` for live discovery. `repomap.py` is a second MCP server that orchestrates an iterative repo-summarisation workflow — Claude calls `get_next_path()`, summarises it, calls `save_summary()`, and finally `build_map()` writes per-directory rule files into `.claude/rules/repomap/` with `paths:` frontmatter; the path list is driven by `.claude/repomap-config.json`.
