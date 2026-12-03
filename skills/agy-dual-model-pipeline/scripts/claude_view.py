#!/usr/bin/env python3
"""Watch the Claude Code lanes driven by claude_drive.py in their official live TUI.

Start this in a terminal:

    claude watch          open `claude agents` or follow the lane whose turn started last
    claude watch <lane>   attach directly to `<lane>`

On Windows (or any host without tmux), this invokes official `claude attach <id|name>`
(press Left Arrow for `claude agents` multi-session view, Ctrl+Z to detach without stopping)
or `claude agents` when no lane session is active yet. On POSIX with tmux, it attaches to
the `agy-claude` tmux server.
"""
import os
import subprocess
import sys
import time

from claude_drive import (
    CLAUDE,
    CONTROL,
    HAS_TMUX,
    SERVER,
    SESSION,
    TMUX,
    Lane,
    bg_session_name,
    clean_child_env,
    read_json,
    session_exists,
    window_exists,
)


def attach_native_bg(pinned):
    latest = CONTROL / "latest_lane"
    lane_id = pinned or (latest.read_text(encoding="utf-8").strip() if latest.exists() else None)
    if lane_id:
        lane = Lane(lane_id)
        if lane.current.exists():
            session = read_json(lane.current)
            target = session.get("bg_id") or bg_session_name(lane, session)
            subprocess.run([CLAUDE, "attach", target], env=clean_child_env())
            return
    subprocess.run([CLAUDE, "agents"], env=clean_child_env())


def attach_tmux(lane):
    if lane is None:
        subprocess.run([TMUX, "-L", SERVER, "attach-session", "-t", SESSION])
        return
    view = "view-{}".format(os.getpid())
    subprocess.run([TMUX, "-L", SERVER, "new-session", "-t", SESSION, "-s", view,
                    ";", "set", "-t", view, "destroy-unattached", "on",
                    ";", "select-window", "-t", "{}:={}".format(view, lane)])


def main():
    lane = sys.argv[1] if len(sys.argv) > 1 else None
    if not HAS_TMUX:
        attach_native_bg(lane)
        return
    waiting = False
    try:
        while True:
            if lane is None and session_exists() or lane is not None and window_exists(Lane(lane)):
                attach_tmux(lane)
                if session_exists():
                    return
                print("\nClaude 会话所在的 tmux 已关闭，等待主代理重新开启……", flush=True)
                waiting = True
            elif not waiting:
                print("等待主代理开启 Claude {}……".format("会话" if lane is None else "车道 " + lane), flush=True)
                waiting = True
            time.sleep(2)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
