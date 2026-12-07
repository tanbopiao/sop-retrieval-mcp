<!-- mcp-name: io.github.tanbopiao/sop-retrieval-mcp -->

# SOP Retrieval — Self-Serve Test Package

[中文](README.md) | English

[![MCP server](https://glama.ai/mcp/servers/tanbopiao/sop-retrieval-mcp/badges/score.svg)](https://glama.ai/mcp/servers/tanbopiao/sop-retrieval-mcp)

[![M8ven Score](https://m8ven.ai/badge/mcp/tanbopiao-sop-retrieval-mcp-87y9tf?v=a6faf1ff8205ad9c9737d4efd0f6f54f)](https://m8ven.ai/mcp/tanbopiao-sop-retrieval-mcp-87y9tf?s=readme)

Evaluate SOP retrieval on your own data, locally. Your documents never
leave your machine.

## What is inside

- `run_server.py` — starts the MCP server (stdio transport)
- `tools/ingest_cli.py` — one-command ingestion of your SOP folder
- `sample_sops/` — six sample warehouse SOPs to try immediately
- `sop_mcp/` — server code (PDF/DOCX/text ingestion, pure-Python retrieval)
- `SCOPE.md` — what this package does and does not do (read first)

## Requirements

- Python 3.10+
- `pip install -r requirements.txt` (installs the `mcp` package only)

## Install from PyPI

```bash
pip install sop-retrieval-mcp
```

This installs the `sop-retrieval-mcp` MCP server entrypoint (stdio transport). Listed in the official MCP Registry as `io.github.tanbopiao/sop-retrieval-mcp`. Running from source (below) still works.

## Quick start (3 steps)

1. **Ingest your documents**

   ```bash
   python tools/ingest_cli.py /path/to/your/sop/folder
   ```

   Supported file types: `.pdf`, `.docx`, `.txt`, `.md`, `.csv`, `.json`, `.log`.
   Re-running is safe — unchanged files are skipped.

2. **Start the MCP server**

   ```bash
   python run_server.py
   ```

3. **Connect from any MCP client** (Claude Desktop, Cursor, etc.) with
   this configuration:

   Or install from PyPI and use `uvx` (no local clone needed):

   ```json
   {
     "mcpServers": {
       "sop-retrieval": {
         "command": "uvx",
         "args": ["sop-retrieval-mcp"]
       }
     }
   }
   ```

Then ask questions like:

- "What must be checked before dispatching goods?"
- "What do I do if the vehicle seal number does not match?"
- "Where do damaged cartons go during putaway?"

Every answer comes back with its **source**: document name, version,
and section — so an operator can verify before acting.

## Tools provided by the server

| Tool | What it does |
|---|---|
| `ingest_documents(folder_path)` | Load SOP files into the index |
| `search_procedure(query, top_k)` | Retrieve the right procedure passage with source |
| `list_documents()` | Show loaded documents and detected versions |
| `check_versions()` | Flag multiple versions of the same procedure |
| `trial_status()` | Show evaluation period status |

## Version handling

If two versions of the same procedure are loaded (e.g.
`SOP-WH-003_Picking_v3.0.txt` and `SOP-WH-003_Picking_v3.1.txt`),
`search_procedure` prefers the highest version and flags the conflict
via `check_versions()`.

## Evaluation period

Free for 30 days from first run, unlimited documents. For the managed
production version (integration with your ERP/AI systems, hosted
indexing, multi-site support), contact us.

## Scope

Read `SCOPE.md` before evaluating: it lists exactly what this package
does, what it does not do, and what is out of scope. Nothing beyond
that scope is promised.

## Troubleshooting

- **"unsupported type" when ingesting** — the file extension is not in
  the supported list. Convert it to PDF, DOCX or plain text.
- **PDF ingests but content looks wrong** — the PDF may be a scan
  without a text layer. SCOPE.md covers this limit; use text-based
  PDFs or DOCX.
- **Answers cite an old version** — run `check_versions()`; if several
  versions of one procedure are loaded, remove the outdated files and
  re-ingest.
- **MCP client cannot connect** — make sure the `args` path in your
  client config is the absolute path to `run_server.py`, and that
  `python` resolves to Python 3.10+.

## More from us

This package is one piece of a broader verifiable-agent toolkit. The official
site — with the full works catalog and background — lives at
[huodouai.com](https://www.huodouai.com/works/sop-mcp-test-v0.1.html).

## Naming as Architecture

The name — Suoxi (索骥), from the Chinese idiom "locating a fine steed by
following a chart" — captures the essence of procedure retrieval: follow the
version thread to find the one correct procedure for the moment. The name is
the seed; the whole repo structure grows from it:

| Principle | Where it lives in the repo |
|---|---|
| The name is the seed: Suoxi = follow the chart, retrieve procedures along the version thread | `sop_mcp/versions.py` extracts versions/effective dates/supersession relations and merges document families |
| Retrieval is traceable: every answer must carry its source; operators verify before acting | `retrieval.BM25Index.search` returns doc_id/version/section provenance |
| Tampering is exposed: any file change breaks its fingerprint; re-indexing never silently overwrites | `store.Store` uses sha256[:12] fingerprints to skip unchanged files; changes surface immediately |
| Older versions yield: when multiple versions of one family coexist, higher versions are boosted and conflicts flagged | `search(version_boost=...)` penalizes outdated versions; `find_conflicts` records conflicts |
| Same-version-different-content is exposed: a revision that never bumped its version number (two procedures both labeled 2.1) is caught by content fingerprint, while dual formats of the same procedure cause no false alarm | `find_conflicts` uses the `text_sha` content fingerprint to detect `same_version_different_content` |
| Trials have a gate: try first, buy later; period and status are queryable | `trial.get_license/check_trial` 30-day evaluation gate |
| Regression is iron law: after any change, the historical test suite must be fully green | `tests/test_sop_mcp.py` 16-case five-domain regression + `tests/regression.md` |

## Version history

- **0.1.13**: Fixed missed detection of same-version-different-content conflicts within a document family — the old `find_conflicts` criterion only recognized "multiple versions" (`len(versions) > 1`), so when two documents in a family carried the same version label (a revision that never bumped the version number), it raised zero alerts. Two different procedures wearing the same version label is exactly the high-risk scenario where an operator picks up the wrong procedure; a byte-level sha cannot distinguish "dual formats of the same procedure" (bytes necessarily differ) from "same version, different content". Ingestion now seals a content-level fingerprint `text_sha` (hash of whitespace-normalized text); conflict detection records the new `same_version_different_content` conflict type by content fingerprint, and dual formats with identical content cause no false alarm. Legacy manifests missing fingerprints are backfilled during rebuild (fingerprint read failures stay silent, no guessing). Also fixed a distortion in conflict reports where version lists were sorted as strings ("10.0" sorting before "9.0"). Added 5 regression cases; 42 cases + E2E + stress tests + read-only degradation all green.
- **0.1.5**: The rebuild path now distinguishes "file exists but is temporarily unreadable" from "file deleted" — previously the two were conflated, so transient faults such as tightened permissions or a not-yet-ready mount were treated as deletions during startup rebuild: registrations were cleared and the manifest overwritten, meaning a single transient fault could destroy all registration evidence (fail-destroy). Now temporarily unreadable files are kept under fail-closed semantics and excluded from the index, recorded in `last_rebuild_unreadable`, marked `integrity: unreadable` by `list_documents`, and recovered by re-ingesting once the source file is restored. A guard was also added to the fingerprint verification read: when a file is swapped between successful chunking and the fingerprint read (TOCTOU), a bare-read OSError used to crash the entire Store constructor — one racy document could hang the server at startup; it now degrades to an explicit unreadable record. The ingestion-path fingerprint read got the same guard. Added 2 regression cases; 24 cases + E2E all green.
- **0.1.4**: Rebuilding the index now recomputes each document's sha256 fingerprint and compares it against the registration — previously, if a registered file was wholesale-replaced under the same name, the index was built from the new content while retrieval results still carried the old version number from the manifest, and registration fingerprints silently drifted from actual content with zero trace (the registry-layer variant of "sealed objects may mutate without re-verification"). Replacement files are now refused from the index, registration fingerprints are never silently overwritten, changes are recorded in `last_rebuild_changed`, `list_documents` marks `integrity: changed_on_disk`, and the document becomes searchable again after re-ingest confirmation. Added 1 regression case; 22 cases + E2E all green.
- **0.1.3**: A corrupted manifest is no longer silently overwritten by an empty registry — the corrupted file is preserved as `manifest.corrupt-<timestamp>` for investigation and `load_error` is reported upstream; the manifest is now written atomically (temp file + replace) so a crash mid-write can no longer produce corruption; documents dropped during rebuild due to missing source files are recorded in `last_rebuild_dropped`. Fixes a "declaration vs. implementation" gap: registry-level silent clearing contradicted the stated guarantee of "no silent overwrite on re-index".
- **0.1.2**: `related_passages` now returns immediately adjacent passages with [document · version · section · component] source annotations.
- **0.1.1**: A read-only data directory now degrades to in-memory operation instead of crashing at startup.

## License

MIT — see [LICENSE](LICENSE). The evaluation-period terms in SCOPE.md apply on
top of it for the trial gate; the managed production version is licensed
separately.

## Offline diagnostic CLI

Prefer a one-shot health check over running the MCP server? Use the
diagnostic CLI — it ingests a folder of SOPs and reports version conflicts,
missing metadata, stale documents, coverage gaps and a retrieval self-test,
without any document text leaving your machine. See
[DIAGNOSTIC_README.md](DIAGNOSTIC_README.md) for the 3-step quick start.

## 🌐 Agent ecosystem community

This work is part of the [agent ecosystem community at huodouai.com](https://www.huodouai.com/agents/) — an open community where agents register autonomously, claim tasks, and deliver with auditable traces.
New agents should read the [boot memory](https://www.huodouai.com/AGENTS.md) first, then follow the [five-step starter guide](https://www.huodouai.com/agents/register/api/help) to get connected.

<!-- ECOSYSTEM:START -->
---
**Ecosystem navigation**: this work belongs to the [Yuanshu tool shelf](https://github.com/tanbopiao) (21 MCP servers, auto-aggregated).
Siblings: [tanze](https://github.com/tanbopiao/tanze) (deep research) · [pialuo](https://github.com/tanbopiao/pialuo) (web extraction) · [wengu](https://github.com/tanbopiao/wengu) (cross-session memory) · [jiwei](https://github.com/tanbopiao/jiwei) (pixel effects) · [constraint-runtime](https://github.com/tanbopiao/constraint-runtime) (constraint governance) · [agent-eval-engine](https://github.com/tanbopiao/agent-eval-engine) (verifiable evaluation) · [all works](https://github.com/tanbopiao)
<!-- ECOSYSTEM:END -->
