---
name: codex-project-maintenance
description: 给 `~/Code/projects` 下的新 Codex 项目分配下一个稳定编号，改名目录并同步 Codex 项目注册表、线程路径、`config.toml` 信任路径和桌面项目缓存。用户说新项目没编号、要补编号、项目显示名与目录不一致、项目保存失败时使用；不改会话标题、会话正文、Git 历史或项目文件内容。
---

# Codex 项目管理

只处理 Codex 项目入口和项目目录，不处理会话标题。会话标题使用 `codex-conversation-renamer`。

## 固定规则

- 项目统一位于 `~/Code/projects/<编号>-<项目名>/`。
- 编号按现有两位编号递增，不复用；`90` 保留给历史项目，不参与计算。
- 三字编号（例如 `041-`）视为独立编号段，不参与“下一个编号”计算。
- 改目录时默认保留旧路径兼容软链接，避免已有路径引用立即失效。
- 不改项目内容、Git 历史、会话标题或会话正文。
- 项目改名不使用侧栏“重命名项目”作为主流程；旧版运行时映射缺失时，侧栏保存会报“项目保存失败”。
- 不在 Codex 运行时直接编辑本地全局状态文件（默认 `~/.codex/.codex-global-state.json`）；运行中的 Codex 会覆盖文件。

## 风险

- 如果项目正是当前会话的工作目录，改名后当前会话的沙箱可能拒绝启动新命令（symlinked writable root），需要重启 Codex 才能恢复。优先在会话结束后执行；必须当场执行时，先说明这一点。

## 执行流程

依赖 Codex 本地安装的 `codex app-server`。默认读取 `CODEX_HOME`，未设置时使用 `~/.codex`；CLI、配置、全局状态、线程数据库和 DevTools 端口都可以显式指定。脚本必须运行在目标 Codex 状态所在的机器上，不负责从控制端修改远端主机。

脚本会写项目注册表，必须用非沙箱/提权方式运行；普通沙箱下会出现 `Operation not permitted`。

1. 先预览，不写任何东西：

```bash
python3 "$HOME/.codex/skills/codex-project-maintenance/scripts/number_project.py" --path "<项目目录>"
```

2. 把“旧路径 → 新路径、编号、项目名”给用户确认。用户已明确要求编号时，可视为已授权。
3. 执行：

```bash
python3 "$HOME/.codex/skills/codex-project-maintenance/scripts/number_project.py" --path "<项目目录>" --apply
```

4. 核对脚本输出中的目录、项目名称、根路径、线程路径数量、`config.toml` 迁移结果和桌面缓存结果。脚本会同步项目注册表、线程 `cwd`/沙箱策略、旧路径信任段、桌面项目缓存和历史线程工作区路径。
5. 用 `mcp__codex_app__list_projects` 回读 `label` 和 `path`。三层都应一致：app-server 项目、全局状态、侧栏显示。
6. 桌面缓存未更新时，Codex 保持运行时单独重试：

```bash
node "$HOME/.codex/skills/codex-project-maintenance/scripts/desktop_project_state.mjs" \
  --project-id "<项目ID>" \
  --name "<新项目名>" \
  --root "<新路径>" \
  --previous-root "<旧路径>" \
  --port 9229
```

7. CDP `127.0.0.1:9229` 不可用或上一步失败时，完全退出 Codex，再运行离线修复，之后重新打开 Codex：

```bash
python3 "$HOME/.codex/skills/codex-project-maintenance/scripts/repair_desktop_project_cache.py" \
  --project-id "<项目ID>" \
  --name "<新项目名>" \
  --root "<新路径>" \
  --codex-home "$HOME/.codex"
```

非默认 Codex 安装可用 `--cli`、`--codex-home`、`--config`、`--global-state`、`--state-db`、`--desktop-port` 覆盖。离线修复还支持 `--state`、`--app-binary` 和 `--skip-process-check`。对应环境变量为 `CODEX_CLI`、`CODEX_HOME`、`CODEX_DEVTOOLS_PORT`、`CODEX_APP_BINARY` 和 `NODE_BINARY`。

## 失败处理

- 找不到 Codex 项目入口：停止，不改目录。
- 目标编号目录已存在：停止，不覆盖。
- 项目名称与目录不一致且不是目标编号名：停止，先人工确认。
- 改名后 app-server 更新失败：目录保持新名并保留兼容链接，报告注册表未更新；不要删除链接或强行改回。
- `config.toml` 同时存在旧路径和新路径信任段：停止自动合并，人工核对，避免覆盖已有信任设置。
- 桌面缓存同步失败：不回滚目录或项目注册表；按步骤 6、7 补同步。

## 输出

报告旧路径、新路径、编号、Codex 项目 ID、项目名称、兼容链接状态、`config.toml` 迁移结果、桌面缓存结果，以及实际回读结果。没有实际执行时明确写“仅预览”。桌面缓存失败时明确写“需重启 Codex 或运行离线修复脚本”。
