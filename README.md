# Paper Reading Tool

A private, local-first MVP for reading academic papers paragraph by paragraph, translating them into Chinese, asking grounded questions, practicing manual translation, and doing basic reading-aloud feedback.

## Round 1 scope

- Upload or register a local PDF.
- Extract sections and paragraphs into SQLite.
- Translate paragraphs with DeepSeek and cache every LLM response.
- Build a bilingual glossary of paper terms.
- Read the paper paragraph by paragraph.
- Ask grounded questions with SQLite FTS5 retrieval first.
- Submit your own Chinese translation for scoring and feedback.
- Upload or record audio for a paragraph and get a local transcription-based reading report.
- Keep an Azure pronunciation adapter boundary in place, but disabled by default.

## Monorepo layout

```text
paper-reading-tool/
  apps/
    api/              # FastAPI backend
    web/              # Next.js frontend
  data/
    papers/           # Stored PDFs
    audio/            # Stored practice audio
    cache/            # Reserved local cache directory
    app.db            # SQLite database
  scripts/
    *.sh              # Local launch/build/smoke helpers
    python/           # Demo seed and smoke logic
  .env.example
  README.md
```

## Current machine constraints

Round 1c keeps the MVP runnable on this machine without changing the product architecture:

- `python3` exists.
- System `pip`, `ensurepip`, and usable `venv` are missing.
- Linux `node` is not installed.
- `apt-get` is blocked by permissions.
- Loopback socket access is restricted in this sandbox.
- Backend fallback deps live in `.local/api_deps`.
- A local Node runtime is downloaded and unpacked under `/tmp` when needed.

## Main scripts

### One-time local preparation

```bash
./scripts/prepare_local.sh
```

What it does:

- ensures backend fallback deps in `.local/api_deps`
- downloads a local Node runtime under `/tmp` if needed
- installs frontend npm dependencies

### Run the backend

```bash
./scripts/run_backend.sh
```

This uses:

- fallback Python: `python3`
- fallback Python deps: `.local/api_deps`
- app module path: `apps/api`

### Run the frontend in dev mode

```bash
./scripts/dev_frontend.sh
```

### Build the frontend

```bash
./scripts/build_frontend.sh
```

### Start the frontend in production mode

```bash
./scripts/start_frontend.sh
```

Note: on this sandboxed machine, binding to `127.0.0.1:3000` may fail with `EPERM`, even though `next build` succeeds.

## Demo seed and repeatable smoke

### Rebuild demo paper seed

```bash
./scripts/seed_demo.sh
```

This will:

- remove the previous `demo_seed.pdf` record and managed copy
- generate a synthetic local PDF at `data/demo_seed.pdf`
- register and ingest it into SQLite
- copy the managed PDF into `data/papers/`

### Run no-paid-API smoke test

```bash
./scripts/smoke_test.sh
```

This verifies:

- SQLite DB exists
- local storage directories exist
- demo paper exists and has paragraphs
- DeepSeek is effectively disabled
- speech provider remains optional
- grounded QA falls back to retrieval-only mode

### Optional local speech scoring

Speech scoring is local-first and optional. Recording works without it; analysis returns a Chinese unavailable message until local transcription is installed.

Check current status:

```bash
./scripts/setup_speech_local.sh
```

This reports whether `faster-whisper` is importable, whether `ffmpeg` is on PATH, whether a small model cache is visible, and the exact install commands.

Install the CPU-compatible local dependency into `.local/api_deps`:

```bash
./scripts/setup_speech_local.sh --install --model tiny.en
```

Choose a larger model only when you explicitly want the speed/accuracy tradeoff:

```bash
./scripts/setup_speech_local.sh --install --model small
./scripts/setup_speech_local.sh --install --model medium
./scripts/setup_speech_local.sh --install --model large
```

Windows PowerShell wrappers delegate to the same WSL setup path:

```powershell
.\scripts\windows\setup_speech_local.ps1 -Install -Model tiny.en
.\scripts\windows\setup_speech_local.ps1 -Install -Model small
.\scripts\windows\setup_speech_local.ps1 -Install -Model medium
.\scripts\windows\setup_speech_local.ps1 -Install -Model large
```

`tiny.en` is the default because it is fast enough for preview testing on ordinary CPUs. `medium` and `large` are available for advanced users, but are slower and should not be bundled or downloaded by default.

The selected-text pronunciation UI uses real-time recording only and does not expose audio file upload. Scores are approximate transcript-similarity feedback, not professional phoneme-level pronunciation assessment.

### Windows preview packaging

The private preview packaging path uses an Electron shell plus a PyInstaller FastAPI backend executable. The app stores tester data in `%APPDATA%\PaperTool\`, including `config.json`, `app.db`, `papers\`, `audio\`, `cache\`, and `models\`.

Build from a Windows environment with packaging dependencies installed:

```powershell
.\scripts\windows\package_windows_preview.ps1
```

Or from WSL for staging checks:

```bash
./scripts/package_windows_preview.sh
```

The installer does not include developer API keys, `.env` files, local PDFs, SQLite databases, uploaded audio, caches, or speech model files. Users enter their own DeepSeek and optional scholarly-search settings inside the app. Those settings are stored locally in `%APPDATA%\PaperTool\config.json`.

Local speech models are not bundled. In the app settings panel, users can select `tiny.en`, `small`, `medium`, or `large` and click the install button. The model downloads to `%APPDATA%\PaperTool\models\`; the app does not upload papers or audio during model installation.

The package workflow runs a safety scan for `.env`, `paper/`, `data/`, `.local/`, `node_modules/`, `.next/cache`, logs, PDFs, audio, SQLite databases, API keys, and model caches. Run the safety scan directly with:

```bash
./scripts/check_distribution_safety.sh dist/windows-preview
```

Limitations for this preview: no code signing, no auto-update, and possible Windows Defender false positives because the executable is unsigned.

### Paper assistant and legal scholarly search

The right sidebar calls `POST /papers/{paper_id}/assistant` and routes Chinese questions into grounded paper QA, summary, method explanation, contribution/limitation analysis, reference lookup, related-paper lookup, or broader scholarly search.

Offline regression mode is the default. In that mode, related-paper and external scholarly search return a clear Chinese unavailable message and no fabricated papers.

To enable public metadata lookup in normal local use:

```bash
RELATED_PAPERS_ENABLE_NETWORK=true
SCHOLARLY_SEARCH_ENABLE_NETWORK=true
UNPAYWALL_EMAIL=you@example.com
```

Legal link discovery uses DOI resolver links, arXiv abs/PDF links, Semantic Scholar records/openAccessPdf, Crossref metadata links, and Unpaywall open-access locations when an email is configured. It does not use piracy sources and does not claim a PDF exists unless a legal metadata source provides one.

### Run full demo workflow

```bash
./scripts/demo_workflow.sh
```

This is the preferred repeatable smoke path. It runs:

1. `seed_demo.sh`
2. `smoke_test.sh`

### Run controlled DeepSeek real-call smoke

```bash
DEEPSEEK_API_KEY=your_key_here ./scripts/deepseek_real_smoke.sh
```

This Round 1d script is intentionally cost-controlled. It only runs:

- one paragraph translation
- one tiny glossary extraction pass on the demo paper
- one user translation review
- one grounded QA request
- one cache reuse check by repeating the same paragraph translation
- one JSON validation and repair-path check

It does not run full-paper translation by default.

## What Round 1c verified

The scripted workflow now works locally without paid API calls:

- backend fallback deps can be reused idempotently
- frontend dependencies can be installed through the local Node runtime
- frontend production build succeeds
- demo seed PDF is generated and ingested successfully
- SQLite tables and FTS5 are working
- retrieval-only QA fallback returns stable contexts when DeepSeek is not configured
- speech capability remains graceful when `faster-whisper` is missing

A successful smoke run prints checks like:

```json
{
  "db_exists": true,
  "papers_dir_exists": true,
  "audio_dir_exists": true,
  "cache_dir_exists": true,
  "paragraph_count": 3,
  "glossary_count": 0,
  "deepseek_configured": false,
  "faster_whisper_available": false,
  "qa_confidence": "low",
  "qa_context_count": 3,
  "qa_answer": "DeepSeek is not configured yet, so this is a retrieval-only response. Review the supporting paragraphs below."
}
```

## Direct fallback commands

If you need the raw commands instead of scripts, the main working backend fallback is:

```bash
PYTHONPATH=".local/api_deps:apps/api" \
  python3 -m uvicorn app.main:app \
  --host 127.0.0.1 --port 8000
```

Frontend build fallback:

```bash
PATH="/tmp/node-v20.18.0-linux-x64/bin:$PATH" \
  /tmp/node-v20.18.0-linux-x64/bin/node \
  /tmp/node-v20.18.0-linux-x64/lib/node_modules/npm/bin/npm-cli.js run build:web
```

## Important environment variables

From [`.env.example`](./.env.example):

- `DB_PATH`: SQLite database path
- `PAPER_DIR`: local PDF storage
- `AUDIO_DIR`: local audio storage
- `DEEPSEEK_API_KEY`: required for translation, glossary extraction, QA generation, and review
- `AUTO_TRANSLATE_ON_INGEST`: auto-run translation after parsing if DeepSeek is configured
- `WHISPER_MODEL_SIZE`: local whisper model size, default `base`
- `RELATED_PAPERS_ENABLE_NETWORK`: disabled by default; enables Semantic Scholar/arXiv/Crossref metadata lookup for related papers and reference links
- `SCHOLARLY_SEARCH_ENABLE_NETWORK`: disabled by default; enables broader assistant scholarly search
- `SEMANTIC_SCHOLAR_API_KEY`: optional key for Semantic Scholar rate limits; not required for offline validation
- `UNPAYWALL_EMAIL`: optional email for Unpaywall legal open-access lookup; leave empty to skip Unpaywall
- `ENABLE_AZURE_PRONUNCIATION`: reserved for future work, should stay `false` in Round 1

## Current limitations

- PDF structure extraction is heuristic and optimized for MVP simplicity.
- QA uses BM25-style FTS retrieval before any vector search.
- No user auth, multi-user isolation, or deployment infrastructure is included.
- Browser recording depends on browser support for `MediaRecorder`.
- Frontend polling is lightweight and intended only for a single local user.
- The automated smoke test intentionally avoids DeepSeek calls.
- The Round 1d DeepSeek smoke should be run only with an explicit `DEEPSEEK_API_KEY` and is limited to a tiny demo sample.
- `faster-whisper` is still optional and not installed by default.

## Good next steps

1. Add a small data reset script that removes only demo-seeded papers and keeps user-imported papers untouched.
2. Add lightweight backend unit tests around the seed/smoke helpers.
3. Add a local launcher script that runs backend and frontend in separate background processes with logs.
