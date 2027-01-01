from __future__ import annotations

import importlib.util
import json
import sqlite3
import tempfile
import tomllib
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PROJECT_SKILL_ROOT = ROOT / "skills" / "codex-project-maintenance"
PROJECT_ID = "project-123"
OLD_ROOT = Path("/Users/example/Code/projects/示例项目")
NEW_ROOT = Path("/Users/example/Code/projects/35-示例项目")


def load_module(name: str, relative_path: str):
    path = PROJECT_SKILL_ROOT / relative_path
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载模块：{path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


NUMBER_PROJECT = load_module("number_project", "scripts/number_project.py")
REPAIR_CACHE = load_module(
    "repair_desktop_project_cache",
    "scripts/repair_desktop_project_cache.py",
)


class ConfigTrustTests(unittest.TestCase):
    def test_move_config_trust_migrates_once(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = Path(temporary) / "config.toml"
            config.write_text(
                '[model_providers.example]\nname = "example"\n\n'
                f"[projects.{json.dumps(str(OLD_ROOT))}]"
                '\ntrust_level = "trusted"\n',
                encoding="utf-8",
            )

            first = NUMBER_PROJECT.move_config_trust(
                config,
                OLD_ROOT,
                NEW_ROOT,
            )
            second = NUMBER_PROJECT.move_config_trust(
                config,
                OLD_ROOT,
                NEW_ROOT,
            )
            text = config.read_text(encoding="utf-8")
            projects = tomllib.loads(text).get("projects", {})

            self.assertTrue(first["updated"])
            self.assertFalse(second["updated"])
            self.assertNotIn(str(OLD_ROOT), projects)
            self.assertIn(str(NEW_ROOT), projects)

    def test_move_config_trust_refuses_duplicate_sections(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = Path(temporary) / "config.toml"
            config.write_text(
                f"[projects.{json.dumps(str(OLD_ROOT))}]"
                '\ntrust_level = "trusted"\n\n'
                f"[projects.{json.dumps(str(NEW_ROOT))}]"
                '\ntrust_level = "trusted"\n',
                encoding="utf-8",
            )

            with self.assertRaisesRegex(RuntimeError, "同时存在"):
                NUMBER_PROJECT.move_config_trust(
                    config,
                    OLD_ROOT,
                    NEW_ROOT,
                )

    def test_move_config_trust_handles_windows_style_paths(self):
        windows_old = Path(r"C:\Users\example\Code\projects\示例项目")
        windows_new = Path(r"C:\Users\example\Code\projects\35-示例项目")

        with tempfile.TemporaryDirectory() as temporary:
            config = Path(temporary) / "config.toml"
            config.write_text(
                f"[projects.{json.dumps(str(windows_old))}]"
                '\ntrust_level = "trusted"\n',
                encoding="utf-8",
            )

            result = NUMBER_PROJECT.move_config_trust(
                config,
                windows_old,
                windows_new,
            )
            projects = tomllib.loads(
                config.read_text(encoding="utf-8")
            )["projects"]

        self.assertTrue(result["updated"])
        self.assertIn(str(windows_new), projects)
        self.assertNotIn(str(windows_old), projects)


class DesktopLookupTests(unittest.TestCase):
    def test_find_desktop_project_id_by_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary) / "state.json"
            state.write_text(
                json.dumps(
                    {
                        "local-projects": {
                            PROJECT_ID: {
                                "name": "示例项目",
                                "rootPaths": [str(OLD_ROOT)],
                            },
                            "another-project": {
                                "name": "Other",
                                "rootPaths": ["/tmp/other"],
                            },
                        }
                    }
                ),
                encoding="utf-8",
            )

            self.assertEqual(
                NUMBER_PROJECT.find_desktop_project_id(
                    state,
                    [OLD_ROOT, NEW_ROOT],
                ),
                PROJECT_ID,
            )

    def test_find_desktop_project_id_rejects_ambiguity(self):
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary) / "state.json"
            state.write_text(
                json.dumps(
                    {
                        "local-projects": {
                            "one": {"rootPaths": [str(OLD_ROOT)]},
                            "two": {"rootPaths": [str(NEW_ROOT)]},
                        }
                    }
                ),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(RuntimeError, "多个项目"):
                NUMBER_PROJECT.find_desktop_project_id(
                    state,
                    [OLD_ROOT, NEW_ROOT],
                )


class PathResolutionTests(unittest.TestCase):
    def test_resolve_codex_paths_uses_codex_home(self):
        config, global_state, state_db, codex_home = (
            NUMBER_PROJECT.resolve_codex_paths(
                "/tmp/custom-codex-home",
                None,
                None,
                None,
            )
        )

        self.assertEqual(codex_home, Path("/tmp/custom-codex-home"))
        self.assertEqual(config, codex_home / "config.toml")
        self.assertEqual(
            global_state,
            codex_home / ".codex-global-state.json",
        )
        self.assertEqual(state_db, codex_home / "state_5.sqlite")

    def test_resolve_codex_cli_accepts_explicit_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            cli = Path(temporary) / "codex"
            cli.write_text("#!/bin/sh\n", encoding="utf-8")

            self.assertEqual(NUMBER_PROJECT.resolve_codex_cli(str(cli)), cli)


class ThreadDatabaseTests(unittest.TestCase):
    def test_update_thread_paths_uses_custom_database(self):
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "state_5.sqlite"
            connection = sqlite3.connect(database)
            connection.execute(
                "create table threads "
                "(id text primary key, cwd text, sandbox_policy text, project_id text)"
            )
            connection.execute(
                "insert into threads values (?, ?, ?, ?)",
                (
                    "thread-1",
                    str(OLD_ROOT),
                    json.dumps({"root": str(OLD_ROOT)}),
                    None,
                ),
            )
            connection.commit()
            connection.close()

            count = NUMBER_PROJECT.update_thread_paths(
                OLD_ROOT,
                NEW_ROOT,
                PROJECT_ID,
                database,
            )
            connection = sqlite3.connect(database)
            row = connection.execute(
                "select cwd, sandbox_policy, project_id from threads"
            ).fetchone()
            connection.close()

            self.assertEqual(count, 1)
            self.assertEqual(row[0], str(NEW_ROOT))
            self.assertEqual(json.loads(row[1]), {"root": str(NEW_ROOT)})
            self.assertEqual(row[2], PROJECT_ID)


class OfflineRepairTests(unittest.TestCase):
    def make_state(self, path: Path) -> None:
        path.write_text(
            json.dumps(
                {
                    "local-projects": {
                        PROJECT_ID: {
                            "id": PROJECT_ID,
                            "name": "示例项目",
                            "rootPaths": [str(OLD_ROOT)],
                            "createdAt": 1,
                            "updatedAt": 2,
                        }
                    },
                    "thread-writable-roots": {
                        "thread-1": [str(OLD_ROOT), "/tmp/other"]
                    },
                    "thread-workspace-root-hints": {
                        "thread-1": str(OLD_ROOT)
                    },
                    "electron-persisted-atom-state": {
                        "thread-workspace-state-v1:thread-1": {
                            "project": {"projectId": PROJECT_ID},
                            "applied": {
                                "projectSources": [str(OLD_ROOT)],
                                "cwd": str(NEW_ROOT),
                                "runtimeWorkspaceRoots": [str(OLD_ROOT)],
                            },
                        }
                    },
                }
            ),
            encoding="utf-8",
        )

    def test_repair_updates_project_threads_and_atoms(self):
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary) / "state.json"
            self.make_state(state)

            result = REPAIR_CACHE.repair(
                state,
                PROJECT_ID,
                NEW_ROOT.name,
                str(NEW_ROOT),
            )
            repaired = json.loads(state.read_text(encoding="utf-8"))

            self.assertTrue(result["updated"])
            self.assertEqual(
                repaired["local-projects"][PROJECT_ID]["rootPaths"],
                [str(NEW_ROOT)],
            )
            self.assertEqual(
                repaired["thread-writable-roots"]["thread-1"],
                [str(NEW_ROOT), "/tmp/other"],
            )
            atom = repaired["electron-persisted-atom-state"][
                "thread-workspace-state-v1:thread-1"
            ]["applied"]
            self.assertEqual(atom["projectSources"], [str(NEW_ROOT)])
            self.assertEqual(atom["runtimeWorkspaceRoots"], [str(NEW_ROOT)])

    def test_repair_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary) / "state.json"
            self.make_state(state)
            REPAIR_CACHE.repair(state, PROJECT_ID, NEW_ROOT.name, str(NEW_ROOT))

            second = REPAIR_CACHE.repair(
                state,
                PROJECT_ID,
                NEW_ROOT.name,
                str(NEW_ROOT),
            )

            self.assertFalse(second["updated"])

    def test_app_process_detection_uses_app_bundle_name(self):
        patterns = REPAIR_CACHE.app_process_patterns(
            Path("/Applications/ChatGPT.app/Contents/MacOS/ChatGPT")
        )
        self.assertIn("ChatGPT.app", patterns)
        self.assertIn("ChatGPT", patterns)

    def test_windows_process_names_cover_common_image_names(self):
        names = REPAIR_CACHE.windows_process_names(Path("ChatGPT.exe"))

        self.assertIn("ChatGPT.exe", names)
        self.assertIn("Codex.exe", names)
        self.assertEqual(len(names), len(set(names)))


if __name__ == "__main__":
    unittest.main()
