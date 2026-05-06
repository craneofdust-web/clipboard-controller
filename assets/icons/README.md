# Icons

Drop PNG icons here and reference them from `config.json::model_icons`. Paths
are resolved relative to `controller.py` (or absolute paths work too).

```json
"model_icons": {
  "GPT": "assets/icons/gpt.png",
  "Claude": "assets/icons/claude.png"
}
```

When a group label has no entry, no file at the path, or Tk can't decode the
PNG, the controller falls back to rendering the text label (e.g. "GPT"). This
means the app works out of the box without icon assets; icons are an opt-in
visual upgrade.

## Format guidance

- PNG, RGBA, transparent background.
- Roughly 22×22 logical pixels. Larger images are subsampled at runtime; very
  small icons render fine but look blurry on hi-DPI displays.
- Tk's built-in PhotoImage handles PNG natively (Tk 8.6+). No PIL dependency.

## Licensing

Logos for OpenAI / Anthropic / Google / etc. are owned by their respective
companies. If you intend to distribute this repo with icons baked in, only
ship icons you have the right to redistribute (CC0 / Apache / public domain
text-only marks, or your own re-drawn approximations).

This repo gitignores `*.png` / `*.svg` under `assets/icons/` by default — drop
your own files locally and they won't show up in commits unless you explicitly
remove the gitignore line.
