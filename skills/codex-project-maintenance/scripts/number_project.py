#!/usr/bin/env python3
"""Assign the next stable number to a Codex project."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import time
import tomllib
from pathlib import Path


DEFAULT_ROOT = Path.home() / "Code" / "projects"
DEFAULT_CODEX_HOME = Path(
    os.environ.get("CODEX_HOME", Path.home() / ".codex")
).expanduser()
DEFAULT_CLI_CANDIDATES = (
    Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"),
    Path("/Applications/Codex.app/Contents/Resources/codex-cli/bin/codex"),
)
DEFAULT_DEVTOOLS_PORT = int(os.environ.get("CODEX_DEVTOOLS_PORT", "9229"))
MAIN_NUMBER = re.compile(r"^(\d{2})-")
ANY_NUMBER = re.compile(r"^\d{2,3}-")
RESERVED_NUMBER = 90


def resolve_codex_cli(value: str | None) -> Path:
    requested = value or os.environ.get("CODEX_CLI")
    if requested:
        path = Path(requested).expanduser()
        if path.is_file():
            return path
        found = shutil.which(requested)
        if found:
            return Path(found)
        raise RuntimeError(
            f"找不到 Codex CLI：{requested}；请用 --cli 指定可执行文件"
        )
    for candidate in DEFAULT_CLI_CANDIDATES:
        if candidate.is_file():
            return candidate
    found = shutil.which("codex")
    if found:
        return Path(found)
    raise RuntimeError(
        "找不到 Codex CLI；请用 --cli 指定，或设置 CODEX_CLI"
    )


def resolve_codex_paths(
    codex_home_arg: str | None,
    config_arg: str | None,
    global_state_arg: str | None,
    state_db_arg: str | None,
) -> tuple[Path, Path, Path, Path]:
    codex_home = Path(codex_home_arg).expanduser() if codex_home_arg else DEFAULT_CODEX_HOME
    config = Path(config_arg).expanduser() if config_arg else codex_home / "config.toml"
    global_state = (
        Path(global_state_arg).expanduser()
        if global_state_arg
        else codex_home / ".codex-global-state.json"
    )
    state_db = (
        Path(state_db_arg).expanduser()
        if state_db_arg
        else codex_home / "state_5.sqlite"
    )
    return config, global_state, state_db, codex_home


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


def replace_exact_path(value, old: str, new: str):
    if isinstance(value, str):
        return new if value == old else value
    if isinstance(value, list):
        return [replace_exact_path(item, old, new) for item in value]
    if isinstance(value, dict):
        return {
            key: replace_exact_path(item, old, new)
            for key, item in value.items()
        }
    return value


class AppServer:
    def __init__(self, cli: str):
        self.proc = subprocess.Popen(
            [cli, "app-server", "--stdio"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        self.request_id = 0
        self.call(
            "initialize",
            {
                "clientInfo": {"name": "codex-project-maintenance", "version": "1"},
                "capabilities": {"experimentalApi": True},
            },
        )
        self.proc.stdin.write('{"method":"initialized"}\n')
        self.proc.stdin.flush()

    def call(self, method: str, params: dict) -> dict:
        self.request_id += 1
        request_id = self.request_id
        self.proc.stdin.write(
            json.dumps({"id": request_id, "method": method, "params": params}) + "\n"
        )
        self.proc.stdin.flush()
        for line in self.proc.stdout:
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            if message.get("id") != request_id:
                continue
            if "error" in message:
                raise RuntimeError(f"{method} failed: {message['error']}")
            return message["result"]
        raise RuntimeError("Codex app-server closed unexpectedly")

    def close(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()


def next_number(root: Path) -> int:
    numbers = []
    for child in root.iterdir():
        if not child.is_dir():
            continue
        match = MAIN_NUMBER.match(child.name)
        if not match:
            continue
        number = int(match.group(1))
        if number < RESERVED_NUMBER:
            numbers.append(number)
    return max(numbers) + 1 if numbers else 0


def project_list(server: AppServer) -> list[dict]:
    projects = []
    cursor = None
    while True:
        params = {"limit": 100}
        if cursor:
            params["cursor"] = cursor
        page = server.call("project/list", params)
        projects.extend(page.get("data", []))
        cursor = page.get("nextCursor")
        if not cursor:
            return projects


def find_project(projects: list[dict], source: Path) -> dict | None:
    paths = {str(source), str(source.resolve())}
    matches = [
        project
        for project in projects
        if any(root.get("path") in paths for root in project.get("roots", []))
    ]
    if len(matches) > 1:
        raise RuntimeError("同一目录对应多个 Codex 项目，已停止")
    return matches[0] if matches else None


def find_desktop_project_id(state_path: Path, roots: list[Path]) -> str | None:
    if not state_path.exists():
        return None
    state = json.loads(state_path.read_text(encoding="utf-8"))
    projects = state.get("local-projects")
    if not isinstance(projects, dict):
        return None
    root_strings = {str(path) for path in roots}
    matches = []
    for project_id, project in projects.items():
        if not isinstance(project, dict):
            continue
        project_roots = {str(path) for path in project.get("rootPaths", [])}
        if project_roots & root_strings:
            matches.append(project_id)
    if len(matches) > 1:
        raise RuntimeError(f"桌面项目缓存中同一根路径对应多个项目：{matches!r}")
    return matches[0] if matches else None


def parse_project_header(line: str) -> str | None:
    stripped = line.strip()
    if not stripped.startswith("[projects."):
        return None
    try:
        parsed = tomllib.loads(stripped)
    except tomllib.TOMLDecodeError:
        return None
    projects = parsed.get("projects")
    if not isinstance(projects, dict) or len(projects) != 1:
        return None
    return next(iter(projects))


def move_config_trust(config_path: Path, source: Path, target: Path) -> dict:
    if not config_path.exists():
        return {"updated": False, "reason": "config.toml 不存在"}
    original = config_path.read_text(encoding="utf-8")
    lines = original.splitlines(keepends=True)
    source_index = None
    target_found = False
    for index, line in enumerate(lines):
        project_path = parse_project_header(line)
        if project_path == str(source):
            source_index = index
        elif project_path == str(target):
            target_found = True
    if source_index is None:
        reason = "已迁移" if target_found else "未找到旧路径信任配置"
        return {"updated": False, "reason": reason}
    if target_found:
        raise RuntimeError(
            "config.toml 同时存在旧路径和新路径信任段，未自动修改"
        )

    line = lines[source_index]
    header = re.compile(
        r"^(?P<indent>[ \t]*)\[projects\."
        r"(?P<quoted>\"(?:[^\"\\]|\\.)*\"|'[^']*')\]"
        r"(?P<rest>[^\r\n]*)(?P<eol>\r?\n)?$"
    )
    match = header.match(line)
    if match is None:
        raise RuntimeError(f"无法解析信任配置行：{line.rstrip()!r}")
    quoted_target = json.dumps(str(target), ensure_ascii=False)
    lines[source_index] = (
        f"{match.group('indent')}[projects.{quoted_target}]"
        f"{match.group('rest')}{match.group('eol') or ''}"
    )
    updated = "".join(lines)
    parsed = tomllib.loads(updated)
    project_keys = set(parsed.get("projects", {}))
    if str(source) in project_keys or str(target) not in project_keys:
        raise RuntimeError("config.toml 更新后回读校验失败")

    temporary = config_path.with_name(
        f".{config_path.name}.tmp-{os.getpid()}-{int(time.time())}"
    )
    try:
        with temporary.open("w", encoding="utf-8", newline="") as handle:
            handle.write(updated)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, stat.S_IMODE(config_path.stat().st_mode))
        os.replace(temporary, config_path)
        fsync_directory(config_path.parent)
    finally:
        temporary.unlink(missing_ok=True)
    return {"updated": True, "reason": "trust_level 已迁移"}


def sync_desktop_cache(
    project_id: str,
    name: str,
    root: Path,
    previous_root: Path,
    port: int,
) -> dict:
    node = os.environ.get("NODE_BINARY") or shutil.which("node")
    if not node:
        raise RuntimeError("找不到 Node.js，无法同步桌面项目缓存")
    script = Path(__file__).with_name("desktop_project_state.mjs")
    if not script.exists():
        raise RuntimeError(f"缺少桌面缓存同步脚本：{script}")
    completed = subprocess.run(
        [
            node,
            str(script),
            "--project-id",
            project_id,
            "--name",
            name,
            "--root",
            str(root),
            "--previous-root",
            str(previous_root),
            "--port",
            str(port),
        ],
        capture_output=True,
        text=True,
        timeout=45,
    )
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip()
        raise RuntimeError(f"桌面项目缓存同步失败：{detail}")
    try:
        result = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"桌面缓存脚本输出不是 JSON：{completed.stdout!r}") from exc
    if not result.get("ok"):
        raise RuntimeError(f"桌面项目缓存同步失败：{result.get('error')}")
    return result


def build_plan(source: Path, root: Path, project: dict | None) -> dict:
    number = next_number(root)
    target_name = f"{number:02d}-{source.name}"
    target = root / target_name
    if target.exists() or target.is_symlink():
        raise RuntimeError(f"目标目录已存在：{target}")
    if project is not None:
        allowed_names = {source.name, target_name}
        if project.get("name") not in allowed_names:
            raise RuntimeError(
                f"项目当前名称与目录不一致：{project.get('name')!r}，已停止"
            )
    return {
        "source": str(source),
        "target": str(target),
        "number": number,
        "projectId": project.get("id") if project else None,
        "projectName": project.get("name") if project else None,
    }


def update_project(server: AppServer, project: dict, target: Path) -> dict:
    server.call(
        "project/update",
        {
            "projectId": project["id"],
            "name": target.name,
            "roots": [{"path": str(target)}],
        },
    )
    updated = [p for p in project_list(server) if p.get("id") == project["id"]]
    if len(updated) != 1:
        raise RuntimeError("项目更新后无法唯一回读")
    project = updated[0]
    if project.get("name") != target.name:
        raise RuntimeError(f"项目名称回读不一致：{project.get('name')!r}")
    roots = [item.get("path") for item in project.get("roots", [])]
    if roots != [str(target)]:
        raise RuntimeError(f"项目根目录回读不一致：{roots!r}")
    return project


def update_thread_paths(
    source: Path,
    target: Path,
    project_id: str,
    database: Path,
) -> int:
    if not database.is_file():
        raise RuntimeError(f"找不到 Codex 线程数据库：{database}")
    connection = sqlite3.connect(database, timeout=15)
    try:
        rows = connection.execute(
            "select id, sandbox_policy from threads where cwd=?", (str(source),)
        ).fetchall()
        with connection:
            for thread_id, policy in rows:
                updated_policy = policy
                if policy:
                    policy_value = json.loads(policy)
                    updated_policy = json.dumps(
                        replace_exact_path(
                            policy_value,
                            str(source),
                            str(target),
                        ),
                        ensure_ascii=False,
                    )
                connection.execute(
                    "update threads set cwd=?, sandbox_policy=?, "
                    "project_id=coalesce(project_id, ?) where id=?",
                    (str(target), updated_policy, project_id, thread_id),
                )
        remaining = connection.execute(
            "select count(*) from threads where cwd=?", (str(source),)
        ).fetchone()[0]
        if remaining:
            raise RuntimeError(f"仍有 {remaining} 个线程使用旧路径")
        return len(rows)
    finally:
        connection.close()


def apply_plan(
    source: Path,
    target: Path,
    project: dict | None,
    server: AppServer | None,
    symlink: bool,
    config_path: Path,
    global_state_path: Path,
    state_database: Path,
    desktop_port: int,
) -> dict:
    desktop_project_id = None
    desktop_lookup_error = None
    try:
        desktop_project_id = find_desktop_project_id(
            global_state_path, [source, target]
        )
    except Exception as exc:
        desktop_lookup_error = str(exc)

    source.rename(target)
    try:
        if symlink:
            try:
                os.symlink(target.name, source, target_is_directory=True)
            except OSError as exc:
                hint = (
                    "；Windows 未开启开发者模式时请加 --no-symlink"
                    if os.name == "nt"
                    else ""
                )
                raise RuntimeError(f"创建兼容链接失败：{exc}{hint}") from exc
    except Exception:
        target.rename(source)
        raise
    link_created = symlink
    if project is not None:
        if server is None:
            raise RuntimeError("缺少 app-server 连接；目录已改名并保留兼容链接")
        try:
            update_project(server, project, target)
        except Exception as exc:
            raise RuntimeError(
                f"目录已改名到 {target} 并保留兼容链接，但 Codex 项目注册表更新失败：{exc}"
            ) from exc
        try:
            thread_count = update_thread_paths(
                source, target, project["id"], state_database
            )
        except Exception as exc:
            raise RuntimeError(f"项目已更新，但线程路径同步失败：{exc}") from exc
    else:
        thread_count = 0
    if not target.is_dir():
        raise RuntimeError(f"改名后目标目录不存在：{target}")
    if symlink and not (source.is_symlink() and source.samefile(target)):
        raise RuntimeError("兼容链接校验失败")
    result = {
        "renamed": True,
        "symlink": str(source) if link_created else None,
        "projectUpdated": project is not None,
        "threadsUpdated": thread_count,
        "desktopProjectId": desktop_project_id,
        "configTrustUpdated": False,
        "configTrustError": None,
        "desktopCacheUpdated": False,
        "desktopCacheError": desktop_lookup_error,
    }
    if project is not None:
        try:
            config_result = move_config_trust(config_path, source, target)
            result["configTrustUpdated"] = bool(config_result.get("updated"))
            result["configTrustReason"] = config_result.get("reason")
        except Exception as exc:
            result["configTrustError"] = str(exc)
        if desktop_project_id is not None:
            try:
                desktop_result = sync_desktop_cache(
                    desktop_project_id, target.name, target, source, desktop_port
                )
                result["desktopCacheUpdated"] = True
                result["desktopCacheResult"] = desktop_result
            except Exception as exc:
                result["desktopCacheError"] = str(exc)
        elif result["desktopCacheError"] is None:
            result["desktopCacheError"] = "桌面项目缓存中未找到对应项目"
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="给 Codex 项目分配下一个编号")
    parser.add_argument("--path", default=os.getcwd(), help="项目目录，默认当前目录")
    parser.add_argument("--root", default=str(DEFAULT_ROOT), help="项目根目录")
    parser.add_argument("--cli", default=None, help="Codex CLI；默认自动查找")
    parser.add_argument("--codex-home", default=None, help="Codex 状态目录")
    parser.add_argument("--config", default=None, help="config.toml 路径")
    parser.add_argument("--global-state", default=None, help="桌面全局状态文件")
    parser.add_argument("--state-db", default=None, help="线程数据库路径")
    parser.add_argument(
        "--desktop-port",
        type=int,
        default=DEFAULT_DEVTOOLS_PORT,
        help="Codex Desktop DevTools 端口",
    )
    parser.add_argument("--no-symlink", action="store_true", help="不保留旧路径兼容链接")
    parser.add_argument("--apply", action="store_true", help="实际执行；默认只预览")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args()

    root = Path(args.root).expanduser().resolve()
    source = Path(args.path).expanduser().absolute()
    if source.resolve().parent != root:
        raise SystemExit(f"项目必须直接位于 {root} 下：{source}")
    if not source.is_dir() or source.is_symlink():
        raise SystemExit(f"不是普通项目目录：{source}")
    if ANY_NUMBER.match(source.name):
        print(f"目录已带编号：{source.name}")
        return 0
    config_path, global_state_path, state_database, _ = resolve_codex_paths(
        args.codex_home,
        args.config,
        args.global_state,
        args.state_db,
    )
    cli = resolve_codex_cli(args.cli)

    server = AppServer(str(cli))
    try:
        project = find_project(project_list(server), source)
        if project is None:
            raise SystemExit("没有找到对应的 Codex 项目入口，未做任何修改")
        plan = build_plan(source, root, project)
        if not args.apply:
            result = {**plan, "applied": False}
        else:
            result = {
                **plan,
                "applied": True,
                **apply_plan(
                    source,
                    Path(plan["target"]),
                    project,
                    server,
                    not args.no_symlink,
                    config_path,
                    global_state_path,
                    state_database,
                    args.desktop_port,
                ),
            }
    finally:
        server.close()

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        state = "已执行" if result.get("applied") else "预览"
        print(f"{state}：{result['source']} -> {result['target']}")
        print(f"编号：{result['number']:02d}；Codex 项目：{result.get('projectName')!r}")
        if result.get("applied"):
            print("兼容链接：" + (result.get("symlink") or "未创建"))
            print(f"同步线程路径：{result.get('threadsUpdated', 0)} 个。")
            if result.get("configTrustUpdated"):
                print("config.toml：旧路径信任配置已迁移。")
            elif result.get("configTrustError"):
                print(f"config.toml 未迁移：{result['configTrustError']}")
            else:
                print(f"config.toml：{result.get('configTrustReason') or '无需修改'}。")
            if result.get("desktopCacheUpdated"):
                print("桌面项目缓存：名称和根路径已同步并回读。")
                workspace = (
                    result.get("desktopCacheResult", {}).get("workspaceState") or {}
                )
                side_keys = workspace.get("sideKeys", {})
                side_paths = sum(
                    item.get("replacedPaths", 0) for item in side_keys.values()
                )
                workspace_paths = (
                    workspace.get("atomPathsReplaced", 0) + side_paths
                )
                if workspace_paths:
                    print(f"历史线程工作区路径：已同步 {workspace_paths} 处。")
            else:
                print(f"桌面项目缓存未同步：{result.get('desktopCacheError')}")
                print(
                    "处理方式：Codex 运行时重试 desktop_project_state.mjs；"
                    "否则完全退出 Codex 后运行 repair_desktop_project_cache.py。"
                )
            print("Codex 项目名称和根目录已回读核对。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(1)
