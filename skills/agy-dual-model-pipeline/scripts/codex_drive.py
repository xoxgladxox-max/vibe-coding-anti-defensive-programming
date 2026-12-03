#!/usr/bin/env python3
"""Drive the shared Codex session through the local app-server daemon.

Subcommands
  new     switch to a fresh thread: the next `turn` starts it (viewer follows)
  turn    send a message as a new turn on the current thread and follow it
  answer  reply to the question Codex asked in the running turn and keep following
  wait    re-attach to the running turn (e.g. after this script was killed)
  steer   append a message to the turn that is running right now

Every subcommand takes --lane: each lane drives its own thread with its own state,
so lanes run in parallel. The viewer follows the lane whose turn started last.

`turn`, `answer` and `wait` follow the running turn and exit when it completes
(0, or 1 on turn error) or when Codex asks a question through
request_user_input (77, question saved in question.json). Run them with
IsDaemon=false so the exit wakes the host main agent. While Codex waits
for the answer the turn stays alive in the daemon; `answer` resumes the thread,
the daemon re-sends the pending question, and the reply goes back to it.
"""
import argparse
import base64
import glob
import io
import json
import os
import re
import select
import shutil
import socket
import struct
import subprocess
import sys
import time
import tomllib
from pathlib import Path

if sys.platform == "win32":
    for _stream in (sys.stdout, sys.stderr):
        if isinstance(_stream, io.TextIOWrapper):
            _stream.reconfigure(encoding="utf-8", errors="replace")

SOCKET = os.path.expanduser("~/.codex/app-server-control/app-server-control.sock")
WIN_WS_HOST = "127.0.0.1"
WIN_WS_PORT = int(os.environ.get("CODEX_APP_SERVER_PORT", "47821"))
WIN_CREATE_BREAKAWAY_FROM_JOB = 0x01000000
# Shared with codex_view.py: per lane, which thread is current and whether a turn is
# running; latest_lane names the lane whose turn started last.
BASE = Path.home() / ".cache" / "agy-dual-model-pipeline" / "codex"


def resolve_codex_bin():
    found = shutil.which("codex")
    if found:
        p = Path(found)
        if sys.platform == "win32" and p.suffix.lower() in (".cmd", ".bat", ".ps1"):
            vendor_glob = str(p.parent / "node_modules" / "@openai" / "codex" / "vendor" / "*" / "codex" / "codex.exe")
            vendor_bins = [m for m in glob.glob(vendor_glob) if os.path.isfile(m)]
            if vendor_bins:
                return vendor_bins[0]
        return found
    for pat in (
        r"~\AppData\Local\OpenAI\Codex\bin\codex.exe",
        r"~\AppData\Local\OpenAI\Codex\bin\*\codex.exe",
        r"~\AppData\Roaming\npm\codex.cmd",
        "~/.local/bin/codex",
    ):
        exp = os.path.expanduser(pat)
        if "*" in exp:
            matches = sorted((p for p in glob.glob(exp) if os.path.isfile(p)), key=os.path.getmtime, reverse=True)
            if matches:
                return matches[0]
        elif os.path.exists(exp):
            return exp
    return "codex"


def load_codex_defaults():
    default_effort = "xhigh" if sys.platform == "win32" else "ultra"
    cfg_path = Path.home() / ".codex" / "config.toml"
    if cfg_path.is_file():
        cfg = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
        return cfg.get("model") or "gpt-6.2-sol", cfg.get("model_reasoning_effort") or default_effort
    return "gpt-6.2-sol", default_effort


MODEL, EFFORT = load_codex_defaults()
EXIT_BUSY = 75
EXIT_IDLE = 76
EXIT_QUESTION = 77
# Sent on the line after the guard directive of every turn, so each turn knows
# how to reach the main agent. request_user_input is root-thread only.
ASK_RULE = ("遇到必须由主代理裁决才能继续的问题（裁决单与源码不符、需要超出允许范围的文件、契约有歧义等），"
            "不要猜，也不要自行扩大范围：由根代理调用 request_user_input 提问，写清证据和可选方案；"
            "subAgent 遇到时先汇报给根代理。不阻塞的工作照常推进。")


def connect_daemon_socket():
    if sys.platform != "win32":
        sock = socket.socket(socket.AF_UNIX)
        sock.connect(SOCKET)
        return sock

    for attempt in range(2):
        try:
            sock = socket.create_connection((WIN_WS_HOST, WIN_WS_PORT), timeout=2.0)
            sock.settimeout(None)
            return sock
        except OSError:
            if attempt > 0:
                raise
            cmd = [
                resolve_codex_bin(),
                "app-server",
                "--listen", f"ws://{WIN_WS_HOST}:{WIN_WS_PORT}",
                "-c", 'web_search="disabled"',
            ]
            base_flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            try:
                subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                    creationflags=base_flags | subprocess.DETACHED_PROCESS | WIN_CREATE_BREAKAWAY_FROM_JOB,
                )
            except PermissionError:
                subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                    creationflags=base_flags,
                )
            deadline = time.time() + 8.0
            while time.time() < deadline:
                try:
                    sock = socket.create_connection((WIN_WS_HOST, WIN_WS_PORT), timeout=1.0)
                    sock.settimeout(None)
                    return sock
                except OSError:
                    time.sleep(0.25)
    raise RuntimeError(f"Failed to start or connect to codex app-server at ws://{WIN_WS_HOST}:{WIN_WS_PORT}")


class Client:
    """JSON-RPC over the daemon's control socket, which speaks WebSocket."""

    def __init__(self):
        self.sock = connect_daemon_socket()
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(("GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                           "Sec-WebSocket-Key: {}\r\nSec-WebSocket-Version: 13\r\n\r\n").format(key).encode())
        self.buffer = b""
        while b"\r\n\r\n" not in self.buffer:
            self.buffer += self.recv()
        head, self.buffer = self.buffer.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise RuntimeError("websocket upgrade refused: " + head.decode(errors="replace"))
        self.next_id = 0
        self.request("initialize", {"clientInfo": {"name": "agy-dual-model-pipeline", "version": "1"}}, on_event=None)
        self.notify("initialized")

    def recv(self):
        chunk = self.sock.recv(65536)
        if not chunk:
            raise RuntimeError("app-server connection closed")
        return chunk

    def take(self, size):
        while len(self.buffer) < size:
            self.buffer += self.recv()
        data, self.buffer = self.buffer[:size], self.buffer[size:]
        return data

    def write_frame(self, opcode, payload):
        mask = os.urandom(4)
        header = bytearray([0x80 | opcode])
        if len(payload) < 126:
            header.append(0x80 | len(payload))
        elif len(payload) < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", len(payload))
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", len(payload))
        self.sock.sendall(bytes(header) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def send(self, message):
        self.write_frame(0x1, json.dumps(message, ensure_ascii=False).encode())

    def read(self):
        parts = []
        while True:
            first, second = self.take(2)
            size = second & 0x7F
            if size == 126:
                size = struct.unpack(">H", self.take(2))[0]
            elif size == 127:
                size = struct.unpack(">Q", self.take(8))[0]
            payload = self.take(size)
            opcode = first & 0x0F
            if opcode == 0x9:
                self.write_frame(0xA, payload)
                continue
            if opcode == 0x8:
                raise RuntimeError("app-server closed the websocket")
            if opcode in (0x1, 0x0):
                parts.append(payload)
                if first & 0x80:
                    return json.loads(b"".join(parts))

    def notify(self, method):
        self.send({"jsonrpc": "2.0", "method": method, "params": {}})

    def request(self, method, params, on_event):
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params})
        while True:
            message = self.read()
            if message.get("id") == self.next_id and "method" not in message:
                if "error" in message:
                    raise RuntimeError("{} failed: {}".format(method, message["error"]))
                return message["result"]
            if on_event is not None:
                on_event(message)


def lane_name(value):
    if not re.fullmatch(r"[a-z][a-z0-9-]*", value):
        raise argparse.ArgumentTypeError("lane names are lowercase letters, digits and '-'")
    return value


def directive(mode, files):
    if mode == "review":
        return "$stop-that-shit review"
    if files:
        return "$stop-that-shit change\n允许修改的文件范围：" + files
    return "$stop-that-shit change"


def text_input(text):
    return [{"type": "text", "text": text}]


def show(message, family):
    """Print one line per completed item of this thread and its subAgents; the live view is the TUI in the viewer terminal."""
    if message.get("method") != "item/completed" or message["params"]["threadId"] not in family:
        return
    item = message["params"]["item"]
    kind = item["type"]
    if kind == "agentMessage":
        print(item["text"])
    elif kind == "commandExecution":
        print("$ {}  (exit {})".format(item["command"], item.get("exitCode")))
    elif kind == "fileChange":
        print("[patch] " + ", ".join(change["path"] for change in item["changes"]))
    elif kind == "collabAgentToolCall":
        family.update(item["receiverThreadIds"])
        print("[subagent {}] -> {}".format(item["tool"], ", ".join(item["receiverThreadIds"])))
    sys.stdout.flush()


def print_question(params):
    print("\n===== CODEX ASKS (turn still running, waiting for `answer`) =====")
    for question in params["questions"]:
        print("[{}] {}".format(question["header"], question["question"]))
        for option in question["options"] or ():
            print("  - {}: {}".format(option["label"], option["description"]))


def finish_from_turn_snapshot(control, turn, answered_late):
    """Emit final output and clean up state files when a turn already finished before/during resume."""
    (control / "active_turn").unlink(missing_ok=True)
    (control / "question.json").unlink(missing_ok=True)
    if answered_late:
        print("NOTE: turn already completed before `answer` was delivered (e.g. TUI 120s auto-resolve timer expired).")
    messages = [item.get("text", "") for item in turn.get("items", ()) if item.get("type") == "agentMessage" and item.get("text")]
    for msg in messages[:-1]:
        print(msg)
    final = messages[-1] if messages else "<no final agent message>"
    print("\n===== TURN COMPLETED status={} error={} =====".format(turn.get("status"), turn.get("error")))
    print(final)
    return 1 if turn.get("error") else 0


def find_turn(thread_res, turn_id):
    for turn in thread_res.get("thread", {}).get("turns", ()):
        if turn.get("id") == turn_id:
            return turn
    return None


def follow(control, client, thread_id, turn_id, answer, buffered):
    """Stream the running turn until it completes or Codex asks a new question.

    `answer` is (question, text) or None: the reply to the saved question, delivered
    when the daemon re-sends that request on this connection, or injected via
    `turn/steer` if the TUI auto-resolve timer already closed the prompt.
    """
    family = {thread_id}
    final = "<no final agent message>"
    pending = list(buffered)
    while True:
        if pending:
            message = pending.pop(0)
        else:
            if answer is not None and not client.buffer:
                ready, _, _ = select.select([client.sock], [], [], 0.5)
                if not ready:
                    try:
                        client.request(
                            "turn/steer",
                            {
                                "threadId": thread_id,
                                "expectedTurnId": turn_id,
                                "input": text_input(answer[1]),
                            },
                            on_event=pending.append,
                        )
                        print("ANSWER STEERED (question was already auto-resolved in TUI)")
                    except (RuntimeError, OSError) as exc:
                        print("NOTE: answer steer fallback failed ({})".format(exc))
                        if not any(m.get("method") == "turn/completed" and m.get("params", {}).get("turn", {}).get("id") == turn_id for m in pending):
                            res = client.request("thread/resume", {"threadId": thread_id, "excludeTurns": False}, on_event=pending.append)
                            snap = find_turn(res, turn_id)
                            if snap is not None and snap.get("status") != "inProgress":
                                return finish_from_turn_snapshot(control, snap, True)
                    (control / "question.json").unlink(missing_ok=True)
                    answer = None
                    continue
            message = client.read()
        show(message, family)
        method, params = message.get("method"), message.get("params", {})
        ours = params.get("threadId") == thread_id
        if method == "item/tool/requestUserInput" and ours:
            if answer and params["itemId"] == answer[0]["itemId"]:
                client.send({"jsonrpc": "2.0", "id": message["id"],
                             "result": {"answers": {q["id"]: {"answers": [answer[1]]} for q in params["questions"]}}})
                print("ANSWER DELIVERED")
                (control / "question.json").unlink(missing_ok=True)
                answer = None
                continue
            if answer:
                print("NOTE: the saved question was already answered elsewhere (e.g. in the TUI); this answer was not delivered.")
            (control / "question.json").write_text(json.dumps(params, ensure_ascii=False), encoding="utf-8")
            print_question(params)
            return EXIT_QUESTION
        if "id" in message and method and ours:
            print("UNHANDLED SERVER REQUEST {}: the turn is blocked on it; handle it in `codex watch`, then run `wait`.".format(method))
            return 1
        if method == "item/completed" and params["item"]["type"] == "agentMessage" and ours:
            final = params["item"]["text"]
        if method == "turn/completed" and params["turn"]["id"] == turn_id:
            done = params["turn"]
            break
    (control / "active_turn").unlink(missing_ok=True)
    if answer:
        print("NOTE: the saved question was already answered elsewhere (e.g. in the TUI); this answer was not delivered.")
        (control / "question.json").unlink(missing_ok=True)
    print("\n===== TURN COMPLETED status={} error={} =====".format(done["status"], done["error"]))
    print(final)
    return 1 if done["error"] else 0


def read_prompt_arg(parser, args):
    if args.prompt_file:
        return Path(args.prompt_file).read_text(encoding="utf-8")
    if args.prompt is not None:
        return args.prompt
    parser.error("{} requires --prompt-file or --prompt".format(args.command))
    return ""


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("new", "turn", "answer", "wait", "steer"))
    parser.add_argument("--lane", type=lane_name, required=True, help="independent thread to drive, e.g. ag-counter or lc-review")
    parser.add_argument("--cwd", help="new: repository root the next thread works in")
    parser.add_argument("--mode", choices=("review", "change"), help="turn: guard mode of this turn")
    parser.add_argument("--files", default="", help="turn --mode change: |-separated repo-relative paths")
    parser.add_argument("--prompt-file", help="turn/steer/answer: message text file")
    parser.add_argument("--prompt", help="turn/steer/answer: inline message text")
    parser.add_argument("--model", default=MODEL, help="Codex model id (defaults to ~/.codex/config.toml)")
    parser.add_argument("--effort", default=EFFORT, help="reasoning effort (defaults to ~/.codex/config.toml)")
    args = parser.parse_args()

    control = BASE / args.lane
    control.mkdir(parents=True, exist_ok=True)
    current = control / "current_thread"
    active = control / "active_turn"
    question = control / "question.json"

    if args.command == "new":
        if not args.cwd:
            parser.error("new requires --cwd")
        if active.exists():
            print("BUSY: a turn is still running on the current thread; wait for it before switching.")
            return EXIT_BUSY
        (control / "cwd").write_text(args.cwd + "\n", encoding="utf-8")
        current.unlink(missing_ok=True)
        print("NEXT TURN STARTS A NEW THREAD in " + args.cwd)
        return 0

    if args.command in ("answer", "wait"):
        if not active.exists():
            print("IDLE: no turn is running.")
            return EXIT_IDLE
        if args.command == "answer" and not question.exists():
            print("NO QUESTION: Codex has no open question; use `steer` to add information to the running turn.")
            return EXIT_IDLE
        answer = None
        if args.command == "answer":
            answer = (json.loads(question.read_text(encoding="utf-8")), read_prompt_arg(parser, args))
        thread_id = current.read_text(encoding="utf-8").strip()
        turn_id = active.read_text(encoding="utf-8").strip()
        client = Client()
        buffered = []
        res = client.request("thread/resume", {"threadId": thread_id, "excludeTurns": False}, on_event=buffered.append)
        snap = find_turn(res, turn_id)
        if snap is not None and snap.get("status") != "inProgress":
            return finish_from_turn_snapshot(control, snap, answer is not None)
        return follow(control, client, thread_id, turn_id, answer, buffered)

    text = read_prompt_arg(parser, args)
    client = Client()

    if args.command == "steer":
        if not active.exists():
            print("IDLE: no turn is running; send it with `turn` instead.")
            return EXIT_IDLE
        thread_id = current.read_text(encoding="utf-8").strip()
        client.request("thread/resume", {"threadId": thread_id, "excludeTurns": True}, on_event=None)
        result = client.request(
            "turn/steer",
            {"threadId": thread_id, "expectedTurnId": active.read_text(encoding="utf-8").strip(), "input": text_input(text)},
            on_event=None,
        )
        print("STEERED " + json.dumps(result, ensure_ascii=False))
        return 0

    if not args.mode:
        parser.error("turn requires --mode")
    if active.exists():
        print("BUSY: a turn is already running; use `steer` to add to it, or `wait`/`answer` to follow it.")
        return EXIT_BUSY
    if current.exists():
        thread_id = current.read_text(encoding="utf-8").strip()
        client.request("thread/resume", {"threadId": thread_id, "excludeTurns": True}, on_event=None)
    else:
        cwd = (control / "cwd").read_text(encoding="utf-8").strip()
        config = {"model_reasoning_effort": args.effort, "features.default_mode_request_user_input": True}
        thread_id = client.request("thread/start", {"cwd": cwd, "model": args.model, "config": config}, on_event=None)["thread"]["id"]
        current.write_text(thread_id + "\n", encoding="utf-8")
        with open(BASE / "threads.log", "a", encoding="utf-8") as log:
            log.write("{} {} {}\n".format(thread_id, args.lane, cwd))
    turn = client.request(
        "turn/start",
        {
            "threadId": thread_id,
            "model": args.model,
            "effort": args.effort,
            "input": text_input(directive(args.mode, args.files) + "\n" + ASK_RULE + "\n" + text),
        },
        on_event=None,
    )["turn"]
    active.write_text(turn["id"] + "\n", encoding="utf-8")
    (BASE / "latest_lane").write_text(args.lane + "\n", encoding="utf-8")
    print("TURN STARTED thread={} turn={} mode={}".format(thread_id, turn["id"], args.mode))
    return follow(control, client, thread_id, turn["id"], None, ())


if __name__ == "__main__":
    sys.exit(main())
