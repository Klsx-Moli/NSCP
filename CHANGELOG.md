# CHANGELOG — NeuroPrompt Semantic Compiler

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- **Proxy de compactacion compatible con Ollama** (`npsc-proxy`, `src/npsc_proxy.py`):
  escucha en `127.0.0.1:11435`, compacta solo `POST /api/chat` y retransmite el
  resto de la API byte a byte. Streaming NDJSON sin bufferizar, cabeceras
  `X-NSCP-Compaction*`, endpoints `/nscp/status` y `/nscp/report`, limite de
  cuerpo, concurrencia acotada y escucha solo en loopback por defecto.
- **Cache content-addressed de resumenes** (`src/compaction_summary_cache.py`):
  SQLite acotada y LRU; evita re-resumir el mismo bloque en cada turno de
  `/api/chat`. Base corrupta se cuarentena; un fallo de cache nunca rompe la
  peticion.
- **Benchmark estructural del proxy** (`tools/benchmark_compaction_proxy.py`):
  36 casos sinteticos, sin red ni modelo; falla si se rompe un invariante duro.
- **Documentacion** `docs/CONTEXT_COMPACTION_PROXY.md` y 35 pruebas nuevas
  (`tests/test_npsc_proxy.py`, `tests/test_compaction_summary_cache.py`).

### Changed

- `compact_with_gate` acepta `protect_users` para desacoplar la conservacion de
  turnos de usuario de la compuerta estricta (por defecto mantiene el
  comportamiento anterior).
- El informe de compactacion incluye `user_turns_kept` / `user_turns_dropped` y
  cuenta los turnos de codigo conservados aunque no haya recorte.
- El verificador penaliza en `score` la perdida de turnos de usuario, coherente
  con que sea una perdida critica.

### Fixed

- Compactaciones que no reducian tokens ya no se aplican en el proxy (`no_gain`):
  se reenvia el historial original.

## [1.0.0] — 2026-06-13

First public, portfolio-ready release of NeuroPrompt Semantic Compiler.

### Added

- **Variables system `{{name}}`** — auto-detection, fill dialog (`Ctrl+Shift+V`), safe substitution before compilation.
- **Reusable templates page** — full CRUD (create, edit, duplicate, delete, import, export) with categories, tags and search.
- **Persistent version history** — every successful compilation is auto-saved; visual diff between any two versions.
- **Triple export** — Markdown (structured document), JSON (stable schema `neuroprompt/compilation-result/v1`), TXT (prompt only).
- **Field validator** — detects empty fields, unfilled variables, very short prompts; distinguishes errors from warnings.
- **Project save / load** — `.npsc.json` format with a versioned schema.
- **Simple and advanced modes** — advanced mode exposes 6 editable sections (context/role, query/task, specifications, quality criteria, output format, verification) that can be saved/loaded as `.nsect.json`.
- **About dialog** — version, license, privacy notes, limitations, GitHub link.
- **Export preview dialog** — Markdown, JSON, and text tabs with copy-to-clipboard and export-to-file.
- **Keyboard shortcuts** — `Ctrl+Enter` (compile), `Ctrl+Shift+C` (copy), `Ctrl+N/L` (new), `Ctrl+O` (open), `Ctrl+S` (save), `Ctrl+G` (save project), `Ctrl+Shift+O` (load project), `Ctrl+Shift+V` (variables), `Ctrl+M` (toggle mode), `F1` (help).
- **Static web demo** — see [`web-demo/`](web-demo/) for a no-install preview of the core flow.
- **Bilingual UI** — Spanish and English; launcher key labels and CLI fully translated.
- **Scripts** — `scripts/run.sh`, `scripts/smoke_test.sh`, `scripts/setup_venv_instructions.sh`.
- **Documentation** — `README.md` and `README.es.md`, `docs/FINAL_PATH_AUDIT.md`, `docs/PUBLICATION_PRIVACY_AUDIT.md`.

### Improved

- **GUI** — nine pages in advanced mode (including Templates and History).
- **Pre-compile validation** — the form is validated before sending the request to the compilation worker.
- **Error messages** — friendlier Spanish copy across the application.
- **i18n** — ~80 new translation keys for templates, history, validation, advanced mode and about dialog.
- **Theme** — optimised for KDE Plasma on X11; light and dark variants.

### Tests

- **110 tests passing** (non-GUI pytest suite).
- **0 syntax errors** across all `src/` Python files.
- GUI widget tests documented as `MANUAL_REVIEW_REQUIRED` (require `pytest-qt` and a real display).

### Technical

- Python 3.10+ and PySide6 6.11+.
- Compatible with KDE Plasma on X11; works on legacy NVIDIA Kepler GPUs.
- No third-party dependencies beyond PySide6 and `tiktoken` (optional, for token estimation).
- 100% local, no telemetry, no API keys, no internet access.
