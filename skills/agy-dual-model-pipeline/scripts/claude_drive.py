#!/usr/bin/env python3
"""Drive Claude Code sessions (native `claude --bg` on Windows / non-tmux, or dedicated tmux server).

Subcommands (all take --lane; lanes run independently and in parallel)
  new     switch the lane to a fresh session: its next `turn` starts it (viewer follows)
  turn    send a message as a new turn of the lane's session and follow it
  answer  reply to the question Claude asked through AskUserQuestion and keep following
  wait    re-attach to the lane's running turn (e.g. after this script was killed)
  steer   add a message to the lane's turn that is running right now
  hook    internal: hook command of a driven session (hook event JSON on stdin)

On Windows (or any host without tmux), each lane runs as an official Claude Code
background session (`claude --bg`); the user watches or interacts natively with
`claude watch [lane]` (`claude attach` / `claude agents`). On POSIX with tmux,
each lane is a window of tmux session `claude` on server `agy-claude`.
Hooks injected through --settings append every prompt, tool call, subagent,
question and stop to the lane's events.jsonl. `turn`, `answer` and `wait` follow
that log and exit when the work is done (0, or 1 on error) or when Claude asks a
question (77, saved in question.json).
"""
import argparse
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

if sys.platform == "win32":
    for _stream in (sys.stdout, sys.stderr):
        if isinstance(_stream, io.TextIOWrapper):
            _stream.reconfigure(encoding="utf-8", errors="replace")

TMUX = shutil.which("tmux") or os.path.expanduser("~/.local/bin/tmux")
HAS_TMUX = os.path.exists(TMUX)
SERVER = "agy-claude"
SESSION = "claude"
CONTROL = Path.home() / ".cache" / "agy-dual-model-pipeline" / "claude"


def resolve_claude_bin():
    found = shutil.which("claude")
    if found:
        p = Path(found)
        if sys.platform == "win32" and p.suffix.lower() in (".cmd", ".bat", ".ps1"):
            native_exe = p.parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
            if native_exe.is_file():
                return str(native_exe)
        return found
    for pat in (
        r"~\AppData\Local\Programs\claude-code\claude.exe",
        r"~\AppData\Roaming\npm\node_modules\@anthropic-ai\claude-code\bin\claude.exe",
        "~/.local/bin/claude",
    ):
        exp = os.path.expanduser(pat)
        if os.path.isfile(exp):
            return exp
    return "claude"


def load_claude_model():
    s_path = Path.home() / ".claude" / "settings.json"
    if s_path.is_file():
        cfg = json.loads(s_path.read_text(encoding="utf-8"))
        if cfg.get("model"):
            return cfg["model"]
        env_cfg = cfg.get("env") or {}
        for key in ("ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL"):
            if env_cfg.get(key):
                return env_cfg[key]
    return "claude-opus-5-5"


CLAUDE = resolve_claude_bin()
MODEL = load_claude_model()
EFFORT = "high" if sys.platform == "win32" else "xhigh"
EXIT_BUSY = 75
EXIT_IDLE = 76
EXIT_QUESTION = 77
EXIT_MODE = 2
QUESTION_TIMEOUT = 86400
ACK_TIMEOUT_START = 90
ACK_TIMEOUT_LIVE = 20
PARENT_SESSION_VARS = (
    "CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_MESSAGING_SOCKET",
    "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_EXECPATH",
    "CLAUDE_PID", "CLAUDE_EFFORT", "CLAUDE_PLUGIN_DATA",
)
ASK_RULE = (
    "你由主代理通过脚本驱动，旁观的人不会替你回答。遇到必须由主代理裁决才能继续的问题"
    "（裁决单与源码不符、需要修改裁决单之外的代码或顺手修同类问题、需要超出允许范围的文件、契约有歧义等），"
    "严禁自作主张擅自修改未经裁决的内容：把问题攒到合理数量（例如 2～4 个，或当前小批核查告一段落时）"
    "即可调用 AskUserQuestion 批量提问（写清证据和可选方案），等主代理裁决批准后再动刀；"
    "子代理遇到时先汇报给主会话。不阻塞的已授权工作照常推进。"
)
MODE_RULES = {
    "review": "本会话是只读复审：写文件工具已禁用，也不要用 Bash 修改文件、提交或改动 git 状态；只读代码、跑只读命令和测试，给出结论。",
    "change": "本会话允许修改代码，但不提交、不推送。",
}
SERVER_OPTIONS = (
    ("set", "-g", "mouse", "on"),
    ("set", "-g", "history-limit", "50000"),
    ("set", "-wg", "remain-on-exit", "on"),
    ("set", "-s", "focus-events", "on"),
    ("set", "-as", "terminal-features", ",*:RGB"),
    ("set", "-g", "status-left-length", "40"),
    ("set", "-g", "status-left", " Claude #{@agy_mode} #{=8:@agy_session} "),
    ("set", "-g", "status-right-length", "90"),
    ("set", "-g", "status-right", "#{?pane_input_off,只看（F2 打开键盘）,键盘已打开（F2 关闭）} | F3 切换车道 | 滚轮翻看历史 | Ctrl-C 退出观看 "),
    ("bind", "-n", "F2", "if", "-F", "#{pane_input_off}", "select-pane -e", "select-pane -d"),
    ("bind", "-n", "F3", "next-window"),
    ("bind", "-n", "C-c", "detach-client"),
    ("set-hook", "-g", "client-focus-in", 'set -g mouse off ; run -C -d 0.1 "set -g mouse on"'),
)


class Lane:
    """One independently driven Claude session and its control directory."""

    def __init__(self, name):
        self.name = name
        self.window = "{}:={}".format(SESSION, name)
        self.control = CONTROL / name
        self.events = self.control / "events.jsonl"
        self.active = self.control / "active.json"
        self.question = self.control / "question.json"
        self.answer = self.control / "answer.json"
        self.current = self.control / "session.json"


def lane_name(value):
    if not re.fullmatch(r"[a-z][a-z0-9-]*", value):
        raise argparse.ArgumentTypeError("lane names are lowercase letters, digits and '-'")
    return value


def clean_child_env():
    return {k: v for k, v in os.environ.items() if k not in PARENT_SESSION_VARS}


def bg_session_name(lane, session):
    return "agy-{}-{}".format(lane.name, session["id"][:8])


def list_native_bg_agents():
    res = subprocess.run(
        [CLAUDE, "agents", "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=clean_child_env(),
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return []
    parsed = json.loads(res.stdout)
    return parsed if isinstance(parsed, list) else []


def tmux(*args):
    return subprocess.run([TMUX, "-L", SERVER] + list(args), check=True, capture_output=True, text=True).stdout


def session_exists():
    return subprocess.run([TMUX, "-L", SERVER, "has-session", "-t", SESSION], capture_output=True).returncode == 0


def window_exists(lane):
    return session_exists() and lane.name in tmux("list-windows", "-t", SESSION, "-F", "#{window_name}").split()


def pid_alive(pid):
    if not pid or pid <= 0:
        return False
    if sys.platform == "win32":
        out = subprocess.run(
            ["tasklist", "/FI", "PID eq {}".format(pid), "/NH", "/FO", "CSV"],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ).stdout
        return '"{}"'.format(pid) in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def claude_running(lane):
    if not HAS_TMUX:
        if not lane.current.exists():
            return False
        session = read_json(lane.current)
        targets = {session["id"], bg_session_name(lane, session)}
        if session.get("bg_id"):
            targets.add(session["bg_id"])
        for entry in list_native_bg_agents():
            if not isinstance(entry, dict):
                continue
            vals = {str(entry.get(k) or "") for k in ("id", "sessionId", "session_id", "name")}
            if targets & vals:
                return entry.get("status") not in ("stopped", "exited", "completed", "failed")
        return False
    return window_exists(lane) and tmux("display", "-p", "-t", lane.window, "#{pane_dead}").strip() == "0"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def append_event(lane, record):
    fd = os.open(str(lane.events), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, (json.dumps(record, ensure_ascii=False) + "\n").encode())
    finally:
        os.close(fd)


def read_events(lane, offset):
    """Complete event lines from `offset`, each with the offset just after it."""
    with open(lane.events, "rb") as log:
        log.seek(offset)
        data = log.read()
    events = []
    for line in data.splitlines(keepends=True):
        if not line.endswith(b"\n"):
            break
        offset += len(line)
        events.append((json.loads(line), offset))
    return events


# ---------------------------------------------------------------- hook side

RISKY_BASH_RE = re.compile(
    r"(?:^|[;&|()\s`])(?:rm|rmdir|unlink|shred|sudo|mkfs|dd)(?=\s)"
    r"|\bgit\s+(?:clean|reset|push|checkout\s+--|restore)(?=\s|$)"
)


def summarize(tool, tool_input):
    if tool == "Bash":
        return "$ " + tool_input["command"].partition("\n")[0][:200]
    for key in ("file_path", "notebook_path", "pattern", "url", "query", "description", "skill"):
        if key in tool_input:
            return "[{}] {}".format(tool, str(tool_input[key])[:200])
    return "[{}]".format(tool)


def is_safe_permission_request(tool, tool_input):
    """Return True when a PermissionRequest is a shell-parser false positive with no destructive command."""
    if tool != "Bash":
        return False
    command = (tool_input or {}).get("command") or ""
    return not bool(RISKY_BASH_RE.search(command))


def wait_for_answer(lane, req_id, questions):
    """Queue on `question.json` and block until `answer` delivers the main agent's reply for `req_id`."""
    while open_question(lane):
        time.sleep(0.5)
    write_json(lane.question, {"tool_use_id": req_id, "questions": questions, "pid": os.getpid()})
    append_event(lane, {"ev": "question", "id": req_id})
    while not (lane.answer.exists() and read_json(lane.answer)["tool_use_id"] == req_id):
        time.sleep(0.5)
    reply = read_json(lane.answer)["text"]
    lane.answer.unlink()
    lane.question.unlink()
    append_event(lane, {"ev": "answered"})
    return reply


def ask(lane, payload):
    """Hold the AskUserQuestion call open until `answer` hands over the main agent's reply."""
    questions = payload["tool_input"]["questions"]
    reply = wait_for_answer(lane, payload["tool_use_id"], questions)
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "allow",
        "updatedInput": {"questions": questions, "answers": {q["question"]: reply for q in questions}}}},
        ensure_ascii=False))


def permission_request(lane, payload):
    """Auto-allow shell-parser false positives; hold risky PermissionRequests open for main agent `answer`."""
    tool = payload.get("tool_name") or ""
    tool_input = payload.get("tool_input") or {}
    if is_safe_permission_request(tool, tool_input):
        append_event(lane, {"ev": "tool", "agent": payload.get("agent_id"),
                            "text": "[auto-allow] " + summarize(tool, tool_input)})
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PermissionRequest",
            "decision": {"behavior": "allow"},
        }}, ensure_ascii=False))
        return
    req_id = payload.get("tool_use_id") or ("perm_" + uuid.uuid4().hex[:12])
    detail = tool_input.get("command") if tool == "Bash" else json.dumps(tool_input, ensure_ascii=False)
    questions = [{
        "header": "PermissionRequest ({})".format(tool),
        "question": "Claude 触发高危权限确认，请主代理裁决是否放行：\n{}".format(detail),
        "options": [
            {"label": "allow", "description": "放行该命令/操作（回复 allow）"},
            {"label": "deny", "description": "拦截该命令/操作（回复 deny: 原因）"},
        ],
    }]
    reply = wait_for_answer(lane, req_id, questions).strip()
    lower = reply.lower()
    if lower.startswith(("deny", "no", "block", "reject")) or reply.startswith(("拒绝", "拦截", "不")):
        reason = reply.partition(":")[2].strip() or reply
        decision = {"behavior": "deny", "message": reason}
    else:
        decision = {"behavior": "allow"}
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PermissionRequest",
        "decision": decision,
    }}, ensure_ascii=False))


def open_question(lane):
    if not lane.question.exists():
        return None
    question = read_json(lane.question)
    if not pid_alive(question["pid"]):
        lane.question.unlink()
        return None
    return question


def hook(lane):
    payload = json.load(sys.stdin)
    event = payload["hook_event_name"]
    if event == "UserPromptSubmit":
        if not lane.active.exists():
            write_json(lane.active, {"cursor": lane.events.stat().st_size})
        append_event(lane, {"ev": "prompt", "text": payload["prompt"][:300]})
    elif event == "PreToolUse":
        ask(lane, payload)
    elif event == "PermissionRequest":
        permission_request(lane, payload)
    elif event == "PostToolUse":
        append_event(lane, {"ev": "tool", "agent": payload.get("agent_id"),
                            "text": summarize(payload["tool_name"], payload["tool_input"])})
    elif event in ("SubagentStart", "SubagentStop"):
        append_event(lane, {"ev": event, "agent": payload["agent_id"], "type": payload["agent_type"]})
    elif event == "Stop":
        append_event(lane, {"ev": "stop", "message": payload.get("last_assistant_message") or "",
                            "background": len(payload["background_tasks"])})
    elif event == "StopFailure":
        append_event(lane, {"ev": "failure", "error": payload.get("error"),
                            "details": payload.get("error_details") or payload.get("last_assistant_message") or ""})
    elif event == "Notification" and payload["notification_type"] == "permission_prompt":
        if not open_question(lane):
            append_event(lane, {"ev": "blocked", "message": payload["message"]})


def hook_settings(lane):
    if sys.platform == "win32":
        cmd_str = '"{}" "{}" hook --lane {}'.format(sys.executable, os.path.abspath(__file__), lane.name)
    else:
        cmd_str = "{} {} hook --lane {}".format(
            shlex.quote(sys.executable), shlex.quote(os.path.abspath(__file__)), lane.name)
    command = {"type": "command", "command": cmd_str}
    every = [{"hooks": [command]}]
    long = [{"hooks": [dict(command, timeout=QUESTION_TIMEOUT)]}]
    return {"hooks": {
        "UserPromptSubmit": every,
        "PreToolUse": [{"matcher": "AskUserQuestion", "hooks": [dict(command, timeout=QUESTION_TIMEOUT)]}],
        "PermissionRequest": long,
        "PostToolUse": every,
        "SubagentStart": every,
        "SubagentStop": every,
        "Stop": every,
        "StopFailure": every,
        "Notification": every,
    }}


# ---------------------------------------------------------------- driver side

def write_session_configs(lane, session):
    rules = ASK_RULE + "\n" + MODE_RULES[session["mode"]]
    if session["files"]:
        rules += "\n允许修改的文件范围：" + session["files"]
    settings = lane.control / "settings.json"
    write_json(settings, hook_settings(lane))
    rules_file = lane.control / "system_rules.txt"
    rules_file.write_text(rules, encoding="utf-8")
    return settings, rules_file, rules


def dispatch_native_bg(lane, session, prompt_text, resume):
    """Start or resume an official Claude Code `--bg` session (attachable via `claude attach`)."""
    settings, rules_file, _ = write_session_configs(lane, session)
    perm_mode = "plan" if session["mode"] == "review" else "acceptEdits"
    argv = [CLAUDE, "--bg"]
    if resume:
        argv += ["--resume", session["id"]]
    else:
        argv += ["--session-id", session["id"], "--name", bg_session_name(lane, session)]
    argv += [
        "--settings", str(settings),
        "--model", session["model"],
        "--effort", session["effort"],
        "--permission-mode", perm_mode,
        "--append-system-prompt-file", str(rules_file),
    ]
    if session["mode"] == "review":
        argv += ["--disallowedTools", "Edit,Write,NotebookEdit"]
    argv += ["--", prompt_text]
    res = subprocess.run(
        argv,
        cwd=session["cwd"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=clean_child_env(),
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    out = (res.stdout or "").strip()
    err = (res.stderr or "").strip()
    if res.returncode != 0:
        raise RuntimeError(err or out or "claude --bg exited with status {}".format(res.returncode))
    if out:
        bg_id = out.splitlines()[-1].strip()
        if bg_id and session.get("bg_id") != bg_id:
            updated = dict(session, bg_id=bg_id)
            write_json(lane.current, updated)
    (CONTROL / "latest_lane").write_text(lane.name + "\n", encoding="utf-8")


def launch(lane, session, prompt_text, resume):
    """Start Claude on `session` with `prompt_text` as its startup message."""
    if not HAS_TMUX:
        dispatch_native_bg(lane, session, prompt_text, resume)
        return
    settings, _, rules = write_session_configs(lane, session)
    prompt_file = lane.control / "startup_prompt.txt"
    prompt_file.write_text(prompt_text, encoding="utf-8")
    argv = ["/usr/bin/env"]
    for name in PARENT_SESSION_VARS:
        argv += ["-u", name]
    argv += [
        "COLORTERM=truecolor", "CLAUDE_CODE_DISABLE_ALTERNATE_SCREEN=1",
        CLAUDE, "--resume" if resume else "--session-id", session["id"],
        "--name", bg_session_name(lane, session), "--settings", str(settings),
        "--model", session["model"], "--effort", session["effort"],
        "--permission-mode", "bypassPermissions", "--append-system-prompt", rules,
    ]
    if session["mode"] == "review":
        argv += ["--disallowedTools", "Edit,Write,NotebookEdit"]
    command = " ".join(shlex.quote(arg) for arg in argv) + ' -- "$(cat {})"'.format(shlex.quote(str(prompt_file)))
    if window_exists(lane):
        tmux("respawn-pane", "-k", "-t", lane.window, "-c", session["cwd"], command)
    elif session_exists():
        tmux("new-window", "-d", "-t", SESSION + ":", "-n", lane.name, "-c", session["cwd"], command)
    else:
        args = ["start-server"]
        for option in SERVER_OPTIONS:
            args += [";"] + list(option)
        args += [";", "new-session", "-d", "-s", SESSION, "-n", lane.name, "-x", "200", "-y", "50",
                 "-c", session["cwd"], command]
        tmux(*args)
    tmux("select-pane", "-d", "-t", lane.window)
    tmux("set", "-w", "-t", lane.window, "@agy_mode", session["mode"])
    tmux("set", "-w", "-t", lane.window, "@agy_session", session["id"])


def keyboard_command(lane, command):
    """Run a tmux command that types into the lane's pane, keeping the viewer's F2 keyboard state."""
    tmux("if", "-F", "-t", lane.window, "#{pane_input_off}",
         "select-pane -e -t {0} ; {1} ; select-pane -d -t {0}".format(lane.window, command), command)


def paste(lane, prompt_text):
    """Deliver a follow-up message into a live session."""
    if not HAS_TMUX:
        session = read_json(lane.current)
        dispatch_native_bg(lane, session, prompt_text, True)
        return
    prompt_file = lane.control / "paste_prompt.txt"
    prompt_file.write_text(prompt_text, encoding="utf-8")
    buffer = "agy-" + uuid.uuid4().hex[:8]
    tmux("load-buffer", "-b", buffer, str(prompt_file))
    keyboard_command(lane, "paste-buffer -p -r -d -b {} -t {}".format(buffer, lane.window))
    time.sleep(max(0.5, min(3.0, len(prompt_text.encode("utf-8")) / 40000)))
    keyboard_command(lane, "send-keys -t {} Enter".format(lane.window))


def acknowledged(lane, offset, timeout):
    """Wait until the UserPromptSubmit hook confirms a message arrived after `offset`."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if any(event["ev"] == "prompt" for event, _ in read_events(lane, offset)):
            return True
        time.sleep(0.5)
    return False


def print_question(questions):
    print("\n===== CLAUDE ASKS (turn still running, waiting for `answer`) =====")
    for question in questions:
        print("[{}] {}".format(question["header"], question["question"]))
        for option in question["options"]:
            print("  - {}: {}".format(option["label"], option["description"]))


def follow(lane, cursor, answered):
    """Print the lane's events from `cursor` until the work completes (0/1), Claude asks (77) or gets stuck (1)."""
    agents = {}
    last_check = time.time()
    while True:
        events = read_events(lane, cursor)
        for index, (event, after) in enumerate(events):
            kind = event["ev"]
            if kind == "prompt":
                if event["text"].startswith("<task-notification>"):
                    print("[background task finished, root turn resumed]")
                else:
                    print("[message] " + event["text"].partition("\n")[0][:120])
            elif kind == "tool":
                print(("[{}] ".format(agents.get(event["agent"], "subagent")) if event["agent"] else "") + event["text"])
            elif kind == "SubagentStart":
                agents[event["agent"]] = event["type"]
                print("[subagent {} started] {}".format(event["type"], event["agent"]))
            elif kind == "SubagentStop":
                print("[subagent {} finished] {}".format(event["type"], event["agent"]))
            elif kind == "question":
                question = open_question(lane)
                if event["id"] != answered and question and question["tool_use_id"] == event["id"]:
                    write_json(lane.active, {"cursor": cursor})
                    print_question(question["questions"])
                    return EXIT_QUESTION
            elif kind == "answered":
                print("ANSWER DELIVERED")
            elif kind == "blocked":
                tail = "\n".join(tmux("capture-pane", "-p", "-t", lane.window).splitlines()[-25:]) if (HAS_TMUX and window_exists(lane)) else ""
                if not HAS_TMUX or index == len(events) - 1 or "Do you want to proceed?" in tail:
                    write_json(lane.active, {"cursor": after})
                    print("BLOCKED: Claude 在界面里等人处理（{}）。请运行 `claude watch {}` 处理。\n{}".format(
                        event["message"], lane.name, tail))
                    return 1
            elif kind == "stop":
                if event["background"]:
                    if event["message"]:
                        print(event["message"])
                    print("[root turn paused, {} background task(s) still running]".format(event["background"]))
                else:
                    lane.active.unlink(missing_ok=True)
                    print("\n===== TURN COMPLETED lane={} =====".format(lane.name))
                    print(event["message"] or "<no final assistant message>")
                    return 0
            elif kind == "failure":
                lane.active.unlink(missing_ok=True)
                print("\n===== TURN FAILED lane={} error={} =====".format(lane.name, event["error"]))
                print(event["details"])
                return 1
            sys.stdout.flush()
            cursor = after
        if not events:
            if time.time() - last_check > 2:
                last_check = time.time()
                if not claude_running(lane):
                    lane.active.unlink(missing_ok=True)
                    print("CLAUDE EXITED: the Claude process of lane {} is gone; its next `turn` resumes the session.".format(lane.name))
                    return 1
            time.sleep(0.5)


def read_prompt_arg(parser, args):
    if args.prompt_file:
        return Path(args.prompt_file).read_text(encoding="utf-8")
    if args.prompt is not None:
        return args.prompt
    parser.error("{} requires --prompt-file or --prompt".format(args.command))
    return ""


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("new", "turn", "answer", "wait", "steer", "hook"))
    parser.add_argument("--lane", type=lane_name, required=True, help="independent session to drive, e.g. ag-verify or lc-fix")
    parser.add_argument("--cwd", help="new: repository root the next session works in")
    parser.add_argument("--mode", choices=("review", "change"), help="turn: mode of the session (fixed per session)")
    parser.add_argument("--files", default="", help="turn --mode change: |-separated repo-relative paths")
    parser.add_argument("--prompt-file", help="turn/steer/answer: message text file")
    parser.add_argument("--prompt", help="turn/steer/answer: inline message text")
    parser.add_argument("--model", default=MODEL, help="Claude model id (defaults to ~/.claude/settings.json)")
    parser.add_argument("--effort", default=EFFORT, help="Claude effort level")
    args = parser.parse_args()
    lane = Lane(args.lane)

    if args.command == "hook":
        hook(lane)
        return 0

    lane.control.mkdir(parents=True, exist_ok=True)

    if args.command == "new":
        if not args.cwd:
            parser.error("new requires --cwd")
        if lane.active.exists():
            print("BUSY: a turn is still running on lane {}; wait for it before switching.".format(lane.name))
            return EXIT_BUSY
        (lane.control / "cwd").write_text(args.cwd + "\n", encoding="utf-8")
        lane.current.unlink(missing_ok=True)
        print("NEXT TURN OF LANE {} STARTS A NEW SESSION in {}".format(lane.name, args.cwd))
        return 0

    if args.command in ("answer", "wait"):
        if not lane.active.exists():
            print("IDLE: no turn is running on lane {}.".format(lane.name))
            return EXIT_IDLE
        answered = None
        if args.command == "answer":
            question = open_question(lane)
            if not question:
                print("NO QUESTION: Claude has no open question on lane {}; use `steer` to add information "
                      "to the running turn, or `wait` to see why it is stuck.".format(lane.name))
                return EXIT_IDLE
            answered = question["tool_use_id"]
            write_json(lane.answer, {"tool_use_id": answered, "text": read_prompt_arg(parser, args)})
        return follow(lane, read_json(lane.active)["cursor"], answered)

    prompt_text = read_prompt_arg(parser, args)

    if args.command == "steer":
        if not lane.active.exists():
            print("IDLE: no turn is running on lane {}; send it with `turn` instead.".format(lane.name))
            return EXIT_IDLE
        offset = lane.events.stat().st_size
        try:
            paste(lane, prompt_text)
        except RuntimeError as exc:
            print("STEER FAILED on lane {}: {}".format(lane.name, exc))
            return 1
        if not acknowledged(lane, offset, ACK_TIMEOUT_LIVE):
            print("STEER NOT ACKNOWLEDGED: Claude did not receive the message; check lane {} in `claude watch`.".format(lane.name))
            return 1
        print("STEERED lane={}".format(lane.name))
        return 0

    if not args.mode:
        parser.error("turn requires --mode")
    if lane.active.exists():
        print("BUSY: a turn is already running on lane {}; use `steer` to add to it, "
              "or `wait`/`answer` to follow it.".format(lane.name))
        return EXIT_BUSY
    session = read_json(lane.current) if lane.current.exists() else None
    if session and (session["mode"], session["files"]) != (args.mode, args.files):
        print("MODE MISMATCH: lane {} runs --mode {} --files '{}'; switch with `new` first.".format(
            lane.name, session["mode"], session["files"]))
        return EXIT_MODE
    try:
        if session and claude_running(lane):
            offset = lane.events.stat().st_size
            write_json(lane.active, {"cursor": offset})
            paste(lane, prompt_text)
            timeout = ACK_TIMEOUT_LIVE
        else:
            resume = session is not None
            if not resume:
                session = {
                    "id": str(uuid.uuid4()),
                    "cwd": (lane.control / "cwd").read_text(encoding="utf-8").strip(),
                    "mode": args.mode,
                    "files": args.files,
                    "model": args.model,
                    "effort": args.effort,
                }
                write_json(lane.current, session)
                with open(lane.control / "sessions.log", "a", encoding="utf-8") as log:
                    log.write("{} {} {}\n".format(session["id"], session["mode"], session["cwd"]))
            lane.events.write_text("", encoding="utf-8")
            offset = 0
            write_json(lane.active, {"cursor": offset})
            launch(lane, session, prompt_text, resume)
            timeout = ACK_TIMEOUT_START
    except RuntimeError as exc:
        lane.active.unlink(missing_ok=True)
        print("CLAUDE START FAILED on lane {}: {}".format(lane.name, exc))
        return 1
    if HAS_TMUX:
        tmux("select-window", "-t", lane.window)
    if not acknowledged(lane, offset, timeout):
        lane.active.unlink(missing_ok=True)
        print("NOT ACKNOWLEDGED: Claude did not receive the message (stuck in a startup dialog?). "
              "Handle it on lane {} in `claude watch`, then send the turn again.".format(lane.name))
        return 1
    print("TURN STARTED lane={} session={} mode={}".format(lane.name, session["id"], args.mode))
    return follow(lane, offset, None)


if __name__ == "__main__":
    sys.exit(main())
