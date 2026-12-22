#!/usr/bin/env node
"use strict";

/**
 * Thin launcher for the Print3D MCP server.
 *
 * Resolution order:
 *   1. PRINT3D_PYTHON  — absolute path to a print3d executable (advanced)
 *   2. print3d on PATH — an existing install, version not pinned
 *   3. uvx             — runs the pinned PyPI release (default)
 *
 * With no arguments it starts the stdio MCP server, so MCP clients only need
 * `command: "npx", args: ["-y", "print3d-mcp"]`.
 */

const { spawn } = require("node:child_process");
const { existsSync } = require("node:fs");
const path = require("node:path");

const PYPI_VERSION = "0.9.1";
const DEFAULT_SPEC = `print3d==${PYPI_VERSION}`;

function findOnPath(name) {
  const dirs = (process.env.PATH || "").split(path.delimiter);
  const exts = process.platform === "win32" ? [".exe", ".cmd", ".bat", ""] : [""];
  for (const dir of dirs) {
    if (!dir) continue;
    for (const ext of exts) {
      const candidate = path.join(dir, name + ext);
      if (existsSync(candidate)) return candidate;
    }
  }
  return null;
}

function resolveCommand(args) {
  if (process.env.PRINT3D_PYTHON) {
    return { command: process.env.PRINT3D_PYTHON, args };
  }
  const installed = findOnPath("print3d");
  if (installed) {
    return { command: installed, args };
  }
  const uvx = findOnPath("uvx");
  if (!uvx) {
    console.error(
      "print3d-mcp: no `print3d` and no `uvx` found.\n" +
        "Install Python 3.11+ and uv (https://docs.astral.sh/uv/), or set PRINT3D_PYTHON\n" +
        "to a print3d executable. Manual install:\n" +
        `  uvx --python 3.11 --from "${process.env.PRINT3D_SPEC || DEFAULT_SPEC}" print3d version`
    );
    process.exit(127);
  }
  const spec = process.env.PRINT3D_SPEC || DEFAULT_SPEC;
  return {
    command: uvx,
    args: ["--python", "3.11", "--from", spec, "print3d", ...args],
  };
}

const argv = process.argv.slice(2);
const finalArgs = argv.length === 0 ? ["serve", "--stdio"] : argv;
const { command, args } = resolveCommand(finalArgs);
const child = spawn(command, args, {
  stdio: "inherit",
  env: process.env,
  windowsHide: false,
});

child.on("error", (error) => {
  console.error(`print3d-mcp: failed to start ${command}: ${error.message}`);
  process.exit(1);
});
child.on("exit", (code, signal) => {
  if (signal) process.kill(process.pid, signal);
  else process.exit(code === null ? 1 : code);
});

for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => {
    if (!child.killed) child.kill(signal);
  });
}
