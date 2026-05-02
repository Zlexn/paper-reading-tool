# Round 2g Browser Manual Acceptance

This checklist is for browser-based end-to-end manual acceptance of the current local app.

## Before You Start

1. Prepare local dependencies.

```bash
./scripts/prepare_local.sh
```

2. Start the backend in terminal A.

```bash
./scripts/run_backend.sh
```

3. Start the frontend in terminal B.

```bash
./scripts/dev_frontend.sh
```

4. Open the browser.

```text
http://127.0.0.1:3000
```

5. Keep one real paper ready from:

```text
/mnt/c/Users/张乐航/Desktop/英文学习软件/paper
```

## Acceptance Scope

This checklist covers:
- local PDF registration
- parser output visibility in the UI
- stepwise paragraph translation workflow
- separate glossary refresh workflow
- grounded QA
- manual translation review
- global glossary library maintenance and apply-preview flow

This checklist does not require:
- full-paper translation
- Azure pronunciation
- embeddings or vector search

## Pass Criteria

The round passes if:
- the app starts locally
- a real paper can be registered and opened
- paragraphs appear in the reader
- paragraph translation is a single independent step
- glossary refresh is a separate independent step
- QA and translation review can be triggered separately
- global glossary export/import/preview/apply controls remain usable
- failures are bounded and visible, not silent or hanging forever

## Manual Steps

### A. Startup

- Confirm the page loads without a blank screen.
- Confirm the hero status cards render.
- Confirm the `DeepSeek`, `faster-whisper`, and `Azure adapter` status chips render.
- Confirm the library panel and right-side workflow panels render.

### B. Register Real Paper

- In `登记本地路径`, paste one PDF path from the local `paper/` folder.
- Click `登记`.
- Confirm a notice appears saying parsing has started.
- Confirm a new paper card appears in `Library`.
- Open that paper once parsing finishes.
- Confirm the main panel shows:
  - title
  - author or fallback author text
  - translated/pending paragraph progress

### C. Reader Basics

- Confirm paragraph pills appear in the left sub-panel of the reader.
- Click several paragraph pills.
- Confirm the English paragraph text updates.
- Confirm the Chinese column shows either translated text or the empty-state text.
- Confirm section labels and page numbers are visible.

### D. Stepwise Translation

- Choose one untranslated paragraph.
- Click `只翻译本段`.
- Confirm only the paragraph translation action runs.
- Confirm the notice mentions duration and whether cache was expected.
- Confirm the paragraph now shows translated Chinese text.
- Confirm the paper still does not pretend the glossary was refreshed automatically.

### E. Independent Glossary Refresh

- After translating at least one paragraph, click `单独刷新术语表`.
- Confirm the notice explicitly reports glossary refresh as its own step.
- Confirm glossary item count updates in the `Glossary` panel.
- Confirm this step is independently retryable without retranslating the paragraph.

### F. Glossary Editing

- Edit one paper glossary term translation.
- Optionally edit its explanation.
- Toggle lock on or off.
- Click `保存术语`.
- Confirm the saved values remain after reload.

### G. Grounded QA

- Ask a question in `中文问答`.
- Confirm the app returns:
  - answer text
  - confidence
  - answer language
  - cited context cards
- Confirm the result card shows timing information or clearly indicates local retrieval mode.
- Retry with a narrower question and confirm the action is independent of paragraph translation and glossary refresh.

### H. Manual Translation Review

- Pick a paragraph.
- Enter a short Chinese translation in `人工翻译点评`.
- Click `提交点评`.
- Confirm the result card shows:
  - score
  - dimension scores
  - strengths
  - priority improvements
  - corrected translation
  - error analysis
- Confirm timing information is shown for the review step.

### I. Global Glossary Workflow

- Lock at least one glossary term in the current paper.
- Click `导出锁定术语`.
- Confirm entries appear in `Global Library`.
- Edit one global glossary term and save it.
- Try `导入到当前论文`.
- Try `预览应用结果`.
- Confirm preview shows inserts/updates/skips separately.
- If safe, try `应用全局术语库`.
- Confirm the operation is separate from translation and separate from glossary refresh.

### J. Failure Handling

- If DeepSeek is unavailable or slow, confirm the UI surfaces an error banner instead of silently hanging.
- Confirm a failed QA/review/paragraph translation attempt does not break the rest of the page.
- Confirm you can retry the same action without refreshing the whole app.
- Confirm paragraph translation, glossary refresh, QA, and review remain separate buttons and separate retries.

## Suggested Real-Paper Smoke Path

Use one real paper and walk this exact sequence:

1. Register the paper by path.
2. Open it and click a paragraph in a method-like section.
3. Run `只翻译本段`.
4. Run `单独刷新术语表`.
5. Ask one grounded QA question.
6. Submit one manual translation review.
7. Export one locked term to the global glossary.
8. Preview applying the global glossary back to the current paper.

## What To Record

While testing, note:
- which PDF you used
- whether title and section labels looked reasonable
- whether paragraph granularity felt usable
- which single-step actions succeeded
- which single-step actions timed out or errored
- whether any action unexpectedly triggered extra work
- whether retry behavior felt clear

## Failure Examples Worth Reporting

- register succeeds but paper never leaves processing
- title is obviously wrong
- all sections collapse to `Front Matter`
- `只翻译本段` also appears to do hidden extra work
- `单独刷新术语表` cannot be retried independently
- QA or review hangs without visible failure
- global glossary preview or apply mutates data unexpectedly
