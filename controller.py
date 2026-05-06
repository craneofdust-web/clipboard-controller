"""Tone-AR Clipboard Controller (v0.1).

GUI controller for the multi-AI parallel review workflow.

TX mode: walks through init prompts one at a time. Click Copy → paste into
the corresponding AI window. Manual file attachment is still on the user.

RX mode: polls the clipboard. When new text appears, sniffs whether it's a
YAML packet or an entry markdown, saves it to the canonical inbox path for
the current slot, and auto-advances. Use "Mark Wrong" to undo the last save
and re-listen for the same slot.

Schedule (round 1):
    A..R × [yaml, entry_md]  = 36 slots
    yaml  → ar-r{N}-{ID}-reviewer-{date}.yaml
    entry → entry-r{N}-{ID}.md
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import sys


def _enable_windows_dpi_awareness() -> None:
    """Declare DPI awareness before tkinter is imported or any HWND exists."""
    if sys.platform != "win32":
        return
    try:
        from ctypes import windll  # type: ignore[attr-defined]
    except ImportError:
        return
    # Per-Monitor v2 (Windows 10 1703+) — best. ctypes does not raise when
    # this API returns FALSE, so check the return value before accepting it.
    try:
        if windll.user32.SetProcessDpiAwarenessContext(-4):  # PER_MONITOR_AWARE_V2
            return
    except (AttributeError, OSError):
        pass
    # Per-Monitor v1. S_OK == 0.
    try:
        if windll.shcore.SetProcessDpiAwareness(2) == 0:
            return
    except (AttributeError, OSError):
        pass
    # System DPI Awareness (Vista+)
    try:
        windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


_enable_windows_dpi_awareness()

import tkinter as tk
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import font as tkfont
from tkinter import messagebox, ttk, scrolledtext
from typing import Callable, Optional

try:
    import yaml  # PyYAML; optional, only used to read state.yaml
except Exception:
    yaml = None


# ─────────────────────────────────────────────────────────────────────
# Config + i18n
#
# Resolution order for project_root:
#   1. --project=<path> CLI arg
#   2. CLIPBOARD_CONTROLLER_PROJECT env var
#   3. project_root field in config.json (next to controller.py)
#   4. project_root field in config.example.json (fallback)
#   5. cwd
#
# All MODEL_LABELS / MODEL_GROUP_LABELS / icon paths likewise live in config.

HERE = Path(__file__).resolve().parent
CONFIG_PATH = HERE / "config.json"
CONFIG_EXAMPLE_PATH = HERE / "config.example.json"
LOCALES_DIR = HERE / "locales"


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _load_config() -> dict:
    """Load config.json if present, else fall back to config.example.json.

    Open-source extract: config.example.json is checked into the repo,
    config.json is gitignored so each user keeps their own paths/labels."""
    if CONFIG_PATH.is_file():
        cfg = _read_json(CONFIG_PATH)
        if cfg:
            return cfg
    return _read_json(CONFIG_EXAMPLE_PATH)


def _resolve_project_root(cfg: dict) -> Path:
    # 1. CLI --project=...
    for arg in sys.argv[1:]:
        if arg.startswith("--project="):
            return Path(arg.split("=", 1)[1]).expanduser().resolve()
    # 2. env var
    env = os.environ.get("CLIPBOARD_CONTROLLER_PROJECT", "").strip()
    if env:
        return Path(env).expanduser().resolve()
    # 3. config
    cfg_root = (cfg.get("project_root") or "").strip()
    if cfg_root:
        return Path(cfg_root).expanduser().resolve()
    # 4. cwd
    return Path.cwd().resolve()


def _resolve_language(cfg: dict) -> str:
    for arg in sys.argv[1:]:
        if arg.startswith("--lang="):
            return arg.split("=", 1)[1].strip()
    env = os.environ.get("CLIPBOARD_CONTROLLER_LANG", "").strip()
    if env:
        return env
    return (cfg.get("language") or "zh_TW").strip()


def _load_locale(lang: str) -> dict:
    """Load `locales/<lang>.json`. Falls back to zh_TW if file missing."""
    primary = LOCALES_DIR / f"{lang}.json"
    if primary.is_file():
        return _read_json(primary)
    fallback = LOCALES_DIR / "zh_TW.json"
    return _read_json(fallback)


CONFIG = _load_config()
PROJECT = _resolve_project_root(CONFIG)
LANG = _resolve_language(CONFIG)
_STRINGS = _load_locale(LANG)
_FALLBACK_STRINGS = _load_locale("zh_TW") if LANG != "zh_TW" else _STRINGS


def t(key: str, **kwargs) -> str:
    """Translate `key` using current locale, falling back to zh_TW, then key.

    Missing keys return the key itself so the UI surfaces the omission instead
    of crashing. .format() failures fall back to the unformatted string.
    """
    raw = _STRINGS.get(key) or _FALLBACK_STRINGS.get(key) or key
    if not kwargs:
        return raw
    try:
        return raw.format(**kwargs)
    except (KeyError, IndexError, ValueError):
        return raw


STATE_PATH = PROJECT / "state.yaml"

# init prompt search paths — formatted with {project}, {HOME}, {N}
def _init_prompt_candidates(round_num: int) -> list[Path]:
    raw_paths = CONFIG.get("init_prompts_search_paths") or [
        "{project}/prompts/init-prompts-r{N}.md",
        "{HOME}/Downloads/init-prompts-r{N}.md",
    ]
    out: list[Path] = []
    for p in raw_paths:
        s = (
            str(p)
            .replace("{project}", str(PROJECT))
            .replace("{HOME}", str(Path.home()))
            .replace("{N}", str(round_num))
        )
        out.append(Path(s))
    return out


# ─────────────────────────────────────────────────────────────────────
# Model label maps (loaded from config; current AR-語氣 layout in
# config.example.json — A..R contiguous by model)

MODEL_LABELS: dict[str, str] = dict(CONFIG.get("model_labels") or {})
MODEL_GROUP_LABELS: dict[str, str] = {
    k: v for k, v in (CONFIG.get("model_group_labels") or {}).items()
    if not k.startswith("_")
}
MODEL_ICONS: dict[str, str] = {
    k: v for k, v in (CONFIG.get("model_icons") or {}).items()
    if not k.startswith("_")
}


# ─────────────────────────────────────────────────────────────────────
# Schedule

@dataclass
class Slot:
    codename: str
    kind: str          # "yaml" | "entry_md"
    filename: str
    target_path: Path
    saved: bool = False


@dataclass
class Schedule:
    round_num: int
    round_mode: str
    date: str
    inbox_dir: Path
    slots: list[Slot] = field(default_factory=list)
    codenames: list[str] = field(default_factory=list)


def load_state() -> dict:
    if yaml is None:
        # tiny fallback parser (we only need a few flat fields and ai_order).
        # It intentionally tracks top-level keys so unrelated top-level lists
        # such as processed_hashes never leak into ai_order.
        text = STATE_PATH.read_text(encoding="utf-8")
        out: dict = {"ai_order": [], "parallel_state": {}}
        section: Optional[str] = None
        for raw in text.splitlines():
            line = raw.rstrip()
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            is_top_key = not raw.startswith((" ", "\t", "-")) and ":" in stripped
            if is_top_key:
                key, val = stripped.split(":", 1)
                section = key
                if key == "current_round":
                    out["current_round"] = int(val.strip().strip("'\""))
                continue
            if section == "ai_order" and line.startswith("- "):
                out["ai_order"].append(line[2:].strip().strip("'\""))
            elif section == "parallel_state" and stripped.startswith("round_mode:"):
                out["parallel_state"]["round_mode"] = stripped.split(":", 1)[1].strip().strip("'\"")
        return out
    return yaml.safe_load(STATE_PATH.read_text(encoding="utf-8"))


def build_schedule(date_str: Optional[str] = None) -> Schedule:
    state = load_state()
    round_num = int(state.get("current_round", 1))
    round_mode = state.get("parallel_state", {}).get("round_mode", "strategy")
    codenames = []
    seen_codenames: set[str] = set()
    for raw in state.get("ai_order", []):
        cn = str(raw).strip().upper()
        if re.fullmatch(r"[A-R]", cn) and cn not in seen_codenames:
            codenames.append(cn)
            seen_codenames.add(cn)
    if date_str is None:
        date_str = _dt.date.today().isoformat()

    inbox = PROJECT / "rounds" / f"round-{round_num:03d}" / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)

    slots: list[Slot] = []
    for cn in codenames:
        yaml_name = f"ar-r{round_num}-{cn}-reviewer-{date_str}.yaml"
        entry_name = f"entry-r{round_num}-{cn}.md"
        slots.append(Slot(cn, "yaml", yaml_name, inbox / yaml_name))
        slots.append(Slot(cn, "entry_md", entry_name, inbox / entry_name))

    # mark already-saved slots so we resume cleanly
    for sl in slots:
        if sl.target_path.exists() and sl.target_path.stat().st_size > 0:
            sl.saved = True

    return Schedule(round_num, round_mode, date_str, inbox, slots, codenames)


def load_init_prompts(round_num: int) -> dict[str, str]:
    """Parse `prompts/init-prompts-r{N}.md` into {codename: text}.

    Format expected: sections starting with `## 代號 X` or `## X` or
    `## ▶ X` followed by the prompt body. Empty if file not found.
    """
    text: Optional[str] = None
    for p in _init_prompt_candidates(round_num):
        if p.exists():
            text = p.read_text(encoding="utf-8")
            break
    if text is None:
        return {}

    out: dict[str, str] = {}
    cur_id: Optional[str] = None
    cur_buf: list[str] = []
    head_re = re.compile(r"^#{1,3}\s*(?:▶\s*|代號\s*)?([A-R])\b", re.IGNORECASE)
    for line in text.splitlines():
        m = head_re.match(line.strip())
        if m:
            if cur_id is not None:
                out[cur_id] = "\n".join(cur_buf).strip()
            cur_id = m.group(1).upper()
            cur_buf = []
        elif cur_id is not None:
            cur_buf.append(line)
    if cur_id is not None:
        out[cur_id] = "\n".join(cur_buf).strip()
    return out


# ─────────────────────────────────────────────────────────────────────
# Content sniffing

YAML_HINTS = (
    "packet_type:",
    "schema_version:",
    "case_id:",
    "round:",
    "ar_question_bank",
    "---",
)

ENTRY_HINTS = (
    "## 條目",
    "## R",
    "### 你的策略",
    "### 你 persona",
)


def sniff_kind(text: str) -> str:
    """Return 'yaml' | 'entry_md' | 'unknown'."""
    head = text.lstrip()[:400]
    has_yaml = any(h in head for h in YAML_HINTS)
    has_entry = any(h in head for h in ENTRY_HINTS) or "## 條目" in text[:1500]
    if has_entry and not has_yaml:
        return "entry_md"
    if has_yaml and not has_entry:
        return "yaml"
    # ambiguous → make a guess by structure
    if head.startswith(("packet_type:", "schema_version:")):
        return "yaml"
    if head.startswith("##"):
        return "entry_md"
    return "unknown"


# ─────────────────────────────────────────────────────────────────────
# Codename detection — extract the A-R letter from inside the content
# itself, not the filename. Verified against round-001/inbox samples
# (Explore agent, 2026-05-05): YAML uses nested `ai_codename: X`
# under `handoff_packet.produced_by`; entry MD uses `## 條目 R{N}-X(...)`.

# Multiple patterns ranked by confidence — first hit wins.
_CODENAME_PATTERNS_YAML = [
    re.compile(r"\bai_codename\s*:\s*['\"]?([A-R])['\"]?\b"),
    re.compile(r"\bcodename\s*:\s*['\"]?([A-R])['\"]?\b"),
    re.compile(r"\breviewer_id\s*:\s*['\"]?([A-R])['\"]?\b"),
    re.compile(r"\breviewer\s*:\s*['\"]?([A-R])['\"]?\b"),
]
_CODENAME_PATTERNS_ENTRY = [
    re.compile(r"##\s*條目\s*R\d+-([A-R])\("),
    re.compile(r"##\s*條目\s*R\d+-([A-R])\b"),
    re.compile(r"##\s*R\d+-([A-R])\b"),
    re.compile(r"條目\s*R\d+-([A-R])\b"),
]


def detect_codename(text: str, kind_hint: Optional[str] = None) -> Optional[str]:
    """Pull the codename letter out of the content body.

    `kind_hint` ∈ {'yaml', 'entry_md', None} — when provided, we try
    that family of patterns first, then fall back to the other.
    Returns the letter (A-R) or None.
    """
    if not isinstance(text, str) or not text:
        return None
    head = text[:4000]  # 4 KB is plenty; ai_codename always near top of yaml

    families = []
    if kind_hint == "yaml":
        families = [_CODENAME_PATTERNS_YAML, _CODENAME_PATTERNS_ENTRY]
    elif kind_hint == "entry_md":
        families = [_CODENAME_PATTERNS_ENTRY, _CODENAME_PATTERNS_YAML]
    else:
        families = [_CODENAME_PATTERNS_YAML, _CODENAME_PATTERNS_ENTRY]

    for family in families:
        for pat in family:
            m = pat.search(head)
            if m:
                return m.group(1).upper()
    return None


# ─────────────────────────────────────────────────────────────────────
# Content sanity — block obviously-wrong clipboard content from saving

URL_ONLY_RE = re.compile(r"^\s*https?://\S+\s*$", re.IGNORECASE)
CJK_CHAR_RE = re.compile(r"[一-鿿぀-ヿ]")  # CJK + kana


def looks_suspicious(text: str) -> Optional[str]:
    """Return a human-readable reason if this clipboard content is unlikely
    to be a real packet/entry — or None if it looks plausible.
    """
    if not text or not text.strip():
        return t("suspicion.empty")
    s = text.strip()
    if len(s) < 80:
        return t("suspicion.too_short", n=len(s))
    if URL_ONLY_RE.match(s):
        return t("suspicion.url_only")
    # if no CJK AND no yaml/markdown markers, probably stray text
    if not CJK_CHAR_RE.search(s):
        if not any(marker in s for marker in ("packet_type:", "schema_version:", "ai_codename:", "## ", "---")):
            return t("suspicion.no_structure")
    return None


# ─────────────────────────────────────────────────────────────────────
# File I/O — atomic write + content hash

def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> Optional[str]:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def atomic_write_text(path: Path, text: str) -> None:
    """Write text to `path` via a temp file + os.replace, so a crash
    mid-write never leaves a half-written target. Always UTF-8 with no BOM.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    # write bytes ourselves to avoid platform newline mangling
    data = text.encode("utf-8")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        try:
            os.fsync(f.fileno())
        except OSError:
            pass  # best-effort; OneDrive FUSE may reject fsync
    os.replace(tmp, path)


# ─────────────────────────────────────────────────────────────────────
# UI


class App(tk.Tk):
    """Tk shell styled after the Notion design system.

    Tokens sourced from `design/NOTION-DESIGN.md`
    (voltagent/awesome-design-md). Mapped to tkinter approximations:
    pure-white canvas, warm-charcoal type, 1px hairlines, primary
    Notion purple CTA, segmented bottom-border tabs.
    """

    POLL_MS = 250

    # ── Palettes ──────────────────────────────────────────────
    # Notion-aligned tokens. Light is sourced from design/NOTION-DESIGN.md;
    # dark is derived to match Notion's actual dark-mode aesthetic
    # (warm off-white text on near-black canvas, lifted purple CTA).
    PALETTES: dict[str, dict[str, str]] = {
        "light": {
            # surfaces
            "CANVAS":        "#ffffff",
            "SURFACE":       "#f6f5f4",
            "SURFACE_SOFT":  "#fafaf9",
            "HAIRLINE":      "#e5e3df",
            "HAIRLINE_SOFT": "#ede9e4",
            "HAIRLINE_BOLD": "#c8c4be",
            # text
            "INK":           "#1a1a1a",
            "CHARCOAL":      "#37352f",
            "SLATE":         "#5d5b54",
            "STEEL":         "#787671",
            "STONE":         "#a4a097",
            "MUTED_T":       "#bbb8b1",
            # primary
            "PRIMARY":       "#5645d4",
            "PRIMARY_HOVER": "#4534b3",
            "PRIMARY_DEEP":  "#3a2a99",
            "ON_PRIMARY":    "#ffffff",
            # semantic
            "LINK_BLUE":     "#0075de",
            "SUCCESS":       "#1aae39",
            "WARNING":       "#dd5b00",
            "ERROR":         "#e03131",
            # brand accents used as restrained "sticky note" art marks
            "BRAND_ORANGE":   "#dd5b00",
            "BRAND_PINK":     "#ff64c8",
            "BRAND_GREEN":    "#1aae39",
            "BRAND_YELLOW":   "#f5d75e",
            # tints
            "TINT_MINT":     "#d9f3e1",
            "TINT_PEACH":    "#ffe8d4",
            "TINT_ROSE":     "#fde0ec",
            "TINT_SKY":      "#dcecfa",
            "TINT_YELLOW":   "#fef7d6",
            "TINT_YELLOW_BOLD": "#f9e79f",
            "TINT_LAVENDER": "#e6e0f5",
            "BRAND_PURPLE_DEEP": "#391c57",
            "GHOST_ACTIVE_BG": "#e6e0f5",
            "DANGER_ACTIVE_BG": "#fde7e7",
            "DANGER_PRESSED_BG": "#fbd5d5",
            # state-specific text
            "OK_FG_TEXT":    "#0f6f30",
            "CUR_FG_TEXT":   "#793400",
        },
        "dark": {
            # surfaces — Notion's dark mode uses a near-black warm-tinted
            # canvas (#191919 in production) with a slightly elevated
            # surface for cards.
            "CANVAS":        "#191919",
            "SURFACE":       "#202020",
            "SURFACE_SOFT":  "#252525",
            "HAIRLINE":      "#2f2f2f",
            "HAIRLINE_SOFT": "#272727",
            "HAIRLINE_BOLD": "#3d3d3d",
            # text — warm off-white, mirroring Notion's #e8e6e3 family
            "INK":           "#ffffff",
            "CHARCOAL":      "#e8e6e3",
            "SLATE":         "#b6b4af",
            "STEEL":         "#9b9a97",
            "STONE":         "#7d7c78",
            "MUTED_T":       "#5a5853",
            # primary — lift the purple so it doesn't disappear on dark
            "PRIMARY":       "#9081e0",
            "PRIMARY_HOVER": "#a899ed",
            "PRIMARY_DEEP":  "#7866d1",
            "ON_PRIMARY":    "#0f0f10",
            # semantic — desaturated for dark
            "LINK_BLUE":     "#5fa6ec",
            "SUCCESS":       "#62c97a",
            "WARNING":       "#f0a060",
            "ERROR":         "#f57878",
            # brand accents lifted for dark mode
            "BRAND_ORANGE":   "#f0a060",
            "BRAND_PINK":     "#ff82d4",
            "BRAND_GREEN":    "#7dd9a0",
            "BRAND_YELLOW":   "#f5d75e",
            # tints — recessed, subtle bg with brighter glyph fg
            "TINT_MINT":     "#1d3328",
            "TINT_PEACH":    "#3a2618",
            "TINT_ROSE":     "#3a2130",
            "TINT_SKY":      "#1d3042",
            "TINT_YELLOW":   "#3a3219",
            "TINT_YELLOW_BOLD": "#4a3c12",
            "TINT_LAVENDER": "#2c2440",
            "BRAND_PURPLE_DEEP": "#bcaaff",
            "GHOST_ACTIVE_BG": "#2c2440",
            "DANGER_ACTIVE_BG": "#3b2020",
            "DANGER_PRESSED_BG": "#4a2525",
            # state-specific text on dark tints
            "OK_FG_TEXT":    "#7dd9a0",
            "CUR_FG_TEXT":   "#f5b380",
        },
    }

    def _apply_palette(self, name: str) -> None:
        """Copy the named palette's keys onto self as instance attributes."""
        p = self.PALETTES[name]
        for k, v in p.items():
            setattr(self, k, v)
        self.theme = name

    # ── Theme persistence ─────────────────────────────────────
    THEME_PREF_PATH = Path(__file__).parent / ".theme.json"

    def _load_theme_pref(self) -> str:
        try:
            data = json.loads(self.THEME_PREF_PATH.read_text(encoding="utf-8"))
            theme_pref = data.get("theme")
            if theme_pref in self.PALETTES:
                return theme_pref
        except (OSError, json.JSONDecodeError):
            pass
        return "light"

    # ── Group-icon loader (PNG via tk.PhotoImage; falls back to text)
    def _load_group_icon(self, group: str) -> Optional[tk.PhotoImage]:
        """Resolve the icon for a model group from MODEL_ICONS config.

        Returns None when the group has no icon, the file does not exist,
        or Tk can't decode it. Caller falls back to the text label. Loaded
        images are cached on `self._icon_cache` so Tk doesn't garbage-
        collect them mid-render (which silently blanks the cell)."""
        if not group:
            return None
        cache: dict = getattr(self, "_icon_cache", None) or {}
        if group in cache:
            return cache[group]
        rel = MODEL_ICONS.get(group)
        if not rel:
            cache[group] = None
            self._icon_cache = cache
            return None
        path = Path(rel)
        if not path.is_absolute():
            path = HERE / path
        if not path.is_file():
            cache[group] = None
            self._icon_cache = cache
            return None
        try:
            img = tk.PhotoImage(file=str(path))
            # Subsample if image is large — keep header height tidy.
            # Target roughly 18px tall; PhotoImage doesn't expose target
            # height so we sample on width >32 as a proxy.
            if img.width() > 32:
                factor = max(1, img.width() // 22)
                img = img.subsample(factor, factor)
        except tk.TclError:
            cache[group] = None
            self._icon_cache = cache
            return None
        cache[group] = img
        self._icon_cache = cache
        return img

    def _save_theme_pref(self) -> None:
        try:
            self.THEME_PREF_PATH.write_text(
                json.dumps({"theme": self.theme}, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass

    def __init__(self) -> None:
        super().__init__()
        self._sync_tk_scaling()
        self.title("Tone-AR Clipboard Controller")
        self.geometry("1360x960")
        self.minsize(1160, 820)
        # Load and apply theme BEFORE the first widget background is set,
        # so we don't paint a flash of white on a dark-mode startup.
        self.theme = "light"  # placeholder; _apply_palette overwrites below
        self._apply_palette(self._load_theme_pref())
        self.configure(bg=self.CANVAS)

        self.schedule = build_schedule()
        self.init_prompts = load_init_prompts(self.schedule.round_num)

        # State
        self.tx_index = 0
        self.rx_index = self._first_unsaved_index()
        self.last_clip = ""
        # save_history is a stack of slot indices most-recently saved; Mark
        # Wrong pops one at a time. Capped at 20 entries to bound memory.
        self.save_history: list[int] = []
        # When TX puts something on the clipboard, we also note it here so
        # RX never tries to save our own outgoing prompt as an inbound packet.
        self.suppress_clip: set[str] = set()
        self.watching = True
        # Decision metadata for the most recent clipboard event (rendered in
        # the "decision row" above the preview).
        self.last_decision: dict = {}
        self._poll_after_id: Optional[str] = None
        self._after_ids: set[str] = set()

        # Logging — append-only JSONL per day
        self.log_dir = PROJECT / "logs"
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.log_dir / f"controller-{_dt.date.today().isoformat()}.jsonl"

        # ── Fonts. Tk on Windows is sharper with traditional hinted fonts
        # than with variable fonts, and this controller is CJK-heavy, so
        # prefer Microsoft JhengHei UI / Consolas over variable families.
        avail = set(tkfont.families())
        ui = (
            "Microsoft JhengHei UI" if "Microsoft JhengHei UI" in avail
            else "Segoe UI"
        )
        mono = "Consolas" if "Consolas" in avail else "Cascadia Mono"
        # Large type scale for long review sessions. Tk scaling is
        # synchronized before these Font objects are created, so point sizes
        # stay crisp instead of depending on Windows bitmap scaling.
        self.f_h1      = tkfont.Font(family=ui, size=24, weight="bold")
        self.f_h2      = tkfont.Font(family=ui, size=19, weight="bold")
        self.f_body    = tkfont.Font(family=ui, size=16)
        self.f_body_m  = tkfont.Font(family=ui, size=16, weight="bold")
        self.f_meta    = tkfont.Font(family=ui, size=15)
        self.f_micro   = tkfont.Font(family=ui, size=14, weight="bold")
        self.f_cell    = tkfont.Font(family=ui, size=16, weight="bold")
        self.f_mono    = tkfont.Font(family=mono, size=15)
        self.f_mono_sm = tkfont.Font(family=mono, size=14)
        self.f_icon    = tkfont.Font(family="Segoe UI Symbol", size=19)
        # Override the Tk named defaults so ttk widgets pick up the same
        # family/size and don't render in TkDefaultFont (which mismatches).
        for _name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
            try:
                tkfont.nametofont(_name).configure(family=ui, size=16)
            except tk.TclError:
                pass
        try:
            tkfont.nametofont("TkFixedFont").configure(family=mono, size=15)
        except tk.TclError:
            pass

        self._setup_style()
        self._build_ui()
        self._bind_keys()
        self._refresh()
        # Prime last_clip with whatever the clipboard already holds at
        # launch — this prevents the first poll from saving stale OS
        # clipboard content (e.g. a YAML packet copied before the app
        # opened) without any user action. We only want to react to
        # changes AFTER launch.
        try:
            current = self.clipboard_get()
            if isinstance(current, str):
                self.last_clip = current
        except tk.TclError:
            pass
        self._log_event("startup", round_num=self.schedule.round_num,
                        round_mode=self.schedule.round_mode,
                        date=self.schedule.date,
                        already_saved=sum(1 for s in self.schedule.slots if s.saved),
                        total=len(self.schedule.slots),
                        theme=self.theme)
        # Resume toast: tell the user we picked up where they left off
        already = sum(1 for s in self.schedule.slots if s.saved)
        if already > 0:
            self.status.set(t(
                "rx.resume_toast",
                already=already,
                total=len(self.schedule.slots),
                next_idx=self.rx_index + 1,
            ))
        self._poll_after_id = self.after(self.POLL_MS, self._poll_clipboard)

    # ─── keyboard shortcuts ─────────────────────────────────────────

    def _bind_keys(self) -> None:
        self.bind("<Control-Right>", lambda e: self._kbd_next())
        self.bind("<Control-Left>",  lambda e: self._kbd_prev())
        self.bind("<Control-z>",     lambda e: self._rx_mark_wrong())
        self.bind("<Control-Z>",     lambda e: self._rx_mark_wrong())
        self.bind("<F2>",            lambda e: self._toggle_watch())
        self.bind("<Control-d>",     lambda e: self._toggle_theme())
        self.bind("<Control-D>",     lambda e: self._toggle_theme())

    def _sync_tk_scaling(self) -> None:
        """Synchronize Tk's point-to-pixel scale before Font creation."""
        try:
            scale = self.winfo_fpixels("1i") / 72.0
            self.tk.call("tk", "scaling", scale)
        except tk.TclError:
            pass

    def _schedule_after(self, delay_ms: int, callback: Callable[[], None]) -> Optional[str]:
        """Schedule a short UI callback and track it for clean teardown."""
        after_id: Optional[str] = None

        def run() -> None:
            if after_id is not None:
                self._after_ids.discard(after_id)
            try:
                callback()
            except tk.TclError:
                pass

        try:
            after_id = self.after(delay_ms, run)
            self._after_ids.add(after_id)
            return after_id
        except tk.TclError:
            return None

    def _cancel_transient_afters(self) -> None:
        """Cancel non-poll UI callbacks, typically before rebuild/destroy."""
        for after_id in list(getattr(self, "_after_ids", set())):
            try:
                self.after_cancel(after_id)
            except tk.TclError:
                pass
            self._after_ids.discard(after_id)

    # ─── theme toggle ───────────────────────────────────────────────

    def _toggle_theme(self) -> None:
        """Swap palette and rebuild the UI tree.

        Strategy: blow away every widget under root, re-apply ttk style,
        re-build header/tabs/content. All app state lives on `self.*`
        (rx_index, save_history, last_decision, etc.) so it survives a
        rebuild trivially. The currently-selected tab is also preserved.
        """
        # Remember tab choice so we restore it after rebuild
        cur_tab = getattr(self, "_current_tab", "")
        if not cur_tab:
            cur_tab = "rx" if any(s.saved for s in self.schedule.slots) else "tx"
        new = "dark" if self.theme == "light" else "light"
        self._apply_palette(new)
        self.configure(bg=self.CANVAS)
        self._cancel_transient_afters()
        for w in self.winfo_children():
            w.destroy()
        self._setup_style()
        self._build_ui()
        # restore tab
        if cur_tab in ("tx", "rx"):
            # _build_ui already selected one tab; force-switch only if different
            if self._current_tab != cur_tab:
                self._select_tab(cur_tab)
        # repaint dynamic content (decision row, status dot, slot grid)
        if self.last_decision:
            d = self.last_decision
            target = None
            if d.get("target"):
                # reconstruct Slot reference from "X/kind" string
                cn, kind = d["target"].split("/", 1)
                idx = self._find_slot_for_codename(cn, kind)
                if idx is not None:
                    target = self.schedule.slots[idx]
            self._set_decision(
                routed=d.get("routed", False),
                sniff=d.get("sniff"),
                detected=d.get("detected"),
                target=target,
                reason=d.get("reason", ""),
            )
        if self.last_clip:
            self._update_preview(self.last_clip)
        self._save_theme_pref()
        self._refresh()
        self.status.set(t("status.theme_switched", theme=self.theme))
        self._log_event("theme_toggle", theme=self.theme)

    def _kbd_next(self) -> None:
        if getattr(self, "_current_tab", "tx") == "tx":
            self._tx_copy_next()
        else:
            self._rx_goto(self.rx_index + 1)

    def _kbd_prev(self) -> None:
        if getattr(self, "_current_tab", "tx") == "tx":
            self._tx_prev()
        else:
            self._rx_prev()

    # ─── logging ────────────────────────────────────────────────────

    def _log_event(self, event: str, **fields) -> None:
        """Append one JSON line to the daily log. Best-effort; never raises."""
        try:
            rec = {"ts": _dt.datetime.now().isoformat(timespec="seconds"),
                   "event": event, **fields}
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass

    # ─── style ──────────────────────────────────────────────────────

    def _setup_style(self) -> None:
        """Apply the Notion design tokens to ttk widgets."""
        s = ttk.Style(self)
        try:
            s.theme_use("clam")  # only theme that honors our overrides on Windows
        except tk.TclError:
            pass

        # Base
        s.configure(".", background=self.CANVAS, foreground=self.CHARCOAL, font=self.f_body)
        s.configure("TFrame", background=self.CANVAS)
        s.configure("Surface.TFrame", background=self.SURFACE)
        s.configure("TLabel", background=self.CANVAS, foreground=self.CHARCOAL)

        # Notebook — Notion segmented-tab style: no background, 2px
        # bottom border on the active tab, charcoal text on active and
        # steel text on inactive.
        s.configure("TNotebook", background=self.CANVAS, borderwidth=0, tabmargins=(0, 4, 0, 0))
        s.configure(
            "TNotebook.Tab",
            background=self.CANVAS,
            foreground=self.STEEL,
            padding=(22, 14),
            font=self.f_body_m,
            borderwidth=0,
            focuscolor=self.CANVAS,
        )
        s.map(
            "TNotebook.Tab",
            background=[("selected", self.CANVAS), ("active", self.CANVAS)],
            foreground=[("selected", self.CHARCOAL), ("active", self.CHARCOAL)],
            expand=[("selected", (0, 0, 0, 0))],
        )
        # Try to render a 2px bottom underline on active by manipulating the
        # tab layout. This is best-effort; if Tcl rejects it we still get a
        # clean text-color-only difference.
        try:
            s.layout(
                "TNotebook.Tab",
                [
                    ("Notebook.tab", {
                        "sticky": "nswe",
                        "children": [
                            ("Notebook.padding", {
                                "side": "top",
                                "sticky": "nswe",
                                "children": [
                                    ("Notebook.label", {"side": "top", "sticky": ""}),
                                ],
                            }),
                        ],
                    }),
                ],
            )
        except tk.TclError:
            pass

        # Buttons — Notion button-secondary by default (transparent bg,
        # ink text, 1px hairline-strong border, rounded md=8px [tk fakes
        # corners flat — close enough]).
        s.configure(
            "TButton",
            background=self.CANVAS,
            foreground=self.CHARCOAL,
            bordercolor=self.HAIRLINE_BOLD,
            lightcolor=self.HAIRLINE_BOLD,
            darkcolor=self.HAIRLINE_BOLD,
            padding=(16, 10),
            borderwidth=1,
            relief="solid",
            font=self.f_body_m,
            focusthickness=0,
        )
        s.map(
            "TButton",
            background=[("active", self.SURFACE), ("pressed", self.HAIRLINE_SOFT)],
            bordercolor=[("active", self.STEEL)],
        )

        # Primary CTA — signature Notion purple
        s.configure(
            "Primary.TButton",
            background=self.PRIMARY,
            foreground=self.ON_PRIMARY,
            bordercolor=self.PRIMARY,
            lightcolor=self.PRIMARY,
            darkcolor=self.PRIMARY,
            padding=(18, 10),
            borderwidth=1,
        )
        s.map(
            "Primary.TButton",
            background=[("active", self.PRIMARY_HOVER), ("pressed", self.PRIMARY_DEEP)],
            bordercolor=[("active", self.PRIMARY_HOVER)],
            foreground=[("active", self.ON_PRIMARY)],
        )

        # Ghost — for low-emphasis (Prev / Skip / etc).
        # Hover uses the lavender tint so the affordance is clearly
        # visible on both light & dark themes (SURFACE alone is too
        # subtle on dark since it's only one shade above CANVAS).
        s.configure(
            "Ghost.TButton",
            background=self.CANVAS,
            foreground=self.SLATE,
            bordercolor=self.CANVAS,
            lightcolor=self.CANVAS,
            darkcolor=self.CANVAS,
            padding=(14, 9),
            borderwidth=0,
            relief="flat",
        )
        s.map(
            "Ghost.TButton",
            background=[("active", self.GHOST_ACTIVE_BG), ("pressed", self.HAIRLINE_SOFT)],
            foreground=[("active", self.PRIMARY)],
        )

        # Danger — for Mark Wrong
        s.configure(
            "Danger.TButton",
            background=self.CANVAS,
            foreground=self.ERROR,
            bordercolor=self.HAIRLINE_BOLD,
            lightcolor=self.HAIRLINE_BOLD,
            darkcolor=self.HAIRLINE_BOLD,
            padding=(16, 10),
            borderwidth=1,
            relief="solid",
        )
        s.map(
            "Danger.TButton",
            background=[("active", self.DANGER_ACTIVE_BG), ("pressed", self.DANGER_PRESSED_BG)],
            bordercolor=[("active", self.ERROR)],
        )

    # ─── helpers ────────────────────────────────────────────────────

    def _first_unsaved_index(self) -> int:
        for i, sl in enumerate(self.schedule.slots):
            if not sl.saved:
                return i
        return len(self.schedule.slots) - 1

    def _slot(self, i: int) -> Optional[Slot]:
        if 0 <= i < len(self.schedule.slots):
            return self.schedule.slots[i]
        return None

    @property
    def cur_slot(self) -> Optional[Slot]:
        return self._slot(self.rx_index)

    def _tx_codenames(self) -> list[str]:
        return [c for c in self.schedule.codenames if c in self.init_prompts] or self.schedule.codenames

    @property
    def cur_tx_codename(self) -> Optional[str]:
        cns = self._tx_codenames()
        if 0 <= self.tx_index < len(cns):
            return cns[self.tx_index]
        return None

    # ─── ui build ───────────────────────────────────────────────────

    # ─── primitives ─────────────────────────────────────────────────

    def _make_card(
        self,
        parent: tk.Misc,
        padding: int = 24,
        accent: Optional[str] = None,
    ) -> tk.Frame:
        """Notion card: canvas bg with a true 1px hairline border via
        ``highlightthickness=1`` (DPI-scales correctly, unlike a bg-trick).

        ``accent`` (optional): hex color for a 4px left-edge stripe — used
        by the decision row to indicate routed/not.
        ``padding`` defaults to `xl` (24px), per `card-base` token.
        """
        outer = tk.Frame(
            parent,
            bg=self.CANVAS,
            highlightthickness=1,
            highlightbackground=self.HAIRLINE,
            bd=0,
        )
        if accent:
            stripe = tk.Frame(outer, bg=accent, width=4)
            stripe.pack(side="left", fill="y")
        pad = tk.Frame(outer, bg=self.CANVAS)
        pad.pack(side="left", fill="both", expand=True, padx=padding, pady=padding)
        outer._content = pad  # type: ignore[attr-defined]
        return outer

    @staticmethod
    def _content(card: tk.Frame) -> tk.Frame:
        return card._content  # type: ignore[attr-defined]

    def _section_label(self, parent: tk.Misc, text: str, *, bg: Optional[str] = None) -> tk.Label:
        """Notion's signature micro-uppercase section label."""
        return tk.Label(
            parent,
            text=text.upper(),
            font=self.f_micro,
            bg=bg or self.CANVAS,
            fg=self.STEEL,
        )

    def _hairline(self, parent: tk.Misc, *, bg: Optional[str] = None) -> tk.Frame:
        """A 1px horizontal divider line."""
        return tk.Frame(parent, bg=self.HAIRLINE, height=1)

    def _brand_mark(self, parent: tk.Misc) -> tk.Frame:
        """Small Notion-like sticky-note mark for the title strip."""
        mark = tk.Frame(parent, bg=self.CANVAS)
        colors = (self.PRIMARY, self.BRAND_YELLOW, self.BRAND_PINK, self.BRAND_GREEN)
        for idx, color in enumerate(colors):
            note = tk.Frame(mark, bg=color, width=8, height=8)
            note.grid(
                row=idx // 2,
                column=idx % 2,
                padx=(0, 3 if idx % 2 == 0 else 0),
                pady=(0, 3 if idx < 2 else 0),
            )
        return mark

    def _bind_cell_hover(self, cell: tk.Label, idx: int) -> None:
        """Add a precise hover target for slot-grid cells."""
        def on_enter(_):
            try:
                slot = self.schedule.slots[idx]
                bg = self.TINT_LAVENDER if not slot.saved and idx != self.rx_index else cell.cget("bg")
                cell.configure(bg=bg, highlightbackground=self.PRIMARY)
            except tk.TclError:
                pass

        def on_leave(_):
            self._refresh()

        cell.bind("<Enter>", on_enter, add="+")
        cell.bind("<Leave>", on_leave, add="+")

    # ─── tooltip ───────────────────────────────────────────────────

    def _attach_tooltip(self, widget: tk.Misc, text: str) -> None:
        """Lightweight hover-tooltip. Appears 600ms after Enter, gone on Leave."""
        state = {"after_id": None, "win": None}

        def show():
            state["after_id"] = None
            try:
                x = widget.winfo_rootx() + 10
                y = widget.winfo_rooty() + widget.winfo_height() + 6
            except tk.TclError:
                return
            top = tk.Toplevel(widget)
            top.wm_overrideredirect(True)
            top.attributes("-topmost", True)
            top.geometry(f"+{x}+{y}")
            tk.Label(
                top, text=text, font=self.f_meta,
                bg=self.CHARCOAL, fg=self.CANVAS,
                padx=10, pady=6,
                bd=0,
            ).pack()
            state["win"] = top

        def on_enter(_):
            on_leave(_)  # cancel any pending
            state["after_id"] = widget.after(600, show)

        def on_leave(_):
            if state["after_id"] is not None:
                try:
                    widget.after_cancel(state["after_id"])
                except tk.TclError:
                    pass
                state["after_id"] = None
            if state["win"] is not None:
                try:
                    state["win"].destroy()
                except tk.TclError:
                    pass
                state["win"] = None

        widget.bind("<Enter>", on_enter, add="+")
        widget.bind("<Leave>", on_leave, add="+")
        widget.bind("<Button-1>", on_leave, add="+")

    # ─── ui build ───────────────────────────────────────────────────

    def _build_ui(self) -> None:
        # ─── Title strip (white, no dark band — Notion stays light) ──
        title_bar = tk.Frame(self, bg=self.CANVAS)
        title_bar.pack(fill="x", side="top", padx=32, pady=(24, 0))

        title_left = tk.Frame(title_bar, bg=self.CANVAS)
        title_left.pack(side="left")
        # Title row: 8px purple brand dot + name
        title_row = tk.Frame(title_left, bg=self.CANVAS)
        title_row.pack(anchor="w")
        self._brand_mark(title_row).pack(side="left", anchor="center", pady=(2, 0))
        tk.Label(
            title_row,
            text="Tone-AR Controller",
            font=self.f_h1,
            bg=self.CANVAS,
            fg=self.CHARCOAL,
            anchor="w",
        ).pack(side="left", padx=(10, 0))
        tk.Label(
            title_left,
            text=f"Round {self.schedule.round_num}  ·  {self.schedule.round_mode}  ·  {self.schedule.date}",
            font=self.f_meta,
            bg=self.CANVAS,
            fg=self.STEEL,
            anchor="w",
        ).pack(anchor="w", pady=(4, 0))

        # ── Right-side cluster: theme toggle + progress pill ────────
        right_cluster = tk.Frame(title_bar, bg=self.CANVAS)
        right_cluster.pack(side="right", anchor="ne", pady=(6, 0))

        # Theme toggle button (sun ☀ for light → click switches to dark;
        # moon ☾ for dark → click switches to light). Built as tk.Label
        # to avoid ttk theme inheritance quirks.
        toggle_label = "☾" if self.theme == "light" else "☀"
        toggle_tip = (t("theme.tooltip.to_dark") if self.theme == "light"
                      else t("theme.tooltip.to_light"))
        self.btn_theme = tk.Label(
            right_cluster,
            text=toggle_label,
            font=self.f_icon,
            bg=self.CANVAS,
            fg=self.SLATE,
            padx=12, pady=6,
            cursor="hand2",
            highlightthickness=1,
            highlightbackground=self.HAIRLINE,
        )
        self.btn_theme.pack(side="left", padx=(0, 10))
        self.btn_theme.bind("<Button-1>", lambda e: self._toggle_theme())
        self.btn_theme.bind(
            "<Enter>",
            lambda e: self.btn_theme.configure(
                bg=self.SURFACE, fg=self.CHARCOAL,
                highlightbackground=self.HAIRLINE_BOLD,
            ),
        )
        self.btn_theme.bind(
            "<Leave>",
            lambda e: self.btn_theme.configure(
                bg=self.CANVAS, fg=self.SLATE,
                highlightbackground=self.HAIRLINE,
            ),
        )
        self._attach_tooltip(self.btn_theme, toggle_tip)

        # Progress pill (lavender)
        prog_pill = tk.Frame(
            right_cluster,
            bg=self.TINT_LAVENDER,
            highlightthickness=1,
            highlightbackground=self.HAIRLINE,
        )
        prog_pill.pack(side="left")
        self.lbl_progress = tk.Label(
            prog_pill,
            text="",
            font=self.f_body_m,
            bg=self.TINT_LAVENDER,
            fg=self.BRAND_PURPLE_DEEP,
            padx=16,
            pady=7,
        )
        self.lbl_progress.pack()

        # Hairline divider under title
        tk.Frame(self, bg=self.HAIRLINE, height=1).pack(fill="x", padx=32, pady=(20, 0))

        # ─── Status bar (declared early; bottom of window) ──────────
        self.status = tk.StringVar(value=t("status.ready"))
        sb_outer = tk.Frame(self, bg=self.CANVAS)
        sb_outer.pack(fill="x", side="bottom")
        tk.Frame(sb_outer, bg=self.HAIRLINE, height=1).pack(fill="x", padx=32)
        sb = tk.Frame(sb_outer, bg=self.CANVAS, height=48)
        sb.pack(fill="x", padx=32)
        sb.pack_propagate(False)
        # tiny status dot
        self.status_dot = tk.Label(sb, text="●", font=self.f_meta, bg=self.CANVAS, fg=self.SUCCESS)
        self.status_dot.pack(side="left", pady=10, padx=(0, 6))
        tk.Label(
            sb,
            textvariable=self.status,
            font=self.f_meta,
            bg=self.CANVAS,
            fg=self.SLATE,
            anchor="w",
        ).pack(side="left", fill="both", expand=True, pady=10)

        # ─── Custom segmented tabs (Notion 2px-underline) ────────────
        # We avoid ttk.Notebook because its tab strip styling is rigid
        # and never quite matches Notion's signature look. Two tk.Label
        # tabs + a 2px underline frame per tab; baseline hairline runs
        # under the whole row.
        nb_outer = tk.Frame(self, bg=self.CANVAS)
        nb_outer.pack(fill="both", expand=True, padx=32, pady=(16, 0))

        tab_strip = tk.Frame(nb_outer, bg=self.CANVAS)
        tab_strip.pack(fill="x")
        # baseline hairline under the entire tab row
        tk.Frame(tab_strip, bg=self.HAIRLINE, height=1).pack(side="bottom", fill="x")

        self._tab_labels: dict[str, tk.Label] = {}
        self._tab_indicators: dict[str, tk.Frame] = {}
        for key, label in (("tx", t("tab.tx")), ("rx", t("tab.rx"))):
            holder = tk.Frame(tab_strip, bg=self.CANVAS)
            holder.pack(side="left")
            lbl = tk.Label(
                holder, text=label, font=self.f_body_m,
                bg=self.CANVAS, fg=self.STEEL,
                padx=22, pady=14, cursor="hand2",
            )
            lbl.pack(side="top")
            ind = tk.Frame(holder, bg=self.CANVAS, height=2)  # invisible until active
            ind.pack(side="top", fill="x")
            lbl.bind("<Button-1>", lambda e, k=key: self._select_tab(k))
            lbl.bind("<Enter>",
                     lambda e, k=key: self._tab_labels[k].configure(bg=self.SURFACE, fg=self.CHARCOAL)
                     if self._current_tab != k else None)
            lbl.bind("<Leave>",
                     lambda e, k=key: self._tab_labels[k].configure(bg=self.CANVAS, fg=self.STEEL)
                     if self._current_tab != k else None)
            self._tab_labels[key] = lbl
            self._tab_indicators[key] = ind

        # Tab content area — both frames live here; only one is packed
        content_root = tk.Frame(nb_outer, bg=self.CANVAS)
        content_root.pack(fill="both", expand=True)

        self.tab_tx = tk.Frame(content_root, bg=self.CANVAS)
        self.tab_rx = tk.Frame(content_root, bg=self.CANVAS)
        self._tab_frames: dict[str, tk.Frame] = {"tx": self.tab_tx, "rx": self.tab_rx}

        self._build_tx(self.tab_tx)
        self._build_rx(self.tab_rx)

        # Pick initial tab — RX if some slots already saved, else TX
        any_saved = any(sl.saved for sl in self.schedule.slots)
        initial_tab = "rx" if any_saved else "tx"
        self._current_tab = ""  # forces _select_tab to actually do work
        self._select_tab(initial_tab)

    def _select_tab(self, key: str) -> None:
        if key == self._current_tab:
            return
        # Update label colors + 2px underline
        for k, lbl in self._tab_labels.items():
            if k == key:
                lbl.configure(bg=self.CANVAS, fg=self.CHARCOAL)
                self._tab_indicators[k].configure(bg=self.CHARCOAL)
            else:
                lbl.configure(bg=self.CANVAS, fg=self.STEEL)
                self._tab_indicators[k].configure(bg=self.CANVAS)
        # Swap content frames
        if self._current_tab and self._current_tab in self._tab_frames:
            self._tab_frames[self._current_tab].pack_forget()
        self._tab_frames[key].pack(fill="both", expand=True)
        self._current_tab = key
        self._refresh()

    def _build_tx(self, parent: tk.Frame) -> None:
        outer = tk.Frame(parent, bg=self.CANVAS)
        outer.pack(fill="both", expand=True, padx=2, pady=20)

        # ── Target card ─────────────────────────────────────────────
        card = self._make_card(outer, padding=26, accent=self.PRIMARY)
        card.pack(fill="x")
        c = self._content(card)
        self._section_label(c, "Current target").pack(anchor="w")
        self.tx_target = tk.Label(
            c, text="", font=self.f_h1, bg=self.CANVAS, fg=self.CHARCOAL, anchor="w"
        )
        self.tx_target.pack(anchor="w", pady=(8, 0))
        self.tx_sub = tk.Label(
            c, text="", font=self.f_body, bg=self.CANVAS, fg=self.SLATE,
            anchor="w", justify="left",
        )
        self.tx_sub.pack(anchor="w", pady=(8, 0))

        # ── Prompt preview card ─────────────────────────────────────
        pcard = self._make_card(outer, padding=22, accent=self.LINK_BLUE)
        pcard.pack(fill="both", expand=True, pady=(16, 0))
        pc = self._content(pcard)
        self._section_label(pc, "Prompt content").pack(anchor="w")
        text_wrap = tk.Frame(pc, bg=self.HAIRLINE)
        text_wrap.pack(fill="both", expand=True, pady=(10, 0))
        self.tx_text = scrolledtext.ScrolledText(
            text_wrap, font=self.f_mono, wrap="word", height=13,
            bg=self.SURFACE_SOFT, fg=self.CHARCOAL,
            relief="flat", borderwidth=0,
            padx=16, pady=14,
            insertbackground=self.CHARCOAL,
        )
        self.tx_text.pack(fill="both", expand=True, padx=1, pady=1)
        self.tx_text.configure(state="disabled")

        # ── Buttons ─────────────────────────────────────────────────
        btns = tk.Frame(outer, bg=self.CANVAS)
        btns.pack(fill="x", pady=(20, 0))
        ttk.Button(btns, text=t("tx.btn.prev"), style="Ghost.TButton", command=self._tx_prev).pack(side="left")
        self.btn_copy = ttk.Button(
            btns, text=t("tx.btn.copy_next"), style="Primary.TButton", command=self._tx_copy_next,
        )
        self.btn_copy.pack(side="left", padx=12)
        ttk.Button(btns, text=t("tx.btn.copy_only"), style="Ghost.TButton", command=self._tx_copy_only).pack(side="left")
        ttk.Button(btns, text=t("tx.btn.go_first"), style="Ghost.TButton", command=lambda: self._tx_goto(0)).pack(side="right")

    def _build_rx(self, parent: tk.Frame) -> None:
        outer = tk.Frame(parent, bg=self.CANVAS)
        outer.pack(fill="both", expand=True, padx=2, pady=20)

        # ── Target card ─────────────────────────────────────────────
        card = self._make_card(outer, padding=26, accent=self.PRIMARY)
        card.pack(fill="x")
        c = self._content(card)
        self._section_label(c, "Current slot").pack(anchor="w")
        self.rx_target = tk.Label(
            c, text="", font=self.f_h1, bg=self.CANVAS, fg=self.CHARCOAL, anchor="w"
        )
        self.rx_target.pack(anchor="w", pady=(8, 0))
        self.rx_sub = tk.Label(
            c, text="", font=self.f_body, bg=self.CANVAS, fg=self.SLATE, anchor="w",
        )
        self.rx_sub.pack(anchor="w", pady=(8, 0))
        self.rx_path = tk.Label(
            c, text="", font=self.f_mono_sm, bg=self.CANVAS, fg=self.LINK_BLUE,
            anchor="w", justify="left", wraplength=1080,
        )
        self.rx_path.pack(anchor="w", pady=(6, 0))

        # ── Slot grid card ──────────────────────────────────────────
        gcard = self._make_card(outer, padding=22, accent=self.TINT_YELLOW_BOLD)
        gcard.pack(fill="x", pady=(16, 0))
        gc = self._content(gcard)

        head = tk.Frame(gc, bg=self.CANVAS)
        head.pack(fill="x")
        self._section_label(head, t("rx.section.slot_progress")).pack(side="left")
        self.lbl_grid_summary = tk.Label(
            head, text="", font=self.f_meta, bg=self.CANVAS, fg=self.STEEL,
        )
        self.lbl_grid_summary.pack(side="right")

        # Sit the actual grid on a soft surface tile so cells read crisp
        tile = tk.Frame(
            gc,
            bg=self.SURFACE,
            highlightthickness=1,
            highlightbackground=self.HAIRLINE_SOFT,
        )
        tile.pack(fill="x", pady=(12, 0))
        gridf = tk.Frame(tile, bg=self.SURFACE)
        gridf.pack(padx=14, pady=14)

        # row 0: model group headers — adjacent same-model codenames span
        # one cell. If a PNG icon is configured for the group it renders
        # in-place; otherwise the text label is used. Icons are kept on
        # `self._icon_cache` to survive Tk's image GC.
        tk.Label(gridf, text="", bg=self.SURFACE, width=4).grid(row=0, column=0)
        codenames_list = self.schedule.codenames
        col_pos = 1
        idx_g = 0
        while idx_g < len(codenames_list):
            cn0 = codenames_list[idx_g]
            group = MODEL_GROUP_LABELS.get(cn0, "")
            jdx = idx_g + 1
            while (
                jdx < len(codenames_list)
                and MODEL_GROUP_LABELS.get(codenames_list[jdx], "") == group
            ):
                jdx += 1
            span = jdx - idx_g
            icon_img = self._load_group_icon(group)
            header_kwargs: dict = dict(
                bg=self.SURFACE, fg=self.STEEL,
            )
            if icon_img is not None:
                header_kwargs["image"] = icon_img
                header_kwargs["compound"] = "top"
                header_kwargs["text"] = group
                header_kwargs["font"] = self.f_micro
            else:
                header_kwargs["text"] = group
                header_kwargs["font"] = self.f_micro
            tk.Label(gridf, **header_kwargs).grid(
                row=0, column=col_pos, columnspan=span,
                padx=2, pady=(0, 2), sticky="ew",
            )
            col_pos += span
            idx_g = jdx

        # row 1: codename letter headers (H is Sonnet — coloured slightly differently)
        for col, cn in enumerate(codenames_list, start=1):
            fg = self.PRIMARY if cn == "H" else self.SLATE
            tk.Label(
                gridf, text=cn, font=self.f_cell, bg=self.SURFACE, fg=fg, width=3,
            ).grid(row=1, column=col, padx=2, pady=(0, 8))

        # rows 2-3: YAML / ENTRY row labels
        for row, label in ((2, "YAML"), (3, "ENTRY")):
            tk.Label(
                gridf, text=label, font=self.f_micro, bg=self.SURFACE, fg=self.STEEL,
                anchor="e",
            ).grid(row=row, column=0, sticky="e", padx=(0, 12))

        self.rx_cells: dict[int, tk.Label] = {}
        for i, sl in enumerate(self.schedule.slots):
            cn_idx = codenames_list.index(sl.codename) + 1
            row = 2 if sl.kind == "yaml" else 3
            cell = tk.Label(
                gridf, text="·", font=self.f_cell,
                bg=self.CANVAS, fg=self.STONE,
                width=3, height=1, bd=0, relief="flat",
                padx=3, pady=5,
                highlightthickness=1,
                highlightbackground=self.HAIRLINE,
                cursor="hand2",
            )
            cell.grid(row=row, column=cn_idx, padx=3, pady=3)
            cell.bind("<Button-1>", lambda e, idx=i: self._rx_jump_to(idx))
            self._bind_cell_hover(cell, i)
            self.rx_cells[i] = cell

        # Hint
        tk.Label(
            gc, text=t("rx.grid_legend"),
            font=self.f_meta, bg=self.CANVAS, fg=self.STONE, anchor="w",
        ).pack(anchor="w", pady=(10, 0))

        # ── Decision row (last clipboard event explanation) ─────────
        # The card's left-edge accent stripe color updates via _set_decision.
        # Initial neutral uses STEEL (visible on both light & dark).
        self.dcard = self._make_card(outer, padding=14, accent=self.STEEL)
        self.dcard.pack(fill="x", pady=(16, 0))
        # remember the stripe so we can re-color it
        self.dcard_stripe = self.dcard.winfo_children()[0]
        dc = self._content(self.dcard)
        self._section_label(dc, "Last clipboard decision").pack(anchor="w")
        self.lbl_decision_head = tk.Label(
            dc, text=t("rx.no_clip_event"),
            font=self.f_body_m, bg=self.CANVAS, fg=self.STEEL, anchor="w",
        )
        self.lbl_decision_head.pack(anchor="w", pady=(8, 0))
        self.lbl_decision_body = tk.Label(
            dc, text="", font=self.f_meta, bg=self.CANVAS, fg=self.SLATE, anchor="w",
            justify="left", wraplength=1080,
        )
        self.lbl_decision_body.pack(anchor="w", pady=(4, 0))

        # ── Clipboard preview card ──────────────────────────────────
        pcard = self._make_card(outer, padding=22, accent=self.LINK_BLUE)
        pcard.pack(fill="both", expand=True, pady=(16, 0))
        pc = self._content(pcard)
        self._section_label(pc, t("rx.section.clipboard_preview")).pack(anchor="w")
        text_wrap = tk.Frame(pc, bg=self.HAIRLINE)
        text_wrap.pack(fill="both", expand=True, pady=(10, 0))
        self.rx_text = scrolledtext.ScrolledText(
            text_wrap, font=self.f_mono, wrap="word", height=10,
            bg=self.SURFACE_SOFT, fg=self.CHARCOAL,
            relief="flat", borderwidth=0,
            padx=16, pady=14,
            insertbackground=self.CHARCOAL,
        )
        self.rx_text.pack(fill="both", expand=True, padx=1, pady=1)
        self.rx_text.configure(state="disabled")

        # ── Buttons ─────────────────────────────────────────────────
        btns = tk.Frame(outer, bg=self.CANVAS)
        btns.pack(fill="x", pady=(20, 0))
        ttk.Button(btns, text=t("rx.btn.prev"), style="Ghost.TButton", command=self._rx_prev).pack(side="left")
        ttk.Button(btns, text=t("rx.btn.skip"), style="Ghost.TButton", command=self._rx_skip).pack(side="left", padx=12)
        self.btn_undo = ttk.Button(
            btns, text=t("rx.btn.mark_wrong"), style="Danger.TButton", command=self._rx_mark_wrong,
        )
        self.btn_undo.pack(side="left")
        # Hint: keyboard shortcuts
        tk.Label(
            btns, text=t("rx.shortcuts_hint"),
            font=self.f_meta, bg=self.CANVAS, fg=self.STONE,
        ).pack(side="left", padx=16)
        self.btn_watch = ttk.Button(
            btns,
            text=t("rx.btn.pause") if self.watching else t("rx.btn.start"),
            style="Ghost.TButton" if self.watching else "Primary.TButton",
            command=self._toggle_watch,
        )
        self.btn_watch.pack(side="right")

    # ─── refresh / state display ────────────────────────────────────

    def _refresh(self) -> None:
        # Header progress (lavender pill)
        done = sum(1 for sl in self.schedule.slots if sl.saved)
        total = len(self.schedule.slots)
        full_codenames = sum(
            1 for cn in self.schedule.codenames
            if all(sl.saved for sl in self.schedule.slots if sl.codename == cn)
        )
        self.lbl_progress.configure(
            text=t("rx.progress",
                   done=done, total=total,
                   full=full_codenames,
                   total_codenames=len(self.schedule.codenames))
        )
        # status dot tracks watching state
        if hasattr(self, "status_dot"):
            self.status_dot.configure(fg=self.SUCCESS if self.watching else self.WARNING)
        # grid summary (above the slot tile)
        if hasattr(self, "lbl_grid_summary"):
            self.lbl_grid_summary.configure(text=f"{done} / {total}")
        # Mark Wrong button enabled only when undo stack non-empty
        if hasattr(self, "btn_undo"):
            base_label = t("rx.btn.mark_wrong")
            self.btn_undo.configure(
                state=("normal" if self.save_history else "disabled"),
                text=(f"{base_label} ({len(self.save_history)})"
                      if self.save_history else base_label),
            )

        # TX
        cn = self.cur_tx_codename
        cns = self._tx_codenames()
        if cn:
            self.tx_target.configure(text=f"▶ {cn}  ({MODEL_LABELS.get(cn, '?')})")
            sub = t("tx.progress",
                    cur=self.tx_index + 1, total=len(cns),
                    N=self.schedule.round_num)
            if not self.init_prompts:
                sub = sub + t("tx.no_init_prompts")
            self.tx_sub.configure(text=sub)
            body = self.init_prompts.get(cn, t("tx.no_codename_for_prompt"))
            self.tx_text.configure(state="normal")
            self.tx_text.delete("1.0", "end")
            self.tx_text.insert("1.0", body)
            self.tx_text.configure(state="disabled")
        else:
            self.tx_target.configure(text=t("tx.no_target"))
            self.tx_sub.configure(text="")

        # RX
        sl = self.cur_slot
        if sl:
            kind_ch = "YAML" if sl.kind == "yaml" else "Entry MD"
            self.rx_target.configure(
                text=f"▶ {sl.codename}  ({MODEL_LABELS.get(sl.codename, '?')})  ·  {kind_ch}"
            )
            state_label = t("rx.state.received") if sl.saved else t("rx.state.waiting")
            self.rx_sub.configure(
                text=t("rx.slot_status",
                       cur=self.rx_index + 1, total=total, state=state_label)
            )
            self.rx_path.configure(text=f"→ {sl.target_path}")
        # color slot grid — keep a visible 1px border in every state so
        # the grid reads as a coherent matrix, not floating chips.
        for i, cell in self.rx_cells.items():
            slot = self.schedule.slots[i]
            if slot.saved:
                cell.configure(
                    text="✓", bg=self.TINT_MINT, fg=self.OK_FG_TEXT,
                    highlightbackground=self.SUCCESS,
                )
            elif i == self.rx_index:
                cell.configure(
                    text="▶", bg=self.TINT_PEACH, fg=self.CUR_FG_TEXT,
                    highlightbackground=self.WARNING,
                )
            else:
                cell.configure(
                    text="·", bg=self.CANVAS, fg=self.STONE,
                    highlightbackground=self.HAIRLINE,
                )

    # ─── TX actions ─────────────────────────────────────────────────

    def _tx_goto(self, i: int) -> None:
        cns = self._tx_codenames()
        self.tx_index = max(0, min(i, len(cns) - 1))
        self._refresh()

    def _tx_prev(self) -> None:
        self._tx_goto(self.tx_index - 1)

    def _tx_copy_only(self) -> None:
        cn = self.cur_tx_codename
        if cn is None:
            return
        body = self.init_prompts.get(cn, "")
        if not body:
            self.status.set(t("tx.empty_prompt", cn=cn))
            return
        self._set_clipboard(body)
        self.status.set(t("tx.copied", cn=cn, n=len(body)))

    def _tx_copy_next(self) -> None:
        self._tx_copy_only()
        cns = self._tx_codenames()
        if self.tx_index < len(cns) - 1:
            self.tx_index += 1
        self._refresh()

    # ─── RX actions ─────────────────────────────────────────────────

    def _rx_goto(self, i: int) -> None:
        self.rx_index = max(0, min(i, len(self.schedule.slots) - 1))
        self._refresh()
        sl = self.cur_slot
        if sl is not None and getattr(self, "_current_tab", "") == "rx":
            self.status.set(t("rx.cursor_to", cn=sl.codename, kind=sl.kind))

    def _rx_prev(self) -> None:
        # find previous slot (skip backward through any state)
        self._rx_goto(self.rx_index - 1)

    def _rx_skip(self) -> None:
        # Advance to next unsaved AFTER current pointer; if none, stay
        for j in range(self.rx_index + 1, len(self.schedule.slots)):
            if not self.schedule.slots[j].saved:
                self.rx_index = j
                self._refresh()
                sl = self.schedule.slots[j]
                self.status.set(t("rx.skip_to_next", cn=sl.codename, kind=sl.kind))
                return
        # Fall back to lowest unsaved (might be earlier)
        for j, sl in enumerate(self.schedule.slots):
            if not sl.saved:
                self.rx_index = j
                self._refresh()
                self.status.set(t("rx.skip_back_earliest", cn=sl.codename, kind=sl.kind))
                return
        self._refresh()
        self.status.set(t("rx.no_skip_target"))

    def _rx_mark_wrong(self) -> None:
        if not self.save_history:
            self.status.set(t("rx.undo_empty"))
            return
        i = self.save_history.pop()
        sl = self.schedule.slots[i]
        try:
            if sl.target_path.exists():
                sl.target_path.unlink()
        except OSError as e:
            messagebox.showerror(t("dialog.undo_failed.title"), str(e))
            # roll back the pop
            self.save_history.append(i)
            return
        sl.saved = False
        self.rx_index = i
        # clear last_clip so the same content can re-trigger when user re-copies
        self.last_clip = ""
        self.status.set(t(
            "rx.undone",
            cn=sl.codename, kind=sl.kind, n=len(self.save_history),
        ))
        self._log_event("undo", slot=i, codename=sl.codename, kind=sl.kind,
                        history_remaining=len(self.save_history))
        self._refresh()
        self._flash_cell(i, kind="undo")

    def _toggle_watch(self) -> None:
        self.watching = not self.watching
        self.btn_watch.configure(
            text=t("rx.btn.pause") if self.watching else t("rx.btn.start"),
            style="Ghost.TButton" if self.watching else "Primary.TButton",
        )
        self.status.set(t("status.watching") if self.watching else t("status.paused"))
        self._refresh()  # update status dot color

    # ─── clipboard polling ──────────────────────────────────────────

    def _set_clipboard(self, text: str) -> None:
        # Anti-echo: TX put this on the clipboard ourselves; RX must not
        # treat it as an inbound packet. We register the text in
        # `suppress_clip` AND set last_clip so the next poll cycle is a
        # double no-op. Cap suppression set to last 50 prompts.
        self.suppress_clip.add(text)
        if len(self.suppress_clip) > 50:
            # drop arbitrary old entry; this is a hot set, not a queue
            self.suppress_clip.pop()
        self.last_clip = text
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update_idletasks()

    def _poll_clipboard(self) -> None:
        # Defensive: app may have been destroyed between scheduled polls
        # (e.g. during theme rebuild or test teardown). Bail silently.
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        try:
            if self.watching and getattr(self, "_current_tab", "") == "rx":
                self._handle_rx_clip()
        except tk.TclError:
            return
        finally:
            try:
                self._poll_after_id = self.after(self.POLL_MS, self._poll_clipboard)
            except tk.TclError:
                pass

    def destroy(self) -> None:
        # Cancel any pending after() callback so we don't get
        # "invalid command name" noise during teardown.
        try:
            if getattr(self, "_poll_after_id", None) is not None:
                self.after_cancel(self._poll_after_id)
        except tk.TclError:
            pass
        self._cancel_transient_afters()
        super().destroy()

    def _handle_rx_clip(self) -> None:
        try:
            txt = self.clipboard_get()
        except tk.TclError:
            return
        if not isinstance(txt, str) or len(txt) < 30:
            return
        if txt == self.last_clip:
            return
        # Echo guard: TX put this on the clipboard ourselves
        if txt in self.suppress_clip:
            self.last_clip = txt
            return
        self.last_clip = txt

        # Always update the preview (regardless of whether we save)
        self._update_preview(txt)

        # ── Sanity check ────────────────────────────────────────────
        bad = looks_suspicious(txt)
        if bad is not None:
            ans = messagebox.askyesno(
                t("dialog.suspicious.title"),
                t("dialog.suspicious.body", reason=bad),
            )
            if not ans:
                self.status.set(t("rx.clip_ignored_suspicious", reason=bad))
                self._log_event("clip_rejected", reason=bad, length=len(txt))
                self._set_decision(routed=False, reason=bad)
                return

        # ── Sniff & detect ──────────────────────────────────────────
        kind = sniff_kind(txt)
        detected = detect_codename(txt, kind_hint=kind if kind != "unknown" else None)

        # ── Routing decision ────────────────────────────────────────
        # Priority order:
        # 1. If detected codename has an unsaved slot of the matching kind → use it
        # 2. If detected codename has an unsaved slot of any kind → use it
        # 3. If sniffed kind has an unsaved slot for the *current pointer's* codename → use it
        # 4. Fall back to current pointer (with kind-mismatch confirmation)
        target_idx: Optional[int] = None
        route_reason = ""

        if detected is not None:
            kind_for_match = kind if kind != "unknown" else None
            if kind_for_match:
                target_idx = self._find_unsaved_for_codename(detected, kind_for_match)
                if target_idx is not None:
                    route_reason = t("route.reason.detected_match",
                                     cn=detected, kind=kind)
            if target_idx is None:
                # detected codename, but matching-kind slot already saved or kind unknown
                # → try the other kind under the same codename
                alt_kind = "entry_md" if kind == "yaml" else "yaml"
                target_idx = self._find_unsaved_for_codename(detected, alt_kind)
                if target_idx is not None:
                    route_reason = t("route.reason.detected_alt_kind",
                                     cn=detected, kind=kind, alt_kind=alt_kind)

            # If detected codename has all slots full, ask whether to overwrite
            if target_idx is None:
                # both slots saved — ask whether to overwrite the matching-kind one
                if kind_for_match:
                    overwrite_idx = self._find_slot_for_codename(detected, kind_for_match)
                    if overwrite_idx is not None and self.schedule.slots[overwrite_idx].saved:
                        ans = messagebox.askyesno(
                            t("dialog.duplicate.title"),
                            t("dialog.duplicate.body", cn=detected, kind=kind),
                        )
                        if ans:
                            target_idx = overwrite_idx
                            route_reason = t("route.reason.detected_overwrite",
                                             cn=detected, kind=kind)

        if target_idx is None:
            # Fall back to current pointer
            sl = self.cur_slot
            if sl is None or sl.saved:
                self.status.set(t("rx.clip_ignored_by_target"))
                self._set_decision(
                    routed=False,
                    sniff=kind, detected=detected,
                    reason=t("route.reason.cursor_full"),
                )
                self._log_event("clip_no_route", sniff=kind, detected=detected, length=len(txt))
                return
            target_kind = sl.kind
            if kind != target_kind and kind != "unknown":
                ans = messagebox.askyesno(
                    t("dialog.kind_mismatch.title"),
                    t("dialog.kind_mismatch.body",
                      expected=target_kind, actual=kind, cn=sl.codename),
                )
                if not ans:
                    self.status.set(t("rx.clip_ignored_kind_mismatch"))
                    self._set_decision(
                        routed=False, sniff=kind, detected=detected,
                        reason=t("route.reason.kind_mismatch_rejected"),
                    )
                    return
            target_idx = self.rx_index
            route_reason = t("route.reason.no_codename_pointer",
                             cn=sl.codename, kind=sl.kind)

        # ── Save ────────────────────────────────────────────────────
        self._set_decision(
            routed=True, sniff=kind, detected=detected,
            target=self.schedule.slots[target_idx],
            reason=route_reason,
        )
        self._save_to_slot(target_idx, txt)

    def _update_preview(self, txt: str) -> None:
        self.rx_text.configure(state="normal")
        self.rx_text.delete("1.0", "end")
        self.rx_text.insert(
            "1.0",
            txt[:800] + ("\n…(truncated)" if len(txt) > 800 else ""),
        )
        self.rx_text.configure(state="disabled")

    def _find_slot_for_codename(self, codename: str, kind: str) -> Optional[int]:
        """Return slot index for (codename, kind) regardless of saved state."""
        for i, sl in enumerate(self.schedule.slots):
            if sl.codename == codename and sl.kind == kind:
                return i
        return None

    # ─── visual feedback ────────────────────────────────────────────

    def _flash_cell(self, i: int, kind: str = "save") -> None:
        """Briefly highlight a cell so the user can see the save landed.

        kind ∈ {'save', 'dedup', 'undo'}. Animation is three steps:
        bright fill → soft settle → canonical refresh.
        """
        cell = self.rx_cells.get(i)
        if cell is None:
            return
        if kind == "save":
            flash_bg, flash_fg = self.SUCCESS, "#ffffff"
            settle_bg, settle_fg, settle_line = self.TINT_MINT, self.OK_FG_TEXT, self.SUCCESS
            symbol = "✓"
        elif kind == "dedup":
            flash_bg, flash_fg = self.PRIMARY, self.ON_PRIMARY
            settle_bg, settle_fg, settle_line = self.TINT_LAVENDER, self.BRAND_PURPLE_DEEP, self.PRIMARY
            symbol = "↻"
        else:
            flash_bg, flash_fg = self.WARNING, "#ffffff"
            settle_bg, settle_fg, settle_line = self.TINT_PEACH, self.CUR_FG_TEXT, self.WARNING
            symbol = "↩"
        try:
            cell.configure(text=symbol, bg=flash_bg, fg=flash_fg,
                           highlightbackground=flash_bg)
            self.update_idletasks()
        except tk.TclError:
            return

        def settle() -> None:
            cell.configure(
                text=symbol,
                bg=settle_bg,
                fg=settle_fg,
                highlightbackground=settle_line,
            )

        self._schedule_after(140, settle)
        self._schedule_after(380, self._refresh)

    def _set_decision(self, *, routed: bool, sniff: Optional[str] = None,
                      detected: Optional[str] = None,
                      target: Optional[Slot] = None,
                      reason: str = "") -> None:
        """Update the decision row above the clipboard preview."""
        d = {
            "routed": routed,
            "sniff": sniff,
            "detected": detected,
            "target": f"{target.codename}/{target.kind}" if target else None,
            "reason": reason,
        }
        self.last_decision = d
        if not hasattr(self, "lbl_decision_head"):
            return  # UI not built yet
        if routed:
            color = self.SUCCESS
            head = t("rx.route.target", target=d['target'])
        else:
            color = self.WARNING
            head = t("rx.route.no_landing")
        bits = []
        if sniff:
            bits.append(f"sniff={sniff}")
        if detected:
            bits.append(f"detected={detected}")
        if reason:
            bits.append(reason)
        tail = "  ·  ".join(bits) if bits else t("rx.route.no_details")
        self.lbl_decision_head.configure(text=head, fg=color)
        self.lbl_decision_body.configure(text=tail)
        # Re-color the left accent stripe to match the routed/not state
        if hasattr(self, "dcard_stripe"):
            try:
                self.dcard_stripe.configure(bg=color)
            except tk.TclError:
                pass

    def _rx_jump_to(self, i: int) -> None:
        """Click handler: move pointer to slot i."""
        if not (0 <= i < len(self.schedule.slots)):
            return
        self.rx_index = i
        sl = self.schedule.slots[i]
        # Allow re-paste into already-saved slots (will trigger overwrite-confirm path)
        # but clear last_clip so a fresh copy of the same content is detected.
        self.last_clip = ""
        self.status.set(t("rx.cursor_to_manual", cn=sl.codename, kind=sl.kind))
        self._log_event("jump", slot=i, codename=sl.codename, kind=sl.kind)
        self._refresh()

    def _find_unsaved_for_codename(self, codename: str, kind: str) -> Optional[int]:
        for i, sl in enumerate(self.schedule.slots):
            if sl.codename == codename and sl.kind == kind and not sl.saved:
                return i
        return None

    def _save_to_slot(self, i: int, text: str) -> None:
        sl = self.schedule.slots[i]
        new_hash = sha256_text(text)

        # Hash dedup — if the file already has this exact content, skip the
        # write but still mark saved + advance, so the user gets feedback
        # for a "I already pasted this" scenario.
        existing_hash = sha256_file(sl.target_path) if sl.target_path.exists() else None
        was_overwrite = sl.target_path.exists() and existing_hash != new_hash

        if existing_hash == new_hash and existing_hash is not None:
            # Identical — skip write entirely. Do NOT push to history:
            # we didn't change anything, so there's nothing for Mark
            # Wrong to undo. (If we pushed, undo would delete a file
            # that the user already had on disk before we ran.)
            sl.saved = True
            self.status.set(t("rx.duplicate_skip", cn=sl.codename, kind=sl.kind))
            self._log_event("save_dedup", slot=i, codename=sl.codename, kind=sl.kind,
                            path=str(sl.target_path), sha256=new_hash)
            self._flash_cell(i, kind="dedup")
            self._advance_after_save(i)
            self._refresh()
            return

        try:
            atomic_write_text(sl.target_path, text)
        except OSError as e:
            messagebox.showerror(
                t("dialog.write_failed.title"),
                t("dialog.write_failed.body", path=str(sl.target_path), err=str(e)),
            )
            self._log_event("save_failed", slot=i, codename=sl.codename, kind=sl.kind,
                            path=str(sl.target_path), error=str(e))
            return

        sl.saved = True
        self.save_history.append(i)
        self.save_history[:] = self.save_history[-20:]

        verb = t("rx.verb.overwrite") if was_overwrite else t("rx.verb.write")
        self.status.set(t(
            "rx.saved",
            cn=sl.codename, kind=sl.kind, verb=verb,
            name=sl.target_path.name, n=len(text),
        ))
        self._log_event(
            "save",
            slot=i, codename=sl.codename, kind=sl.kind,
            path=str(sl.target_path),
            length=len(text),
            sha256=new_hash,
            overwrite=was_overwrite,
            sniff=self.last_decision.get("sniff"),
            detected=self.last_decision.get("detected"),
            route_reason=self.last_decision.get("reason"),
        )
        self._flash_cell(i, kind="save")
        self._advance_after_save(i)
        self._refresh()

    def _advance_after_save(self, just_saved: int) -> None:
        """Advance pointer with a smart heuristic:
        1. If the just-saved slot's codename still has an unsaved slot, point there.
        2. Else, point at the lowest-index unsaved slot anywhere.
        3. Else, stay where we are (everything done).
        """
        cn = self.schedule.slots[just_saved].codename
        # Step 1
        for j, sl in enumerate(self.schedule.slots):
            if sl.codename == cn and not sl.saved:
                self.rx_index = j
                return
        # Step 2
        for j, sl in enumerate(self.schedule.slots):
            if not sl.saved:
                self.rx_index = j
                return
        # Step 3 — all done
        self.rx_index = just_saved
        self.status.set(t("rx.all_done"))

    def _advance_to_next_unsaved(self, from_index: int) -> None:
        for j in range(from_index, len(self.schedule.slots)):
            if not self.schedule.slots[j].saved:
                self.rx_index = j
                self._refresh()
                return
        # all saved
        self.rx_index = len(self.schedule.slots) - 1
        self._refresh()
        self.status.set(t("rx.all_done"))

def main() -> int:
    if not STATE_PATH.exists():
        print(t("main.state_yaml_not_found", path=str(STATE_PATH)), file=sys.stderr)
        return 1
    app = App()
    # App synchronizes Tk scaling before Font objects/widgets are created.
    app.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
