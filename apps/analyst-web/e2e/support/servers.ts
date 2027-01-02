import { spawn, spawnSync, type ChildProcess } from "node:child_process";
import fs from "node:fs";
import net from "node:net";
import path from "node:path";

import {
  artifactsDir,
  backendDir,
  backendEnv,
  backendUrl,
  ensureArtifacts,
  frontendDir,
  frontendUrl,
} from "./env";

type ManagedServer = {
  name: string;
  child: ChildProcess;
  logFiles: number[];
};

let managed: ManagedServer[] = [];

function openLog(name: string): { out: number; err: number } {
  ensureArtifacts();
  return {
    out: fs.openSync(path.join(artifactsDir, `${name}.out.log`), "a"),
    err: fs.openSync(path.join(artifactsDir, `${name}.err.log`), "a"),
  };
}

function readTail(name: string): string {
  const file = path.join(artifactsDir, `${name}.err.log`);
  if (!fs.existsSync(file)) {
    return "";
  }
  const content = fs.readFileSync(file, "utf8");
  return content.slice(-4000);
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitForUrl(url: string, timeoutMs: number, name: string): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const current = managed.find((server) => server.name === name);
    if (current && current.child.exitCode !== null) {
      throw new Error(
        `${name} exited with code ${current.child.exitCode} before becoming ready\n${readTail(name)}`,
      );
    }
    try {
      const response = await fetch(url, { redirect: "manual" });
      if (response.status < 500) {
        return;
      }
    } catch {
      // Not listening yet.
    }
    await sleep(250);
  }
  throw new Error(`${name} did not answer ${url} within ${timeoutMs} ms\n${readTail(name)}`);
}

async function stop(server: ManagedServer): Promise<void> {
  const { child } = server;
  if (child.exitCode === null && child.pid) {
    if (process.platform === "win32") {
      spawnSync("taskkill", ["/PID", String(child.pid), "/T", "/F"], { stdio: "ignore" });
    } else {
      try {
        process.kill(-child.pid, "SIGTERM");
      } catch {
        child.kill("SIGTERM");
      }
    }
    await Promise.race([
      new Promise<void>((resolve) => child.once("exit", () => resolve())),
      sleep(10_000),
    ]);
    if (child.exitCode === null && child.pid) {
      if (process.platform === "win32") {
        spawnSync("taskkill", ["/PID", String(child.pid), "/T", "/F"], { stdio: "ignore" });
      } else {
        try {
          process.kill(-child.pid, "SIGKILL");
        } catch {
          child.kill("SIGKILL");
        }
      }
    }
  }
  for (const descriptor of server.logFiles) {
    try {
      fs.closeSync(descriptor);
    } catch {
      // Already closed.
    }
  }
  managed = managed.filter((entry) => entry !== server);
}

export async function startBackend(): Promise<void> {
  const logs = openLog("backend");
  const child = spawn(
    "uv",
    [
      "run",
      "uvicorn",
      "app.main:create_app",
      "--factory",
      "--host",
      "127.0.0.1",
      "--port",
      new URL(backendUrl).port || "8000",
    ],
    {
      cwd: backendDir,
      env: backendEnv(),
      stdio: ["ignore", logs.out, logs.err],
      windowsHide: true,
      detached: process.platform !== "win32",
    },
  );
  managed.push({ name: "backend", child, logFiles: [logs.out, logs.err] });
  await waitForUrl(`${backendUrl}/health`, 60_000, "backend");
}

export async function startFrontend(): Promise<void> {
  const logs = openLog("frontend");
  const viteBin = path.join(frontendDir, "node_modules", "vite", "bin", "vite.js");
  if (!fs.existsSync(viteBin)) {
    throw new Error(`vite binary not found at ${viteBin}; run pnpm install`);
  }
  const child = spawn(
    process.execPath,
    [viteBin, "--host", "127.0.0.1", "--port", new URL(frontendUrl).port || "5173", "--strictPort"],
    {
      cwd: frontendDir,
      env: backendEnv(),
      stdio: ["ignore", logs.out, logs.err],
      windowsHide: true,
      detached: process.platform !== "win32",
    },
  );
  managed.push({ name: "frontend", child, logFiles: [logs.out, logs.err] });
  await waitForUrl(frontendUrl, 90_000, "frontend");
}

export async function startAll(): Promise<void> {
  // A stale or foreign server on the default port would answer the readiness probe
  // and silently produce false results, so refuse to start on a busy port instead.
  await assertPortFree(backendUrl, "backend");
  await assertPortFree(frontendUrl, "frontend");
  await startBackend();
  await startFrontend();
}

// A foreign server may listen on the loopback address, on the IPv4 wildcard, or
// on the dual-stack IPv6 wildcard, and on Windows none of these blocks another
// bind without SO_EXCLUSIVEADDRUSE. Probe all three with exclusive binds (Node
// maps `exclusive` to SO_EXCLUSIVEADDRUSE) so a listener on any of them is
// detected — a dual-stack `::` listener also answers on 127.0.0.1.
const PROBE_HOSTS = ["127.0.0.1", "0.0.0.0", "::"] as const;

async function assertPortFree(url: string, name: string): Promise<void> {
  const port = Number(new URL(url).port);
  if (!port) {
    return;
  }
  for (const host of PROBE_HOSTS) {
    if (await isPortBound(port, host)) {
      throw new Error(
        `${name} port ${port} is already in use; another server is still running. ` +
          "Stop it, or set M1_BACKEND_URL / M1_FRONTEND_URL to free ports, then rerun.",
      );
    }
  }
}

function isPortBound(port: number, host: string): Promise<boolean> {
  return new Promise((resolve) => {
    const probe = net.createServer();
    probe.once("error", (error: NodeJS.ErrnoException) => resolve(error.code === "EADDRINUSE"));
    probe.once("listening", () => probe.close(() => resolve(false)));
    probe.listen({ port, host, exclusive: true });
  });
}

export async function stopAll(): Promise<void> {
  for (const server of [...managed].reverse()) {
    await stop(server);
  }
}

export async function restartAll(): Promise<void> {
  await stopAll();
  await startAll();
}
