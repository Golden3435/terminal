"use strict";

const terminal = new Terminal({
  cursorBlink: true,
  fontFamily: "ui-monospace, SFMono-Regular, Consolas, monospace",
  fontSize: 14,
  theme: { background: "#0b1017" }
});
const fit = new FitAddon.FitAddon();
const status = document.getElementById("status");
terminal.loadAddon(fit);
terminal.open(document.getElementById("terminal"));
fit.fit();

const token = location.hash.slice(1) || sessionStorage.getItem("terminal-token");
if (token) {
  sessionStorage.setItem("terminal-token", token);
  history.replaceState(null, "", "/");
}

async function request(path, body) {
  const response = await fetch(path, {
    method: body === undefined ? "GET" : "POST",
    headers: {
      "X-Terminal-Token": token || "",
      ...(body === undefined ? {} : { "Content-Type": "application/json" })
    },
    body: body === undefined ? undefined : JSON.stringify(body)
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "Request failed");
  return result;
}

let pending = Promise.resolve();
let connected = false;
function send(path, body) {
  if (!connected) return;
  pending = pending.then(() => request(path, body)).catch(fail);
}
function fail(error) {
  connected = false;
  status.textContent = "Disconnected";
  terminal.writeln(`\r\n[${error.message}]`);
}

async function poll() {
  try {
    while (true) {
      const result = await request("/api/output", {});
      if (result.data) {
        const bytes = Uint8Array.from(atob(result.data), char => char.charCodeAt(0));
        terminal.write(bytes);
      }
      if (result.finished) {
        connected = false;
        status.textContent = "Session ended";
        terminal.writeln("\r\n[Session ended. Restart the server for a new session.]");
        return;
      }
    }
  } catch (error) {
    fail(error);
  }
}

terminal.onData(data => send("/api/input", { data }));
terminal.onResize(({ cols, rows }) => send("/api/resize", { cols, rows }));
window.addEventListener("resize", () => fit.fit());

if (!token) {
  fail(new Error("Open the full URL printed by the server."));
} else {
  request("/api/start", {}).then(() => {
    connected = true;
    status.textContent = "Connected";
    send("/api/resize", { cols: terminal.cols, rows: terminal.rows });
    terminal.focus();
    poll();
  }).catch(fail);
}
