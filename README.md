<img src="docs/icon.png" width="128" alt="Starshelf icon">

# starshelf

**English** · [简体中文](README.zh-CN.md)

Organise your **GitHub Star Lists** in bulk. GitHub's web page changes one repository at a time;
starshelf lets you create, rename and delete lists, and add, move or remove hundreds of starred
repositories at once — in a local web page, a small macOS app, or from the command line.

![All stars](docs/screenshots/en/all-stars.png)

## What it does

- **Edit a draft, then apply.** Every change is a local draft (saved automatically, with undo/redo).
  Nothing reaches GitHub until you open the preview and press *Apply to GitHub*.
- **Preview first.** The preview lists every list that is created, renamed or deleted and every
  repository whose lists change.
- **Backup before every write.** Each apply first saves the current state; any backup can be
  restored from the *Backups* dialog (or `star_lists.py restore`).
- **Safe and resumable.** If GitHub fails half-way (network, rate limit), apply again: it continues
  from the live state. After writing, starshelf reads GitHub back and checks the result.
- **Never unstars by accident.** Only repositories you explicitly mark *Unstar* lose their star:
  they are listed separately in the preview, you must tick a confirmation box, and the star is
  removed as the very last step. A later restore stars them again (with a new star date).
- **Search across names, descriptions and GitHub topics.** Filter with free text or composable
  prefixes (`lang:python`, `in:EdgeAI`, `in:"LLM related"`, `-in:any`, `archived`, `pushed:<2024`),
  while keeping selected repositories across searches for bulk edits.
- **Optional AI assistant.** Chat with an AI in a side panel ("move the quant repos to Finance",
  "split FunProjects into three lists") — each answer edits the draft as one undoable step. AI only
  ever changes the draft. It runs through your local **Claude Code**, **Codex** or **Antigravity**
  CLI and uses that tool's own subscription — no API key, no extra bill.
- **English or Chinese.** One switch in the top-right corner changes the whole interface — see
  [Language](#language).

![Preview](docs/screenshots/en/preview.png)

## Requirements

- Python 3.9 or newer.
- A GitHub token with the `user` scope. Easiest: the [GitHub CLI](https://cli.github.com/), logged in
  (`gh auth login`), then `gh auth refresh -h github.com -s user`. Or set `GH_TOKEN`.
- `pip install pyyaml` — only for the command-line `layout.yaml` workflow.
- Optional, for the AI features: the `claude` (Claude Code), `codex` (Codex) or `agy` (Antigravity)
  CLI, logged in with your subscription.

## Quick start

```bash
git clone https://github.com/dtjgp/starshelf.git
cd starshelf
python3 star_lists_ui.py          # opens http://127.0.0.1:8765/#t=<per-run secret> in your browser
```

Your data (backups, draft, logs) is kept in `stars_backup/` next to the scripts. Use `--dir` to
choose another folder.

### macOS app

```bash
cd app && ./build_app.sh --install    # needs Xcode Command Line Tools; installs "Starshelf.app"
```

The app is a small window around the same local page, with native macOS menus and keyboard
shortcuts (`⌘F` search, `⌘N` new list, `⌘1`–`⌘3` views, `⌘I` AI assistant, `⌘↩` preview changes,
`⌘R` refresh from GitHub, `⌘Z`/`⇧⌘Z` undo/redo, `⌘/` shortcut cheat sheet). It keeps its data in
`~/Library/Application Support/Starshelf`; to use another folder:

```bash
defaults write io.github.dtjgp.starshelf SLDataDir "~/path/to/folder"
```

On macOS 26 and later the icon follows **System Settings → Appearance → Icon & widget style**
(Default, Dark, Clear, Tinted) when the app is built with Xcode 26 or later; older macOS shows the
classic icon. The build is ad-hoc signed for your own Mac. A copy downloaded from elsewhere would be blocked
by Gatekeeper, so build it yourself.

### Command line

```bash
python3 star_lists.py export     # backup + an editable stars_backup/layout.yaml
# edit layout.yaml: move repo lines between lists, rename/delete/add list blocks,
# cut repo lines into `unstar:` to remove their star
python3 star_lists.py plan       # dry run
python3 star_lists.py apply      # asks, backs up, applies, verifies
python3 star_lists.py restore stars_backup/snapshots/<file>.json
```

With `--yes`, a plan that removes stars also needs `--allow-unstar`.

![Unstar needs confirmation](docs/screenshots/en/unstar-confirm.png)

## AI assistant

**AI assistant** opens a chat panel on the right. Tell it what to change in plain words —
from a single move to a complete new layout. It asks back when a request is unclear.

- Each answer is a short note (with **bold** and bullet lists where useful) plus **change cards**:
  one row per list with `+N` / `−N` tags, new / renamed / deleted lists and the unstar marks; open a
  row to click any repository and jump straight to it, click the list name to filter to it, or undo
  just that list's changes.
- Routine edits apply to the draft as one undoable step; high-impact turns (15+ repositories, or any
  `unstar` / `delete_list`) preview their change cards first with **Apply to draft** / **Discard**.
  Running turns can be cancelled any time with **Stop**.
- **New chat** starts a new topic: earlier messages stay visible but are no longer sent
  to the AI. A note under the input says how many recent messages the AI is using.
- After you apply to GitHub or refresh, the conversation is archived. **History** lists the last
  10 conversations with their changes, read-only; they stay in this browser only and can be cleared.
- Drag the panel's left edge to make it wider or narrower (or focus the edge and use ← / →;
  double-click resets it). The width is remembered.

![AI assistant](docs/screenshots/en/ai-assistant.png)

Pick the backend in the panel:

| Backend | Uses | Notes |
|---|---|---|
| Claude Code (default) | `claude -p`, your Claude Code login | Runs with no tools, no MCP servers and no user settings. |
| Codex | `codex exec`, your Codex/ChatGPT login | Read-only sandbox in an empty folder, but its tools cannot be fully switched off; the page shows a warning. |
| Antigravity | `agy` (`stream-json`), your Antigravity login | Empty folder, terminal sandbox and session settings denying tools/MCP, but Starshelf cannot confirm all tools/MCP are disabled; the page shows a warning. |

Models can be changed with `STAR_LISTS_CLAUDE_MODEL`, `STAR_LISTS_CODEX_MODEL` and
`STAR_LISTS_AGY_MODEL` (default `gemini-4-neon-high`). Each run counts against that tool's
subscription usage limits; Starshelf removes API-key variables from the CLI's environment so the
subscription login is used.

## Language

The interface is available in **English** and **Simplified Chinese** (简体中文). Pick one with the
switch at the right end of the top bar (next to **Preview changes**). The page redraws at once and
keeps your draft, selection and open panel.

- **What follows the choice:** every label, dialog and message on the page; messages from the local
  server (errors, apply progress, warnings in the preview); the AI assistant's replies and its setup
  hints; and, in the macOS app, the menus, the quit dialog and the start-up pages.
- **The first time** (nothing chosen yet), the language comes from the launcher: the macOS app uses
  your system language, `star_lists_ui.py` uses `LANG` / `LC_ALL` or `--lang en|zh`. Without a hint,
  the page follows the browser's language.
- **Remembered** per browser (and in the app, which also keeps it in the user default `SLLanguage`):
  ```bash
  defaults write io.github.dtjgp.starshelf SLLanguage en    # or zh
  ```
- **Not translated:** your own data (repository descriptions, list names), chat messages already
  written, the technical apply log and GitHub's own error texts (always English), and the
  command-line tool (English).

## Privacy and security

- The page is served on `127.0.0.1` only; every API call needs a per-run secret, and the Host and
  Origin headers are checked. Your GitHub token stays in the local Python process.
- Data leaves your computer only to GitHub — and, if you use the AI assistant, the repositories'
  names, languages and descriptions plus your list names go to the AI service you chose
  (Anthropic, OpenAI or Google). The GitHub token is never sent to an AI service.

## Tests

All tests use an in-memory fake of GitHub — no network, no token.

```bash
pip install pyyaml playwright && python3 -m playwright install chromium
python3 tests/test_engine.py
python3 tests/test_lifecycle.py
python3 tests/test_ai.py
python3 tests/test_ui.py          # browser click-through on a made-up account, in Chinese and English
python3 tests/make_screenshots.py # redraws the README screenshots (docs/screenshots, docs/screenshots/en)
```

## Limitations

- GitHub Lists are still a public preview; the API may change.
- GitHub limits write speed: starshelf waits about 1 s between writes, so hundreds of changes take
  minutes.
- Tested on macOS. The page and the command line should also work on Linux; Windows is untested.

## License

[MIT](LICENSE)
