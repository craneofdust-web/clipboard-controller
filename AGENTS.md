# AGENTS RULES (clipboard-controller)

Open-source extract of a Tkinter GUI used for parallel-dispatch multi-AI review.
Future agent windows working on this repo follow these rules.

## Scope

1. Single Python file (`controller.py`) plus JSON config + locales is the surface area. Resist adding deps; stdlib + Tk only unless a feature genuinely needs more.
2. Config-driven, not user-specific. Hardcoded paths or per-user codename layouts belong in `config.json` (gitignored), never in `controller.py`.
3. Behavior preserved across versions. The clipboard polling, hash dedup, atomic write, and Mark Wrong undo stack are the load-bearing safety features — touch only with a written reason in the commit body.

## Diff hygiene

1. Keep diffs small and reviewable; one concern per commit.
2. Justify changes in the commit body — what changed, why, and what user-visible behavior shifts (or doesn't).
3. Don't refactor for refactor's sake. If a change is purely stylistic say so explicitly.
4. Translations: when adding a UI string, add the key + zh_TW + en in the same commit. Missing keys surface as the raw key in the UI by design.

## Safety / privacy

1. Never write or commit secrets, tokens, cookies, credentials, or user file paths that contain personal info. `config.json` is gitignored for exactly this reason.
2. Never add hidden network calls, telemetry, or auto-updaters.
3. Atomic writes only (`atomic_write_text` → `os.replace`). Don't replace with naive open/write.
4. Hash dedup: keep the SHA256 check before any disk write — losing it lets duplicate paste events double-write.

## i18n / a11y

1. New UI text → add a key in `locales/zh_TW.json` AND `locales/en.json`. Don't hardcode strings.
2. zh_TW remains the source-of-truth language (the original tool was zh_TW). en is a courtesy translation; both must stay in sync.
3. Keep .format() placeholders identical between locales.

## Tests / validation

1. `python -m py_compile controller.py` must pass before commit.
2. Smoke test: `CLIPBOARD_CONTROLLER_LANG=en python -c "import controller; print(controller.t('tab.tx'))"` should print English.
3. Tk PhotoImage uses cp950 on Windows shells — terminal Unicode errors when printing translated strings are normal and not a controller bug.

## Cross-platform

1. Tk Per-Monitor v2 DPI awareness is Windows-only; the helper no-ops elsewhere.
2. Treat `Path` everywhere; never join paths with string `+`.
3. File system is case-preserving but case-insensitive on Windows — don't rely on case to differentiate filenames.
