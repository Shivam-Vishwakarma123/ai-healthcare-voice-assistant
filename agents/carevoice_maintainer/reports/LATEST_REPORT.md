# CareVoice Autonomous Maintainer — Latest Report

- **Generated:** `2026-12-26T17:17:13.271119+00:00`
- **Mode:** `plan`
- **Overall Status:** `healthy`
- **Branch:** `feat/full-site-ai-2026` (clean=False)
- **Kill-Switch (`PAUSE`):** `clear` · **Auto-Merge to `dev`:** `false` · **Blast Cap:** `8 files / 400 lines`
- **Host Memory:** `1930 MB` available / `6362 MB` total · GPU: `none/nouveau`

## Health & QA Scorecard

| Gate | Status | Evidence |
| :--- | :--- | :--- |
| Docker Stack | `PASS` | `5/5` running/healthy (`docker --context desktop-linux`) |
| Backend Ready | `PASS` | HTTP 200 |
| Frontend Vite | `PASS` | HTTP 200 |
| Local AI / RAG | `PASS` | `ollama:qwen2.5:1.5b` · RAG `10` docs · embed=`hash` |
| Alembic Schema | `PASS` | `0020_voice_saas_config (head)` (No drift detected) |
| Safety Invariants | `PASS` | `6/6` static invariants verified |
| Backend `pytest` | `PASS` | `253` passed, `0` failed, `0` skipped |
| Frontend `npm test` | `PASS` | `89` passed, `0` failed |
| Vite `npm run build` | `PASS` | Largest JS: `index-BYxMwm70.js` (`117.19` KB gzip) |
| Playwright Audit | `PASS` | `37` screens, `0` issue(s), `0` console err(s) |

## Prioritized Prompt Queue

- `P0`: **0** · `P1`: **0** · `P2`: **0** · `P3`: **6**
- **Top Next Prompt:** `[P3] RAG embeddings still using offline hash fallback instead of multilingual Ollama embeddings` (`agents/carevoice_maintainer/NEXT_PROMPT.md`)
