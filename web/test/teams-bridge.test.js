import assert from "node:assert/strict";
import test from "node:test";
import { WidgetBridge } from "../src/teams-bridge.js";

function fixture(timeout = 1000) {
  const sent = [];
  let receive;
  const host = {
    parent: { postMessage: (message, origin) => sent.push({ message, origin }) },
    addEventListener: (_name, listener) => { receive = listener; },
    removeEventListener: () => {},
  };
  const bridge = new WidgetBridge(host, timeout);
  const respond = (result, extra = {}) => receive({
    source: host.parent, origin: "https://teams.example.invalid",
    data: { jsonrpc: "2.0", id: sent.at(-1).message.id, result }, ...extra,
  });
  return { bridge, sent, respond };
}

test("Teams bridge initializes once and pins parent source and origin", async () => {
  const { bridge, sent, respond } = fixture();
  try {
    const connected = bridge.connect();
    assert.equal(bridge.connect(), connected);
    assert.equal(sent[0].message.method, "ui/initialize");
    respond({ forged: true }, { source: {} });
    assert.equal(bridge.pending.size, 1);
    respond({ hostContext: { theme: "dark" } });
    assert.equal((await connected).hostContext.theme, "dark");
    assert.equal(sent.at(-1).message.method, "ui/notifications/initialized");
    const call = bridge.call("load_chart", "widget");
    await Promise.resolve();
    assert.equal(sent.at(-1).origin, "https://teams.example.invalid");
    respond({}, { origin: "https://attacker.example.invalid" });
    assert.equal(bridge.pending.size, 1);
    respond({ structuredContent: { version: 1, id: "widget", chart: { title: "Revenue" } } });
    assert.deepEqual(await call, { chart: { title: "Revenue" }, depth: 0 });
  } finally { bridge.dispose(); }
});

test("drill-down and full screen use host RPC rather than network APIs", async () => {
  const { bridge, sent, respond } = fixture();
  try {
    const connected = bridge.connect();
    respond({ hostContext: { availableDisplayModes: ["inline", "fullscreen"] } });
    await connected;
    const request = { kind: "bar", query: { group_by: "country", filters: { region: ["Europe"] } } };
    const call = bridge.call("drill_chart", "widget", request);
    await Promise.resolve();
    assert.deepEqual(sent.at(-1).message.params, { name: "drill_chart", arguments: { id: "widget", request } });
    respond({ structuredContent: { version: 1, id: "widget", chart: { title: "Europe countries" }, depth: 1 } });
    assert.deepEqual(await call, { chart: { title: "Europe countries" }, depth: 1 });
    const back = bridge.call("back_chart", "widget");
    await Promise.resolve();
    assert.deepEqual(sent.at(-1).message.params, { name: "back_chart", arguments: { id: "widget" } });
    respond({ structuredContent: { version: 1, id: "widget", chart: { title: "Revenue" }, depth: 0 } });
    assert.deepEqual(await back, { chart: { title: "Revenue" }, depth: 0 });
    const fullscreen = bridge.displayMode("fullscreen");
    await Promise.resolve();
    assert.equal(sent.at(-1).message.method, "ui/request-display-mode");
    respond({ mode: "fullscreen" });
    assert.equal(await fullscreen, "fullscreen");
    const inline = bridge.displayMode("inline");
    await Promise.resolve();
    respond({ mode: "fullscreen" });
    assert.equal(await inline, "fullscreen");
  } finally { bridge.dispose(); }
});

test("server errors and mismatched chart responses are explicit", async () => {
  const { bridge, respond } = fixture();
  try {
    const connected = bridge.connect();
    respond({});
    await connected;
    await assert.rejects(bridge.displayMode("fullscreen"), /does not support/);
    const call = bridge.call("load_chart", "widget");
    await Promise.resolve();
    respond({ isError: true, content: [{ type: "text", text: "Chart was cleared." }] });
    await assert.rejects(call, /cleared/);
    const wrong = bridge.call("load_chart", "widget");
    await Promise.resolve();
    respond({ structuredContent: { version: 1, id: "another-widget", chart: {} } });
    await assert.rejects(wrong, /invalid chart/);
  } finally { bridge.dispose(); }
});

test("initialization timeout can retry and disposal rejects pending calls", async () => {
  const { bridge, respond } = fixture(10);
  try {
    await assert.rejects(bridge.connect(), /did not respond/);
    const connected = bridge.connect();
    respond({});
    await connected;
    const call = bridge.call("load_chart", "widget");
    await Promise.resolve();
    bridge.dispose();
    await assert.rejects(call, /closed/);
    assert.equal(bridge.pending.size, 0);
  } finally { bridge.dispose(); }
});
