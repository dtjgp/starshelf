"""Tests for star_lists_ai.py and the /api/chat endpoint (no network, no API key needed)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).parent))
import star_lists as sl  # noqa: E402
import star_lists_ai as ai  # noqa: E402
import star_lists_ui as ui  # noqa: E402
from fake_ai import FakeSuggester  # noqa: E402

sl.set_lang("zh")  # sections 1-4 read the Chinese messages; section 5 covers English
results: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    results.append((name, bool(cond), detail))
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"\n      {detail}"), flush=True)


def raises(fn: Any, text: str) -> bool:
    try:
        fn()
    except ai.AIError as exc:
        return text in str(exc)
    return False


# --------------------------------------------------------------------------- synthetic account
def gone(pid: int, wait: float = 3.0) -> bool:
    """True once process pid no longer exists (an orphan is reaped by init shortly after it dies)."""
    end = time.monotonic() + wait
    while time.monotonic() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        time.sleep(0.05)
    return False


def stop_after(seconds: float) -> threading.Event:
    ev = threading.Event()
    threading.Timer(seconds, ev.set).start()
    return ev


def state() -> sl.State:
    repos = {f"R{i}": sl.RepoInfo(f"R{i}", f"alice/repo{i}", starred=i <= 10, language="Python" if i % 2 else "",
                                  description=f"tool number {i} " + ("x" * 300 if i == 1 else ""))
             for i in range(1, 12)}
    lists = {
        "UL_ai": sl.ListInfo("UL_ai", "AI", "machine learning", items=["R1", "R2", "R3"]),
        "UL_tools": sl.ListInfo("UL_tools", "Tools", items=["R4", "R5"]),
        "UL_old": sl.ListInfo("UL_old", "Old", items=["R6", "R11"]),  # R11 is in a list but not starred
    }
    return sl.State("alice", "2026-10-17T00:00:00+00:00", lists, repos)


BASE = state()
DRAFT = [{"key": l.id, "name": l.name, "description": l.description, "items": list(l.items)} for l in BASE.lists.values()]


# --------------------------------------------------------------------------- 1. chat request, prompt and answers
def chat_req(message: str = "hi", **kw: Any) -> ai.ChatRequest:
    return ai.parse_chat({"lists": DRAFT, "message": message, **kw}, BASE)


c = chat_req("  把它们移到 Tools  ", unstar=["R7", "R11", "nope"],
             history=[{"role": "user", "text": "你好"}, {"role": "assistant", "text": "在"}, {"role": "system", "text": "x"},
                      {"role": "user", "text": "   "}] + [{"role": "user", "text": f"m{i}"} for i in range(20)])
check("chat: message trimmed, unstar only starred known repos", c.message == "把它们移到 Tools" and c.unstar == ["R7"], str(c.unstar))
check("chat: history keeps user/assistant turns, newest 12", len(c.history) == ai.CHAT_HISTORY_MAX
      and c.history[-1] == ("user", "m19") and all(r in ("user", "assistant") for r, _ in c.history))
check("chat: empty message refused", raises(lambda: chat_req("   "), "请先输入"))
cp = ai.build_chat_prompt(c, BASE.repos)
check("chat prompt: lists, repos with memberships, unstar mark", "L1 | AI | machine learning | 3" in cp.user
      and any(l.startswith("r") and "alice/repo7" in l and "in: none" in l and "MARKED TO UNSTAR" in l for l in cp.user.splitlines())
      and any("alice/repo11" in l and "in: L3" in l for l in cp.user.splitlines()), cp.user[:800])
check("chat prompt: conversation then newest message last", cp.user.rstrip().endswith("Newest message from the person:\n把它们移到 Tools")
      and "person: m19" in cp.user and cp.schema is ai.CHAT_SCHEMA and cp.system == ai.chat_system("zh"))
cref = {v: k for k, v in cp.repo_refs.items()}
B = {"repos": [], "list": "", "to": "", "name": "", "description": ""}
res = ai.interpret_chat(c, cp, {"reply": "把 r1 从 L1 移到 N1，L9 不存在", "operations": [
    {**B, "op": "create_list", "list": "N1", "name": "New One", "description": "d"},
    {**B, "op": "move", "repos": [cref["R1"], "r999"], "list": "L1", "to": "N1"},
    {**B, "op": "add", "repos": [cref["R8"]], "list": "L2"},
    {**B, "op": "remove", "repos": [cref["R4"]], "list": "L2"},
    {**B, "op": "rename_list", "list": "L3", "name": "Archive"},
    {**B, "op": "delete_list", "list": "L3"},
    {**B, "op": "unstar", "repos": [cref["R9"]]},
    {**B, "op": "keep_star", "repos": [cref["R7"]]},
    {**B, "op": "add", "repos": [cref["R2"]], "list": "L9"},          # unknown list -> skipped
    {**B, "op": "move", "repos": [cref["R2"]], "list": "L1", "to": "L1"},  # same list -> skipped
    {**B, "op": "create_list", "list": "L1", "name": "clash"},        # reuses an L id -> skipped
    {**B, "op": "fly", "repos": []},                                   # unknown op -> skipped
]})
kinds = [o["op"] for o in res["operations"]]
check("chat ops: valid ones kept in order", kinds == ["create_list", "move", "add", "remove", "rename_list", "delete_list", "unstar", "keep_star"], str(kinds))
mv = res["operations"][1]
check("chat ops: refs mapped to draft keys, repo ids and new-list refs", mv["list"] == "UL_ai" and mv["to"] == "new:N1"
      and mv["repos"] == ["R1"] and res["operations"][0]["list"] == "new:N1" and res["operations"][6]["repos"] == ["R9"])
check("chat ops: invalid steps and ids reported", any("1 个无效的仓库编号" in w for w in res["warnings"])
      and any("4 步操作" in w for w in res["warnings"]), str(res["warnings"]))
check("chat reply: ids become names", res["reply"] == "把 alice/repo1 从 「AI」 移到 「New One」，L9 不存在", res["reply"])
md = ai.interpret_chat(c, cp, {"reply": "已移动  **2 个**：\n- r1 到 L1\n\n\n\n- 完成   了", "operations": []})["reply"]
check("chat reply keeps line breaks (Markdown) and maps ids", md == "已移动 **2 个**：\n- alice/repo1 到 「AI」\n\n- 完成 了", repr(md))
check("chat: a question without operations is fine", ai.interpret_chat(c, cp, {"reply": "哪个列表？", "operations": []})["operations"] == [])
check("chat: nothing at all refused", raises(lambda: ai.interpret_chat(c, cp, {"reply": "", "operations": []}), "没有给出回答"))

# topics: up to five per repo in the prompt, none when a repo has none; the page payload carries them all
TOPIC_BASE = state()
TOPIC_BASE.repos["R2"].topics = ["llm", "agents", "rag", "vision", "speech", "robotics", "extra"]
TOPIC_BASE.repos["R4"].topics = ["cli"]
tp = ai.build_chat_prompt(ai.parse_chat({"lists": DRAFT, "message": "hi"}, TOPIC_BASE), TOPIC_BASE.repos)
line = lambda name: next(l for l in tp.user.splitlines() if f"| {name} |" in l)  # noqa: E731
check("chat prompt: topics appended, at most 5", line("alice/repo2").endswith(" | topics: llm,agents,rag,vision,speech")
      and "robotics" not in tp.user and line("alice/repo4").endswith(" | in: L2 | topics: cli"), line("alice/repo2"))
check("chat prompt: no topics part for a repo without topics", "topics:" not in line("alice/repo3")
      and "topics:" not in ai.build_chat_prompt(chat_req("hi"), BASE.repos).user.split("Repositories", 1)[1]
      .split("\n", 1)[1], line("alice/repo3"))
check("chat prompt: the topics column is described once in the header", "topics: up to 5 GitHub topics" in tp.user)
payload = {r["id"]: r for r in ui.state_payload(TOPIC_BASE)["repos"]}
check("page payload: every repo has its topics (all of them, a list)", payload["R2"]["topics"] == TOPIC_BASE.repos["R2"].topics
      and payload["R3"]["topics"] == [] and all(isinstance(r["topics"], list) for r in payload.values()))

P = cp  # the CLI backend checks below send this chat prompt

# --------------------------------------------------------------------------- 2. CLI backends (fake claude / codex executables)
bindir = Path(tempfile.mkdtemp(prefix="sl_bin_"))
LOG = bindir / "calls.jsonl"
FAKE_CLAUDE = f"""#!{sys.executable}
import json, os, sys
args = sys.argv[1:]
mode = os.environ.get("FAKE_MODE", "")
if args[:2] == ["auth", "status"]:
    print(json.dumps({{"loggedIn": mode != "loggedout", "authMethod": "claude.ai"}}))
    with open({str(LOG)!r}, "a") as f: f.write(json.dumps({{"tool": "claude", "status": True}}) + "\\n")
    sys.exit(0)
stdin = sys.stdin.read()
with open({str(LOG)!r}, "a") as f:
    f.write(json.dumps({{"tool": "claude", "args": args, "stdin": stdin, "cwd": os.getcwd(),
                        "api_key": "ANTHROPIC_API_KEY" in os.environ}}) + "\\n")
if mode == "slow":   # a long turn that also started a helper process; Stop must end both
    import subprocess, time
    kid = subprocess.Popen(["sleep", "30"])
    open({str(bindir / "slow.json")!r}, "w").write(json.dumps({{"pid": os.getpid(), "kid": kid.pid, "cwd": os.getcwd()}}))
    time.sleep(30)
if mode == "error":
    print(json.dumps({{"type": "result", "subtype": "success", "is_error": True, "result": "Usage limit reached"}})); sys.exit(1)
if mode == "garbage":
    print("boom", file=sys.stderr); sys.exit(2)
print(json.dumps({{"type": "result", "subtype": "success", "is_error": False, "result": "",
                  "structured_output": {{"lists": [], "notes": "cc"}},
                  "usage": {{"input_tokens": 5, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": 200, "output_tokens": 77}},
                  "modelUsage": {{"claude-opus-5-5": {{}}}}}}))
"""
FAKE_CODEX = f"""#!{sys.executable}
import json, os, sys
args = sys.argv[1:]
mode = os.environ.get("FAKE_MODE", "")
if args[:2] == ["login", "status"]:
    print("Not logged in" if mode == "loggedout" else "Logged in using ChatGPT", file=sys.stderr); sys.exit(0)
stdin = sys.stdin.read()
schema = open(args[args.index("--output-schema") + 1]).read()
with open({str(LOG)!r}, "a") as f:
    f.write(json.dumps({{"tool": "codex", "args": args, "stdin": stdin, "cwd": os.getcwd(), "schema": schema,
                        "api_key": "OPENAI_API_KEY" in os.environ, "path0": os.environ["PATH"].split(os.pathsep)[0]}}) + "\\n")
if mode == "slow":   # a long turn that also started a helper process; Stop must end both
    import subprocess, time
    kid = subprocess.Popen(["sleep", "30"])
    open({str(bindir / "slow.json")!r}, "w").write(json.dumps({{"pid": os.getpid(), "kid": kid.pid, "cwd": os.getcwd()}}))
    time.sleep(30)
print(json.dumps({{"type": "thread.started", "thread_id": "t"}}))
if mode == "error":
    print(json.dumps({{"type": "turn.failed", "error": {{"message": "usage limit"}}}})); sys.exit(1)
open(args[args.index("-o") + 1], "w").write(json.dumps({{"lists": [], "notes": "cx"}}))
print("not json at all")
print(json.dumps({{"type": "turn.completed", "usage": {{"input_tokens": 900, "output_tokens": 40}}}}))
"""
for name, text in (("claude", FAKE_CLAUDE), ("codex", FAKE_CODEX)):
    (bindir / name).write_text(text)
    (bindir / name).chmod(0o755)


def log() -> list[dict[str, Any]]:
    return [json.loads(l) for l in LOG.read_text().splitlines()] if LOG.exists() else []


saved_env = {k: os.environ.get(k) for k in ("STAR_LISTS_CLAUDE_BIN", "STAR_LISTS_CODEX_BIN", "ANTHROPIC_API_KEY",
                                            "OPENAI_API_KEY", "FAKE_MODE")}
try:
    os.environ.update({"STAR_LISTS_CLAUDE_BIN": str(bindir / "claude"), "STAR_LISTS_CODEX_BIN": str(bindir / "codex"),
                       "ANTHROPIC_API_KEY": "sk-should-not-leak", "OPENAI_API_KEY": "sk-should-not-leak"})
    cc, cx = ai.ClaudeCodeSuggester(), ai.CodexSuggester()
    st = cc.status()
    check("claude-code: logged in via subscription", st["available"] and "会员额度" in st["note"] and st["model"] == "opus", str(st))
    cc.status()
    check("claude-code: status is cached", sum(1 for c in log() if c.get("status")) == 1)
    data, usage = cc.complete(P)
    c = log()[-1]
    a = c["args"]
    check("claude-code: headless with schema", a[:3] == ["-p", "--output-format", "json"]
          and json.loads(a[a.index("--json-schema") + 1]) == ai.CHAT_SCHEMA)
    check("claude-code: no tools, no MCP, no user settings, no saved session",
          a[a.index("--tools") + 1] == "" and "--strict-mcp-config" in a and a[a.index("--setting-sources") + 1] == "project"
          and "--no-session-persistence" in a, str(a))
    check("claude-code: our system prompt and model/effort", a[a.index("--system-prompt") + 1] == ai.chat_system("zh")
          and a[a.index("--model") + 1] == "opus" and a[a.index("--effort") + 1] == "medium")
    check("claude-code: prompt on stdin, temp folder, API key not passed", c["stdin"] == P.user
          and "starshelf-ai-" in c["cwd"] and c["api_key"] is False, str({k: c[k] for k in ("cwd", "api_key")}))
    check("claude-code: answer and usage", data == {"lists": [], "notes": "cc"} and usage == {
        "backend": "claude-code", "model": "claude-opus-5-5", "input_tokens": 1205, "output_tokens": 77}, str(usage))
    os.environ["FAKE_MODE"] = "error"
    check("claude-code: CLI error shown", raises(lambda: cc.complete(P), "Usage limit reached"))
    os.environ["FAKE_MODE"] = "garbage"
    check("claude-code: crash shows stderr", raises(lambda: cc.complete(P), "boom"))
    os.environ["FAKE_MODE"] = "loggedout"
    st = ai.ClaudeCodeSuggester().status()
    check("claude-code: logged out explains login", not st["available"] and "claude" in st["setup"])
    st = ai.CodexSuggester().status()
    check("codex: logged out explains login", not st["available"] and "codex login" in st["setup"])
    os.environ["FAKE_MODE"] = ""
    st = cx.status()
    check("codex: logged in via ChatGPT, with security warning", st["available"] and "ChatGPT" in st["note"]
          and "读取你电脑上的文件" in st["warning"], str(st))
    data, usage = cx.complete(P)
    c = log()[-1]
    a = c["args"]
    check("codex: read-only, ephemeral, no user config", a[0] == "exec" and a[a.index("--sandbox") + 1] == "read-only"
          and {"--ephemeral", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check", "--json"} <= set(a), str(a))
    check("codex: schema file and stdin prompt", json.loads(c["schema"]) == ai.CHAT_SCHEMA and a[-1] == "-"
          and c["stdin"].startswith(ai.CodexSuggester.PREFACE) and P.user in c["stdin"])
    check("codex: temp folder, its own folder first on PATH, API key not passed",
          "starshelf-ai-" in c["cwd"] and c["path0"] == str(bindir) and c["api_key"] is False)
    check("codex: answer and usage from events", data == {"lists": [], "notes": "cx"}
          and usage["input_tokens"] == 900 and usage["output_tokens"] == 40)
    os.environ["FAKE_MODE"] = "error"
    check("codex: failure message shown", raises(lambda: cx.complete(P), "usage limit"))
    os.environ["STAR_LISTS_CLAUDE_BIN"] = str(bindir / "missing")
    check("missing CLI reported", not ai.ClaudeCodeSuggester().status()["available"]
          and raises(lambda: ai.ClaudeCodeSuggester().complete(P), "没有找到"))
    os.environ["CLAUDE_CODE_SESSION_ID"] = "parent"
    os.environ["CLAUDECODE"] = "1"
    env = ai.cli_env(str(bindir / "claude"), ai.ClaudeCodeSuggester.DROP_ENV)
    os.environ.pop("CLAUDE_CODE_SESSION_ID"); os.environ.pop("CLAUDECODE")
    check("parent Claude session variables are not passed on", "CLAUDE_CODE_SESSION_ID" not in env and "CLAUDECODE" not in env
          and "ANTHROPIC_API_KEY" not in env)
    check("only subscription backends: Claude Code, then Codex, then Antigravity",
          [b.id for b in ai.default_backends()] == ["claude-code", "codex", "antigravity"])

    # Stop: the CLI, the processes it started and its temp folder are gone; no answer is used
    os.environ.update({"FAKE_MODE": "slow", "STAR_LISTS_CLAUDE_BIN": str(bindir / "claude"),
                       "STAR_LISTS_CODEX_BIN": str(bindir / "codex")})
    for name, backend in (("claude", ai.ClaudeCodeSuggester()), ("codex", ai.CodexSuggester())):
        info = bindir / "slow.json"
        if info.exists():
            info.unlink()
        t0 = time.monotonic()
        try:
            backend.complete(P, cancel_event=stop_after(0.6))
            err = "no error"
        except ai.AICancelled as exc:
            err = "cancelled:" + str(exc)
        except Exception as exc:  # noqa: BLE001
            err = repr(exc)
        took = time.monotonic() - t0
        d = json.loads(info.read_text()) if info.exists() else {}
        check(f"{name}: Stop ends a slow turn at once with AICancelled", err.startswith("cancelled:") and took < 4,
              f"{err} {took:.1f}s")
        check(f"{name}: Stop kills the CLI and the process it started, and removes the temp folder",
              d and gone(d["pid"]) and gone(d["kid"]) and not os.path.exists(d["cwd"]), str(d))
    os.environ["FAKE_MODE"] = ""
    try:
        ai.ClaudeCodeSuggester().complete(P, cancel_event=threading.Event())
        ok = True
    except Exception as exc:  # noqa: BLE001
        ok = False
        print(exc)
    check("claude: an unset stop signal changes nothing", ok)
finally:
    for k, v in saved_env.items():
        os.environ.pop(k, None)
        if v is not None:
            os.environ[k] = v

# --------------------------------------------------------------------------- 2b. Antigravity backend (fake agy executable)
# The fake reads its mode from a file: the agy child environment is an allowlist, so FAKE_MODE would not reach it.
agy_dir = Path(tempfile.mkdtemp(prefix="sl_agy_"))
AGY_LOG, AGY_MODE = agy_dir / "calls.jsonl", agy_dir / "mode"
AGY_HOME = agy_dir / "home"
(AGY_HOME / ".local/bin").mkdir(parents=True)
LEAK_MARK = "LEAK-MARK-42"
AGY_SENTINELS = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_GENAI_USE_VERTEXAI",
                 "GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION", "ANTIGRAVITY_SESSION_ID", "AGY_TOKEN", "GCLOUD_PROJECT",
                 "CLOUDSDK_CONFIG", "VERTEX_LOCATION", "GH_TOKEN", "GITHUB_TOKEN", "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
                 "CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CODEX_HOME", "MY_SERVICE_SECRET", "SOME_PASSWORD",
                 "STARSHELF_UNKNOWN_VAR", "XDG_API_KEY", "XDG_SECRET_TOKEN")
FAKE_AGY = r'''#!@PY@
import json, os, sys, time
args = sys.argv[1:]
mode = open(@MODE@).read().strip() if os.path.exists(@MODE@) else ""
SENT = @SENT@
LEAK_MARK = @MARK@
def record(entry):
    entry.update({"env_leaks": [k for k in SENT if k in os.environ],
                  "path0": os.environ.get("PATH", "").split(os.pathsep)[0], "home": os.environ.get("HOME"),
                  "lang": os.environ.get("LANG"), "no_proxy": os.environ.get("NO_PROXY"), "lc_all": os.environ.get("LC_ALL"), "tmpdir": "TMPDIR" in os.environ,
                  "cwd": os.getcwd(), "cwd_files": sorted(os.listdir(os.getcwd()))})
    with open(@LOG@, "a") as f:
        f.write(json.dumps(entry) + "\n")
if args[:1] == ["usage"]:
    record({"kind": "usage", "args": args, "stdin": sys.stdin.read()})
    if mode == "usage_slow":
        time.sleep(5)
    if mode == "unauth":
        print("Error: authentication required. Please sign in. " + LEAK_MARK, file=sys.stderr); sys.exit(1)
    if mode == "usage_rc":
        print("network unreachable " + LEAK_MARK, file=sys.stderr); sys.exit(3)
    if mode == "usage_garbage":
        print("not json " + LEAK_MARK); sys.exit(0)
    if mode == "usage_list":
        print("[]"); sys.exit(0)
    good = {"conversation_id": "c", "status": "SUCCESS", "response": LEAK_MARK, "duration_seconds": 0, "num_turns": 0,
            "usage": {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "cache_read_tokens": 0, "total_tokens": 0},
            "command": {"name": "usage", "data": {"description": LEAK_MARK, "groups": [{"name": "g", "description": LEAK_MARK,
                        "buckets": [{"id": "b", "name": "n", "description": "", "window": "5h",
                                     "remaining_fraction": 0.5, "reset_time": "t"}]}]}}}
    if mode == "usage_status":
        good["status"] = "ERROR"
    elif mode == "usage_cmd":
        good["command"]["name"] = "models"
    elif mode == "usage_empty":
        good["command"]["data"]["groups"] = []
    elif mode == "usage_nodata":
        good["command"]["data"] = "x"
    elif mode == "usage_badgroup":
        good["command"]["data"]["groups"] = ["x"]
    print(json.dumps(good)); sys.exit(0)
stdin = sys.stdin.read()
def opt(name):
    return args[args.index(name) + 1] if name in args else None
def content(path):
    return open(path).read() if path and os.path.isfile(path) else None
record({"kind": "turn", "args": args, "stdin": stdin, "schema_path": opt("--json-schema"),
        "settings_path": opt("--settings"), "schema": content(opt("--json-schema")),
        "settings": content(opt("--settings"))})
# Like the real agy: every stdin line must be an NDJSON message with "event": "user".
for line in stdin.splitlines():
    try:
        msg = json.loads(line)
    except ValueError:
        print("error: stream input is not valid JSON", file=sys.stderr); sys.exit(1)
    if not isinstance(msg, dict) or "event" not in msg:
        print('error: stream input message is missing the "event" field', file=sys.stderr); sys.exit(1)
    if msg["event"] != "user" or not isinstance((msg.get("message") or {}).get("content"), str):
        print("error: unsupported stream input message", file=sys.stderr); sys.exit(1)
def emit(ev):
    print(json.dumps(ev, ensure_ascii=False), flush=True)
B = {"to": "", "name": "", "description": ""}
answer = {"reply": "已把 r1 加进 L2", "operations": [{**B, "op": "add", "repos": ["r1", "r999"], "list": "L2"}]}
# Real agy event shapes: {"event": ..., <event name>: {...}}; the result envelope is nested.
env = {"conversation_id": "c", "status": "SUCCESS", "response": json.dumps(answer), "duration_seconds": 3,
       "num_turns": 1, "structured_output": answer, "json_schema": {},
       "usage": {"input_tokens": 1200, "output_tokens": 80, "thinking_tokens": 500, "cache_read_tokens": 300,
                 "total_tokens": 2080}}
result = {"event": "result", "result": env}
emit({"event": "init", "conversation_id": "c", "init": {}})
emit({"event": "step_update", "step_update": {"status": "running"}})
if mode == "slow":
    time.sleep(5)
if mode == "response_only":
    env.pop("structured_output"); env["response"] = json.dumps({"reply": "from response", "operations": []})
elif mode == "legacy_type":        # the old guess: "type" instead of "event"
    result = {"type": "result", "result": env}
elif mode == "legacy_type_flat":
    result = {"type": "result", **env}
elif mode == "flat":               # "event": "result" without the nested result object
    result = {"event": "result", **env}
elif mode == "status_error":
    env["status"] = "ERROR"; env["response"] = LEAK_MARK
elif mode == "rc_nonzero":
    emit(result); print(LEAK_MARK, file=sys.stderr); sys.exit(1)
elif mode == "malformed":
    print("garbage " + LEAK_MARK)
elif mode == "no_result":
    print(LEAK_MARK, file=sys.stderr); sys.exit(0)
elif mode == "two_results":
    emit(result)
elif mode == "non_object":
    env.pop("structured_output"); env["response"] = "[1, 2]"
elif mode == "bad_response":
    env.pop("structured_output"); env["response"] = "not json " + LEAK_MARK
elif mode == "structured_non_dict":
    env["structured_output"] = [1]
elif mode == "bad_usage":
    env["usage"] = {"input_tokens": "x", "output_tokens": -5}
elif mode == "bool_usage":
    env["usage"] = {"input_tokens": True, "output_tokens": False}
elif mode == "no_usage":
    env.pop("usage")
emit(result)
'''
FAKE_AGY = (FAKE_AGY.replace("@PY@", sys.executable).replace("@MODE@", repr(str(AGY_MODE)))
            .replace("@LOG@", repr(str(AGY_LOG))).replace("@SENT@", repr(AGY_SENTINELS)).replace("@MARK@", repr(LEAK_MARK)))
AGY_BIN = bindir / "agy"
for path in (AGY_BIN, AGY_HOME / ".local/bin/agy"):
    path.write_text(FAKE_AGY)
    path.chmod(0o755)
NOT_EXEC = agy_dir / "agy-not-executable"
NOT_EXEC.write_text(FAKE_AGY)
NOT_EXEC.chmod(0o644)
BROKEN = agy_dir / "agy-broken"          # executable, but the interpreter does not exist -> OSError when started
BROKEN.write_text("#!/nonexistent/interpreter\n")
BROKEN.chmod(0o755)
AGY_SETTINGS = AGY_HOME / ".gemini/antigravity-cli/settings.json"


def agy_mode(mode: str) -> None:
    AGY_MODE.write_text(mode)


def agy_log(kind: str) -> list[dict[str, Any]]:
    return [c for c in ([json.loads(l) for l in AGY_LOG.read_text().splitlines()] if AGY_LOG.exists() else [])
            if c["kind"] == kind]


def agy_fails(fn: Any, text: str) -> tuple[bool, str]:
    """(raised AIError containing text and no secret, message)."""
    try:
        fn()
    except ai.AIError as exc:
        msg = str(exc)
        return text in msg and LEAK_MARK not in msg, msg
    return False, "no error"


EXPECTED_SETTINGS = {"agentMode": "", "toolPermission": "strict", "allowNonWorkspaceAccess": False,
                     "enableTerminalSandbox": True, "useG1Credits": False, "modelProvider": "",
                     "permissions": {"deny": ["command(*)", "read_file(*)", "write_file(*)", "edit_file(*)", "mcp(*)"]}}
FORBIDDEN_FLAGS = {"-p", "--print", "--prompt", "--dangerously-skip-permissions", "--mode", "--add-dir", "--continue",
                   "-c", "--conversation", "--resume", "-r", "--remote-agent", "--remote-control", "--project",
                   "--new-project", "--prompt-interactive", "-i", "--agent"}
agy_keys = ("STAR_LISTS_AGY_BIN", "STAR_LISTS_AGY_MODEL", "STAR_LISTS_CLAUDE_BIN", "STAR_LISTS_CODEX_BIN", "HOME", "PATH",
            "LANG", "LC_ALL", "TMPDIR", "NO_PROXY") + AGY_SENTINELS
saved_env = {k: os.environ.get(k) for k in agy_keys}
real_time = ai.time
try:
    os.environ.update({k: LEAK_MARK for k in AGY_SENTINELS})
    os.environ.update({"HOME": str(AGY_HOME), "LANG": "zh_CN.UTF-8", "LC_ALL": "zh_CN.UTF-8",
                       "TMPDIR": tempfile.gettempdir(), "STAR_LISTS_AGY_BIN": str(AGY_BIN), "NO_PROXY": "localhost"})
    os.environ.pop("STAR_LISTS_AGY_MODEL", None)
    agy_mode("")

    # -- model and binary discovery
    check("agy: id, default model", ai.AntigravitySuggester.id == "antigravity"
          and ai.AntigravitySuggester().model == "gemini-4-neon-high" == ai.AGY_DEFAULT_MODEL)
    os.environ["STAR_LISTS_AGY_MODEL"] = "gemini-4-carbon-medium"
    check("agy: STAR_LISTS_AGY_MODEL overrides the default, the constructor overrides both",
          ai.AntigravitySuggester().model == "gemini-4-carbon-medium"
          and ai.AntigravitySuggester(model="gemini-4-hydrogen-low").model == "gemini-4-hydrogen-low")
    os.environ["STAR_LISTS_AGY_MODEL"] = ""
    check("agy: empty model variable means the default", ai.AntigravitySuggester().model == "gemini-4-neon-high")
    os.environ.pop("STAR_LISTS_AGY_MODEL")
    check("agy: STAR_LISTS_AGY_BIN override is used", ai.find_cli("agy", "STAR_LISTS_AGY_BIN") == str(AGY_BIN))
    for label, bad in (("missing file", agy_dir / "nope"), ("not executable", NOT_EXEC), ("directory", agy_dir)):
        os.environ["STAR_LISTS_AGY_BIN"] = str(bad)
        st = ai.AntigravitySuggester().status()
        check(f"agy: invalid override ({label}) is unavailable, no silent fallback",
              ai.find_cli("agy", "STAR_LISTS_AGY_BIN") is None and not st["available"]
              and st["reason"] == "没有找到 Antigravity（agy 命令）。" and any("agy" in x for x in st["setup"]), str(st))
    os.environ["STAR_LISTS_CLAUDE_BIN"] = str(agy_dir)
    check("claude-code: a directory override is not a CLI either", ai.find_cli("claude", "STAR_LISTS_CLAUDE_BIN") is None)
    os.environ.pop("STAR_LISTS_CLAUDE_BIN")
    os.environ.pop("STAR_LISTS_AGY_BIN")
    os.environ["PATH"] = "/usr/bin:/bin"   # what an app started from Finder gets
    found = ai.find_cli("agy", "STAR_LISTS_AGY_BIN")
    st = ai.AntigravitySuggester().status()
    check("agy: Finder's short PATH still finds ~/.local/bin/agy", found == str(AGY_HOME / ".local/bin/agy")
          and st["available"], f"{found} {st}")
    os.environ["PATH"] = saved_env["PATH"] or "/usr/bin:/bin"
    os.environ["STAR_LISTS_AGY_BIN"] = str(AGY_BIN)

    # -- quota-free status check
    if AGY_LOG.exists():
        AGY_LOG.unlink()
    st = ai.AntigravitySuggester().status()
    u = agy_log("usage")
    check("agy: signed in -> available, label/provider/model", st["available"] and st["id"] == "antigravity"
          and st["label"] == "Antigravity" and st["provider"] == "Google" and st["model"] == "gemini-4-neon-high"
          and st["reason"] == "" and st["setup"] == [], str(st))
    check("agy: status runs only `agy usage --json`, never a model turn", len(u) == 1 and u[0]["args"] == ["usage", "--json"]
          and not agy_log("turn"), str(u))
    check("agy: status check gets no stdin, an empty temp folder and a clean environment",
          u[0]["stdin"] == "" and "starshelf-ai-" in u[0]["cwd"] and u[0]["cwd_files"] == []
          and u[0]["env_leaks"] == [] and u[0]["path0"] == str(bindir) and u[0]["home"] == str(AGY_HOME), str(u[0]))
    check("agy: status timeout is short", ai.AntigravitySuggester.STATUS_TIMEOUT == 10)
    check("agy: note about plan usage, warning about tools / MCP / sandbox", "Antigravity 账号" in st["note"]
          and "无法确认" in st["warning"] and "MCP" in st["warning"] and "终端沙箱" in st["warning"]
          and "只读" in st["warning"] and "Claude Code" in st["warning"] and LEAK_MARK not in json.dumps(st), str(st))
    agy_mode("unauth")
    st = ai.AntigravitySuggester().status()
    check("agy: explicit 'authentication required' -> not signed in, with sign-in steps",
          not st["available"] and st["reason"] == "Antigravity 还没有登录。" and any("agy" in x for x in st["setup"])
          and LEAK_MARK not in json.dumps(st), str(st))
    for mode in ("usage_rc", "usage_status", "usage_garbage", "usage_list", "usage_cmd", "usage_empty", "usage_nodata",
                 "usage_badgroup", "usage_slow"):
        agy_mode(mode)
        s = ai.AntigravitySuggester()
        s.STATUS_TIMEOUT = 0.5
        st = s.status()
        check(f"agy: {mode} -> cannot verify sign-in (not 'not signed in')", not st["available"]
              and st["reason"] == "无法确认 Antigravity 的登录状态。" and "agy usage --json" in "\n".join(st["setup"])
              and LEAK_MARK not in json.dumps(st), str(st))
    agy_mode("")
    os.environ["STAR_LISTS_AGY_BIN"] = str(BROKEN)
    st = ai.AntigravitySuggester().status()
    check("agy: a CLI that cannot start -> cannot verify sign-in", not st["available"]
          and st["reason"] == "无法确认 Antigravity 的登录状态。", str(st))
    os.environ["STAR_LISTS_AGY_BIN"] = str(AGY_BIN)

    # -- billing guard (user settings: only key names / types are looked at)
    AGY_SETTINGS.parent.mkdir(parents=True)
    for label, text in (("modelProvider", json.dumps({"modelProvider": "vertex-" + LEAK_MARK})),
                        ("customModelsConfig", json.dumps({"customModelsConfig": {"x": LEAK_MARK}})),
                        ("gcp", json.dumps({"gcp": {"project": LEAK_MARK}})), ("malformed", "{" + LEAK_MARK),
                        ("not an object", "[]")):
        AGY_SETTINGS.write_text(text)
        st = ai.AntigravitySuggester().status()
        check(f"agy: user settings with {label} -> cannot verify plan quota", not st["available"]
              and st["reason"] == "无法确认 Antigravity 使用的是订阅额度。" and LEAK_MARK not in json.dumps(st), str(st))
    n_turns = len(agy_log("turn"))
    for label, text in (("modelProvider", json.dumps({"modelProvider": "vertex-" + LEAK_MARK})),
                        ("customModelsConfig", json.dumps({"customModelsConfig": {"x": LEAK_MARK}})),
                        ("gcp", json.dumps({"gcp": {"project": LEAK_MARK}})), ("malformed", "{" + LEAK_MARK),
                        ("not an object", "[]"), ("unreadable", json.dumps({"model": "x"}))):
        AGY_SETTINGS.write_text(text)
        if label == "unreadable":
            AGY_SETTINGS.chmod(0o000)
        ok, msg = agy_fails(lambda: ai.AntigravitySuggester().complete(P), "无法确认 Antigravity 使用的是订阅额度。")
        AGY_SETTINGS.chmod(0o644)
        check(f"agy: a chat turn re-checks billing ({label}) and never starts agy", ok
              and len(agy_log("turn")) == n_turns, msg)
    AGY_SETTINGS.write_text(json.dumps({"model": "gemini-4-neon-medium", "trustedWorkspaces": [], "modelProvider": ""}))
    check("agy: ordinary user settings are fine", ai.AntigravitySuggester().status()["available"])

    # -- status cache: 60 s per language, failures too (fake clock, no waiting)
    clock = [1000.0]

    class FakeTime:
        @staticmethod
        def time() -> float:
            return clock[0]

    ai.time = FakeTime  # type: ignore[assignment]
    n0 = len(agy_log("usage"))
    s = ai.AntigravitySuggester()
    s.status(); s.status()
    check("agy: status cached for a minute", len(agy_log("usage")) == n0 + 1)
    sl.set_lang("en")
    st_en = s.status()
    sl.set_lang("zh")
    s.status()
    check("agy: cache is per language; switching back reuses it", len(agy_log("usage")) == n0 + 2
          and "Uses your signed-in Antigravity account" in st_en["note"])
    clock[0] += ai.STATUS_TTL + 1
    s.status()
    check("agy: cache expires after the TTL", len(agy_log("usage")) == n0 + 3)
    agy_mode("unauth")
    s = ai.AntigravitySuggester()
    s.status(); s.status()
    check("agy: a failed check is cached too", len(agy_log("usage")) == n0 + 4)
    ai.time = real_time
    agy_mode("")

    # -- one chat turn
    s = ai.AntigravitySuggester()
    data, usage = s.complete(P)
    t = agy_log("turn")[-1]
    a = t["args"]
    check("agy: stream-json in and out, schema file, model, no redundant --effort",
          a[:4] == ["--input-format", "stream-json", "--output-format", "stream-json"]
          and json.loads(t["schema"]) == ai.CHAT_SCHEMA and a[a.index("--model") + 1] == "gemini-4-neon-high"
          and "--effort" not in a, str(a))
    check("agy: slash commands off, terminal sandbox on, print timeout below ours",
          "--disable-slash-commands" in a and "--sandbox" in a and a[a.index("--sandbox") + 1].startswith("--")
          and a[a.index("--print-timeout") + 1] == "14m" == ai.AGY_PRINT_TIMEOUT, str(a))
    check("agy: session settings deny every tool, strict, no credits, no API provider",
          json.loads(t["settings"]) == EXPECTED_SETTINGS, str(t["settings"]))
    check("agy: no dangerous, resume, remote or extra-folder flags", not (FORBIDDEN_FLAGS & set(a)), str(a))
    check("agy: repo text never in argv", not any("alice/repo" in x or "Starshelf" in x for x in a))
    lines = t["stdin"].splitlines()
    ev = json.loads(lines[0]) if lines else {}
    check("agy: stdin is one NDJSON user event with preface, system prompt and request",
          len(lines) == 1 and ev.get("event") == "user" and "type" not in ev
          and ev.get("message", {}).get("content") == ai.AntigravitySuggester.PREFACE + P.system + "\n\n" + P.user
          and "把它们移到 Tools" in ev["message"]["content"], t["stdin"][:300])
    check("agy: runs in an empty temp folder; schema/settings outside it; all removed afterwards",
          "starshelf-ai-" in t["cwd"] and t["cwd_files"] == [] and not t["schema_path"].startswith(t["cwd"] + os.sep)
          and not os.path.exists(t["cwd"]) and not os.path.exists(t["schema_path"])
          and not os.path.exists(t["settings_path"]), str(t["cwd"]))
    check("agy: clean environment (keys, cloud, GitHub, parent sessions, unknown vars); PATH, HOME, locale kept",
          t["env_leaks"] == [] and t["path0"] == str(bindir) and t["home"] == str(AGY_HOME)
          and t["lang"] == "zh_CN.UTF-8" and t["lc_all"] == "zh_CN.UTF-8" and t["tmpdir"], str(t))
    env = ai.agy_env(str(AGY_BIN))
    check("agy: secret-named XDG_* variables dropped, allowlisted proxy settings kept",
          "XDG_API_KEY" not in env and "XDG_SECRET_TOKEN" not in env and env.get("NO_PROXY") == "localhost"
          and t["no_proxy"] == "localhost", str(sorted(env)))
    check("agy: parent environment unchanged", os.environ["GEMINI_API_KEY"] == LEAK_MARK and os.environ["HOME"] == str(AGY_HOME))
    env = ai.cli_env(str(bindir / "claude"), ai.ClaudeCodeSuggester.DROP_ENV)
    check("agy: Claude Code / Codex environment contract unchanged", "ANTHROPIC_API_KEY" not in env
          and "CLAUDECODE" not in env and "STARSHELF_UNKNOWN_VAR" in env
          and "OPENAI_API_KEY" not in ai.cli_env(str(bindir / "codex"), ai.CodexSuggester.DROP_ENV))
    check("agy: structured_output answer, usage without double counting", data["reply"] == "已把 r1 加进 L2"
          and usage == {"backend": "antigravity", "model": "gemini-4-neon-high", "input_tokens": 1200, "output_tokens": 80},
          str(usage))
    ai.AntigravitySuggester(model="gemini-4-custom").complete(P)
    a = agy_log("turn")[-1]["args"]
    check("agy: model without an effort suffix gets --effort medium", a[a.index("--effort") + 1] == "medium"
          and a[a.index("--model") + 1] == "gemini-4-custom", str(a))
    ai.AntigravitySuggester(model="gemini-4-custom", effort="high").complete(P)
    a = agy_log("turn")[-1]["args"]
    check("agy: chosen effort passed when the model has no suffix", a[a.index("--effort") + 1] == "high")
    for m in ("gemini-4-neon-low", "gemini-4-x-medium", "gemini-4-x-xhigh", "claude-opus-5-5-max"):
        ai.AntigravitySuggester(model=m).complete(P)
        a = agy_log("turn")[-1]["args"]
        check(f"agy: {m} already names its effort -> no --effort", "--effort" not in a, str(a))
    agy_mode("response_only")
    check("agy: falls back to JSON in response", s.complete(P)[0] == {"reply": "from response", "operations": []})
    probe = subprocess.run([str(AGY_BIN), "--input-format", "stream-json", "--output-format", "stream-json"],
                           input=json.dumps({"type": "user", "message": {"content": "hi"}}) + "\n",
                           capture_output=True, text=True, cwd=tempfile.gettempdir())
    check("fake agy: like the real one, rejects a stdin message without \"event\"", probe.returncode == 1
          and 'missing the "event" field' in probe.stderr and probe.stdout == "", probe.stderr)
    for mode in ("legacy_type", "legacy_type_flat", "flat"):
        agy_mode(mode)
        ok, msg = agy_fails(lambda: s.complete(P), "Antigravity 没有返回有效结果（退出码 0）。")
        check(f"agy: {mode} result event is not accepted (needs \"event\": \"result\" with a result object)", ok, msg)
    for mode in ("bad_usage", "bool_usage", "no_usage"):
        agy_mode(mode)
        check(f"agy: {mode} -> no invented token counts", s.complete(P)[1] == {"backend": "antigravity",
                                                                             "model": "gemini-4-neon-high"})
    for mode, text in (("status_error", "Antigravity 没有完成（退出码 0）。"), ("rc_nonzero", "Antigravity 没有完成（退出码 1）。"),
                       ("malformed", "Antigravity 没有返回有效结果（退出码 0）。"),
                       ("no_result", "Antigravity 没有返回有效结果（退出码 0）。"),
                       ("two_results", "Antigravity 没有返回有效结果（退出码 0）。"),
                       ("non_object", "Antigravity 返回的内容不是有效的 JSON，请重试。"),
                       ("bad_response", "Antigravity 返回的内容不是有效的 JSON，请重试。"),
                       ("structured_non_dict", "Antigravity 返回的内容不是有效的 JSON，请重试。")):
        agy_mode(mode)
        ok, msg = agy_fails(lambda: s.complete(P), text)
        check(f"agy: {mode} -> fixed error, no raw output", ok, msg)
    agy_mode("slow")
    slow = ai.AntigravitySuggester()
    slow.timeout = 0.5
    ok, msg = agy_fails(lambda: slow.complete(P), "Antigravity")
    check("agy: timeout -> error", ok and "没有完成" in msg, msg)
    t0 = time.monotonic()
    try:
        ai.AntigravitySuggester().complete(P, cancel_event=stop_after(0.5))
        err = "no error"
    except ai.AICancelled:
        err = "cancelled"
    except Exception as exc:  # noqa: BLE001
        err = repr(exc)
    check("agy: Stop ends a slow turn at once with AICancelled", err == "cancelled" and time.monotonic() - t0 < 4,
          f"{err} {time.monotonic() - t0:.1f}s")
    agy_mode("")
    os.environ["STAR_LISTS_AGY_BIN"] = str(BROKEN)
    ok, msg = agy_fails(lambda: ai.AntigravitySuggester().complete(P), "无法启动 Antigravity（agy 命令）。")
    check("agy: CLI that cannot start -> error", ok, msg)
    os.environ["STAR_LISTS_AGY_BIN"] = str(agy_dir / "nope")
    ok, msg = agy_fails(lambda: ai.AntigravitySuggester().complete(P), "没有找到 Antigravity（agy 命令）。")
    check("agy: missing CLI -> error", ok, msg)
    os.environ["STAR_LISTS_AGY_BIN"] = str(AGY_BIN)

    # -- English messages
    sl.set_lang("en")
    st = ai.AntigravitySuggester().status()
    check("agy en: note and warning", "Uses your signed-in Antigravity account" in st["note"]
          and "cannot confirm that all tools and MCP servers are disabled" in st["warning"]
          and "not a global read-only boundary" in st["warning"] and "use Claude Code" in st["warning"], str(st))
    agy_mode("unauth")
    check("agy en: not signed in", ai.AntigravitySuggester().status()["reason"] == "Antigravity is not signed in.")
    agy_mode("usage_rc")
    check("agy en: cannot verify", ai.AntigravitySuggester().status()["reason"] == "Could not verify Antigravity sign-in status.")
    agy_mode("")
    os.environ["STAR_LISTS_AGY_BIN"] = str(agy_dir / "nope")
    st = ai.AntigravitySuggester().status()
    check("agy en: missing", st["reason"] == "Antigravity (the agy command) was not found." and st["setup"])
    os.environ["STAR_LISTS_AGY_BIN"] = str(AGY_BIN)
    AGY_SETTINGS.write_text(json.dumps({"modelProvider": "x"}))
    check("agy en: billing", ai.AntigravitySuggester().status()["reason"]
          == "Could not verify that Antigravity uses your plan quota.")
    AGY_SETTINGS.write_text("{}")
    for mode, text in (("rc_nonzero", "Antigravity did not finish (exit code 1)."),
                       ("two_results", "Antigravity returned no valid result (exit code 0)."),
                       ("bad_response", "Antigravity did not return valid JSON. Please try again.")):
        agy_mode(mode)
        ok, msg = agy_fails(lambda: s.complete(P), text)
        check(f"agy en: {mode} message", ok, msg)
    agy_mode("")
    sl.set_lang("zh")

    # -- /api/chat with three real backends (Claude Code and Codex missing -> Antigravity is the default)
    os.environ["STAR_LISTS_CLAUDE_BIN"] = str(agy_dir / "no-claude")
    os.environ["STAR_LISTS_CODEX_BIN"] = str(agy_dir / "no-codex")
    work3 = Path(tempfile.mkdtemp(prefix="sl_ai3_"))

    def three() -> ui.App:
        a3 = ui.App(None, work3, suggesters=[ai.ClaudeCodeSuggester(), ai.CodexSuggester(), ai.AntigravitySuggester()])
        a3.baseline = BASE
        return a3

    def wait3(a3: ui.App) -> dict[str, Any]:
        for _ in range(200):
            j = a3.chat_status({})
            if j["status"] != "running":
                return j
            time.sleep(0.05)
        return j

    app3 = three()
    j = app3.chat_status({})
    check("api: three backends in order, Antigravity default when the others are missing",
          [b["id"] for b in j["ai"]["backends"]] == ["claude-code", "codex", "antigravity"]
          and j["ai"]["default"] == "antigravity" and j["ai"]["backends"][2]["warning"], str(j)[:400])
    started = app3.start_chat({"lists": DRAFT, "message": "把它们移到 Tools"})
    j = wait3(app3)
    ops = (j.get("result") or {}).get("operations") or []
    check("api: Antigravity turn -> draft operations mapped to keys, invalid ids reported",
          started["backend"] == "antigravity" and started["label"] == "Antigravity" and j["status"] == "done"
          and ops and ops[0]["op"] == "add" and ops[0]["list"] == "UL_tools" and len(ops[0]["repos"]) == 1
          and any("1 个无效的仓库编号" in w for w in j["result"]["warnings"])
          and j["result"]["usage"]["backend"] == "antigravity", json.dumps(j, ensure_ascii=False)[:500])
    check("api: nothing written to the data folder", not any(work3.iterdir()))
    sl.set_lang("en")
    app3.start_chat({"lists": DRAFT, "message": "add it"})
    sl.set_lang("zh")
    j = wait3(app3)
    check("api: background Antigravity turn keeps the request language", j["status"] == "done"
          and "in English" in agy_log("turn")[-1]["stdin"]
          and j["result"]["warnings"] == ["The AI's answer had 1 invalid repository id(s); they were ignored."], str(j)[:300])
    os.environ["STAR_LISTS_CLAUDE_BIN"] = str(bindir / "claude")
    app3 = three()
    picked = app3.start_chat({"lists": DRAFT, "message": "hi", "backend": "antigravity"})
    wait3(app3)
    check("api: Antigravity can be picked explicitly while Claude Code is the default",
          app3.chat_status({})["ai"]["default"] == "claude-code" and picked["backend"] == "antigravity")
    check("api: unknown backend id refused", raises(lambda: app3.start_chat({"lists": DRAFT, "message": "hi",
                                                                            "backend": "gemini"}), "没有这个"))
    agy_mode("unauth")
    os.environ["STAR_LISTS_CLAUDE_BIN"] = str(agy_dir / "no-claude")
    app3 = three()
    ok, msg = agy_fails(lambda: app3.start_chat({"lists": DRAFT, "message": "hi", "backend": "antigravity"}),
                        "Antigravity 还没有登录。")
    check("api: unavailable Antigravity refuses with sign-in steps", ok and "agy" in msg.split("\n", 1)[1], msg)
    check("api: nothing available -> the first backend stays the default", app3.chat_status({})["ai"]["default"] == "claude-code")
    agy_mode("")
finally:
    ai.time = real_time
    for k, v in saved_env.items():
        os.environ.pop(k, None)
        if v is not None:
            os.environ[k] = v
    sl.set_lang("zh")

# --------------------------------------------------------------------------- 3. /api/chat in the app
work = Path(tempfile.mkdtemp(prefix="sl_ai_"))
fake = FakeSuggester(delay=0.2)
other = FakeSuggester(id="other", label="Other")
app = ui.App(None, work, suggesters=[fake, other])  # type: ignore[arg-type]  # no GitHub calls in this section
app.baseline = BASE


def wait(app: ui.App) -> dict[str, Any]:
    for _ in range(100):
        j = app.chat_status({})
        if j["status"] != "running":
            return j
        time.sleep(0.05)
    return j


j = app.chat_status({})
check("idle status lists the backends with a default", j["status"] == "idle"
      and [b["id"] for b in j["ai"]["backends"]] == ["fake", "other"] and j["ai"]["default"] == "fake")
started = app.start_chat({"lists": DRAFT, "message": "hi"})
check("start returns a running job", started["status"] == "running" and started["mode"] == "chat" and started["n_repos"] == 10 and started["id"] == 1
      and started["backend"] == "fake" and started["label"] == "Fake AI")
check("running status skips the availability check", "ai" not in app.chat_status({}))
j = wait(app)
check("job finishes with a reply", j["status"] == "done" and j["result"]["reply"] == "好的，我在。" and j["result"]["operations"] == []
      and j["result"]["usage"]["model"] == "fake-model", json.dumps(j, ensure_ascii=False)[:500])
first = app.start_chat({"lists": DRAFT, "message": "hi"})
try:
    app.start_chat({"lists": DRAFT, "message": "hi"})
    busy = ""
except ui.Busy as exc:
    busy = str(exc)
j = wait(app)
check("a second turn while one runs is refused (Busy -> HTTP 409); the first one finishes",
      "还在处理" in busy and j["id"] == first["id"] and j["status"] == "done", busy)
check("stop with no running turn is a no-op", app.cancel_chat({})["status"] == "done")
fake.delay = 5
fake.answer = lambda p: {"reply": "late", "operations": [{"op": "add", "repos": ["r1"], "list": "L1", "to": "",
                                                          "name": "", "description": ""}]}
running = app.start_chat({"lists": DRAFT, "message": "hi"})
time.sleep(0.2)
t0 = time.monotonic()
stopped = app.cancel_chat({})
j = wait(app)
time.sleep(0.3)
j = app.chat_status({})
check("stop: the turn ends at once as cancelled, with no result and no error",
      stopped["status"] == "cancelled" and stopped["id"] == running["id"] and time.monotonic() - t0 < 2
      and j["status"] == "cancelled" and j["result"] is None and j["error"] == "" and fake.cancelled == 1, str(j)[:300])
check("stop twice is fine", app.cancel_chat({})["status"] == "cancelled")
after = app.start_chat({"lists": DRAFT, "message": "hi"})
check("a new turn can start after a stop", after["status"] == "running" and after["id"] == running["id"] + 1)
app.cancel_chat({})
fake.delay, fake.answer = 0.2, None
wait(app)


class OldStyle:
    """A backend whose complete() takes only the prompt (as before stop existed)."""
    id, model = "old", "m"

    def complete(self, prompt: ai.Prompt) -> tuple[dict[str, Any], dict[str, Any]]:
        return {"reply": "ok", "operations": []}, {"backend": "old"}


req_hi = ai.parse_chat({"lists": DRAFT, "message": "hi"}, BASE)
check("a one-argument backend still works with a stop signal",
      ai.chat(req_hi, BASE, OldStyle(), cancel_event=threading.Event())["reply"] == "ok")
class LateStop(OldStyle):
    """The stop arrives while the backend is returning its answer."""

    def complete(self, prompt: ai.Prompt, cancel_event: Any = None) -> tuple[dict[str, Any], dict[str, Any]]:
        cancel_event.set()
        return super().complete(prompt)


check("a stop that arrives as the answer comes back drops the answer",
      raises(lambda: ai.chat(req_hi, BASE, LateStop(), cancel_event=threading.Event()), "已停止"))
pre = threading.Event()
pre.set()
counted = FakeSuggester()
check("a stop before the turn starts never calls the backend",
      raises(lambda: ai.chat(req_hi, BASE, counted, cancel_event=pre), "已停止") and not counted.calls)
fake.error = ai.AIError("模拟失败")
app.start_chat({"lists": DRAFT, "message": "hi"})
j = wait(app)
check("failure is reported", j["status"] == "failed" and j["error"] == "模拟失败")
fake.error = None
picked = app.start_chat({"lists": DRAFT, "message": "hi", "backend": "other"})
wait(app)
check("request picks the backend", picked["backend"] == "other" and len(other.calls) == 1)
check("unknown backend refused", raises(lambda: app.start_chat({"lists": DRAFT, "message": "hi", "backend": "x"}), "没有这个"))
fake.available = False
j = app.chat_status({})
check("default falls back to the first available backend", j["ai"]["default"] == "other")
fake.available = True
fake.available = False
try:
    app.start_chat({"lists": DRAFT, "message": "hi", "backend": "fake"})
    ok = False
except ai.AIError as exc:
    ok = "还没有登录" in str(exc) and "claude" in str(exc)
check("unavailable AI refuses to start with setup help", ok)
fake.available = True
check("nothing was written to the data folder", not any(work.iterdir()))

started = app.start_chat({"lists": DRAFT, "message": "请把 L2 的仓库移到 L1", "backend": "fake"})
check("chat start returns a running job", started["status"] == "running" and started["mode"] == "chat" and started["label"] == "Fake AI")
for _ in range(100):
    j = app.chat_status({})
    if j["status"] != "running":
        break
    time.sleep(0.05)
ops = (j.get("result") or {}).get("operations") or []
check("chat job finishes with operations", j["status"] == "done" and ops and ops[0]["op"] == "move"
      and ops[0]["list"] == "UL_tools" and ops[0]["to"] == "UL_ai", json.dumps(j, ensure_ascii=False)[:500])
check("chat start refuses an empty message", raises(lambda: app.start_chat({"lists": DRAFT, "message": ""}), "请先输入"))

# --------------------------------------------------------------------------- 5. English messages
sl.set_lang("en")
check("en: empty message refused in English", raises(lambda: chat_req("   "), "Type a message for the AI first."))
check("en: system prompt asks for English replies", "in English" in ai.chat_system() and '"Preview changes"' in ai.chat_system()
      and "Chinese" not in ai.chat_system() and "in Simplified Chinese" in ai.chat_system("zh"))
c = chat_req("move them")
cp = ai.build_chat_prompt(c, BASE.repos)
res = ai.interpret_chat(c, cp, {"reply": "Moved r1 to L1", "operations": [
    {"op": "add", "repos": ["r999"], "list": "L1", "to": "", "name": "", "description": ""},
    {"op": "bogus", "repos": [], "list": "", "to": "", "name": "", "description": ""}]})
check("en: reply quotes list names with curly quotes", res["reply"] == "Moved alice/repo1 to “AI”", res["reply"])
check("en: warnings in English", res["warnings"] == ["The AI's answer had 1 invalid repository id(s); they were ignored.",
                                                     "2 incomplete or invalid step(s) were skipped."], str(res["warnings"]))
os.environ["STAR_LISTS_CLAUDE_BIN"] = str(Path(tempfile.mkdtemp()) / "missing")
try:
    cc = ai.ClaudeCodeSuggester()
    st_en = cc.status()
    sl.set_lang("zh")
    st_zh = cc.status()
    sl.set_lang("en")
    check("status is cached per language", "was not found" in st_en["reason"] and "Install it" in st_en["setup"][0]
          and "没有找到" in st_zh["reason"] and cc.status() is st_en, f"{st_en} {st_zh}")
finally:
    os.environ.pop("STAR_LISTS_CLAUDE_BIN", None)
check("Codex warning has an English form", "read files on your computer" in ai.CODEX_WARNING_EN)
bad_ids = FakeSuggester(lambda p: {"reply": "", "operations": [
    {"op": "add", "repos": ["r999", "r1"], "list": "L1", "to": "", "name": "", "description": ""}]})
app_en = ui.App(None, work, suggesters=[bad_ids])
app_en.baseline = BASE
app_en.start_chat({"lists": DRAFT, "message": "add it"})
sl.set_lang("zh")  # the job keeps the language it was started with
for _ in range(100):
    j = app_en.chat_status({})
    if j["status"] != "running":
        break
    time.sleep(0.05)
check("a chat job runs in the language of the request that started it", j["status"] == "done"
      and "in English" in bad_ids.calls[-1].system
      and j["result"]["warnings"] == ["The AI's answer had 1 invalid repository id(s); they were ignored."], str(j)[:400])
check("default language from the locale", ui.default_lang({"LANG": "zh_CN.UTF-8"}) == "zh"
      and ui.default_lang({"LANG": "en_US.UTF-8"}) == "en" and ui.default_lang({}) == "en"
      and ui.default_lang({"LC_ALL": "zh_TW.UTF-8", "LANG": "en_US.UTF-8"}) == "zh")


class SlowStatus(FakeSuggester):
    """A backend whose status check takes a while, like a real CLI probe; it records the thread's language."""

    def __init__(self, id: str, wait: float) -> None:
        super().__init__(id=id, label=id)
        self.wait, self.langs = wait, []

    def status(self) -> dict[str, Any]:
        time.sleep(self.wait)
        self.langs.append(sl.get_lang())
        return super().status()


slow = [SlowStatus("claude-code", 0.4), SlowStatus("codex", 0.1), SlowStatus("antigravity", 0.25)]
slow[0].available = False
app_slow = ui.App(None, work, suggesters=slow)
sl.set_lang("zh")
t0 = time.monotonic()
b = app_slow._backends()
took = time.monotonic() - t0
check("backends are probed at the same time, in their fixed order", took < 0.65
      and [x["id"] for x in b["backends"]] == ["claude-code", "codex", "antigravity"] and b["default"] == "codex",
      f"{took:.2f}s {b}")
check("each parallel probe uses the request's language", all(s.langs == ["zh"] for s in slow)
      and b["backends"][0]["reason"] == "claude-code 还没有登录。", str([s.langs for s in slow]))
check("an App does not probe the backends by itself (tests stay deterministic)",
      not any(s.calls for s in slow) and len(slow[0].langs) == 1)
sl.set_lang("en")
app_slow.warm_backends("en").join(5)
check("warm-up probes every backend once in the background, in the given language",
      [s.langs for s in slow] == [["zh", "en"]] * 3, str([s.langs for s in slow]))


class CachedSlow(ai._CachedStatus):
    """A real cached status (as the CLI backends use) whose check is slow; it counts its checks."""

    def __init__(self, id: str) -> None:
        super().__init__()
        self.id, self.checks = id, 0

    def _check(self) -> dict[str, Any]:
        self.checks += 1
        time.sleep(0.3)
        return {"id": self.id, "label": self.id, "provider": "x", "model": "m", "note": "", "warning": "",
                "available": True, "reason": "", "setup": []}


cached = [CachedSlow("claude-code"), CachedSlow("codex"), CachedSlow("antigravity")]
app_c = ui.App(None, work, suggesters=cached)
errs: list[str] = []


def guarded(fn: Any) -> Any:
    def run() -> None:
        sl.set_lang("en")
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - the test records any error
            errs.append(repr(exc))
    return run


sl.set_lang("en")
warm = app_c.warm_backends("en")
others = [threading.Thread(target=guarded(app_c._backends)),
          threading.Thread(target=guarded(lambda: app_c._pick_backend({"backend": "codex"}))),
          threading.Thread(target=guarded(lambda: app_c._pick_backend({})))]
for th in others:
    th.start()
warm.join(10)
for th in others:
    th.join(10)
check("warm-up and concurrent status requests: no errors, one check per backend",
      not errs and [c.checks for c in cached] == [1, 1, 1], f"{errs} {[c.checks for c in cached]}")

# --------------------------------------------------------------------------- report
fails = [r for r in results if not r[1]]
for name, ok, detail in fails:
    print(f"FAIL  {name}\n      {detail[:2000]}")
print(f"\n{len(results) - len(fails)}/{len(results)} passed")
sys.exit(1 if fails else 0)
