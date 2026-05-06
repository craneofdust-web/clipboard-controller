# PLANS — clipboard-controller

> Execution ledger for this repo. Update with reasoning whenever priorities, ordering, or blockers shift.

## Current state

**v0.2.0** — open-source extract from a private workspace tool. Same load-bearing logic (TX/RX, content-based routing, hash dedup, Mark Wrong undo, atomic write); paths and codename layouts now configurable via `config.json` + `--project=` / `CLIPBOARD_CONTROLLER_PROJECT`.

## Recent batches

### 2026-05-06 — Initial open-source extract (this commit)

Why: Tool was useful enough to share; staying inside the EB planning folder kept the user-specific path baked into the source.

What landed:

- Migrated `controller.py` / `controller.cmd` / `README.md` / `design/NOTION-DESIGN.md` out of a private workspace.
- Replaced hardcoded `PROJECT` with config + env + CLI resolution.
- Externalized `MODEL_LABELS` / `MODEL_GROUP_LABELS` to `config.json` (gitignored) + `config.example.json` (generic placeholder).
- Added i18n module (`t()` function) and locales for zh_TW + en.
- Added `_load_group_icon` helper with PhotoImage cache and text-fallback when icons missing or unreadable.
- Added `pyproject.toml`, `LICENSE` (MIT), `AGENTS.md`, `.gitignore`, `assets/icons/` scaffold with README.
- Rewrote top-level `README.md` with bilingual sections + open-source contributor notes.

What stayed identical (intentionally — these are the load-bearing safety bits):

- Clipboard polling loop and TX self-suppression.
- `sniff_kind` / `detect_codename` parser regexes (must keep matching real packet content).
- SHA256 dedup before disk write; atomic `.tmp` → `os.replace()`.
- Mark Wrong undo stack capped at 20 entries.
- Per-Monitor v2 DPI awareness call before any HWND.
- Notion-derived design tokens; Tk pixel-scale alignment.

## Blocked / waiting on user

- **Linear team selection.** Workspace teams seen: Openclaw, Local Systems, Cross-context Logistics, Agent Mailbox, Governance, Study Control, Knowledge Registry. Best guess: **Local Systems** (this is a local desktop tool). Need user confirmation before creating the project.
- **GitHub repo visibility.** "以開源為目標" suggests **public**, but the user may want to iterate privately first. Need explicit yes/no.

## Next pushable items (after auth)

1. `git init` + initial commit on this repo.
2. `gh repo create craneofdust-web/clipboard-controller --[public|private]`
3. `git push -u origin main`.
4. Create Linear project "Clipboard Controller" (or similar) under chosen team.
5. Migrate KR-10 issue under the new project, or attach a link.

## Backlog (deferred — not in scope this session)

- **Round-switch UI** — currently controller reads `current_round` once at startup. Could add a dropdown that re-builds the schedule.
- **TX batch auto-paste** — would require platform-specific window automation (`pyautogui` / `pywin32`); deliberately out of scope for stdlib-only constraint.
- **More languages** — currently zh_TW + en. ja / ko / es likely cheap to add via PR; defer until someone actually asks.
- **Per-language icon set** — model branding doesn't change per locale, so no obvious win.
- **Test harness** — pure-Tk GUI is awkward to unit-test. Defer to later when there's a real bug to repro.

## Decision log

- **Why config.json + config.example.json instead of `.env`?** YAML/JSON nesting is cleaner for `model_labels` / `model_group_labels` than flat env vars; env vars work as overrides for the few scalar fields where they matter (`PROJECT`, `LANG`).
- **Why locales as separate JSON files instead of in-source dicts?** Translation contributors don't have to grok Python to add a language; PR diffs stay readable.
- **Why MIT (not Apache-2.0 or GPL)?** Tiny single-file utility — MIT is the lowest-friction permissive license. If patents become a concern later, switch to Apache-2.0 (it's a one-commit change).
- **Why ship `config.example.json` with generic A..D placeholder instead of A..R real values?** Keeps the example readable as a schema document. Real users with 18 windows still get a complete `config.json` after `cp` + edit.
- **Why keep CJK in regex/parser strings?** They match real reviewer packet content (`## 條目`, `### 你的策略`). Translating them would break the parser. Only UI-display text was extracted.
