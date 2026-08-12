# PaperTool Windows Preview Tester Guide

This preview is for private usability testing only. It is not code-signed, does not auto-update, and is not a polished public installer.

## What You Receive

- A Windows preview installer or portable app named PaperTool.
- A local desktop wrapper that starts the backend automatically.
- A local PDF reader and assistant UI.

Developer API keys, local papers, databases, audio recordings, caches, and `.env` files are not included.

## Install And Run

1. Run the preview installer or open the portable `PaperTool.exe`.
2. Wait for the desktop window to open.
3. If startup fails, send the visible error message to the developer.

The backend listens only on `127.0.0.1`.

## First-run setup

1. Install or open PaperTool.
2. Open **设置**.
3. Enter your own DeepSeek API Key if you want smart translation, assistant answers, glossary extraction, or translation review.
4. Optionally enter a Semantic Scholar API Key and Unpaywall email for public scholarly metadata lookup.
5. Leave external scholarly search disabled unless you intentionally want network lookup.
6. For speech scoring, choose `tiny.en` first and click the model install button. The model is downloaded to `%APPDATA%\PaperTool\models\` and is not bundled with the installer.

Saved keys are masked in the UI after save.

## Speech Scoring

Default model:

- `tiny.en`: fastest, good for trial use and ordinary computers.

Other choices:

- `small`: balanced speed and accuracy.
- `medium`: more accurate, slower on CPU.
- `large`: slowest and large on disk; not recommended as default.

Speech scoring is optional. If it is not installed, recording and read-aloud practice still work, but scoring shows an unavailable message. Use the in-app model install button from **设置** instead of developer setup scripts during preview testing.

## What To Test

- PDF import and opening.
- PDF scroll and page loading.
- Selecting text and translating it.
- Read-aloud playback.
- Self-translation review.
- Pronunciation recording and scoring.
- Smart paper assistant.
- References and legal links.
- Similar papers and external scholarly search.
- Night mode.

## What Data Stays Local

By default, user data is stored under:

```text
%APPDATA%\PaperTool\
```

The app stores:

- `config.json`
- `app.db`
- `papers\`
- `audio\`
- `cache\`
- `models\`

## Privacy note

The preview installer excludes developer secrets, `.env` files, local papers, databases, audio recordings, caches, and speech model files. Runtime data is created under `%APPDATA%\PaperTool\`. API keys entered in the app remain in that local config file and are shown back only in masked form.

The preview package should not contain your PDFs, recordings, database, model cache, or API keys.

## Uninstall And Delete Data

Uninstall the app normally. To remove all local test data, delete:

```text
%APPDATA%\PaperTool\
```

## Feedback To Send

Use `docs/preview_feedback_template.md` and include screenshots or screen recordings when something is confusing, slow, or broken.
