// End-to-end check of reminder delivery in a real browser (optional; not part of `npm test`).
//
// Needs the backend (with PostgreSQL) and the frontend running, and Google Chrome. It loads ALFRED, waits until the
// page has initialised, then creates a real one-time "Notify only" reminder through the API and watches the page for
// its toast: scheduler -> execution -> notification row -> status poll -> after_id fetch -> toast.
//
//   node scripts/e2e-notifications.mjs                 # one tab
//   TABS=2 node scripts/e2e-notifications.mjs          # two ALFRED tabs: both must show it
//
// Env: APP (http://127.0.0.1:3000/), API (http://127.0.0.1:8000), CHROME (path to the Chrome binary),
// DUE_IN_S (20), WATCH_S (75). Use a throwaway database: it creates a task named "E2E reminder".
import { spawn } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

const APP = process.env.APP ?? "http://127.0.0.1:3000/";
const API = process.env.API ?? "http://127.0.0.1:8000";
const CHROME = process.env.CHROME ?? (process.platform === "win32"
  ? "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"
  : process.platform === "darwin" ? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" : "google-chrome");
const DUE_IN_S = Number(process.env.DUE_IN_S ?? 20);
const WATCH_S = Number(process.env.WATCH_S ?? 75);
const TABS = Number(process.env.TABS ?? 1);
const PORT = 9333;
const t0 = Date.now();
const log = (...a) => console.log(`[${((Date.now() - t0) / 1000).toFixed(1).padStart(5)}s]`, ...a);

const chrome = spawn(CHROME, [
  "--headless=new", `--remote-debugging-port=${PORT}`, `--user-data-dir=${mkdtempSync(join(tmpdir(), "alfred-e2e-"))}`,
  "--no-first-run", "--no-default-browser-check", "--window-size=1280,900", "about:blank",
], { stdio: "ignore" });

async function openTab(name) {
  const target = await (await fetch(`http://127.0.0.1:${PORT}/json/new?${APP}`, { method: "PUT" })).json();
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener("open", r, { once: true }));
  const pending = new Map();
  let seq = 0;
  ws.addEventListener("message", (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.id && pending.has(msg.id)) {
      pending.get(msg.id)(msg);
      pending.delete(msg.id);
    } else if (msg.method === "Runtime.consoleAPICalled") {
      const text = msg.params.args.map((a) => a.value ?? a.description ?? "").join(" ");
      if (text.includes("[ALFRED notifications]")) log(`${name} console:`, text);
    }
  });
  const send = (method, params = {}) => new Promise((r) => {
    const id = ++seq;
    pending.set(id, r);
    ws.send(JSON.stringify({ id, method, params }));
  });
  await send("Runtime.enable");
  const toasts = async () => (await send("Runtime.evaluate", {
    expression: "[...document.querySelectorAll('.toast')].map(e => e.innerText.replace(/\\s+/g, ' ').trim())",
    returnByValue: true,
  })).result?.result?.value ?? [];
  return { name, ws, toasts };
}

let ready = false;
for (let i = 0; i < 50 && !ready; i++) {
  try { ready = (await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok; } catch { await sleep(200); }
}
const tabs = [];
for (let i = 1; i <= TABS; i++) tabs.push(await openTab(`tab${i}`));
log(`${TABS} tab(s) on ${APP}`);
await sleep(8000); // every tab has had its first status poll: the reminder below arrives after initialisation

const at = new Date(Date.now() + DUE_IN_S * 1000).toISOString().replace(/\.\d+Z$/, "Z");
const res = await fetch(`${API}/api/proactive/tasks`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ name: "E2E reminder", instructions: "Time to stretch", mode: "notify", timezone: "UTC", schedule: { kind: "once", at } }),
});
if (!res.ok) {
  log("could not create the reminder:", res.status, await res.text());
  chrome.kill();
  process.exit(2);
}
log("reminder created, due", at);

const shown = new Map();
for (let s = 0; s < WATCH_S && shown.size < tabs.length; s++) {
  await sleep(1000);
  for (const tab of tabs) {
    if (!shown.has(tab.name) && (await tab.toasts()).some((t) => t.includes("E2E reminder"))) {
      shown.set(tab.name, (Date.now() - Date.parse(at)) / 1000);
      log(`${tab.name}: toast visible (${shown.get(tab.name).toFixed(1)} s after the due time)`);
    }
  }
}
for (const tab of tabs) tab.ws.close();
chrome.kill();
const ok = shown.size === tabs.length;
log(ok ? "PASS: every tab showed the reminder toast" : `FAIL: toast missing in ${tabs.filter((t) => !shown.has(t.name)).map((t) => t.name).join(", ")}`);
process.exit(ok ? 0 : 1);
