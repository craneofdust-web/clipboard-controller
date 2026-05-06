# Clipboard Controller

A lightweight Tkinter GUI for the **parallel-dispatch multi-AI review** workflow:
walk through TX prompts one window at a time, then collect RX clipboard packets
back into per-AI inbox files, with content-based routing, hash dedup, and an
undo stack so a single misclick doesn't cost you a slot.

[繁體中文](#中文-說明) · [English](#english)

---

## English

### Why this exists

When you ask the same question to N different AI windows in parallel and
each replies with a structured packet, the manual round-trip is brutal:
copy prompt → switch window → paste → run → wait → copy reply → switch back
→ paste into the right file → repeat 18 times. The controller compresses
that to two keypresses per slot and routes inbound clipboard events back
to the right slot **even when you paste in the wrong order**.

### Quick start

```bash
# 1. Get the source
git clone https://github.com/craneofdust-web/clipboard-controller.git
cd clipboard-controller

# 2. Configure (copy and edit)
cp config.example.json config.json
$EDITOR config.json   # set project_root + model_labels

# 3. Run
python controller.py
```

Only Python 3.11+ stdlib + `tkinter` is required. `PyYAML` is auto-detected
when present (faster `state.yaml` parsing); the bundled mini-parser handles
the same flat schema otherwise.

### Configuration

`config.json` (gitignored — copy from `config.example.json`) holds:

| field | meaning |
|------|------|
| `project_root` | absolute path to your workspace; controller reads `state.yaml`, writes `rounds/round-{N}/inbox/` here |
| `init_prompts_search_paths` | list of templates with `{project}` / `{HOME}` / `{N}` placeholders |
| `language` | `zh_TW` or `en` (override at runtime via `--lang=` or `CLIPBOARD_CONTROLLER_LANG`) |
| `model_labels` | `{ "A": "GPT window 1", … }` — full label shown for the active codename |
| `model_group_labels` | `{ "A": "GPT", "B": "GPT", … }` — short group label rendered above the slot grid; adjacent codenames sharing the same group span one cell |
| `model_icons` | `{ "GPT": "assets/icons/gpt.png", … }` — optional PNG icons for the group header |

Override `project_root` ad-hoc with the `--project=PATH` CLI flag or
`CLIPBOARD_CONTROLLER_PROJECT=PATH` env var; both win over `config.json`.

### state.yaml schema

`state.yaml` lives in `project_root` and provides the runtime ground truth:

```yaml
current_round: 1
parallel_state:
  round_mode: strategy   # or "expansion"
ai_order:
  - A
  - B
  # ...up to R
```

Codenames must be single uppercase letters in `[A..R]`. Each codename gets
two slots: a YAML packet and an entry markdown.

### Two tabs

**TX (send).** Reads `prompts/init-prompts-r{N}.md` (sections start with
`## A`, `## ▶ B`, or `## 代號 C`). Click *Copy & next* → prompt is on the
clipboard, cursor advances. Ctrl+V into the AI window. *◀ prev → Copy only*
to re-paste the previous one.

**RX (receive).** Polls the clipboard. When new text appears, the controller:

1. **Sniffs the kind** — looks for `packet_type:` / `schema_version:` (YAML)
   vs `## 條目` / `### 你的策略` (entry markdown).
2. **Detects the codename in the content** — YAML's `ai_codename:`,
   entry's `## 條目 R{N}-X(...)`, etc.
3. **Routes** in this priority:
   1. Detected codename has an unsaved slot of the matching kind → save there.
   2. Detected codename has the other kind unsaved → save there (catches
      yaml/entry swapped windows).
   3. Detected codename's slots are all saved → ask before overwriting.
   4. No codename detected → fall back to the cursor position (with a
      kind-mismatch confirm if the sniff disagrees).

Net effect: **the content finds its own home** even when you paste in the
wrong window order or forget to click the right slot.

### Safety gates

- **Suspicious content check** — empty, < 80 chars, bare URL, or pure
  alphanumeric without YAML/Markdown markers → confirm dialog.
- **SHA256 dedup** — content identical to an existing file → skip the
  write, mark the slot saved, but **don't push to undo stack** (nothing
  to undo means Mark Wrong shouldn't delete the file).
- **TX self-suppression** — when TX puts a prompt on the clipboard, RX
  ignores that very next event so it doesn't ingest its own outbound.
- **Atomic write** — `.{name}.tmp` → `os.replace()`; crash never leaves
  half-written files.

### Keyboard

| key | behavior |
|-----|----------|
| `Ctrl+→` | TX: Copy & next  ·  RX: cursor +1 |
| `Ctrl+←` | TX: previous  ·  RX: cursor −1 |
| `Ctrl+Z` | Mark Wrong (undo last save, up to 20) |
| `F2` | pause / resume clipboard polling |
| `Ctrl+D` | toggle light / dark theme (or click ☀ / ☾ in the title bar) |

### File layout produced

```
project_root/
├── state.yaml                       (you provide this)
├── prompts/
│   └── init-prompts-r1.md           (you provide this)
├── rounds/
│   └── round-001/
│       └── inbox/
│           ├── ar-r1-A-reviewer-2026-05-05.yaml
│           ├── entry-r1-A.md
│           └── ...
└── logs/
    └── controller-2026-05-05.jsonl  (controller writes this)
```

### Event log

Daily JSONL at `logs/controller-{YYYY-MM-DD}.jsonl`. Event kinds:
`startup`, `save`, `save_dedup`, `save_failed`, `undo`, `jump`,
`clip_rejected`, `clip_no_route`. Each record carries timestamp, slot
index, codename, kind, target path, content length, SHA256, sniff
result, detected codename, and the route reason. When something feels
off, grep this file first.

### Visual design

Design tokens borrowed from the Notion design system
(`design/NOTION-DESIGN.md`, sourced from
[voltagent/awesome-design-md](https://github.com/voltagent/awesome-design-md)):
pure-white canvas, warm-charcoal text, 1px hairline borders, purple primary
CTA, 2px segmented underline tabs. The dark-mode palette is hand-rolled to
mirror Notion's actual dark surface (`#191919` near-black, `#e8e6e3` warm
white, `#9081e0` lifted purple).

Windows Per-Monitor v2 DPI awareness is enabled before the first HWND so
Windows doesn't bilinearly upscale a DPI-unaware Tk app into blur. Fonts:
Segoe UI Variable / Segoe UI; mono via Cascadia Mono / Consolas.

### Known limits

- No round-switch UI — controller picks `state.yaml::current_round` once at startup.
- TX has no "auto-switch window" (OS-level work; Alt-Tab manually).
- After a long pause, switching back to RX doesn't auto-resume; press
  *▶ Resume* or F2.
- `looks_suspicious`'s 80-char floor is empirical — very short reviewer
  replies trigger a confirm dialog.

### Contributing

PRs welcome. See `AGENTS.md` for the contract:
keep diffs small, justify each change, never check in `config.json` or
secrets, keep zh_TW + en locales in sync.

---

## 中文 說明

> 這個工具最初為 [Tone-AR 平行審題流程](https://linear.app/crane-sanctuary/issue/KR-10/kr-ref-tone-ar-clipboard-controller-多-ai-平行審題工具上線-2026-05-05) 而做。本 repo 是抽出後的開源版本，原本的 hardcoded 路徑與代號-模型對應已遷移到 `config.json`。

### 啟動

```cmd
controller.cmd
```

或：

```cmd
python controller.py
```

只需要 Python 3.11+ 內建的 `tkinter`；若有 `PyYAML` 會自動使用，否則用簡易解析器讀 `state.yaml`。

### 設定

複製 `config.example.json` 為 `config.json` 後改：

- `project_root`：你的工作目錄絕對路徑
- `language`：`zh_TW` 或 `en`
- `model_labels`：每個 codename（A..R）對應的視窗顯示名
- `model_group_labels`：每個 codename 的「集團短標」（會在 grid 表頭依相鄰相同值合併成一格）
- `model_icons`（可選）：集團短標 → PNG 路徑

也可用環境變數 `CLIPBOARD_CONTROLLER_PROJECT` / `CLIPBOARD_CONTROLLER_LANG` 或 CLI `--project=...` / `--lang=...` 臨時覆蓋。

### 兩個 Tab

**TX 發送（init prompts）**

- 從 `prompts/init-prompts-r{N}.md` 讀 prompt（段落以 `## A`、`## ▶ B`、`## 代號 C` 開頭）。
- 點 **Copy 並下一個** → prompt 進剪貼簿、指針推下一個。Ctrl+V 貼到對應 AI 視窗。
- 沒有 init-prompts 檔時 TX tab 顯示提示，RX 仍可用。

**RX 接收（clipboard → file）**

- 從 `state.yaml` 自動展出全部 slot：每個 codename 兩格（YAML / Entry MD）。
- AI 視窗 Ctrl+C → app 偵測剪貼簿變動 → 路由 → 寫到 `rounds/round-{NNN}/inbox/` → 指針推到下一個未完成。

### 路由邏輯

落點不只看指針：

1. **嗅探內容類型**（YAML 或 Entry MD）— `packet_type:` / `schema_version:` 是 YAML；`## 條目` / `### 你的策略` 是 Entry。
2. **從內容自我認證 codename** — YAML 抓 `ai_codename: X`；Entry 抓 `## 條目 R{N}-X(...)`。

優先序：

1. 內容偵測到 codename = K，K 還有未存的同類型 slot → 落到那裡（**不管你目前指針在哪**）。
2. K 同類型 slot 已滿 → 試 K 的另一個 kind（避免你搞反 yaml/entry）。
3. K 兩個都滿 → 跳出對話框問是否覆寫。
4. 完全偵測不到 codename → 退回到「目前指針 + 嗅探類型」的舊路徑。

意思：**你即使忘了切視窗、忘了用 Skip，內容也會自己找到家**。

### 安全閘

- **可疑內容 sanity check**：< 80 字、純空白、純 URL、全英數無 markdown/yaml/CJK 標記 → 跳出確認。
- **Hash dedup**：要寫的內容 sha256 跟既有檔完全一樣 → 跳過寫檔，只標記 saved。
- **TX 自我抑制**：TX 把 prompt 放剪貼簿後，RX 不會把它當成 inbound packet 存檔。
- **Atomic write**：寫到 `.{name}.tmp` → `os.replace()`，crash 中斷不會留半截檔。

### 鍵盤快捷鍵

| 鍵 | 行為 |
|----|------|
| `Ctrl+→` | TX：Copy 並下一個；RX：指針 +1 |
| `Ctrl+←` | TX：上一個；RX：指針 −1 |
| `Ctrl+Z` | Mark Wrong（撤銷最近一筆） |
| `F2` | 暫停 / 恢復監聽 |
| `Ctrl+D` | 切換明亮 / 暗黑模式 |

### 落地檔名

```
ar-r{N}-{ID}-reviewer-{date}.yaml
entry-r{N}-{ID}.md
```

### 事件日誌

每天一份 JSONL：`logs/controller-{YYYY-MM-DD}.jsonl`。出問題的時候直接 grep 這份檔。

### 已知限制

- 沒有 round 切換 UI（一啟動吃 `state.yaml::current_round`）。
- TX 還沒做「批次自動切窗口」（先手動 Alt+Tab）。
- 暫停監聽期間切回 RX tab 不會自動恢復，需要按 ▶ 開始監聽 或 F2。
- `looks_suspicious` 的 80 字下限是經驗值，非常短的 reviewer 回覆會跳對話框讓你決定。

### License

MIT。詳見 [LICENSE](LICENSE)。
