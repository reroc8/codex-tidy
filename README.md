# Codex 工作区维护

这里放的是减少 Codex Desktop 现场混乱的维护工具，不是 Codex 能力扩展，也不是泛化的“技能合集”。

它目前处理两类反复出现的问题：

- 会话标题重复、缺主题或格式不统一，导致侧栏难以定位
- 项目名称、目录、线程路径、信任配置和桌面缓存不一致，导致项目保存失败或路径错乱

两个模块都按 Codex skill 目录格式安装，但共同点在于维护工作区的一致性，而不是扩展 Codex 的功能。

| 模块 | 用途 |
| --- | --- |
| `codex-conversation-renamer`（v1.1.0） | 按 `MMDD\|主题\|类型` 整理 Codex 会话标题 |
| `codex-project-maintenance` | 给项目补稳定编号，并同步项目改名涉及的目录、线程和缓存 |

两个模块处理的对象和权限边界不同：

- 会话标题只由 `codex-conversation-renamer` 修改
- 项目名称、项目路径和项目注册表只由 `codex-project-maintenance` 修改

合并到一个仓库是为了统一安装、测试和版本管理，不是让两个模块互相调用或改写对方的数据。

## 安装

```bash
git clone https://github.com/reroc8/codex-tidy.git \
  ~/Code/tools/codex-tidy

bash ~/Code/tools/codex-tidy/install.sh
```

默认安装到 `~/.codex/skills/`。也可以指定目录：

```bash
bash install.sh /path/to/skills
```

安装脚本会复制：

```text
~/.codex/skills/codex-conversation-renamer/
~/.codex/skills/codex-project-maintenance/
```

重新打开 Codex 会话后使用。

### Windows

PowerShell 安装，不需要 Git Bash：

```powershell
git clone https://github.com/reroc8/codex-tidy.git "$env:USERPROFILE\Code\tools\codex-tidy"
powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\Code\tools\codex-tidy\install.ps1"
```

默认安装到 `$env:USERPROFILE\.codex\skills`，可用 `-Target` 覆盖。已经在用 Git Bash 的话，`bash install.sh` 同样可用，不再依赖 rsync。

Windows 上的运行差异：

- Python 命令通常是 `python`，不是 `python3`
- 改名项目时默认创建旧路径兼容链接；没有开启开发者模式会失败，加 `--no-symlink`
- 离线修复用 `tasklist` 检测进程，默认检查 `ChatGPT.exe` 和 `Codex.exe`；安装名不同时用 `--app-binary` 指定，或在确认 Codex 已退出后用 `--skip-process-check`
- DevTools 地址仍是 `127.0.0.1:9229`

## codex-conversation-renamer（v1.1.0）

当前版本：`v1.1.0`

把 Codex task 标题规范为：

```text
MMDD|主题|类型
```

日期取会话创建时间，按 `Asia/Shanghai` 转换。支持当天、日期范围、全部历史，以及旧格式迁移。

调用示例：

```text
使用 $codex-conversation-renamer 整理全部历史会话，按 MMDD|主题|类型 命名。
```

修改边界：

- “检查、审阅、梳理”默认只读；只有明确要求改名或确认上一轮清单后才写入
- 只通过 Codex app thread 工具修改标题
- 不改项目、工作区、会话正文或底层数据库
- 排除自动运行、子代理和内部审查线程
- 没有明确主题、创建时间不可信或无法核验的会话保留原名
- 明确授权按 `createdAt` 更正时优先更正；仅迁移旧格式时保留原日期、主题和类型；其他日期冲突保留原名并待确认
- 修改后回读，报告成功、保留、失败和未核验项

完整规则见 [skills/codex-conversation-renamer/SKILL.md](skills/codex-conversation-renamer/SKILL.md)。

## codex-project-maintenance

给 `~/Code/projects` 下的项目补稳定编号，并同步项目改名涉及的多层状态。

它处理：

- app-server 项目名称和根路径
- 线程 `cwd` 和沙箱策略
- 旧路径兼容软链接
- `~/.codex/config.toml` 的 `trust_level`
- 桌面端 `local-projects` 缓存
- 历史线程工作区中的旧路径
- Codex 完全退出后的离线兜底修复

### 环境

- Python 3.11+
- 一个可访问本地状态目录的 Codex 安装
- Node.js 22+（仅桌面缓存在线同步和离线状态修复需要）

`codex-conversation-renamer` 不依赖操作系统，依赖的是 Codex app 暴露的线程工具。

`codex-project-maintenance` 是本地维护脚本，必须运行在目标 Codex 状态所在的机器上。它不是远程编排器；如果项目在远端 Codex host，需要在远端主机执行，而不是从控制端改本地文件。

macOS 上做过真实 Codex Desktop 验证。Windows 提供 PowerShell 安装脚本，进程检测走 `tasklist`，单元测试在 `windows-latest` 上运行；Windows 的真实桌面缓存和 DevTools 行为尚未实测。Linux 未实测。

默认路径：

- Codex 状态目录：`$CODEX_HOME`，未设置时使用 `~/.codex`
- Codex CLI：先查 `CODEX_CLI`、常见 Codex app 路径，再查 `PATH`
- DevTools：`127.0.0.1:9229`

### 非默认安装

```bash
python3 "$HOME/.codex/skills/codex-project-maintenance/scripts/number_project.py" \
  --path "/srv/projects/example-project" \
  --root "/srv/projects" \
  --cli "/opt/codex/bin/codex" \
  --codex-home "/srv/codex-home"
```

可分别覆盖 `--config`、`--global-state`、`--state-db` 和 `--desktop-port`。不保留软链接时加 `--no-symlink`。

对应环境变量：`CODEX_HOME`、`CODEX_CLI`、`CODEX_DEVTOOLS_PORT`、`CODEX_APP_BINARY`、`NODE_BINARY`。

### 预览

```bash
python3 "$HOME/.codex/skills/codex-project-maintenance/scripts/number_project.py" \
  --path "$HOME/Code/projects/example-project"
```

### 执行

确认“旧路径 → 新路径、编号、项目名”后：

```bash
python3 "$HOME/.codex/skills/codex-project-maintenance/scripts/number_project.py" \
  --path "$HOME/Code/projects/example-project" \
  --apply
```

脚本会写 app-server、线程数据库和本地 Codex 状态目录，需要在 Codex 的提权/非沙箱终端中运行。

### 桌面缓存补同步

正常情况下脚本会自动调用：

```bash
node "$HOME/.codex/skills/codex-project-maintenance/scripts/desktop_project_state.mjs" \
  --project-id "<项目ID>" \
  --name "<新项目名>" \
  --root "<新路径>" \
  --previous-root "<旧路径>" \
  --port 9229
```

支持 `--dry-run`。

### 离线兜底

如果 DevTools 不可用，完全退出 Codex 后运行：

```bash
python3 "$HOME/.codex/skills/codex-project-maintenance/scripts/repair_desktop_project_cache.py" \
  --project-id "<项目ID>" \
  --name "<新项目名>" \
  --root "<新路径>" \
  --codex-home "$HOME/.codex"
```

脚本会拒绝在 Codex 仍运行时写入。非默认安装可使用 `--state` 和 `--app-binary`；无法自动检测进程时，在确认 Codex 已退出后使用 `--skip-process-check`。

完整规则见 [skills/codex-project-maintenance/SKILL.md](skills/codex-project-maintenance/SKILL.md)。

## 隐私

- 不主动上传：两个技能不把会话内容、标题、路径或统计发到额外服务。`codex-project-maintenance` 访问本机 DevTools 仅用于同步桌面项目状态；Codex 自身的数据处理遵循运行环境及其配置。
- 读取范围：`$CODEX_HOME` 下的全局状态、线程数据库、`config.toml`，以及为补全标题而读取的会话记录。
- 写入范围：会话标题、项目注册表、线程 `cwd` 和沙箱策略、`config.toml` 信任段、桌面项目缓存、旧路径兼容链接。
- 不写遥测、不建账号；改名清单和备份不发送到额外服务。
- 仓库示例统一使用 `示例项目` 和通用路径，不包含真实项目名、用户名或主机名。

## 许可证

本项目使用 [MIT License](LICENSE)。

## 安全边界

- 不修改项目文件内容、Git 历史、会话正文或底层会话数据库
- 项目目标目录已存在时停止，不覆盖
- 项目名称与目录不一致且不是目标名时停止
- 不改写本地全局状态文件来绕过运行中的 Codex
- 不把用户会话、标题备份、全局状态备份或本机日志提交到仓库

如果项目正好是当前会话的工作目录，改名后当前会话沙箱可能暂时拒绝启动命令。优先在会话结束后执行，或接受一次 Codex 重启。

## 已知限制

- `codex-project-maintenance` 只在 macOS Codex Desktop 上做过真实环境验证；Windows 有 CI 单测，但不等于真实桌面验证
- 项目维护只作用于目标主机上的本地 Codex 状态，不直接管理远端 Codex host
- 依赖 Codex app-server 和桌面端内部状态结构，Codex 升级后需要重新验证
- 侧栏“重命名项目”在旧运行时映射缺失时仍可能报“项目保存失败”，不建议作为主流程
- CI 不连接真实 Codex Desktop；涉及 DevTools 和桌面状态的改动需要在本机 dry-run 和回读验证

## 开发

```bash
python3 -m unittest discover -s tests -v
python3 -m compileall -q skills tests
node --check skills/codex-project-maintenance/scripts/desktop_project_state.mjs
bash -n install.sh
```

## 目录

```text
.
├── install.sh
├── install.ps1
├── skills/
│   ├── codex-conversation-renamer/
│   │   ├── SKILL.md
│   │   └── agents/openai.yaml
│   └── codex-project-maintenance/
│       ├── SKILL.md
│       ├── agents/openai.yaml
│       └── scripts/
│           ├── number_project.py
│           ├── desktop_project_state.mjs
│           └── repair_desktop_project_cache.py
├── tests/test_project_maintenance.py
└── .github/workflows/test.yml
```
