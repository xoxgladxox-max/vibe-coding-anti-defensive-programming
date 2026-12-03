#!/usr/bin/env python3
"""Deploy the vibe-coding-anti-defensive-programming worktree as the single source of truth.

Usage:
  python scripts/deploy_local.py          # sync skills & 48 static tools to all local clients
  python scripts/deploy_local.py --check  # read-only SHA256 & hardlink consistency verification
"""
from __future__ import annotations

import argparse
import hashlib
import io
import os
import py_compile
import re
import subprocess
import sys
from pathlib import Path

if sys.platform == "win32":
    for _stream in (sys.stdout, sys.stderr):
        if isinstance(_stream, io.TextIOWrapper):
            _stream.reconfigure(encoding="utf-8", errors="replace")

REPO_ROOT = Path(__file__).resolve().parent.parent
HOME = Path.home()
APPDATA = Path(os.environ.get("APPDATA", HOME / "AppData" / "Roaming"))

AGENTS_SKILLS = HOME / ".agents" / "skills"
AGENTS_TOOLS = HOME / ".agents" / "tools" / "anti-defense"
CODEX_SKILLS = HOME / ".codex" / "skills"
LIMCODE_SKILLS = APPDATA / "Code" / "User" / "globalStorage" / "your-publisher.limcode-test" / "skills"
HANDOVER_DIR = HOME / "Downloads" / "multi-model-pipeline-handover"
AGY_ADP_PLUGIN = HOME / ".gemini" / "config" / "plugins" / "anti-defensive-programming"

SINGLE_SOURCE_SCRIPTS = REPO_ROOT / "skills" / "agy-dual-model-pipeline" / "scripts"
SINGLE_SOURCE_REFS = REPO_ROOT / "skills" / "agy-dual-model-pipeline" / "references"
MMP_SKILL_MD = REPO_ROOT / "skills" / "multi-model-pipeline" / "SKILL.md"


def normalize_bytes(raw: bytes) -> bytes:
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    return raw.decode("utf-8").replace("\r\n", "\n").encode("utf-8")


def write_preserving_hardlink(dst: Path, data: bytes) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_symlink():
        dst.unlink()
    if dst.is_file():
        if dst.read_bytes() == data:
            return
        if dst.stat().st_nlink > 1:
            with open(dst, "wb") as f:
                f.write(data)
            return
    tmp = dst.with_name(f"{dst.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    tmp.replace(dst)


def sync_tree_preserving_links(src: Path, dst: Path) -> int:
    dst.mkdir(parents=True, exist_ok=True)
    expected_rel: set[Path] = set()
    written = 0
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git", ".pytest_cache")]
        rel_dir = Path(root).relative_to(src)
        if rel_dir != Path("."):
            expected_rel.add(rel_dir)
            (dst / rel_dir).mkdir(parents=True, exist_ok=True)
        for fn in sorted(files):
            if fn.endswith((".pyc", ".pyo")):
                continue
            rel_f = rel_dir / fn if rel_dir != Path(".") else Path(fn)
            expected_rel.add(rel_f)
            sf = Path(root) / fn
            df = dst / rel_f
            data = normalize_bytes(sf.read_bytes())
            write_preserving_hardlink(df, data)
            if fn.endswith(".py"):
                py_compile.compile(str(df), doraise=True)
            written += 1

    for root, _dirs, files in os.walk(dst, topdown=False):
        rel_dir = Path(root).relative_to(dst)
        for fn in files:
            rel_f = rel_dir / fn if rel_dir != Path(".") else Path(fn)
            if rel_f not in expected_rel:
                (Path(root) / fn).unlink(missing_ok=True)
        if rel_dir != Path(".") and rel_dir not in expected_rel:
            p = Path(root)
            if not any(p.iterdir()):
                p.rmdir()
    return written


def sync_mmp_bundle(dst_mmp: Path) -> None:
    """Assemble `multi-model-pipeline` from its SKILL.md plus single-source scripts & references."""
    dst_mmp.mkdir(parents=True, exist_ok=True)
    write_preserving_hardlink(dst_mmp / "SKILL.md", normalize_bytes(MMP_SKILL_MD.read_bytes()))
    sync_tree_preserving_links(SINGLE_SOURCE_SCRIPTS, dst_mmp / "scripts")
    sync_tree_preserving_links(SINGLE_SOURCE_REFS, dst_mmp / "references")
    for stale in dst_mmp.iterdir():
        if stale.name not in ("SKILL.md", "scripts", "references"):
            if stale.is_file() or stale.is_symlink():
                stale.unlink(missing_ok=True)


def build_cognitive_consistency_en(zh_skill_md: Path) -> bytes:
    txt = normalize_bytes(zh_skill_md.read_bytes()).decode("utf-8")
    txt = re.sub(r"(?m)^name:\s*认知一致性\s*$", "name: cognitive-consistency", txt, count=1)
    txt = re.sub(
        r'(?m)^description:\s*"在项目的架构规划',
        'description: "《认知一致性》架构与编码准则：在项目的架构规划',
        txt,
        count=1,
    )
    return txt.encode("utf-8")


def ensure_agy_plugin_links() -> None:
    if not AGY_ADP_PLUGIN.is_dir():
        return
    adp_skills = AGY_ADP_PLUGIN / "skills"
    adp_skills.mkdir(parents=True, exist_ok=True)
    for s in ("multi-model-pipeline", "cognitive-consistency", "stop-that-shit"):
        src_s = AGENTS_SKILLS / s
        dst_s = adp_skills / s
        dst_s.mkdir(parents=True, exist_ok=True)
        for item in src_s.iterdir():
            if item.name == "__pycache__":
                continue
            t_item = dst_s / item.name
            if item.is_dir():
                if not t_item.exists():
                    if sys.platform == "win32":
                        subprocess.run(["cmd", "/c", "mklink", "/J", str(t_item), str(item)], check=True, capture_output=True)
                    else:
                        t_item.symlink_to(item, target_is_directory=True)
            else:
                if t_item.is_file() and t_item.stat().st_ino == item.stat().st_ino and item.stat().st_ino != 0:
                    continue
                t_item.unlink(missing_ok=True)
                os.link(item, t_item)


def sha12(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()[:12]


def verify_deployment() -> bool:
    checks = [
        ("multi-model-pipeline", "SKILL.md"),
        ("multi-model-pipeline", "scripts/codex_drive.py"),
        ("multi-model-pipeline", "scripts/codex_view.py"),
        ("multi-model-pipeline", "scripts/claude_drive.py"),
        ("multi-model-pipeline", "scripts/claude_view.py"),
        ("multi-model-pipeline", "scripts/compaction_skill_gate.py"),
        ("multi-model-pipeline", "references/blacklist.md"),
        ("multi-model-pipeline", "references/blacklist-cases.md"),
        ("cognitive-consistency", "SKILL.md"),
        ("stop-that-shit", "SKILL.md"),
    ]
    legacy_dead = ("agent_drive.py", "agent_panel.py", "agent_view.py", "codex_ws.py", "gateway_models.py")
    roots = [r for r in (AGENTS_SKILLS, LIMCODE_SKILLS, HANDOVER_DIR / "skills", AGY_ADP_PLUGIN / "skills") if r.is_dir()]
    all_ok = True
    print("=== Multi-Client Deployment Consistency Matrix ===")
    for sname, rel in checks:
        hs = [sha12(r / sname / rel) for r in roots if (r / sname / rel).is_file()]
        ok = len(hs) == len(roots) and len(set(hs)) == 1
        all_ok = all_ok and ok
        print(f"  [{'OK' if ok else 'DIFF'}] {sname}/{rel:<34} -> {hs[0] if hs else 'MISSING'} ({len(hs)}/{len(roots)} targets)")
    for r in roots:
        for dead in legacy_dead:
            if (r / "multi-model-pipeline" / "scripts" / dead).exists():
                print(f"  [STALE] leftover legacy script not pruned: {r / 'multi-model-pipeline' / 'scripts' / dead}")
                all_ok = False
    tool_cnt = len(list((AGENTS_TOOLS / "tools").rglob("*.py"))) if (AGENTS_TOOLS / "tools").is_dir() else 0
    print(f"  [{'OK' if tool_cnt >= 48 else 'DIFF'}] anti-defense/tools/*.py count = {tool_cnt}")
    return all_ok and tool_cnt >= 48


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", help="Only verify deployment hashes & links")
    ap.add_argument("--extra-tools-dir", action="append", default=[], help="Additional destination dir for anti-defense/tools")
    args = ap.parse_args()

    if args.check:
        return 0 if verify_deployment() else 1

    tool_targets = [AGENTS_TOOLS / "tools"]
    if AGY_ADP_PLUGIN.is_dir():
        tool_targets.append(AGY_ADP_PLUGIN / "tools")
    if HANDOVER_DIR.is_dir():
        tool_targets.append(HANDOVER_DIR / "tools" / "anti-defense" / "tools")
    for extra in args.extra_tools_dir:
        ep = Path(extra)
        if ep.parent.is_dir():
            tool_targets.append(ep)

    full_md_bytes = normalize_bytes((REPO_ROOT / "反过度防御黑名单全集.md").read_bytes())
    for tt in tool_targets:
        n = sync_tree_preserving_links(REPO_ROOT / "tools", tt)
        if tt.parent.name in ("anti-defense", "anti_defense"):
            write_preserving_hardlink(tt.parent / "反过度防御黑名单全集.md", full_md_bytes)
            (tt.parent / "反过度防御140项黑名单全集.md").unlink(missing_ok=True)
        print(f"[TOOLS] synced {n} files -> {tt}")
    if AGY_ADP_PLUGIN.is_dir():
        write_preserving_hardlink(AGY_ADP_PLUGIN / "反过度防御黑名单全集.md", full_md_bytes)
        (AGY_ADP_PLUGIN / "反过度防御140项黑名单全集.md").unlink(missing_ok=True)

    cc_en_bytes = build_cognitive_consistency_en(REPO_ROOT / "skills" / "认知一致性" / "SKILL.md")
    cc_zh_bytes = normalize_bytes((REPO_ROOT / "skills" / "认知一致性" / "SKILL.md").read_bytes())

    skill_roots = [AGENTS_SKILLS]
    if LIMCODE_SKILLS.parent.is_dir():
        skill_roots.append(LIMCODE_SKILLS)
    if HANDOVER_DIR.is_dir():
        skill_roots.append(HANDOVER_DIR / "skills")

    for sr in skill_roots:
        sync_mmp_bundle(sr / "multi-model-pipeline")
        sync_tree_preserving_links(REPO_ROOT / "skills" / "stop-that-shit", sr / "stop-that-shit")
        sync_tree_preserving_links(REPO_ROOT / "skills" / "认知一致性", sr / "cognitive-consistency")
        write_preserving_hardlink(sr / "cognitive-consistency" / "SKILL.md", cc_en_bytes)
        print(f"[SKILLS] synced multi-model-pipeline, cognitive-consistency, stop-that-shit -> {sr}")

    if CODEX_SKILLS.is_dir():
        sync_tree_preserving_links(REPO_ROOT / "skills" / "认知一致性", CODEX_SKILLS / "认知一致性")
        write_preserving_hardlink(CODEX_SKILLS / "认知一致性" / "SKILL.md", cc_zh_bytes)
        sync_tree_preserving_links(REPO_ROOT / "skills" / "stop-that-shit", CODEX_SKILLS / "stop-that-shit")

    ensure_agy_plugin_links()
    return 0 if verify_deployment() else 1


if __name__ == "__main__":
    raise SystemExit(main())
