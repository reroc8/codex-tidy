#!/usr/bin/env python3
"""Offline repair for a renamed Codex desktop project cache entry."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import subprocess
import time
from pathlib import Path
from typing import Any


DEFAULT_CODEX_HOME = Path(
    os.environ.get("CODEX_HOME", Path.home() / ".codex")
).expanduser()
DEFAULT_STATE = DEFAULT_CODEX_HOME / ".codex-global-state.json"


def default_app_binary() -> Path:
    override = os.environ.get("CODEX_APP_BINARY")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        return Path("ChatGPT.exe")
    return Path("/Applications/ChatGPT.app/Contents/MacOS/ChatGPT")


DEFAULT_APP_BINARY = default_app_binary()
WINDOWS_PROCESS_NAMES = ("ChatGPT.exe", "Codex.exe")


def app_process_patterns(binary: Path) -> list[str]:
    patterns = [str(binary), binary.name]
    for parent in binary.parents:
        if parent.suffix == ".app":
            patterns.append(parent.name)
            break
    return list(dict.fromkeys(patterns))


def windows_process_names(binary: Path) -> list[str]:
    names = [binary.stem + ".exe", *WINDOWS_PROCESS_NAMES]
    return list(dict.fromkeys(names))


def app_is_running(binary: Path) -> bool:
    if os.name == "nt":
        for name in windows_process_names(binary):
            completed = subprocess.run(
                ["tasklist", "/FI", f"IMAGENAME eq {name}"],
                capture_output=True,
                text=True,
            )
            if name.lower() in completed.stdout.lower():
                return True
        return False
    pgrep = shutil.which("pgrep")
    if not pgrep:
        raise RuntimeError(
            "当前系统无法检测 Codex 进程；确认 Codex 已退出后加 --skip-process-check"
        )
    for pattern in app_process_patterns(binary):
        completed = subprocess.run(
            [pgrep, "-f", pattern],
            capture_output=True,
            text=True,
        )
        if completed.returncode == 0:
            return True
    return False


def fsync_directory(path: Path) -> None:
    try:
        directory = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        try:
            os.fsync(directory)
        except OSError:
            pass
    finally:
        os.close(directory)


def replace_exact(value: Any, old: str, new: str) -> tuple[Any, int]:
    if isinstance(value, str):
        if value == old:
            return new, 1
        return value, 0
    if isinstance(value, list):
        output = []
        count = 0
        for item in value:
            replacement, changed = replace_exact(item, old, new)
            output.append(replacement)
            count += changed
        return output, count
    if isinstance(value, dict):
        output = {}
        count = 0
        for key, item in value.items():
            replacement, changed = replace_exact(item, old, new)
            output[key] = replacement
            count += changed
        return output, count
    return value, 0


def atomic_write(path: Path, value: dict) -> None:
    temporary = path.with_name(
        f".{path.name}.tmp-{os.getpid()}-{int(time.time())}"
    )
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, stat.S_IMODE(path.stat().st_mode))
        os.replace(temporary, path)
        fsync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def repair(state_path: Path, project_id: str, name: str, root: str) -> dict:
    state = json.loads(state_path.read_text(encoding="utf-8"))
    projects = state.get("local-projects", {})
    project = projects.get(project_id)
    if not isinstance(project, dict):
        raise RuntimeError(f"找不到桌面项目：{project_id}")
    old_roots = [str(path) for path in project.get("rootPaths", [])]
    if len(old_roots) != 1:
        raise RuntimeError(f"项目根路径不是唯一值，未修改：{old_roots!r}")
    old_root = old_roots[0]
    if old_root == root and project.get("name") == name:
        return {
            "updated": False,
            "reason": "项目名称和根路径已是目标值",
            "projectId": project_id,
            "oldRoot": old_root,
            "root": root,
        }

    project.update(
        {
            "name": name,
            "rootPaths": [root],
            "updatedAt": int(time.time() * 1000),
        }
    )
    counts = {"thread-writable-roots": 0, "thread-workspace-root-hints": 0}
    for key in counts:
        if key in state:
            state[key], counts[key] = replace_exact(state[key], old_root, root)

    atom_values = state.get("electron-persisted-atom-state", {})
    atom_count = 0
    if isinstance(atom_values, dict):
        for atom_key, atom_value in atom_values.items():
            if not isinstance(atom_value, dict):
                continue
            project_ref = atom_value.get("project")
            if not isinstance(project_ref, dict):
                continue
            if project_ref.get("projectId") != project_id:
                continue
            atom_values[atom_key], changed = replace_exact(atom_value, old_root, root)
            atom_count += changed
    counts["electron-persisted-atom-state"] = atom_count
    atomic_write(state_path, state)

    read_back = json.loads(state_path.read_text(encoding="utf-8"))
    after = read_back.get("local-projects", {}).get(project_id, {})
    if after.get("name") != name or after.get("rootPaths") != [root]:
        raise RuntimeError("写入后项目缓存回读不一致")
    return {
        "updated": True,
        "projectId": project_id,
        "oldRoot": old_root,
        "root": root,
        "pathsReplaced": counts,
        "after": after,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="离线修复 Codex 桌面项目缓存")
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--root", required=True)
    parser.add_argument("--codex-home", default=None)
    parser.add_argument("--state", default=None)
    parser.add_argument("--app-binary", default=str(DEFAULT_APP_BINARY))
    parser.add_argument("--skip-process-check", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    codex_home = (
        Path(args.codex_home).expanduser()
        if args.codex_home
        else DEFAULT_CODEX_HOME
    )
    state_path = (
        Path(args.state).expanduser()
        if args.state
        else codex_home / ".codex-global-state.json"
    )
    app_binary = Path(args.app_binary).expanduser()
    if not state_path.is_file():
        raise SystemExit(f"找不到全局状态文件：{state_path}")
    if (
        not args.dry_run
        and not args.skip_process_check
        and app_is_running(app_binary)
    ):
        raise SystemExit("Codex 仍在运行；请完全退出 Codex 后再执行离线修复")
    if args.dry_run:
        state = json.loads(state_path.read_text(encoding="utf-8"))
        project = state.get("local-projects", {}).get(args.project_id)
        if not isinstance(project, dict):
            raise SystemExit(f"找不到桌面项目：{args.project_id}")
        print(
            json.dumps(
                {
                    "dryRun": True,
                    "before": project,
                    "proposed": {
                        **project,
                        "name": args.name,
                        "rootPaths": [args.root],
                    },
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    print(json.dumps(repair(state_path, args.project_id, args.name, args.root), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
