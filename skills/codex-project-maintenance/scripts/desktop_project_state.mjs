import process from "node:process";

function parseArgs(argv) {
  const values = { dryRun: false, port: 9229, previousRoot: null };
  for (let index = 0; index < argv.length; index += 1) {
    const key = argv[index];
    if (key === "--dry-run") {
      values.dryRun = true;
      continue;
    }
    if (
      key === "--project-id"
      || key === "--name"
      || key === "--root"
      || key === "--previous-root"
      || key === "--port"
    ) {
      const value = argv[index + 1];
      if (!value) {
        throw new Error(`缺少参数值：${key}`);
      }
      values[key.slice(2).replace(/-([a-z])/g, (_, letter) => letter.toUpperCase())] = value;
      index += 1;
      continue;
    }
    throw new Error(`未知参数：${key}`);
  }
  if (!values.projectId || !values.name || !values.root) {
    throw new Error(
      "用法：desktop_project_state.mjs --project-id <id> --name <name> "
      + "--root <path> [--previous-root <path>] [--dry-run]",
    );
  }
  values.port = Number(values.port);
  return values;
}

async function findPage(port) {
  const response = await fetch(`http://127.0.0.1:${port}/json/list`);
  if (!response.ok) {
    throw new Error(`CDP 列表请求失败：HTTP ${response.status}`);
  }
  const pages = await response.json();
  const candidates = pages.filter(
    (page) => page.type === "page" && page.url === "app://-/index.html",
  );
  if (candidates.length === 0) {
    throw new Error("没有找到 Codex 主页面；请确认 Codex 已打开且 DevTools 端口可用");
  }
  return candidates[0];
}

function evaluateOverCdp(webSocketUrl, expression, timeoutMs = 20000) {
  return new Promise((resolve, reject) => {
    const socket = new WebSocket(webSocketUrl);
    const timer = setTimeout(() => {
      socket.close();
      reject(new Error("等待 CDP 响应超时"));
    }, timeoutMs);
    const finish = (callback, value) => {
      clearTimeout(timer);
      try {
        socket.close();
      } catch {}
      callback(value);
    };
    socket.addEventListener("open", () => {
      socket.send(
        JSON.stringify({
          id: 1,
          method: "Runtime.evaluate",
          params: {
            expression,
            awaitPromise: true,
            returnByValue: true,
            userGesture: true,
          },
        }),
      );
    });
    socket.addEventListener("message", (event) => {
      const message = JSON.parse(event.data);
      if (message.id !== 1) {
        return;
      }
      if (message.error) {
        finish(reject, new Error(message.error.message ?? JSON.stringify(message.error)));
        return;
      }
      if (message.result?.exceptionDetails) {
        const detail = message.result.exceptionDetails.exception?.description
          ?? message.result.exceptionDetails.text
          ?? "页面脚本执行失败";
        finish(reject, new Error(detail));
        return;
      }
      finish(resolve, message.result?.result?.value);
    });
    socket.addEventListener("error", () => {
      finish(reject, new Error(`无法连接 CDP：${webSocketUrl}`));
    });
  });
}

function pageExpression({ projectId, name, root, dryRun, previousRoot }) {
  const args = JSON.stringify({
    projectId,
    name,
    root,
    dryRun,
    previousRoot,
  });
  return `(async () => {
    const args = ${args};
    let services = null;
    let asset = null;
    let moduleId = null;
    const scriptUrls = [...document.scripts]
      .map((script) => script.src)
      .filter((src) => src.startsWith("app://-/assets/"));
    for (const src of scriptUrls) {
      let namespace;
      try {
        namespace = await import(src);
      } catch {
        continue;
      }
      const require = namespace.__webpack_require__;
      if (!require || !require.c) {
        continue;
      }
      for (const [candidateId, module] of Object.entries(require.c)) {
        const exportsValue = module?.exports;
        const candidate =
          exportsValue?.appServices
          ?? exportsValue?.default?.appServices;
        if (candidate?.applicationState && candidate?.projects) {
          services = candidate;
          asset = src;
          moduleId = candidateId;
          break;
        }
      }
      if (services) {
        break;
      }
    }
    if (!services) {
      return { ok: false, error: "未在页面中定位 appServices" };
    }
    const state = services.applicationState;
    const countExact = (value) => {
      if (value === args.previousRoot) {
        return 1;
      }
      if (Array.isArray(value)) {
        return value.reduce((total, item) => total + countExact(item), 0);
      }
      if (value && typeof value === "object") {
        return Object.values(value).reduce(
          (total, item) => total + countExact(item),
          0,
        );
      }
      return 0;
    };
    const replaceExact = (value) => {
      if (value === args.previousRoot) {
        return { value: args.root, count: 1 };
      }
      if (Array.isArray(value)) {
        const output = [];
        let count = 0;
        for (const item of value) {
          const result = replaceExact(item);
          output.push(result.value);
          count += result.count;
        }
        return { value: output, count };
      }
      if (value && typeof value === "object") {
        const output = {};
        let count = 0;
        for (const [key, item] of Object.entries(value)) {
          const result = replaceExact(item);
          output[key] = result.value;
          count += result.count;
        }
        return { value: output, count };
      }
      return { value, count: 0 };
    };
    async function migrateWorkspaceState() {
      if (!args.previousRoot) {
        return null;
      }
      const atomRead = await state.read("electron-persisted-atom-state");
      const atoms = atomRead?.value ?? atomRead;
      const targetKeys = Object.entries(atoms ?? {})
        .filter(
          ([, atom]) =>
            atom?.project?.projectId === args.projectId
            && countExact(atom) > 0,
        )
        .map(([key]) => key);
      const plannedAtomPaths = targetKeys.reduce(
        (total, key) => total + countExact(atoms[key]),
        0,
      );
      const result = {
        targetAtomKeys: targetKeys,
        plannedAtomPaths,
        atomPathsReplaced: 0,
        sideKeys: {},
      };
      if (!args.dryRun && plannedAtomPaths > 0) {
        let nextAtoms = atoms;
        for (const key of targetKeys) {
          const replacement = replaceExact(atoms[key]);
          nextAtoms = { ...nextAtoms, [key]: replacement.value };
          result.atomPathsReplaced += replacement.count;
        }
        result.atomWriteResult = await state.write(
          "electron-persisted-atom-state",
          nextAtoms,
        );
        const atomReadBack = await state.read("electron-persisted-atom-state");
        const atomsAfter = atomReadBack?.value ?? atomReadBack;
        result.atomOldPathResidue = countExact(atomsAfter);
      }
      for (const key of ["thread-writable-roots", "thread-workspace-root-hints"]) {
        const read = await state.read(key);
        const value = read?.value ?? read;
        const replacement = replaceExact(value);
        result.sideKeys[key] = {
          plannedPaths: replacement.count,
          replacedPaths: 0,
        };
        if (!args.dryRun && replacement.count > 0) {
          result.sideKeys[key].writeResult = await state.write(
            key,
            replacement.value,
          );
          result.sideKeys[key].replacedPaths = replacement.count;
          const readBack = await state.read(key);
          result.sideKeys[key].oldPathResidue = countExact(
            readBack?.value ?? readBack,
          );
        }
      }
      return result;
    }
    const readResult = await state.read("local-projects");
    const projects = readResult?.value ?? readResult;
    const before = projects?.[args.projectId] ?? null;
    if (!before) {
      return {
        ok: false,
        error: "桌面项目缓存中未找到目标项目",
        projectId: args.projectId,
        asset,
        moduleId,
      };
    }
    const nextProject = {
      ...before,
      name: args.name,
      rootPaths: [args.root],
      updatedAt: Date.now(),
    };
    if (args.dryRun) {
      return {
        ok: true,
        dryRun: true,
        asset,
        moduleId,
        before,
        proposed: nextProject,
        workspaceState: await migrateWorkspaceState(),
      };
    }
    const nextProjects = { ...projects, [args.projectId]: nextProject };
    let writeResult = state.write("local-projects", nextProjects);
    if (writeResult != null && typeof writeResult.then === "function") {
      writeResult = await writeResult;
    }
    const readBackResult = await state.read("local-projects");
    const readBack = readBackResult?.value ?? readBackResult;
    const after = readBack?.[args.projectId] ?? null;
    if (
      !after
      || after.name !== args.name
      || JSON.stringify(after.rootPaths) !== JSON.stringify([args.root])
    ) {
      return {
        ok: false,
        error: "写入后回读不一致",
        asset,
        moduleId,
        before,
        after,
        writeResult,
      };
    }
    const workspaceState = await migrateWorkspaceState();
    if (
      workspaceState
      && (
        (workspaceState.atomOldPathResidue ?? 0) > 0
        || Object.values(workspaceState.sideKeys ?? {}).some(
          (item) => (item.oldPathResidue ?? 0) > 0,
        )
      )
    ) {
      return {
        ok: false,
        error: "历史线程工作区路径写入后仍有旧路径残留",
        asset,
        moduleId,
        before,
        after,
        writeResult,
        workspaceState,
      };
    }
    return {
      ok: true,
      dryRun: false,
      asset,
      moduleId,
      before,
      after,
      writeResult,
      workspaceState,
    };
  })()`;
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const page = await findPage(args.port);
  const webSocketUrl = page.webSocketDebuggerUrl
    ?? `ws://127.0.0.1:${args.port}/devtools/page/${page.id}`;
  const result = await evaluateOverCdp(webSocketUrl, pageExpression(args));
  process.stdout.write(`${JSON.stringify(result)}\n`);
  if (!result?.ok) {
    process.exitCode = 1;
  }
}

main().catch((error) => {
  process.stderr.write(`${error?.message ?? error}\n`);
  process.exitCode = 1;
});
