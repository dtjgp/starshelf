"""Click-through test of star_lists_ui against a fake GitHub seeded with a made-up account."""
from __future__ import annotations

import http.client
import colorsys
import json
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).parent))
import star_lists_ai as ai  # noqa: E402
import star_lists_ui as ui  # noqa: E402
from fake_ai import FakeSuggester, chat_repos, list_names  # noqa: E402
from fake_github import FakeGitHub  # noqa: E402
from playwright.sync_api import expect, sync_playwright  # noqa: E402

# Made-up account (321 repos, 9 lists); regenerate with tests/make_demo_snapshot.py.
SNAP = str(Path(__file__).parent / "fixtures" / "demo_snapshot.json")
OUT = Path(__file__).parent / ".shots"
OUT.mkdir(exist_ok=True)
results: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    results.append((name, bool(cond), detail))
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"\n      {detail}"), flush=True)


g = FakeGitHub.from_snapshot(SNAP, page=100)
# Topics for the search tests (the demo snapshot has none).
TOPIC_REPOS = {"fabrikam/orbit-meadow": ["llm", "quantization", "edge-ai", "onnx", "tensorrt", "inference"],
               "contoso-research/cobalt-tundra": ["quantization-aware-training", "pytorch"]}
for _name, _topics in TOPIC_REPOS.items():
    g.set_topics(_name, _topics)
initial = g.view()
work = Path(tempfile.mkdtemp(prefix="sl_ui_")) / "stars_backup"
fake = FakeSuggester(id="claude-code", label="Claude Code", provider="Anthropic")
fake_codex = FakeSuggester(id="codex", label="Codex", provider="OpenAI",
                           warning=lambda: ai.sl.tr(ai.CODEX_WARNING, ai.CODEX_WARNING_EN))
app = ui.App(g, work, sleep=0, settle=0, suggesters=[fake, fake_codex])
server = ui.build_server(app, 18765)
port = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{port}/#t={app.token}"


def raw(method: str, path: str, headers: dict[str, str]) -> int:
    return call(method, path, headers)[0]


def call(method: str, path: str, headers: dict[str, str], body: object = None) -> tuple[int, dict]:
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(method, path, body=None if body is None else json.dumps(body), headers=headers)
    r = c.getresponse(); data = r.read(); c.close()
    try:
        return r.status, json.loads(data or b"{}")
    except ValueError:
        return r.status, {}


# ---------------------------------------------------------------- security
check("API without session secret -> 401", raw("GET", "/api/state", {}) == 401)
check("foreign Host header -> 403 (DNS rebinding)", raw("GET", "/", {"Host": "evil.example:80"}) == 403)
check("foreign Origin -> 401 (CSRF)", raw("GET", "/api/state", {"X-Session": app.token, "Origin": "http://evil.example"}) == 401)
check("page itself is served", raw("GET", "/", {}) == 200)

# ---------------------------------------------------------------- server messages follow X-Lang
AUTH = {"X-Session": app.token, "Content-Type": "application/json"}
ui.sl.set_lang("zh")  # direct App calls below run in this thread, like a request from a Chinese page
call("GET", "/api/state", AUTH)  # loads the baseline
code_en, body_en = call("POST", "/api/chat", {**AUTH, "X-Lang": "en"}, {"lists": [], "message": " "})
code_zh, body_zh = call("POST", "/api/chat", {**AUTH, "X-Lang": "zh"}, {"lists": [], "message": " "})
check("API errors in the page's language (X-Lang)", code_en == code_zh == 400
      and body_en.get("error") == "Type a message for the AI first." and body_zh.get("error") == "请先输入要对 AI 说的话。",
      f"{body_en} {body_zh}")
code_none, body_none = call("POST", "/api/chat", AUTH, {"lists": [], "message": " "})
check("no X-Lang -> the server's default language", body_none.get("error") == "Type a message for the AI first.", str(body_none))
check("unknown X-Lang -> English", call("POST", "/api/chat", {**AUTH, "X-Lang": "fr"}, {"lists": [], "message": " "})[1].get("error")
      == "Type a message for the AI first.")

starred = {r["id"]: r for r in json.load(open(SNAP))["repos"] if r["starred"]}
paper_hits = sorted(r["full_name"] for r in starred.values()
                    if "paper" in (r["full_name"] + " " + (r["description"] or "")).lower())
errors: list[str] = []


# ---------------------------------------------------------------- PR #2 design checks (V2-V14)
ROOT = Path(__file__).resolve().parents[1]
HTML_SRC = (ROOT / "star_lists_ui.html").read_text(encoding="utf-8")
SWIFT_SRC = (ROOT / "app" / "main.swift").read_text(encoding="utf-8")
PALETTE = re.findall(r"#[0-9A-Fa-f]{6}", re.search(r"const PALETTE = \[(.*?)\];", HTML_SRC, re.S).group(1))
GOLD_OK = ".flag, .badge, .chip.added, #changeCount, .op.edit .sign"   # gold may only mean "changed"

# JS helpers, run in the page: colours are composited over their real background, WCAG 2.x contrast.
JS_COLOR = r"""
const parse = s => { let m = s && s.match(/rgba?\(([^)]+)\)/);
  if (m) { const p = m[1].split(/[\s,\/]+/).filter(Boolean).map(Number); return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1]; }
  m = s && s.match(/color\(srgb ([^)]+)\)/);
  if (m) { const p = m[1].split(/[\s\/]+/).filter(Boolean).map(Number); return [p[0] * 255, p[1] * 255, p[2] * 255, p.length > 3 ? p[3] : 1]; }
  return null; };
const over = (top, under) => [0, 1, 2].map(i => top[i] * top[3] + under[i] * (1 - top[3])).concat(1);
const bgOf = el => { const layers = [];
  for (let e = el; e; e = e.parentElement) { const c = parse(getComputedStyle(e).backgroundColor);
    if (c && c[3] > 0) { layers.push(c); if (c[3] >= 1) break; } }
  let base = [255, 255, 255, 1]; if (layers.length && layers[layers.length - 1][3] >= 1) base = layers.pop();
  for (let i = layers.length - 1; i >= 0; i--) base = over(layers[i], base);
  return base; };
const lum = c => { const v = c.slice(0, 3).map(x => { x /= 255; return x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4; });
  return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]; };
const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
const probe = document.createElement("span"); document.body.append(probe);
const tok = v => { probe.style.color = v; probe.style.backgroundColor = ""; return parse(getComputedStyle(probe).color); };
"""


def contrast_report(pg) -> list[str]:
    """Token pairs, real text elements and all 14 list colours as chips; returns the pairs under 4.5:1."""
    return pg.evaluate("palette => {" + JS_COLOR + r"""
      const bad = [];
      const need = (name, fg, bg) => { const r = ratio(over(fg, bg), bg); if (r < 4.5) bad.push(`${name} ${r.toFixed(2)}`); };
      const T = n => tok(`var(--${n})`);
      for (const fg of ["ink", "ink-2", "ink-3", "gold", "add", "remove", "accent"])
        for (const bg of ["panel", "paper", "sunk"]) need(`--${fg} on --${bg}`, T(fg), T(bg));
      for (const fg of ["ink", "ink-2", "add", "remove", "accent"]) need(`--${fg} on --sel`, T(fg), T("sel"));
      need("--gold on --gold-soft", T("gold"), T("gold-soft"));
      need("--on-inverse on --inverse", T("on-inverse"), T("inverse"));
      need("--accent-on-inverse on --inverse", T("accent-on-inverse"), T("inverse"));
      // real elements, as rendered
      const sels = ["#login", "#synced", "#saveState", ".side .n", ".side-head h2", "#btnNewList", ".vbtn", ".lname",
        "#viewTitle", "#viewDesc", "#countLabel", "#rows .row .owner", "#rows .row .desc", "#rows .row .meta .stars",
        "#rows .row .meta .lang", "#rows .row .meta .upd", "#rows .row.sel .meta .upd", "#rows .row.sel .desc",
        "#rows .row .chip .cn", "#rows .row .tag", "#btnBackups", "#btnRefresh", "#btnChat", "#uiLang",
        "#chatContext", ".chat-row .keys", "#chatLog .chat-empty", "#toastMsg", "#toastUndo", "#listhead.has-sel #countLabel"];
      for (const s of sels) { const el = document.querySelector(s);
        if (!el || !el.getClientRects().length || !el.textContent.trim() || el.disabled) continue;
        const bg = bgOf(el); need(s, parse(getComputedStyle(el).color), bg); }
      // every list colour as a chip, on the main panel
      const host = document.querySelector("#rows") || document.body;
      for (const c of palette) { const chip = document.createElement("span"); chip.className = "chip"; chip.style.setProperty("--c", c);
        chip.textContent = "x"; host.prepend(chip); const bg = bgOf(chip); need("chip " + c, parse(getComputedStyle(chip).color), bg); chip.remove(); }
      probe.remove();
      return bad; }""", PALETTE)


def gold_hits(pg, ok: str = GOLD_OK) -> list[str]:
    """Rendered elements (and ::before/::after) that paint gold or gold-soft and are not change markers.

    With ok="" nothing may paint gold (a clean view, where #changeCount shows a neutral 0).
    """
    return pg.evaluate("ok => {" + JS_COLOR + r"""
      const key = c => c ? c.slice(0, 3).map(Math.round).join(",") : "";
      const golds = [key(tok("var(--gold)")), key(tok("var(--gold-soft)"))]; probe.remove();
      const out = [];
      for (const el of document.querySelectorAll("body *")) {
        if (!el.getClientRects().length) continue;
        for (const ps of [null, "::before", "::after"]) {
          const cs = getComputedStyle(el, ps);
          if (ps && (cs.content === "none" || cs.content === "normal")) continue;
          if (cs.visibility === "hidden" || cs.opacity === "0") continue;
          const vals = [cs.backgroundColor, cs.boxShadow];
          if (el.textContent.trim() && !ps) vals.push(cs.color);
          if (el instanceof SVGElement) vals.push(cs.fill, cs.stroke);
          for (const side of ["Top", "Right", "Bottom", "Left"])
            if (cs[`border${side}Style`] !== "none" && parseFloat(cs[`border${side}Width`]) > 0) vals.push(cs[`border${side}Color`]);
          if (cs.outlineStyle !== "none" && parseFloat(cs.outlineWidth) > 0) vals.push(cs.outlineColor);
          const hit = vals.some(v => { const all = (v || "").match(/rgba?\([^)]+\)|color\(srgb [^)]+\)/g) || [];
            return all.some(x => { const c = parse(x); return c && c[3] > 0 && golds.includes(key(c)); }); });
          if (!hit) continue;
          const allowed = ok && (el.closest(ok) || (ps === "::before" && el.matches(".row.changed")));
          if (!allowed) out.push((el.id ? "#" + el.id : el.tagName.toLowerCase() + "." + String(el.className.baseVal ?? el.className).split(" ").join(".")) + (ps || ""));
        }
      }
      return [...new Set(out)]; }""", ok)


def layout(pg) -> dict:
    """Heights of the chrome (top bar + sticky header) and how many rows are fully visible in #main."""
    return pg.evaluate("""() => { const r = s => document.querySelector(s).getBoundingClientRect();
      const top = r(".top"), sticky = r(".sticky"), main = r("#main");
      const full = [...document.querySelectorAll("#rows .row")].filter(x => { const b = x.getBoundingClientRect();
        return b.top >= sticky.bottom - 0.5 && b.bottom <= main.bottom + 0.5; }).length;
      const rowH = document.querySelector("#rows .row") ? r("#rows .row").height : 0;
      return { top: top.height, sticky: sticky.height, chrome: top.height + sticky.height, full, rowH }; }""")


def overflow(pg) -> list[str]:
    return pg.evaluate("""() => { const out = [], W = window.innerWidth;
      if (document.documentElement.scrollWidth > W) out.push("page " + document.documentElement.scrollWidth);
      for (const s of [".top", "#main", ".sticky", ".toolbar", "#listhead", ".side"]) { const el = document.querySelector(s);
        if (el && el.scrollWidth > el.clientWidth + 1) out.push(s + " " + el.scrollWidth + ">" + el.clientWidth); }
      [...document.querySelectorAll("#rows .row")].slice(0, 40).forEach((el, i) => {
        if (el.scrollWidth > el.clientWidth + 1) out.push("row" + i); });
      for (const el of document.querySelectorAll(".top button, .top select")) { const b = el.getBoundingClientRect();
        if (b.width && (b.right > W + 0.5 || b.left < -0.5)) out.push("offscreen " + (el.id || el.className)); }
      return out; }""")


def search(pg, text: str) -> None:
    """Type into the search box and wait for the (debounced) search to show its rows."""
    pg.fill("#q", text)
    expect(pg.locator("#rows[aria-busy=true]")).to_have_count(0)


def clean(pg) -> None:
    """Back to no changes, no toast, no selection, mouse out of the way."""
    pg.keyboard.press("Escape")
    if pg.locator("#btnDiscard").is_enabled():
        pg.click("#btnDiscard")
    pg.locator("#toast").evaluate("el => el.hidden = true")
    pg.mouse.move(1, 1)


# -- static checks: fonts, sources, palette, Swift token sync, string table
check("V2 no Avenir in the page or the app", "Avenir" not in HTML_SRC and "Avenir" not in SWIFT_SRC)
check("V2 no @font-face and no external stylesheet or script", "@font-face" not in HTML_SRC
      and not re.search(r"<(script|link)[^>]+(src|href)=[\"']?https?:", HTML_SRC)
      and not [u for u in re.findall(r"https?://[^\s\"'`)]+", HTML_SRC) if not u.startswith("http://www.w3.org/")],
      str([u for u in re.findall(r"https?://[^\s\"'`)]+", HTML_SRC) if not u.startswith("http://www.w3.org/")][:5]))


def _hue(c: str) -> float:
    r, g_, b = (int(c[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return colorsys.rgb_to_hls(r, g_, b)[0] * 360


check("V6 PALETTE keeps 14 colours", len(PALETTE) == 14, str(PALETTE))
check("V6 no list colour in the gold hue band (20-60 deg)", not [c for c in PALETTE if 20 <= _hue(c) <= 60],
      str([(c, round(_hue(c))) for c in PALETTE]))
check("D3 palette idx 1 and 8 replaced in place", PALETTE[1].upper() == "#C23B55" and PALETTE[8].upper() == "#4B9B3A", str(PALETTE))


def _tokens(css: str) -> tuple[dict[str, str], dict[str, str]]:
    """The light :root block and the dark @media :root block of a stylesheet, as {--name: value}."""
    light = re.search(r":root\s*\{(.*?)\}", css, re.S).group(1)
    dark = re.search(r"prefers-color-scheme:\s*dark\)\s*\{\s*:root[^{]*\{(.*?)\}", css, re.S).group(1)
    pick = lambda block: {k: v.strip().upper() for k, v in re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", block)}
    return pick(light), pick(dark)


SHARED = ["--paper", "--panel", "--sunk", "--ink", "--ink-2", "--ink-3", "--accent"]
html_l, html_d = _tokens(HTML_SRC)
show_page = re.search(r"func showPage.*?\"\"\"(.*?)\"\"\"", SWIFT_SRC, re.S)
sw_l, sw_d = _tokens(show_page.group(1)) if show_page else ({}, {})
check("V10 showPage shares the page's light and dark tokens",
      all(k in sw_l and sw_l[k] == html_l.get(k) and sw_d.get(k) == html_d.get(k) for k in SHARED),
      str({k: (sw_l.get(k), html_l.get(k), sw_d.get(k), html_d.get(k)) for k in SHARED}))
check("V10 showPage uses the system font and a monochrome star", "-apple-system" in show_page.group(1)
      and "--gold" not in show_page.group(1) if show_page else False)
check("D6 transparent unified titlebar and matching window colours", all(x in SWIFT_SRC for x in (
      "titlebarAppearsTransparent = true", "titleVisibility = .hidden", "titlebarSeparatorStyle = .none",
      "underPageBackgroundColor")) and re.search(
      r"panelColor = NSColor\(name:.*?hex\(dark \? 0x(\w{6}) : 0x(\w{6})\)", SWIFT_SRC, re.S) is not None
      and [x.upper() for x in re.search(r"panelColor = NSColor\(name:.*?hex\(dark \? 0x(\w{6}) : 0x(\w{6})\)", SWIFT_SRC, re.S).groups()]
      == [html_d["--panel"].lstrip("#"), html_l["--panel"].lstrip("#")])
STR_SRC = re.search(r"const STR = (\{.*?\n\});\n", HTML_SRC, re.S).group(1)
USED_KEYS = set(re.findall(r'data-i18n(?:-\w+)?="(\w+)"', HTML_SRC)) | set(re.findall(r'\bt\("(\w+)"', HTML_SRC))

with sync_playwright() as p:
    browser = p.chromium.launch()
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))
    page.on("console", lambda m: m.type == "warning" and "missing string" in m.text and errors.append(f"warn: {m.text}"))
    page.goto(URL)
    expect(page.locator("#app")).to_be_visible(timeout=15000)
    rows = page.locator("#rows .row")
    check("a Chinese browser gets the Chinese page", page.locator("#uiLang").input_value() == "zh"
          and page.locator("#viewTitle").inner_text() == "全部 star" and page.evaluate("document.documentElement.lang") == "zh-CN")
    check("all view shows 321 repos", rows.count() == 321, str(rows.count()))
    check("sidebar counts", page.locator("#nAll").inner_text() == "321" and page.locator("#nNone").inner_text() == "12")
    check("9 lists in sidebar", page.locator("#lists .litem").count() == 9)
    page.screenshot(path=str(OUT / "01-all.png"))

    page.click(".vbtn[data-view=none]")
    check("'not in any list' shows 12", rows.count() == 12, str(rows.count()))

    # -- create a private list
    page.click("#btnNewList")
    page.fill("#ldName", "📝 Research & Writing")
    page.fill("#ldDesc", "论文写作、作图、文献")
    page.check("input[name=vis][value=private]")
    page.screenshot(path=str(OUT / "02-new-list.png"))
    page.click("#ldSave")
    new_item = page.locator("#lists .litem", has_text="Research & Writing")
    check("new list appears with badge", new_item.count() == 1 and "新建" in new_item.inner_text())

    # -- duplicate name is rejected
    page.click("#btnNewList")
    page.fill("#ldName", "edgeai")
    page.click("#ldSave")
    check("duplicate name rejected", page.locator("#ldErr").is_visible() and "EdgeAI" in page.locator("#ldErr").inner_text())
    page.click("#ldCancel")

    # -- bulk add search results
    page.click(".vbtn[data-view=all]")
    search(page, "paper")
    check("search filters rows", rows.count() == len(paper_hits), f"{rows.count()} vs {len(paper_hits)}")
    page.check("#selAll")
    check("select all visible", page.locator("#countLabel").inner_text() == f"已选 {len(paper_hits)} 个")
    page.click("#bAdd")
    page.locator("#popover .opt", has_text="Research & Writing").click()
    check("bulk add updates list count", new_item.locator(".n").text_content() == str(len(paper_hits)))
    page.screenshot(path=str(OUT / "03-bulk-added.png"))
    page.fill("#q", "")
    page.click("#bDeselect")

    # -- rename DailyHelper
    page.locator("#lists .litem", has_text="DailyHelper").hover()
    page.locator("#lists .litem", has_text="DailyHelper").locator("[data-act=edit]").click()
    page.fill("#ldName", "💻 Mac & Terminal")
    page.click("#ldSave")
    renamed = page.locator("#lists .litem", has_text="Mac & Terminal")
    check("rename shows badge", renamed.count() == 1 and "改名" in renamed.inner_text())

    # -- delete FunProjects (two-step confirm)
    fun = page.locator("#lists .litem", has_text="FunProjects")
    fun.hover(); fun.locator("[data-act=edit]").click()
    page.click("#ldDelete")
    check("delete asks for confirmation", "确认删除" in page.locator("#ldDelete").inner_text())
    page.click("#ldDelete")
    check("deleted list marked", "将删除" in fun.inner_text())

    # -- chip remove + toggle picker + undo/redo
    page.locator("#lists .litem", has_text="EdgeAI").locator("[data-act=view]").click()
    qlib = page.locator("#rows .row", has_text="microsoft/qlib")
    qlib.locator(".chip [data-act=chip-remove]").first.click()
    check("removed row stays visible as 'gone'", "gone" in (qlib.get_attribute("class") or ""))
    qlib.locator("[data-act=pick-lists]").click()
    page.locator("#popover .opt", has_text="Finance").click()
    page.keyboard.press("Escape")
    check("qlib now has Finance chip", qlib.locator(".chip.added", has_text="Finance").count() == 1)
    page.click("#btnUndo")
    check("undo removes Finance", qlib.locator(".chip", has_text="Finance").count() == 0)
    page.click("#btnRedo")
    check("redo re-adds Finance", qlib.locator(".chip.added", has_text="Finance").count() == 1)

    # -- move papers-we-love from EdgeAI to the new list
    pwl = page.locator("#rows .row", has_text="papers-we-love/papers-we-love")
    pwl.locator("input[type=checkbox]").check()
    page.click("#bMove")
    page.locator("#popover .opt", has_text="Research & Writing").click()
    check("moved row is gone from EdgeAI", "gone" in (pwl.get_attribute("class") or ""))
    page.screenshot(path=str(OUT / "04-edgeai-edits.png"))

    # -- shift-click range selection
    page.click(".vbtn[data-view=all]")
    page.locator("#rows .row").nth(2).locator("input[type=checkbox]").click()
    page.locator("#rows .row").nth(6).locator("input[type=checkbox]").click(modifiers=["Shift"])
    check("shift-click selects a range of 5", page.locator("#countLabel").inner_text() == "已选 5 个", page.locator("#countLabel").inner_text())
    page.keyboard.press("Escape")

    # -- drag & drop codecarbon onto SmartGrid
    search(page, "codecarbon")
    page.locator("#rows .row").first.drag_to(page.locator("#lists .litem", has_text="SmartGrid"))
    check("drag & drop adds to list", page.locator("#rows .row").first.locator(".chip.added", has_text="SmartGrid").count() == 1)
    page.fill("#q", "")

    count_before = page.locator("#changeCount").inner_text()
    # -- reload: draft must survive (no waiting for the save indicator on purpose)
    page.reload()
    expect(page.locator("#app")).to_be_visible(timeout=15000)
    check("draft survives reload", page.locator("#changeCount").inner_text() == count_before and
          page.locator("#lists .litem", has_text="Research & Writing").count() == 1, count_before)
    check("refresh disabled with pending changes", page.locator("#btnRefresh").is_disabled())

    edge_color = page.locator("#lists .litem", has_text="EdgeAI").get_attribute("style")
    # -- review + apply
    page.click("#btnReview")
    expect(page.locator("#rvBody h2")).to_have_text("确认要写入 GitHub 的修改", timeout=15000)
    lead = page.locator("#rvBody .lead").inner_text()
    check("plan summary", "新建 1 个列表" in lead and "修改 1 个列表" in lead and "删除 1 个列表" in lead, lead)
    page.screenshot(path=str(OUT / "05-review.png"), full_page=False)
    check("GitHub untouched before apply", g.mutations == 0)
    page.locator("#rvActions button.primary").click()
    expect(page.locator("#rvBody h2")).to_have_text("已应用到 GitHub", timeout=60000)
    page.screenshot(path=str(OUT / "06-done.png"))
    page.locator("#rvActions button.primary").click()

    v = g.view()
    L = v["lists"]
    research = sorted(set(paper_hits) | {"papers-we-love/papers-we-love"})
    check("FunProjects deleted", "FunProjects" not in L)
    check("DailyHelper renamed, members kept", L.get("💻 Mac & Terminal") == initial["lists"]["DailyHelper"])
    check("new private list with expected repos", L.get("📝 Research & Writing") == research
          and v["meta"]["📝 Research & Writing"] == ("论文写作、作图、文献", True), str(L.get("📝 Research & Writing")))
    check("EdgeAI lost qlib + papers-we-love", sorted(set(initial["lists"]["EdgeAI"]) - {"microsoft/qlib", "papers-we-love/papers-we-love"}) == L["EdgeAI"])
    check("Finance gained qlib", L["Finance"] == sorted(initial["lists"]["Finance"] + ["microsoft/qlib"]))
    check("SmartGrid gained codecarbon", L["SmartGrid"] == sorted(initial["lists"]["SmartGrid"] + ["mlco2/codecarbon"]))
    untouched = [n for n in ("⭐️⭐️LearnSomething", "ClaudeCode&Codex", "LLM related", "GreenAI")]
    check("other lists unchanged", all(L[n] == initial["lists"][n] for n in untouched))
    check("no star lost", v["starred"] == initial["starred"])
    check("list colours stable after deleting another list", page.locator("#lists .litem", has_text="EdgeAI").get_attribute("style") == edge_color)
    check("UI reset after apply", page.locator("#changeCount").inner_text() == "0" and not page.locator("#btnRefresh").is_disabled())
    check("draft file removed", not (work / "ui_draft.json").exists())
    page.locator("#lists .litem", has_text="Research & Writing").locator("[data-act=view]").click()
    check("new list shows its repos after apply", rows.count() == len(research), str(rows.count()))

    # -- drift: a list created on github.com meanwhile is left alone
    g.lists["UL_drift"] = {"name": "Made on github.com", "description": "", "isPrivate": False, "items": [g.rid("ollama/ollama")]}
    page.locator("#rows .row").first.locator("[data-act=pick-lists]").click()
    page.locator("#popover .opt", has_text="Finance").click()
    page.keyboard.press("Escape")
    page.click("#btnReview")
    expect(page.locator("#rvBody h2")).to_have_text("确认要写入 GitHub 的修改", timeout=15000)
    check("drift warning shown", "Made on github.com" in page.locator("#rvBody").inner_text())
    page.locator("#rvActions button.primary").click()
    expect(page.locator("#rvBody h2")).to_have_text("已应用到 GitHub", timeout=60000)
    page.locator("#rvActions button.primary").click()
    check("drift list untouched", g.view()["lists"]["Made on github.com"] == ["ollama/ollama"])
    del g.lists["UL_drift"]

    # -- restore the first backup (state before the first apply)
    page.click("#btnRefresh")
    expect(page.locator("#toast")).to_contain_text("重新读取", timeout=10000)
    page.click("#btnBackups")
    expect(page.locator("#bkList .snap").first).to_be_visible(timeout=10000)
    page.screenshot(path=str(OUT / "07-backups.png"))
    snaps = page.locator("#bkList .snap")
    check("two pre-apply backups listed", snaps.count() == 2, str(snaps.count()))
    snaps.nth(1).locator("button").click()
    expect(page.locator("#rvBody h2")).to_contain_text("恢复到", timeout=15000)
    page.locator("#rvActions button.primary").click()
    expect(page.locator("#rvBody h2")).to_have_text("已恢复", timeout=60000)
    page.locator("#rvActions button.primary").click()
    check("restore brings back the original lists exactly", g.view() == initial,
          json.dumps({k: v for k, v in g.view()["lists"].items() if initial["lists"].get(k) != v}, ensure_ascii=False)[:600])
    check("UI shows 9 lists again", page.locator("#lists .litem").count() == 9)

    # -- failure + resume
    page.locator("#lists .litem", has_text="GreenAI").locator("[data-act=view]").click()
    page.check("#selAll")
    page.click("#bAdd")
    page.locator("#popover .opt", has_text="SmartGrid").click()
    page.click(".vbtn[data-view=none]")
    page.check("#selAll")
    page.click("#bAdd")
    page.locator("#popover .opt", has_text="EdgeAI").click()
    g.fail_at = g.mutations + 3
    page.click("#btnReview")
    expect(page.locator("#rvBody h2")).to_have_text("确认要写入 GitHub 的修改", timeout=15000)
    page.locator("#rvActions button.primary").click()
    expect(page.locator("#rvBody h2")).to_have_text("没有全部完成", timeout=60000)
    fail_text = page.locator("#rvBody").inner_text()
    check("failure explains how to continue (in Chinese)", "从当前进度继续" in fail_text and "第 3/" in fail_text and "run `apply`" not in fail_text, fail_text)
    page.screenshot(path=str(OUT / "08-failed.png"))
    g.fail_at = None
    page.locator("#rvActions button.primary").click()  # 查看剩余修改
    expect(page.locator("#rvBody h2")).to_have_text("确认要写入 GitHub 的修改", timeout=15000)
    page.locator("#rvActions button.primary").click()
    expect(page.locator("#rvBody h2")).to_have_text("已应用到 GitHub", timeout=60000)
    page.locator("#rvActions button.primary").click()
    L = g.view()["lists"]
    check("resume completes", set(initial["lists"]["GreenAI"]) <= set(L["SmartGrid"]) and len(L["EdgeAI"]) == len(initial["lists"]["EdgeAI"]) + 12,
          f'{len(L["EdgeAI"])}')
    check("no stars lost overall", g.view()["starred"] == initial["starred"])

    # -- AI backends in the assistant panel: setup help, backend picker, Codex warning
    check("the 「AI 建议」 button and dialog are gone", page.locator("#btnAI").count() == 0
          and page.locator("#aiDialog").count() == 0)
    fake.available = fake_codex.available = False
    page.click("#btnChat")
    expect(page.locator("#chatNote .warn")).to_contain_text("还没有登录", timeout=10000)
    check("AI unavailable: setup shown, send disabled", page.locator("#chatSend").is_disabled()
          and "claude" in page.locator("#chatNote .setup").inner_text())
    fake.available = fake_codex.available = True
    page.reload()  # the page caches the backend status until it is reloaded
    expect(page.locator("#app")).to_be_visible(timeout=15000)
    page.click("#btnChat")
    expect(page.locator("#chatBackend option").first).to_have_text("Claude Code", timeout=10000)
    check("backend picker lists both, Claude Code first", page.locator("#chatBackend option").all_inner_texts() == ["Claude Code", "Codex"]
          and page.locator("#chatBackend").input_value() == "claude-code" and page.locator("#chatNote .warn").count() == 0)
    page.select_option("#chatBackend", "codex")
    check("Codex shows the security warning", "读取你电脑上的文件" in page.locator("#chatNote").inner_text())
    page.screenshot(path=str(OUT / "12-ai-codex-warning.png"))
    page.select_option("#chatBackend", "claude-code")
    check("switching back hides the warning", page.locator("#chatNote .warn").count() == 0)
    page.click("#chatClose")

    # -- unstar: draft mark -> preview checkbox -> applied last -> restore stars again
    names = {r.id: r.full_name for r in app.baseline.repos.values()}
    starred_before = g.view()["starred"]
    fin = page.locator("#lists .litem", has_text="Finance")
    fin.locator("[data-act=view]").click()
    fin_n = int(fin.locator(".n").text_content())
    ids = [rows.nth(i).get_attribute("data-id") for i in range(2)]
    for i in range(2):
        rows.nth(i).locator("input[type=checkbox]").check()
    check("unstar button shown for starred selection", page.locator("#bUnstar").is_visible() and not page.locator("#bKeep").is_visible())
    page.click("#bUnstar")
    check("marked repos leave their lists and get a view", page.locator("#vUnstar").is_visible()
          and page.locator("#nUnstar").inner_text() == "2" and fin.locator(".n").text_content() == str(fin_n - 2))
    page.locator("#toast").wait_for(state="visible")
    page.click("#toastUndo")
    check("undo removes the unstar mark", page.locator("#vUnstar").is_hidden() and fin.locator(".n").text_content() == str(fin_n))
    page.click("#btnRedo")
    page.click("#vUnstar")
    check("unstar view lists the marked repos", rows.count() == 2 and rows.first.locator(".tag.del").inner_text() == "将取消 star")
    page.screenshot(path=str(OUT / "13-unstar-view.png"))
    rows.first.locator("[data-act=keep-star]").click()
    check("keep star puts the repo back in its lists", page.locator("#nUnstar").inner_text() == "1"
          and fin.locator(".n").text_content() == str(fin_n - 1))
    kept = [i for i in ids if page.locator(f'#rows .row[data-id="{i}"]').count() == 0]
    gone_id = next(i for i in ids if i not in kept)
    page.reload()
    expect(page.locator("#app")).to_be_visible(timeout=15000)
    check("unstar mark survives reload", page.locator("#nUnstar").inner_text() == "1")
    edge = page.locator("#lists .litem", has_text="EdgeAI")
    edge.locator("[data-act=view]").click()
    second_id = rows.first.get_attribute("data-id")
    rows.first.locator("[data-act=pick-lists]").click()
    page.locator("#popover .opt.danger").click()
    check("unstar from the row menu", page.locator("#nUnstar").inner_text() == "2")
    marked = sorted(names[i] for i in (gone_id, second_id))
    muts = g.mutations
    page.click("#btnReview")
    expect(page.locator("#rvBody h2")).to_have_text("确认要写入 GitHub 的修改", timeout=15000)
    go = page.locator("#rvActions button.primary")
    check("preview lists unstars separately", "取消 star（2" in page.locator("#rvUnstarHead").inner_text()
          and sorted(page.locator("#rvUnstar .prepo").all_inner_texts()) == marked
          and "取消 2 个仓库的 star" in page.locator("#rvBody .lead").inner_text())
    check("apply disabled until the unstar is confirmed", go.is_disabled())
    page.screenshot(path=str(OUT / "14-unstar-preview.png"))
    page.check("#rvUnstarOk")
    check("confirming enables apply", go.is_enabled())
    go.click()
    expect(page.locator("#rvBody h2")).to_have_text("已应用到 GitHub", timeout=60000)
    page.locator("#rvActions button.primary").click()
    v = g.view()
    check("stars removed on GitHub", sorted(set(starred_before) - set(v["starred"])) == marked, str(sorted(set(starred_before) - set(v["starred"]))))
    check("unstarred repos are in no list", all(n not in l for n in marked for l in v["lists"].values()))
    check("apply wrote to GitHub and cleared the unstar view", g.mutations > muts and page.locator("#vUnstar").is_hidden())

    # the server refuses an unstar that was not confirmed, even if the page is bypassed
    lists_now = [{"id": l["id"], "name": l["name"], "description": l["description"], "private": l["private"], "items": l["items"]}
                 for l in ui.state_payload(app.baseline)["lists"]]
    victim = next(r.id for r in app.baseline.repos.values() if r.starred)
    for l in lists_now:
        l["items"] = [i for i in l["items"] if i != victim]
    muts = g.mutations
    app.apply({"lists": lists_now, "unstar": [victim]})
    for _ in range(100):
        if app.job.status != "running":
            break
        time.sleep(0.05)
    check("server refuses unconfirmed unstar", app.job.status == "failed" and "勾选确认" in (app.job.error or "")
          and g.mutations == muts, str(app.job.error))
    page.reload()
    expect(page.locator("#app")).to_be_visible(timeout=15000)

    page.click("#btnBackups")
    expect(page.locator("#bkList .snap").first).to_be_visible(timeout=10000)
    page.locator("#bkList .snap").first.locator("button").click()
    expect(page.locator("#rvBody h2")).to_contain_text("恢复到", timeout=15000)
    check("restore preview re-stars them first", "重新 star（2" in page.locator("#rvBody").inner_text()
          and page.locator("#rvActions button.primary").is_enabled())
    page.locator("#rvActions button.primary").click()
    expect(page.locator("#rvBody h2")).to_have_text("已恢复", timeout=60000)
    page.locator("#rvActions button.primary").click()
    check("restore brings the stars back", g.view()["starred"] == starred_before)
    # -- AI assistant drawer (fake AI): each answer edits the draft as one undoable step
    muts = g.mutations
    def count(name: str) -> int:  # text_content: the count is hidden (not removed) while the mouse is over the list
        return int(page.locator("#lists .litem", has_text=name).first.locator(".n").text_content())
    l1, l2 = page.locator("#lists .litem .lname").all_inner_texts()[:2]
    n1, n2 = count(l1), count(l2)
    page.click("#btnChat")
    expect(page.locator("#chat")).to_be_visible()
    expect(page.locator("#chatBackend option").first).to_have_text("Claude Code", timeout=10000)
    check("drawer opens beside the list with examples", page.locator("#chatLog .chat-empty li").count() == 4
          and page.locator("#main").is_visible() and "量化" in page.locator("#chatLog .chat-empty").inner_text())
    ai_msgs = page.locator("#chatLog .msg.ai:not(.pending)")
    page.fill("#chatInput", "请把第二个列表的两个仓库移到第一个")
    page.keyboard.press("Enter")
    expect(ai_msgs).to_have_count(1, timeout=15000)
    reply = ai_msgs.first.inner_text()
    check("reply names lists instead of ids", f"「{l1}」" in reply and " L1" not in reply and "r1" not in reply, reply)
    check("move applied to the draft", count(l1) == n1 + 2 and count(l2) == n2 - 2
          and int(page.locator("#changeCount").inner_text()) > 0, f"{count(l1)} {count(l2)}")
    first = ai_msgs.first
    check("reply rendered as light Markdown", first.locator(".md strong").inner_text() == "2 个仓库"
          and first.locator(".md li").count() == 2, first.inner_html()[:400])
    card = first.locator(".changes")
    head = card.locator(".changes-head").inner_text()
    check("changes shown as cards, one row per list", "改动了 2 个列表" in head and "加入 2" in head and "移出 2" in head
          and card.locator(".change").count() == 2, head)
    row1 = card.locator(".change", has_text=l1)
    check("each row has the list's tags and the repos", row1.locator(".tagc.add").inner_text() == "+2"
          and row1.locator("li.add").count() == 2 and card.locator(".change", has_text=l2).locator(".tagc.del").inner_text() == "−2")
    check("draft-only note under the cards", "还没有写入 GitHub" in first.inner_text())
    page.screenshot(path=str(OUT / "15-ai-assistant.png"))
    row1.locator(".cname").click()
    check("clicking a list name opens that list", l1 in page.locator("#viewTitle").inner_text())
    ai_msgs.first.locator(".undo-turn").click()
    check("undo this step restores the draft", count(l1) == n1 and count(l2) == n2 and "已撤销这一步" in ai_msgs.first.inner_text())
    page.fill("#chatInput", "新建一个列表放没归类的")
    page.click("#chatSend")
    expect(ai_msgs).to_have_count(2, timeout=15000)
    check("create_list adds a new draft list", page.locator("#lists .litem", has_text="Chat Bucket").count() == 1
          and "新建" in page.locator("#lists .litem", has_text="Chat Bucket").inner_text())
    check("history is sent back to the AI", "Conversation so far:" in fake.calls[-1].user
          and "（已改草稿：" in fake.calls[-1].user and "随后被撤销" in fake.calls[-1].user)
    page.fill("#chatInput", "取消第一个仓库的 star")
    page.keyboard.press("Enter")
    expect(ai_msgs).to_have_count(3, timeout=15000)
    check("an unstar from the AI waits for review; the draft is unchanged", ai_msgs.nth(2).locator(".staged-bar").count() == 1
          and page.locator("#vUnstar").is_hidden())
    ai_msgs.nth(2).locator(".stage-apply").click()
    check("unstar via chat marks the repo", page.locator("#nUnstar").inner_text() == "1")
    page.click("#vUnstar")
    check("unstar view says it is not on GitHub yet", "还没有写入 GitHub" in page.locator("#unstarPending").inner_text())
    page.fill("#chatInput", "怎么移？")
    page.keyboard.press("Enter")
    expect(ai_msgs).to_have_count(4, timeout=15000)
    check("a question changes nothing", ai_msgs.nth(3).locator(".changes").count() == 0)
    chat_w = lambda: round(page.locator("#chat").bounding_box()["width"])  # noqa: E731
    w0 = chat_w()
    edge = page.locator("#chatResize").bounding_box()
    page.mouse.move(edge["x"] + edge["width"] / 2, edge["y"] + 300)
    page.mouse.down()
    page.mouse.move(edge["x"] - 200, edge["y"] + 300, steps=6)
    page.mouse.up()
    w1 = chat_w()
    check("drag the left edge to widen the panel", w0 == 400 and 195 <= w1 - w0 <= 205, f"{w0} -> {w1}")
    page.locator("#chatResize").focus()
    page.keyboard.press("ArrowRight")
    w2 = chat_w()
    check("arrow key narrows it by 24 px", w1 - w2 == 24, f"{w1} -> {w2}")
    page.screenshot(path=str(OUT / "16-ai-assistant-wide.png"))
    page.reload()
    expect(page.locator("#app")).to_be_visible(timeout=15000)
    check("drawer closed after reload", page.locator("#chat").is_hidden())
    page.click("#btnChat")
    check("conversation kept after reload", page.locator("#chatLog .msg").count() == 8
          and page.locator("#chatLog .changes").count() == 3)
    check("panel width remembered after reload", chat_w() == w2, str(chat_w()))
    page.locator("#chatResize").dblclick()
    check("double-click restores the default width", chat_w() == 400, str(chat_w()))
    # 「新对话」: a divider; earlier messages stay visible (dimmed) but are no longer sent to the AI
    msgs = page.locator("#chatLog .msg:not(.pending)")
    page.click("#chatNew")
    check("新对话 adds a divider and dims earlier messages", page.locator("#chatLog .chat-divider").count() == 1
          and page.locator("#chatLog .msg.old").count() == 8 and "新对话" in page.locator("#chatContext").inner_text())
    check("新对话 is disabled right after a divider", page.locator("#chatNew").is_disabled())
    page.fill("#chatInput", "怎么移？")
    page.keyboard.press("Enter")
    expect(msgs).to_have_count(10, timeout=15000)
    check("messages before the divider are not sent to the AI", "Conversation so far" not in fake.calls[-1].user,
          fake.calls[-1].user[-300:])
    check("context note counts only the new conversation", "最近 2 条消息" in page.locator("#chatContext").inner_text(),
          page.locator("#chatContext").inner_text())
    # rereading GitHub archives the conversation into the read-only history
    page.click("#chatClose")
    page.click("#btnDiscard")
    page.click("#btnRefresh")
    expect(page.locator("#toast")).to_contain_text("重新读取", timeout=10000)
    page.click("#btnChat")
    check("rereading GitHub archives the conversation", page.locator("#chatLog .msg").count() == 0
          and "历史" in page.locator("#chatLog .chat-empty").inner_text())
    page.click("#chatHistory")
    items = page.locator("#chatLog .hist-item")
    check("history lists the archived conversation", items.count() == 1 and "10 条消息" in items.first.inner_text(),
          items.first.inner_text() if items.count() else "none")
    items.first.click()
    check("an archived conversation is read-only", page.locator("#chatLog .msg").count() == 10
          and page.locator("#chatLog .undo-turn").count() == 0 and page.locator("#chatLog .chat-divider").count() == 1
          and page.locator("#chatForm").is_hidden())
    page.screenshot(path=str(OUT / "17-ai-history.png"))
    page.locator("#chatLog .hist-bar button", has_text="返回列表").click()
    page.reload()
    expect(page.locator("#app")).to_be_visible(timeout=15000)
    page.click("#btnChat")
    page.click("#chatHistory")
    check("history survives a reload", items.count() == 1)
    page.click("#chatClearAll")
    check("clearing everything asks for a second click", "确认清除" in page.locator("#chatClearAll").inner_text()
          and items.count() == 1)
    page.click("#chatClearAll")
    check("clear all empties the conversation", page.locator("#chatLog .msg").count() == 0
          and page.locator("#chatForm").is_visible())
    page.click("#chatHistory")
    check("history is empty after clearing", "还没有存档" in page.locator("#chatLog").inner_text())
    page.click("#chatHistory")
    page.click("#chatClose")
    check("close hides the drawer", page.locator("#chat").is_hidden())
    check("AI assistant never writes to GitHub", g.mutations == muts)
    check("the Chinese page asks for replies in Chinese", "in Simplified Chinese" in fake.calls[-1].system
          and "「预览修改」" in fake.calls[-1].system)
    check("no JS errors", not errors, "\n".join(errors[:10]))

    # -- English: browser language, the switch, server messages and the AI's reply language
    en_ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="en-US")
    ep = en_ctx.new_page()
    ep.on("pageerror", lambda e: errors.append(f"en pageerror: {e}"))
    ep.on("console", lambda m: m.type == "error" and errors.append(f"en console: {m.text}"))
    ep.on("console", lambda m: m.type == "warning" and "missing string" in m.text and errors.append(f"en warn: {m.text}"))
    ep.goto(URL)
    expect(ep.locator("#app")).to_be_visible(timeout=15000)
    check("an English browser gets the English page", ep.locator("#uiLang").input_value() == "en"
          and ep.locator("#viewTitle").inner_text() == "All stars" and ep.evaluate("document.documentElement.lang") == "en"
          and ep.locator("#btnRefresh").inner_text() == "Refresh" and ep.locator("#countLabel").inner_text().endswith("repositories"))
    han = ep.evaluate("""() => { const out = [];
        const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
        while (walk.nextNode()) { const n = walk.currentNode, el = n.parentElement;
          if (el.closest("option[lang=zh-CN], #rows, #lists, #viewTitle, #viewDesc, script")) continue;  // repo/list data
          if (/[\u4e00-\u9fff]/.test(n.textContent)) out.push(n.textContent.trim()); }
        for (const el of document.querySelectorAll("[title], [placeholder], [aria-label]"))
          for (const a of ["title", "placeholder", "aria-label"]) { const v = el.getAttribute(a) || "";
            if (/[\u4e00-\u9fff]/.test(v) && !el.closest("#rows, #lists") && el.id !== "uiLang") out.push(a + ": " + v); }
        return out; }""")
    check("no Chinese left in the English page chrome", not han, str(han[:8]))
    ep.locator("#rows .row").first.locator("input[type=checkbox]").check()
    check("selection bar in English", ep.locator("#countLabel").inner_text() == "1 selected"
          and ep.locator("#bAdd").inner_text() == "Add to list…")
    ep.click("#bAdd")
    check("list picker in English", ep.locator("#popover .ph").inner_text().startswith("Add ")
          and ep.locator("#popover input[type=search]").get_attribute("placeholder") == "Find a list")
    ep.keyboard.press("Escape")
    ep.click("#btnNewList")
    ep.fill("#ldName", "English List")
    ep.click("#ldSave")
    expect(ep.locator("#toast")).to_contain_text("Created “English List”")
    ep.click("#btnReview")
    expect(ep.locator("#rvBody h2")).to_have_text("Confirm the changes to write to GitHub", timeout=15000)
    lead = ep.locator("#rvBody .lead").inner_text()
    check("preview summary in English", lead.startswith("Create 1 list, change the lists of 1 repository.") and "writes in total" in lead, lead)
    ep.locator("#rvActions button", has_text="Cancel").click()
    # switch to Chinese and back: everything redraws, and the choice is remembered in this browser
    ep.select_option("#uiLang", "zh")
    check("switching to 中文 redraws the page", ep.locator("#viewTitle").inner_text() == "全部 star"
          and ep.locator("#btnReview").inner_text().startswith("预览修改") and "新建" in ep.locator("#lists").inner_text()
          and ep.locator("#btnUndo").get_attribute("title") == "撤销 (⌘Z)")
    ep.reload()
    expect(ep.locator("#app")).to_be_visible(timeout=15000)
    check("the language choice survives a reload", ep.locator("#uiLang").input_value() == "zh"
          and ep.locator("#viewTitle").inner_text() == "全部 star")
    ep.select_option("#uiLang", "en")
    check("switching back to English", ep.locator("#viewTitle").inner_text() == "All stars"
          and ep.locator("#saveState").inner_text() == "Draft saved automatically")
    ep.click("#btnDiscard")
    fake.available = fake_codex.available = False
    ep.click("#btnChat")
    expect(ep.locator("#chatNote .warn")).to_contain_text("is not signed in", timeout=10000)
    check("AI setup help comes in English", "Run this in a terminal" in ep.locator("#chatNote").inner_text()
          and ep.locator("#chatBackend option").first.inner_text() == "Claude Code (unavailable)")
    fake.available = fake_codex.available = True
    ep.select_option("#uiLang", "zh")   # a switch fetches the backend status again, in the new language
    expect(ep.locator("#chatLog .chat-empty")).to_contain_text("告诉 AI", timeout=10000)
    ep.select_option("#uiLang", "en")
    ep.select_option("#chatBackend", "codex")
    expect(ep.locator("#chatNote")).to_contain_text("read files on your computer", timeout=10000)
    ep.select_option("#chatBackend", "claude-code")
    expect(ep.locator("#chatSend")).to_be_enabled(timeout=10000)
    ep.fill("#chatInput", "hello")
    ep.click("#chatSend")
    expect(ep.locator("#chatLog .msg.ai").last).to_contain_text("好的", timeout=10000)
    check("the English page asks for replies in English", "in English" in fake.calls[-1].system
          and '"Preview changes"' in fake.calls[-1].system and "Simplified Chinese" not in fake.calls[-1].system)
    ep.screenshot(path=str(OUT / "15-english.png"))
    en_ctx.close()
    # the launcher's #lang= hint is used when this browser has not chosen a language yet
    hint_ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="en-US")
    hp = hint_ctx.new_page(); hp.goto(URL + "&lang=zh")
    expect(hp.locator("#app")).to_be_visible(timeout=15000)
    check("#lang=zh in the link picks Chinese", hp.locator("#viewTitle").inner_text() == "全部 star")
    hint_ctx.close()
    check("no JS errors (English page)", not errors, "\n".join(errors[:10]))

    # -- screenshots: dark + narrow
    dark = browser.new_context(viewport={"width": 1440, "height": 900}, color_scheme="dark")
    dp = dark.new_page(); dp.goto(URL); expect(dp.locator("#app")).to_be_visible(timeout=15000)
    dp.locator("#lists .litem", has_text="EdgeAI").locator("[data-act=view]").click()
    dp.screenshot(path=str(OUT / "09-dark.png"))
    narrow = browser.new_context(viewport={"width": 390, "height": 844})
    np_ = narrow.new_page(); np_.goto(URL); expect(np_.locator("#app")).to_be_visible(timeout=15000)
    np_.screenshot(path=str(OUT / "10-narrow.png"))
    sw = np_.evaluate("document.documentElement.scrollWidth")
    check("no horizontal scroll at 390px", sw <= 390, str(sw))

    # ---------------------------------------------------------------- PR #2: type, colour, layout, a11y
    str_page = browser.new_page()
    bad_str = str_page.evaluate("""([src, used]) => {
        const q = n => n, en = (n, a) => a, enRepos = n => n;
        const S = (new Function("q", "en", "enRepos", "return " + src))(q, en, enRepos);
        const bad = Object.entries(S).filter(([k, v]) => !(Array.isArray(v) && v.length === 2 && typeof v[0] === typeof v[1])).map(([k]) => k);
        return bad.concat(used.filter(k => !(k in S)).map(k => "unknown key " + k)); }""", [STR_SRC, sorted(USED_KEYS)])
    str_page.close()
    check("V12 every STR entry is [zh, en] and every used key exists", not bad_str, str(bad_str[:10]))

    for scheme in ("light", "dark"):
        vc = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN", color_scheme=scheme)
        vp = vc.new_page()
        vp.on("pageerror", lambda e: errors.append(f"{scheme} pageerror: {e}"))
        vp.on("console", lambda m: m.type in ("error", "warning") and ("missing string" in m.text or m.type == "error")
              and errors.append(f"{scheme} console: {m.text}"))
        vp.goto(URL)
        expect(vp.locator("#app")).to_be_visible(timeout=15000)
        clean(vp)
        if scheme == "light":
            ff = vp.evaluate("getComputedStyle(document.body).fontFamily")
            check("V2 body font starts with -apple-system", ff.replace('"', "").startswith("-apple-system"), ff)
            check("V2 tabular numbers everywhere", vp.evaluate("getComputedStyle(document.body).fontVariantNumeric") == "tabular-nums")
            lay = layout(vp)
            check("V7 1440x900 chrome (top bar + sticky header) <= 200px", lay["chrome"] <= 200, str(lay))
            check("V8 1440x900 at least 11 full rows visible", lay["full"] >= 11, str(lay))
            print(f"      measured 1440x900: {lay}", flush=True)
            check("D7 #changeCount at 0 shows '0' in a neutral style", vp.locator("#changeCount").inner_text() == "0"
                  and vp.locator("#changeCount").get_attribute("data-zero") is not None)
            # V11: icon buttons keep their names
            u, r_ = vp.locator("#btnUndo"), vp.locator("#btnRedo")
            check("V11 undo/redo are icon buttons with labels", u.locator("svg").count() == 1 and r_.locator("svg").count() == 1
                  and u.inner_text().strip() == "" and u.get_attribute("aria-label") == "撤销"
                  and r_.get_attribute("aria-label") == "重做" and u.get_attribute("title") == "撤销 (⌘Z)")
            # V13: keyboard focus reaches the controls and shows a 2px ring
            vp.evaluate("document.activeElement && document.activeElement.blur()")
            seen, no_ring = [], []
            for _ in range(80):
                vp.keyboard.press("Tab")
                f = vp.evaluate("""() => { const a = document.activeElement; if (!a || a === document.body) return null;
                    const cs = getComputedStyle(a);
                    const tags = { "#btnBackups": 0, "#btnRefresh": 0, "#btnChat": 0, "#uiLang": 0, ".vbtn": 0, ".lbtn": 0,
                      "#btnNewList": 0, "#q": 0, "#lang": 0, "#sort": 0, "#changedOnly": 0, "#selAll": 0,
                      ".row input[type=checkbox]": 0, ".chip .x": 0, ".chip-add": 0 };
                    const hit = Object.keys(tags).find(s => a.matches(s)) || a.tagName;
                    return [hit, cs.outlineStyle !== "none" && parseFloat(cs.outlineWidth) >= 2]; }""")
                if not f:
                    continue
                seen.append(f[0])
                if not f[1]:
                    no_ring.append(f[0])
                if f[0] == ".chip-add":
                    break
            want = ["#btnBackups", "#btnRefresh", "#btnChat", "#uiLang", ".vbtn", ".lbtn", "#btnNewList", "#q", "#lang",
                    "#sort", "#changedOnly", "#selAll", ".row input[type=checkbox]", ".chip .x", ".chip-add"]
            check("V13 Tab reaches top bar, sidebar, search, filters, row checkbox, chip x and +",
                  all(w in seen for w in want), str([w for w in want if w not in seen]) + " seen " + str(seen[:50]))
            check("V13 every keyboard focus shows a 2px outline", not no_ring, str(no_ring[:10]))
            vp.keyboard.press("Escape")
            chat_btn = vp.locator("#btnChat")
            pressed0 = chat_btn.get_attribute("aria-pressed")
            chat_btn.click()
            pressed1 = chat_btn.get_attribute("aria-pressed")
            vp.click("#chatClose")
            check("V13 #btnChat has aria-pressed in sync with the drawer", pressed0 == "false" and pressed1 == "true"
                  and chat_btn.get_attribute("aria-pressed") == "false", f"{pressed0} {pressed1}")
        # V3 contrast on a clean view, with a selected row, and with the drawer open
        bad = contrast_report(vp)
        vp.locator("#rows .row").nth(1).locator("input[type=checkbox]").check()
        bad += contrast_report(vp)
        vp.click("#bDeselect")
        vp.click("#btnChat")
        expect(vp.locator("#chatLog .chat-empty")).to_be_visible(timeout=10000)
        bad += contrast_report(vp)
        vp.click("#chatClose")
        check(f"V3 {scheme}: text, tokens and 14 chip colours >= 4.5:1", not bad, str(sorted(set(bad))[:12]))
        # V4/V5 gold only means "changed"
        clean(vp)
        hits = gold_hits(vp, ok="")
        check(f"V4 {scheme}: no gold on a clean view (not even #changeCount)", not hits, str(hits[:10]))
        first = vp.locator("#rows .row").first
        first.locator("[data-act=pick-lists]").click()
        vp.locator("#popover .opt").first.click()
        vp.keyboard.press("Escape")
        vp.mouse.move(1, 1)
        hits = gold_hits(vp)
        cc = vp.evaluate("""() => { const p = document.createElement("span"); document.body.append(p);
            const res = v => { p.style.color = v; return getComputedStyle(p).color; };
            const cs = getComputedStyle(document.querySelector("#changeCount"));
            const out = [cs.backgroundColor, res("var(--gold-soft)"), cs.color, res("var(--gold)")]; p.remove(); return out; }""")
        check(f"V5 {scheme}: after a change gold appears only on change markers", not hits
              and vp.locator("#rows .row.changed").count() >= 1 and vp.locator("#changeCount").get_attribute("data-zero") is None,
              str(hits[:10]))
        check(f"V5 {scheme}: #changeCount is gold-soft with gold text when there are changes",
              cc[0] == cc[1] and cc[2] == cc[3], str(cc))
        if scheme == "light":
            # the toast sits over the list, not over the open drawer
            vp.click("#btnChat")
            vp.locator("#rows .row").nth(2).locator("[data-act=pick-lists]").click()
            vp.locator("#popover .opt").first.click()
            vp.keyboard.press("Escape")
            pos = vp.evaluate("""() => { const t = document.querySelector('#toast').getBoundingClientRect(),
                m = document.querySelector('#main').getBoundingClientRect(), c = document.querySelector('#chat').getBoundingClientRect();
                return [t.left + t.width / 2, m.left + m.width / 2, t.right, c.left]; }""")
            check("toast is centred over the list while the drawer is open", abs(pos[0] - pos[1]) <= 2 and pos[2] <= pos[3], str(pos))
            vp.click("#chatClose")
        clean(vp)
        vp.screenshot(path=str(OUT / f"20-pr2-{scheme}.png"))
        vc.close()

    # English at 1440x900 with the AI drawer open: the toolbar stays on one line
    tc = browser.new_context(viewport={"width": 1440, "height": 900}, locale="en-US")
    tp = tc.new_page(); tp.goto(URL); expect(tp.locator("#app")).to_be_visible(timeout=15000)
    clean(tp)
    tp.click("#btnChat")
    band = tp.evaluate("""() => { const r = s => document.querySelector(s).getBoundingClientRect();
        const q = r("#q"), c = r(".toggle"), tb = r(".toolbar");
        return { tb: tb.height, qTop: q.top, qBottom: q.bottom, cTop: c.top, cBottom: c.bottom }; }""")
    check("M1 English toolbar stays single-line with the drawer open", band["tb"] <= 46
          and band["cTop"] < band["qBottom"] and band["cBottom"] > band["qTop"], str(band))
    tc.close()

    # V7 small window, V9 breakpoints
    for w, hgt in ((980, 800), (760, 520)):
        sc = browser.new_context(viewport={"width": w, "height": hgt}, locale="zh-CN")
        sp = sc.new_page(); sp.goto(URL); expect(sp.locator("#app")).to_be_visible(timeout=15000)
        clean(sp)
        ov = overflow(sp)
        check(f"V9 {w}px: no horizontal overflow in the page, top bar or rows", not ov, str(ov[:10]))
        if w == 760:
            lay = layout(sp)
            check("V7 760x520 chrome <= 170px (no banner)", lay["chrome"] <= 170, str(lay))
            print(f"      measured 760x520: {lay}", flush=True)
        sp.screenshot(path=str(OUT / f"21-pr2-{w}.png"))
        sc.close()
    # English chrome at 760 (longer labels) must not overflow either
    ec = browser.new_context(viewport={"width": 760, "height": 520}, locale="en-US")
    ecp = ec.new_page(); ecp.goto(URL); expect(ecp.locator("#app")).to_be_visible(timeout=15000)
    clean(ecp)
    check("V9 760px English: no horizontal overflow", not overflow(ecp), str(overflow(ecp)[:10]))
    check("V11 English icon buttons are labelled", ecp.locator("#btnUndo").get_attribute("aria-label") == "Undo"
          and ecp.locator("#btnRedo").get_attribute("aria-label") == "Redo")
    ec.close()

    # V14 reduced motion: no transition or animation anywhere
    rc = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
    rp = rc.new_page(); rp.goto(URL); expect(rp.locator("#app")).to_be_visible(timeout=15000)
    rp.click("#btnChat")
    moving = rp.evaluate("""() => { const out = [], zero = v => v.split(",").every(x => x.trim() === "auto" || parseFloat(x) === 0);
        for (const el of document.querySelectorAll("*")) for (const ps of [null, "::before", "::after"]) {
          const cs = getComputedStyle(el, ps);
          if (!zero(cs.transitionDuration) || (cs.animationName !== "none" && !zero(cs.animationDuration)))
            out.push((el.id || el.className || el.tagName) + (ps || "")); }
        return [...new Set(out)]; }""")
    check("V14 prefers-reduced-motion: zero transitions and animations", not moving, str(moving[:10]))
    rc.close()

    # in the macOS app (a message handler named starshelf exists) the page marks itself
    ac = browser.new_context(viewport={"width": 1440, "height": 900})
    ac.add_init_script("window.webkit = { messageHandlers: { starshelf: { postMessage: m => (window.__posted = window.__posted || []).push(m) } } };")
    apg = ac.new_page(); apg.goto(URL); expect(apg.locator("#app")).to_be_visible(timeout=15000)
    check("in the app the page has class in-app", apg.evaluate("document.documentElement.classList.contains('in-app')")
          and apg.evaluate("(window.__posted || []).some(m => m.lang)"))
    ac.close()
    plain = browser.new_context().new_page(); plain.goto(URL); expect(plain.locator("#app")).to_be_visible(timeout=15000)
    check("in a browser the page has no in-app class", not plain.evaluate("document.documentElement.classList.contains('in-app')"))
    plain.context.close()
    check("no JS errors or missing strings (PR #2 checks)", not errors, "\n".join(errors[:10]))

    # ---------------------------------------------------------------- PR #3: shortcuts, command bridge, state (K1-K16)
    APP_INIT = ("window.webkit = { messageHandlers: { starshelf: { postMessage: m => "
                "(window.__posted = window.__posted || []).push(JSON.parse(JSON.stringify(m))) } } };")

    def open_page(app_mode: bool, locale: str = "zh-CN"):
        c = browser.new_context(viewport={"width": 1440, "height": 900}, locale=locale)
        if app_mode:
            c.add_init_script(APP_INIT)
        pg = c.new_page()
        pg.on("pageerror", lambda e: errors.append(f"K pageerror: {e}"))
        pg.on("console", lambda m: (m.type == "error" or "missing string" in m.text) and errors.append(f"K console: {m.text}"))
        pg.goto(URL)
        expect(pg.locator("#app")).to_be_visible(timeout=15000)
        clean(pg)
        return c, pg

    def fire(pg, sel, init: dict) -> bool:
        """Dispatch a synthetic keydown on ``sel`` (or the focused element); True if the page called preventDefault."""
        return pg.evaluate("""([sel, init]) => { const el = sel ? document.querySelector(sel) : (document.activeElement || document.body);
            const ev = new KeyboardEvent("keydown", Object.assign({ bubbles: true, cancelable: true }, init));
            el.dispatchEvent(ev); return ev.defaultPrevented; }""", [sel, init])

    def last_state(pg) -> dict:
        pg.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        return pg.evaluate("(() => { const s = (window.__posted || []).filter(m => m.state); return s.length ? s[s.length - 1].state : {}; })()")

    def change(pg, row: int, opt: int = 0) -> None:
        pg.locator("#rows .row").nth(row).locator("[data-act=pick-lists]").click()
        pg.locator("#popover .opt").nth(opt).click()
        pg.keyboard.press("Escape")
        pg.locator("#toast").evaluate("el => el.hidden = true")

    n_changes = lambda pg: int(pg.locator("#changeCount").inner_text())  # noqa: E731
    focused = lambda pg: pg.evaluate("document.activeElement ? (document.activeElement.id || document.activeElement.tagName) : ''")  # noqa: E731

    bc, bp = open_page(False)
    IS_MAC = bp.evaluate("/Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || '')")
    M, MK = ("Meta", "metaKey") if IS_MAC else ("Control", "ctrlKey")
    # K1 "/" focuses the search box; inside it "/" is typed
    bp.locator("body").click(position={"x": 700, "y": 10})
    bp.keyboard.press("/")
    first = focused(bp)
    bp.keyboard.press("/")
    check("K1 / focuses #q, and a second / is typed into it", first == "q" and bp.locator("#q").input_value() == "/",
          f"{first} {bp.locator('#q').input_value()!r}")
    bp.keyboard.press("Escape"); bp.keyboard.press("Escape")
    # K2 (browser) app-only keys are left to the browser
    check("K2 browser: ⌘F, ⌘1, ⌘N, ⌘R are not taken from the browser",
          not any(fire(bp, "body", {"key": k, "code": c, MK: True}) for k, c in (("f", "KeyF"), ("1", "Digit1"), ("n", "KeyN"), ("r", "KeyR"))))
    # K13 cheat sheet in the browser: 14 rows, app-only rows marked, closes with Esc and ⌘/
    bp.keyboard.press(f"{M}+Slash")
    kd = bp.locator("#keysDialog")
    rows_k = kd.locator(".krow")
    check("K13 ⌘/ opens the cheat sheet with one row per registry entry", kd.is_visible() and rows_k.count() == 14, str(rows_k.count()))
    check("K13 browser marks the 5 rows that have no browser key as app-only", kd.locator(".krow .kapp").count() == 5
          and "仅在 Starshelf App 中可用" in kd.inner_text() and kd.locator("kbd.off").count() == 6, kd.inner_text()[:300])
    bp.keyboard.press("Escape")
    closed_esc = not kd.is_visible()
    bp.keyboard.press(f"{M}+Slash"); bp.keyboard.press(f"{M}+Slash")
    check("K13 Esc and ⌘/ close the cheat sheet", closed_esc and not kd.is_visible())
    bp.select_option("#uiLang", "en")
    bp.keyboard.press(f"{M}+Slash")
    en_text = kd.inner_text()
    check("K13 English cheat sheet has no Chinese", "Keyboard shortcuts" in en_text and "Only in the Starshelf app" in en_text
          and not re.search(r"[\u4e00-\u9fff]", en_text), en_text[:200])
    bp.keyboard.press("Escape")
    bp.select_option("#uiLang", "zh")
    bc.close()

    ac, kp = open_page(True)
    check("in the app the search hint shows ⌘F", kp.locator(".search kbd").inner_text() in ("⌘F", "Ctrl+F"))
    # K2 (app) ⌘F focuses and selects the search box, also from the chat input
    kp.fill("#q", "abc"); kp.locator("#q").blur()
    kp.keyboard.press(f"{M}+f")
    sel_all = kp.evaluate("[document.activeElement.id, document.activeElement.selectionStart, document.activeElement.selectionEnd]")
    kp.keyboard.press("Escape"); kp.keyboard.press("Escape")
    kp.click("#btnChat"); kp.locator("#chatInput").focus()
    kp.keyboard.press(f"{M}+f")
    check("K2 app: ⌘F focuses #q and selects its text, also from #chatInput", sel_all == ["q", 0, 3] and focused(kp) == "q", str(sel_all))
    kp.keyboard.press("Escape")
    kp.click("#chatClose")
    # K3 ⌘N opens the list dialog; with a selection it offers to add them; ⌘↩ submits through validation
    kp.locator("#rows .row").first.locator("input[type=checkbox]").check()
    kp.keyboard.press(f"{M}+n")
    ld = kp.locator("#listDialog")
    with_sel = ld.is_visible() and kp.locator("#ldWithWrap").is_visible()
    kp.keyboard.press(f"{M}+Enter")
    empty_err = kp.locator("#ldErr").is_visible() and ld.is_visible()
    kp.fill("#ldName", "Shortcut List")
    kp.keyboard.press(f"{M}+Enter")
    check("K3 ⌘N opens the list dialog (with 'also add'), ⌘↩ validates then saves", with_sel and empty_err and not ld.is_visible()
          and kp.locator("#lists .litem", has_text="Shortcut List").count() == 1, f"{with_sel} {empty_err}")
    clean(kp)
    # K4 ⌘1/⌘2 switch views; ⌘3 without marks does nothing
    title = lambda: kp.locator("#viewTitle").inner_text()  # noqa: E731
    kp.keyboard.press(f"{M}+2"); t2 = title()
    kp.keyboard.press(f"{M}+3"); t3 = title()
    kp.keyboard.press(f"{M}+1"); t1 = title()
    check("K4 ⌘2 / ⌘3 (no marks: no change) / ⌘1", t2 == "不在任何列表" and t3 == "不在任何列表" and t1 == "全部 star", f"{t2} {t3} {t1}")
    # K5 ⌘I opens the drawer with the focus in the input; again closes it and returns the focus
    kp.keyboard.press(f"{M}+i")
    opened = kp.locator("#chat").is_visible() and focused(kp) == "chatInput" and kp.locator("#btnChat").get_attribute("aria-pressed") == "true"
    kp.keyboard.press(f"{M}+i")
    check("K5 ⌘I toggles the AI drawer and moves the focus", opened and kp.locator("#chat").is_hidden()
          and focused(kp) == "btnChat" and kp.locator("#btnChat").get_attribute("aria-pressed") == "false")
    # K6 ⌘↩ previews only when there are changes
    kp.locator("body").click(position={"x": 700, "y": 10})
    kp.keyboard.press(f"{M}+Enter")
    no_dialog = kp.evaluate("!document.querySelector('dialog[open]')")
    change(kp, 0)
    kp.keyboard.press(f"{M}+Enter")
    expect(kp.locator("#rvBody h2")).to_have_text("确认要写入 GitHub 的修改", timeout=15000)
    check("K6 ⌘↩: nothing with 0 changes, the preview with changes", no_dialog)
    kp.keyboard.press("Escape")
    clean(kp)
    # K7 in the preview ⌘↩ only moves the focus (checkbox, then apply button); nothing is written
    muts = g.mutations
    kp.locator("#rows .row").nth(3).locator("input[type=checkbox]").check()
    kp.click("#bUnstar")
    kp.locator("#toast").evaluate("el => el.hidden = true")
    kp.keyboard.press(f"{M}+Enter")
    expect(kp.locator("#rvUnstarOk")).to_be_visible(timeout=15000)
    kp.keyboard.press(f"{M}+Enter")
    f1 = focused(kp)
    kp.locator("#rvUnstarOk").check()
    kp.keyboard.press(f"{M}+Enter")
    f2 = kp.evaluate("document.activeElement.matches('#rvActions button.primary')")
    kp.wait_for_timeout(300)
    check("K7 ⌘↩ in the preview focuses the confirmation, then Apply, and never writes", f1 == "rvUnstarOk" and f2
          and g.mutations == muts and kp.locator("#rvBody h2").inner_text() == "确认要写入 GitHub 的修改", f"{f1} {f2} {g.mutations - muts}")
    kp.keyboard.press("Escape")
    clean(kp)
    # K8 ⌘R: blocked with changes (toast), refreshes without
    change(kp, 0)
    kp.keyboard.press(f"{M}+r")
    blocked_toast = kp.locator("#toastMsg").inner_text()
    clean(kp)
    kp.keyboard.press(f"{M}+r")
    expect(kp.locator("#toastMsg")).to_have_text("已从 GitHub 重新读取", timeout=15000)
    check("K8 ⌘R is blocked while changes are unapplied", blocked_toast.startswith("有未应用的修改时不能重新读取"), blocked_toast)
    clean(kp)
    # K9 in text fields ⌘Z / ⌘A stay native
    change(kp, 0)
    before = (n_changes(kp), kp.locator("#countLabel").inner_text())
    kp.click("#btnChat")
    native_ok = []
    for sel in ("#q", "#chatInput"):
        kp.locator(sel).focus()
        native_ok += [not fire(kp, None, {"key": "z", "code": "KeyZ", MK: True}), not fire(kp, None, {"key": "a", "code": "KeyA", MK: True})]
    kp.click("#chatClose")
    kp.keyboard.press(f"{M}+n")
    kp.locator("#ldName").focus()
    native_ok += [not fire(kp, None, {"key": "z", "code": "KeyZ", MK: True}), not fire(kp, None, {"key": "a", "code": "KeyA", MK: True})]
    kp.keyboard.press("Escape")
    check("K9 ⌘Z/⌘A in #q, #chatInput and #ldName are left to the text field", all(native_ok)
          and (n_changes(kp), kp.locator("#countLabel").inner_text()) == before, f"{native_ok} {before}")
    # K10 IME composition: no search focus, no send, no close, no preview
    kp.locator("body").click(position={"x": 700, "y": 10})
    ime_slash = fire(kp, "body", {"key": "/", "isComposing": True})
    ime_preview = fire(kp, "body", {"key": "Enter", MK: True, "isComposing": True})
    kp.click("#btnChat")
    kp.fill("#chatInput", "你好")
    sent_before = kp.locator("#chatLog .msg.me").count()
    for init in ({"key": "Enter", "isComposing": True}, {"key": "Enter", "keyCode": 229}, {"key": "Escape", "isComposing": True},
                 {"key": "Enter", MK: True, "isComposing": True}):
        fire(kp, "#chatInput", init)
    check("K10 IME composition keys do nothing", not ime_slash and not ime_preview and focused(kp) == "chatInput"
          and kp.locator("#chatLog .msg.me").count() == sent_before and kp.locator("#chat").is_visible()
          and kp.evaluate("!document.querySelector('dialog[open]')") and kp.locator("#chatInput").input_value() == "你好")
    kp.fill("#chatInput", "")
    kp.click("#chatClose")
    # K11 an open dialog blocks the page shortcuts
    c0, v0 = n_changes(kp), kp.locator("#viewTitle").inner_text()
    kp.keyboard.press(f"{M}+n")
    kp.locator("#ldDesc").focus()
    for k in (f"{M}+z", f"{M}+2", f"{M}+Slash"):
        kp.keyboard.press(k)
    check("K11 with a dialog open ⌘Z, ⌘2 and ⌘/ do nothing", n_changes(kp) == c0 and kp.locator("#viewTitle").inner_text() == v0
          and kp.locator("#listDialog").is_visible() and not kp.locator("#keysDialog").is_visible())
    kp.keyboard.press("Escape")
    clean(kp)
    # K12 Esc closes one layer at a time
    kp.locator("#rows .row").nth(1).locator("input[type=checkbox]").check()
    kp.click("#btnChat")
    kp.locator("#rows .row").nth(2).locator("[data-act=pick-lists]").click()
    layers = []
    kp.keyboard.press("Escape"); layers.append(kp.locator("#popover").is_hidden() and kp.locator("#chat").is_visible())
    kp.keyboard.press(f"{M}+n"); kp.keyboard.press("Escape")
    layers.append(kp.locator("#listDialog").is_hidden() and kp.locator("#chat").is_visible())
    kp.fill("#q", "zzz")
    kp.keyboard.press("Escape"); layers.append(kp.locator("#q").input_value() == "" and focused(kp) == "q")
    kp.keyboard.press("Escape"); layers.append(focused(kp) != "q" and kp.locator("#chat").is_visible())
    kp.locator("#rows .row").nth(1).locator("input[type=checkbox]").check()   # the search filter dropped the hidden selection
    kp.locator("#chatInput").focus()
    kp.keyboard.press("Escape"); layers.append(kp.locator("#chat").is_hidden() and focused(kp) == "btnChat"
                                               and kp.locator("#listhead").get_attribute("class").find("has-sel") >= 0)
    kp.keyboard.press("Escape"); layers.append("has-sel" not in kp.locator("#listhead").get_attribute("class"))
    no_esc_default = fire(kp, "body", {"key": "Escape"})
    check("K12 Esc: popover, dialog, clear search, leave search, drawer, selection", all(layers), str(layers))
    check("K12 Esc with nothing to close is still consumed (no beep in the app)", no_esc_default)
    clean(kp)
    # K14 the command bridge answers
    cmd = lambda c: kp.evaluate("c => window.starshelfCommand(c, 'menu')", c)  # noqa: E731
    r_view = cmd("view.none"); t_view = kp.locator("#viewTitle").inner_text()
    r_bogus = cmd("bogus")
    r_unstar = cmd("view.unstar")
    kp.locator("#q").focus(); r_native = cmd("edit.undo"); kp.locator("#q").blur()
    cmd("view.all")
    change(kp, 0)
    r_refresh = cmd("github.refresh")
    check("K14 starshelfCommand returns ok / unknown / blocked / native",
          (r_view, t_view, r_bogus, r_unstar, r_native, r_refresh) == ("ok", "不在任何列表", "unknown", "blocked", "native", "blocked"),
          str((r_view, t_view, r_bogus, r_unstar, r_native, r_refresh)))
    clean(kp)
    # K15 the reported state follows the page
    st0 = last_state(kp)
    change(kp, 0)
    st1 = last_state(kp)
    kp.keyboard.press(f"{M}+n"); st2 = last_state(kp); kp.keyboard.press("Escape")
    kp.click("#btnChat"); st3 = last_state(kp); kp.click("#chatClose")
    check("K15 state reports: changes, canUndo, modal, chatOpen, view, ready", st0.get("v") == 1 and st0.get("ready") is True
          and st0.get("changes") == 0 and st1.get("changes", 0) > 0 and st1.get("canUndo") is True and st2.get("modal") == "list"
          and st3.get("chatOpen") is True and st3.get("view") == "all" and st3.get("running") is False, f"{st0} {st1} {st2} {st3}")
    burst = kp.evaluate("""() => new Promise(r => { const n0 = (window.__posted || []).length;
        for (let i = 0; i < 30; i++) { document.querySelector("#q").focus(); document.querySelector("#q").blur(); }
        requestAnimationFrame(() => requestAnimationFrame(() => r((window.__posted || []).length - n0))); })""")
    check("K15 the state is reported once per frame, not once per event (60 focus events)", 1 <= burst <= 2, str(burst))
    clean(kp)
    # K16 a key and a menu command each run once
    c0 = n_changes(kp)
    change(kp, 0, 0); c1 = n_changes(kp)
    change(kp, 1, 1); c2 = n_changes(kp)
    kp.locator("body").click(position={"x": 700, "y": 10})
    kp.keyboard.press(f"{M}+z"); after_key = n_changes(kp)
    r_menu = cmd("edit.undo"); after_menu = n_changes(kp)
    check("K16 one ⌘Z = one undo step; one menu command = one more", c2 > c1 > c0 and after_key == c1 and r_menu == "ok"
          and after_menu == c0, f"{c0} {c1} {c2} {after_key} {after_menu}")
    clean(kp)
    # ---------------------------------------------------------------- PR #15: P0 quick wins (P1-P5)
    rows = kp.locator("#rows .row")
    label = lambda: kp.locator("#countLabel").inner_text()  # noqa: E731
    name_of = lambda loc: loc.locator("a.name").inner_text().strip()  # noqa: E731
    clean(kp)
    kp.click(".vbtn[data-view=all]")
    # P1 the selection survives searches; the label counts the hidden ones; bulk actions use all of them
    search(kp, "paper")
    n_paper = rows.count()
    paper_names = {name_of(rows.nth(i)) for i in range(n_paper)}
    kp.check("#selAll")
    search(kp, "data")
    extra = next(i for i in range(rows.count()) if name_of(rows.nth(i)) not in paper_names)
    shown_sel = kp.locator("#rows .row.sel").count()
    hidden = n_paper - shown_sel
    lab1 = label()
    rows.nth(extra).locator("input[type=checkbox]").check()
    lab2 = label()
    ind = kp.evaluate("[document.querySelector('#selAll').checked, document.querySelector('#selAll').indeterminate]")
    check("P1 a search keeps the selection; the label counts hidden rows", n_paper > 1 and hidden > 0
          and lab1 == f"已选 {n_paper} 个（其中 {hidden} 个当前隐藏）"
          and lab2 == f"已选 {n_paper + 1} 个（其中 {hidden} 个当前隐藏）" and ind == [False, True], f"{lab1} | {lab2} | {ind}")
    search(kp, "")
    check("P1 clearing the search shows every selected row", label() == f"已选 {n_paper + 1} 个"
          and kp.locator("#rows .row.sel").count() == n_paper + 1, label())
    search(kp, "paper")
    kp.uncheck("#selAll")
    check("P1 unticking 'select all' deselects only the visible rows", label() == "已选 1 个（其中 1 个当前隐藏）", label())
    kp.check("#selAll")
    search(kp, "")
    kp.keyboard.press(f"{M}+n")
    kp.fill("#ldName", "Accumulated")
    kp.click("#ldSave")
    acc = kp.locator("#lists .litem", has_text="Accumulated")
    check("P1 a bulk action uses hidden and visible selected rows", acc.locator(".n").inner_text() == str(n_paper + 1),
          acc.locator(".n").inner_text())
    acc.locator("[data-act=view]").click()
    rows.nth(0).locator("input[type=checkbox]").check()
    rows.nth(1).locator("input[type=checkbox]").check()
    search(kp, name_of(rows.nth(0)))
    kp.click("#bRemove")
    check("P1 'remove from list' also removes the hidden selected rows", acc.locator(".n").inner_text() == str(n_paper - 1),
          acc.locator(".n").inner_text())
    search(kp, "")
    kp.keyboard.press("Escape")
    clean(kp)
    kp.click(".vbtn[data-view=all]")
    check("P1 no selection is left after discarding the draft", "已选" not in label(), label())

    # P2 the AI drawer shows the backend's model and note, above any security warning
    kp.click("#btnChat")
    expect(kp.locator("#chatNote .chat-meta")).to_be_visible(timeout=10000)
    meta_cc = kp.locator("#chatNote .chat-meta").inner_text()
    no_warn_cc = kp.locator("#chatNote .warn").count() == 0
    kp.select_option("#chatBackend", "codex")
    order = kp.evaluate("[...document.querySelector('#chatNote').children].map(e => e.className)")
    check("P2 model and note shown for an available backend", meta_cc == "模型：fake-model · Claude Code 的说明" and no_warn_cc,
          meta_cc)
    check("P2 the note stays above the red warning, which is unchanged", order == ["chat-meta", "warn"]
          and kp.locator("#chatNote .warn b").inner_text() != "", str(order))
    kp.select_option("#chatBackend", "claude-code")
    kp.click("#chatClose")

    # P3 the app is told about unapplied changes and about a full set of lists (Swift side checked statically)
    check("P3 Swift shows unapplied changes as the edited dot and a Dock badge, reset with the page state",
          "window?.isDocumentEdited = n > 0" in SWIFT_SRC and "NSApp.dockTile.badgeLabel = n > 0 ? String(n) : nil" in SWIFT_SRC
          and "let n = page.ready ? page.changes : 0" in SWIFT_SRC and "didSet { showUnapplied() }" in SWIFT_SRC)
    check("P3 Swift accepts page messages only over http from 127.0.0.1 on the backend's port",
          'origin.protocol == "http" && origin.host == "127.0.0.1" && origin.port == port' in SWIFT_SRC)

    # P4 list cap: N / 32 next to the heading, New list off and ⌘N blocked at 32
    cap = kp.locator("#listCap")
    n_lists = kp.locator("#lists .litem").count()
    cap0 = cap.inner_text()
    for i in range(32 - n_lists):
        kp.click("#btnNewList")
        kp.fill("#ldName", f"Cap {i}")
        kp.click("#ldSave")
    kp.locator("#toast").evaluate("el => el.hidden = true")
    kp.locator("body").click(position={"x": 700, "y": 10})
    kp.keyboard.press(f"{M}+n")
    full_toast = kp.locator("#toastMsg").inner_text()
    r_new = kp.evaluate("window.starshelfCommand('list.new', 'menu')")
    st_full = last_state(kp)
    check("P4 the sidebar shows the number of lists out of 32", cap0 == f"{n_lists} / 32" and cap.inner_text() == "32 / 32"
          and "full" in (cap.get_attribute("class") or ""), f"{cap0} {cap.inner_text()}")
    check("P4 at 32 lists New list is off, ⌘N and the menu are blocked with GitHub's limit",
          kp.locator("#btnNewList").is_disabled() and not kp.locator("#listDialog").is_visible()
          and full_toast == "GitHub 最多允许 32 个列表。请先删除一个列表，再新建。" and r_new == "blocked"
          and st_full.get("listsFull") is True, f"{full_toast} {r_new} {st_full}")
    kp.locator("#rows .row").first.locator("[data-act=pick-lists]").click()
    kp.locator("#popover .opt", has_text="新建列表").click()
    check("P4 the picker's 'New list…' is blocked too", not kp.locator("#listDialog").is_visible())
    kp.keyboard.press("Escape")
    doomed = kp.locator("#lists .litem", has_text="FunProjects")   # a list that exists on GitHub
    doomed.hover(); doomed.locator("[data-act=edit]").click()
    kp.click("#ldDelete"); kp.click("#ldDelete")
    kp.click("#btnNewList"); kp.fill("#ldName", "Cap again"); kp.click("#ldSave")
    kp.locator("#toast").evaluate("el => el.hidden = true")
    doomed.locator("[data-act=undelete]").click()
    check("P4 restoring a deleted list is blocked at 32 lists", cap.inner_text() == "32 / 32"
          and "doomed" in (doomed.get_attribute("class") or "")
          and kp.locator("#toastMsg").inner_text() == "GitHub 最多允许 32 个列表。请先删除一个列表，再新建。",
          f"{cap.inner_text()} {kp.locator('#toastMsg').inner_text()}")
    clean(kp)
    check("P4 discarding frees the cap again", cap.inner_text() == f"{n_lists} / 32" and kp.locator("#btnNewList").is_enabled()
          and last_state(kp).get("listsFull") is False)

    # P4 search waits for a pause in typing; Esc cancels a pending search
    total = rows.count()
    kp.fill("#q", "paper")
    busy_rows = rows.count()
    kp.keyboard.press("Escape")
    kp.wait_for_timeout(300)
    check("P4 search is debounced and Esc cancels the pending search", busy_rows == total and rows.count() == total
          and kp.locator("#q").input_value() == "" and kp.locator("#rows[aria-busy]").count() == 0, f"{busy_rows} {rows.count()}")
    kp.fill("#q", "paper")
    kp.locator("#q").blur()          # in the search box ⌘A selects its text; outside it selects rows
    kp.keyboard.press(f"{M}+a")
    check("P4 ⌘A right after typing selects the search results, not the old rows", label() == f"已选 {n_paper} 个", label())
    kp.keyboard.press("Escape"); kp.keyboard.press("Escape"); kp.keyboard.press("Escape")
    clean(kp)

    # P5 the app sees "running" as soon as an apply starts
    app.sleep = 0.4   # slow the fake GitHub writes down so the apply is still running when we look
    change(kp, 0)
    change(kp, 1)
    kp.evaluate("window.__posted = []")
    kp.keyboard.press(f"{M}+Enter")
    expect(kp.locator("#rvActions button.primary")).to_be_enabled(timeout=15000)
    kp.locator("#rvActions button.primary").click()
    first_running = kp.evaluate("""() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() =>
        r((window.__posted || []).filter(m => m.state).map(m => m.state.running)))))""")
    expect(kp.locator("#btnReview")).not_to_have_class(re.compile("running"), timeout=30000)
    app.sleep = 0
    kp.wait_for_timeout(200)
    check("P5 the apply reports running: true at once, then false when it ends", first_running[-1:] == [True]
          and last_state(kp).get("running") is False, str(first_running))
    kp.keyboard.press("Escape")
    clean(kp)

    # P4 the sort order is remembered in this browser; a bad stored value falls back
    sc, sp = open_page(False)
    sp.select_option("#sort", "name")
    first_by_name = name_of(sp.locator("#rows .row").first)
    sp.reload()
    expect(sp.locator("#app")).to_be_visible(timeout=15000)
    kept = sp.locator("#sort").input_value()
    same_first = name_of(sp.locator("#rows .row").first) == first_by_name
    sp.evaluate("localStorage.setItem('sl-sort', 'bogus')")
    sp.reload()
    expect(sp.locator("#app")).to_be_visible(timeout=15000)
    check("P4 the sort order survives a reload; an unknown stored value falls back",
          kept == "name" and same_first and sp.locator("#sort").input_value() == "starred", f"{kept} {same_first}")
    # P5 browser cheat sheet: the search row works with "/", so it is not marked app-only
    sp.keyboard.press(f"{M}+Slash")
    srow = sp.locator('#keysDialog .krow[data-id="search.focus"]')
    check("P5 the search row is not marked app-only in a browser (⌘F dimmed, / usable)", srow.locator(".kapp").count() == 0
          and srow.locator("kbd.off").count() == 1 and srow.locator("kbd:not(.off)").count() == 1)
    sp.keyboard.press("Escape")
    sc.close()
    # ---------------------------------------------------------------- PR #16: AI controls and review (A1-A6)
    lst_n = lambda pg, name: int(pg.locator("#lists .litem", has_text=name).locator(".n").inner_text())  # noqa: E731
    blank_op = {"repos": [], "list": "", "to": "", "name": "", "description": ""}
    # A1 HTTP: one turn at a time (409), and stop is idempotent
    fake.delay = 5
    code1, _ = call("POST", "/api/chat", AUTH, {"lists": [], "message": "one"})
    code2, body2 = call("POST", "/api/chat", AUTH, {"lists": [], "message": "two"})
    code3, body3 = call("POST", "/api/chat/cancel", AUTH, {})
    code4, body4 = call("POST", "/api/chat/cancel", AUTH, {})
    check("A1 a second chat turn while one runs -> 409; stop -> cancelled, twice is fine",
          code1 == 200 and code2 == 409 and "Stop" in body2.get("error", "") and code3 == 200
          and body3.get("status") == "cancelled" and code4 == 200 and body4.get("status") == "cancelled",
          f"{code1} {code2} {body2} {code3} {body3.get('status')} {code4}")

    ac2, ap = open_page(False)
    ap.click("#btnChat")
    expect(ap.locator("#chatSend")).to_be_enabled(timeout=10000)
    ai_msgs2 = ap.locator("#chatLog .msg.ai:not(.pending)")
    # A2 Stop during a slow turn: the draft is untouched, the message comes back to the input
    calls0, stopped0 = len(fake.calls), fake.cancelled
    ap.fill("#chatInput", "停止测试消息")
    ap.keyboard.press("Enter")
    expect(ap.locator("#chatStop")).to_be_visible(timeout=10000)
    send_hidden = ap.locator("#chatSend").is_hidden()
    ap.click("#chatStop")
    expect(ap.locator("#chatLog .msg.note")).to_have_text("已停止这一轮。草稿没有改动。", timeout=10000)
    ap.wait_for_timeout(1500)   # a poll that was in flight must not add an answer
    check("A2 Stop replaces Send while the AI works; stopping ends the turn on the server", send_hidden
          and ap.locator("#chatStop").is_hidden() and ap.locator("#chatSend").is_visible()
          and len(fake.calls) == calls0 + 1 and fake.cancelled == stopped0 + 1 and app.chat_job.status == "cancelled")
    check("A2 after Stop: no answer, draft unchanged, message back in the input",
          ai_msgs2.count() == 0 and ap.locator("#changeCount").inner_text() == "0"
          and ap.locator("#chatInput").input_value() == "停止测试消息")
    fake.delay = 0
    ap.fill("#chatInput", "你好")
    ap.keyboard.press("Enter")
    expect(ai_msgs2).to_have_count(1, timeout=15000)
    check("A2 a new turn works after Stop; the stopped message is not sent as history",
          "停止测试消息" not in fake.calls[-1].user, fake.calls[-1].user[-300:])

    # A3 a turn touching 15+ repos waits for review: Apply to draft / Discard
    def big_add(prompt):
        refs, repos = list(list_names(prompt)), chat_repos(prompt)
        ids = [r for r, _, inside in repos if refs[0] not in inside][:16]
        return {"reply": "加 16 个", "operations": [{**blank_op, "op": "add", "repos": ids, "list": refs[0]}]}
    l1 = ap.locator("#lists .litem .lname").first.inner_text()
    n1 = lst_n(ap, l1)
    fake.answer = big_add
    ap.fill("#chatInput", "大改动")
    ap.keyboard.press("Enter")
    expect(ai_msgs2).to_have_count(2, timeout=15000)
    staged = ai_msgs2.nth(1)
    check("A3 a 16-repo turn is shown as a proposal; the draft is unchanged", staged.locator(".staged-bar").count() == 1
          and "+16" in staged.locator(".changes").inner_text() and lst_n(ap, l1) == n1
          and ap.locator("#changeCount").inner_text() == "0" and staged.locator(".undo-turn").count() == 0
          and staged.locator(".undo-list").count() == 0, staged.inner_text()[:300])
    staged.locator(".stage-apply").click()
    check("A3 Apply to draft adds all 16 as one undoable step", lst_n(ap, l1) == n1 + 16
          and staged.locator(".staged-bar").count() == 0 and staged.locator(".undo-turn").is_enabled()
          and staged.locator(".undo-list").count() == 1)
    ap.locator("body").click(position={"x": 700, "y": 10})
    ap.keyboard.press(f"{M}+z")
    check("A3 one Undo takes back the whole applied proposal", lst_n(ap, l1) == n1, str(lst_n(ap, l1)))
    ap.keyboard.press(f"{M}+Shift+z")
    ap.fill("#chatInput", "再来一次")
    ap.keyboard.press("Enter")
    expect(ai_msgs2).to_have_count(3, timeout=15000)
    ai_msgs2.nth(2).locator(".stage-discard").click()
    check("A3 Discard leaves the draft as it was", lst_n(ap, l1) == n1 + 16
          and "已放弃，草稿没有改动" in ai_msgs2.nth(2).inner_text() and ai_msgs2.nth(2).locator(".stage-apply").count() == 0)
    clean(ap)

    # A4 any delete_list or unstar waits for review, even for one item
    def del_list(prompt):
        return {"reply": "删掉第二个", "operations": [{**blank_op, "op": "delete_list", "list": list(list_names(prompt))[1]}]}
    def one_unstar(prompt):
        refs = list(list_names(prompt))
        first = next(r for r, _, inside in chat_repos(prompt) if refs[0] in inside)
        return {"reply": "取消一个", "operations": [{**blank_op, "op": "unstar", "repos": [first]}]}
    l2 = ap.locator("#lists .litem .lname").nth(1).inner_text()
    fake.answer = del_list
    ap.fill("#chatInput", "删列表")
    ap.keyboard.press("Enter")
    expect(ai_msgs2).to_have_count(4, timeout=15000)
    doomed_before = "doomed" in (ap.locator("#lists .litem", has_text=l2).get_attribute("class") or "")
    ai_msgs2.nth(3).locator(".stage-apply").click()
    check("A4 a list deletion waits for review, then Apply marks the list for deletion", not doomed_before
          and "doomed" in (ap.locator("#lists .litem", has_text=l2).get_attribute("class") or ""))
    clean(ap)
    fake.answer = one_unstar
    ap.fill("#chatInput", "取消一个")
    ap.keyboard.press("Enter")
    expect(ai_msgs2).to_have_count(5, timeout=15000)
    ai_msgs2.nth(4).locator(".stage-discard").click()
    check("A4 a single unstar waits for review; Discard leaves nothing marked", ap.locator("#vUnstar").is_hidden()
          and ap.locator("#changeCount").inner_text() == "0")
    fake.answer = None

    # A5 a repo in a change card shows its row: view switched, filters cleared, scrolled and flashed
    ap.fill("#chatInput", "请把第二个列表的两个仓库移到第一个")
    ap.keyboard.press("Enter")
    expect(ai_msgs2).to_have_count(6, timeout=15000)
    move = ai_msgs2.nth(5)
    target = move.locator(".change li.add .rjump").first
    name = target.inner_text()
    ap.click(".vbtn[data-view=none]")
    search(ap, "zzzz-no-match")
    target.click()
    row = ap.locator("#rows .row", has_text=name)
    flashed = "flash" in (row.get_attribute("class") or "")
    try:   # smooth scrolling over a long list takes a moment
        ap.wait_for_function("""n => { const r = [...document.querySelectorAll('#rows .row')].find(x => x.textContent.includes(n));
            if (!r) return false; const b = r.getBoundingClientRect(); return b.top >= 0 && b.bottom <= innerHeight; }""",
                             arg=name, timeout=5000)
        in_view = True
    except Exception:  # noqa: BLE001 - reported by the check below
        in_view = False
    check("A5 clicking a repo in a change card shows and flashes its row", row.count() == 1 and flashed and in_view
          and ap.locator("#q").input_value() == "" and ap.locator("#viewTitle").inner_text() == "全部 star",
          f"{name} flashed={flashed} in_view={in_view} {row.count()}")

    # A6 per-list undo still works after a later manual edit, and is itself undoable
    l1, l2 = ap.locator("#lists .litem .lname").all_inner_texts()[:2]
    a1, a2 = lst_n(ap, l1), lst_n(ap, l2)
    change(ap, 7, 2)                      # a manual edit after the AI step
    whole = move.locator(".undo-turn")
    move.locator(".change", has_text=l1).locator(".undo-list").click()
    check("A6 'Undo this list' reverses only that list, after a manual edit (whole-step undo is blocked)",
          lst_n(ap, l1) == a1 - 2 and lst_n(ap, l2) == a2 and whole.is_disabled()
          and int(ap.locator("#changeCount").inner_text()) > 0, f"{lst_n(ap, l1)} {a1} {lst_n(ap, l2)} {a2}")
    ap.locator("#toast").evaluate("el => el.hidden = true")
    ap.locator("body").click(position={"x": 700, "y": 10})
    ap.keyboard.press(f"{M}+z")
    after_undo = lst_n(ap, l1)
    ap.keyboard.press(f"{M}+Shift+z")
    check("A6 Undo / Redo bring the list's part back and take it out again", after_undo == a1 and lst_n(ap, l1) == a1 - 2,
          f"{after_undo} {lst_n(ap, l1)}")
    move.locator(".change", has_text=l1).locator(".undo-list").click()
    check("A6 nothing left to undo -> a clear note, no change", lst_n(ap, l1) == a1 - 2
          and "已经没有这一步的改动" in ap.locator("#toastMsg").inner_text(), ap.locator("#toastMsg").inner_text())
    clean(ap)
    ac2.close()
    # ---------------------------------------------------------------- PR #18: topics and search prefixes (T1-T9)
    tc, tp = open_page(False)
    _, st_now = call("GET", "/api/state", AUTH)
    base = st_now["baseline"]
    repos_by = {r["id"]: r for r in base["repos"]}
    member = {}
    for l in base["lists"]:
        for rid in l["items"]:
            member.setdefault(rid, []).append(l["name"].lower())
    in_view = [r for r in base["repos"] if r["starred"] or r["id"] in member]
    rows_t = tp.locator("#rows .row")

    def expect_rows(query: str, want: list) -> tuple:
        search(tp, query)
        got = sorted(tp.locator("#rows .row a.name").all_inner_texts())
        return got == sorted(r["full_name"] for r in want), f"{query!r}: {len(got)} rows, want {len(want)}"

    check("T0 the page payload carries topics", repos_by[g.rid("fabrikam/orbit-meadow")]["topics"]
          == TOPIC_REPOS["fabrikam/orbit-meadow"] and all(isinstance(r.get("topics"), list) for r in base["repos"]))
    check("T1 the resting list shows no topic tags", tp.locator(".tag.topic").count() == 0)
    hay = lambda r: (r["full_name"] + " " + (r["description"] or "") + " " + " ".join(r["topics"])).lower()  # noqa: E731
    by_topic = [r for r in in_view if "quantization" in " ".join(r["topics"]) and "quantization" not in
                (r["full_name"] + " " + (r["description"] or "")).lower()]
    ok, why = expect_rows("quantization", [r for r in in_view if "quantization" in hay(r)])
    hit = tp.locator("#rows .row", has_text="fabrikam/orbit-meadow").locator(".tag.topic")
    check("T1 free words also match topics (2 repos match only through a topic)", ok and len(by_topic) == 2, why)
    check("T1 only the matching topics are shown, as plain text", hit.all_inner_texts() == ["quantization"]
          and hit.first.evaluate("e => e.children.length") == 0
          and tp.locator("#rows .row", has_text="contoso-research/cobalt-tundra").locator(".tag.topic").inner_text()
          == "quantization-aware-training", str(hit.all_inner_texts()))
    check("T1 topic tags are not gold", not gold_hits(tp, ok=GOLD_OK), str(gold_hits(tp, ok=GOLD_OK)))
    py = [r for r in in_view if (r["language"] or "").lower() == "python"]
    ok1, why1 = expect_rows("lang:python", py)
    ok2, why2 = expect_rows("LANG:Python", py)
    jup = [r for r in in_view if r["language"] == "Jupyter Notebook"]
    ok3, why3 = expect_rows("lang:jupyter", jup)
    ok4, why4 = expect_rows('lang:"Jupyter Notebook"', jup)
    check("T2 lang: matches the language, case-insensitive, by name start or quoted", ok1 and ok2 and ok3 and ok4 and py and jup,
          " | ".join((why1, why2, why3, why4)))
    llm = [r for r in in_view if "llm related" in member.get(r["id"], [])]
    ok1, why1 = expect_rows('in:"LLM related"', llm)
    ok2, why2 = expect_rows("in:llm", [r for r in in_view if any("llm" in n for n in member.get(r["id"], []))])
    check("T3 in: matches a list name (quoted with a space, or part of it)", ok1 and ok2 and llm, why1 + " | " + why2)
    none = [r for r in in_view if r["id"] not in member]
    ok, why = expect_rows("-in:any", none)
    check("T4 -in:any finds repos in no list (same as the 'not in any list' count)", ok
          and rows_t.count() == int(tp.locator("#nNone").inner_text()), why)
    arch = [r for r in in_view if r["archived"]]
    ok1, why1 = expect_rows("archived", arch)
    ok2, why2 = expect_rows("is:archived", arch)
    check("T5 archived / is:archived find archived repos", ok1 and ok2 and arch, why1 + " | " + why2)
    old = [r for r in in_view if r["pushed_at"] and r["pushed_at"][:4] < "2026"]
    new = [r for r in in_view if r["pushed_at"] and r["pushed_at"][:4] > "2025"]
    may = [r for r in in_view if r["pushed_at"] and r["pushed_at"][:7] < "2026-05"]
    ok1, why1 = expect_rows("pushed:<2026", old)
    ok2, why2 = expect_rows("pushed:>2025", new)
    ok3, why3 = expect_rows("pushed:<2026-05", may)
    check("T6 pushed:<YYYY / >YYYY / <YYYY-MM compare the last push", ok1 and ok2 and ok3 and new and may,
          " | ".join((why1, why2, why3)))
    # Earlier sections reshuffle memberships (no repo may be unlisted here), so derive the list and the
    # year from a listed repo at hand.
    pick = next(r for r in in_view if r["id"] in member and r["pushed_at"])
    lname, yr = member[pick["id"]][0], int(pick["pushed_at"][:4])
    lshown = next(l["name"] for l in base["lists"] if l["name"].lower() == lname)
    combo = [r for r in in_view if any(lname in n for n in member.get(r["id"], [])) and (r["pushed_at"] or "")[:4] == str(yr)]
    ok, why = expect_rows(f'in:"{lshown}" pushed:>{yr - 1} pushed:<{yr + 1}', combo)
    combo2 = [r for r in in_view if (r["language"] or "").lower() == "python" and "edgeai" in member.get(r["id"], [])
              and "demo" in (r["description"] or "").lower()]
    ok2, why2 = expect_rows('demo lang:python in:EdgeAI', combo2)
    check("T7 prefixes and words combine with AND", ok and ok2 and combo and combo2, why + " | " + why2)
    total = len(in_view)
    ok1, why1 = expect_rows("pushed:<20", in_view)
    ok2, why2 = expect_rows("lang:", in_view)
    check("T8 an unfinished prefix filters nothing while typing", ok1 and ok2 and rows_t.count() == total, why1 + " | " + why2)
    title_zh = tp.locator("#q").get_attribute("title")
    tp.select_option("#uiLang", "en")
    title_en, ph_en = tp.locator("#q").get_attribute("title"), tp.locator("#q").get_attribute("placeholder")
    check("T9 the search box tooltip lists the prefixes, in both languages",
          all(x in title_zh for x in ("lang:python", "in:", "-in:any", "archived", "pushed:<2024"))
          and all(x in title_en for x in ("lang:python", "in:", "-in:any", "archived", "pushed:<2024"))
          and not re.search(r"[\u4e00-\u9fff]", title_en + ph_en), title_en)
    tp.select_option("#uiLang", "zh")
    search(tp, "")
    tc.close()
    ac.close()
    check("no JS errors or missing strings (PR #3, #15, #16 and #18 checks)", not errors, "\n".join(errors[:10]))
    browser.close()

server.shutdown()
fails = [r for r in results if not r[1]]
print(f"\n{len(results) - len(fails)}/{len(results)} passed")
sys.exit(1 if fails else 0)
