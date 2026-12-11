import { createChartView } from "./chart-view.js";
import { WidgetBridge } from "./teams-bridge.js";
import "./style.css";
import "./teams-widget.css";

const root = document.querySelector("#app");
const status = document.querySelector("#widget-status");
const target = document.querySelector("#chart");
const reload = document.querySelector("#reload");
const fullscreen = document.querySelector("#fullscreen");
const id = root.dataset.widgetId;
const bridge = new WidgetBridge();
let chart;
let closed = false;
let mode = "inline";
let context = {};

function showError(error) {
  status.classList.add("error");
  status.textContent = error instanceof Error ? error.message : "The chart widget failed.";
}

function hostContext(update) {
  if (!update || typeof update !== "object") return;
  context = { ...context, ...update };
  if (["light", "dark", "contrast"].includes(context.theme)) document.body.dataset.theme = context.theme;
  fullscreen.disabled = !context.availableDisplayModes?.includes("fullscreen");
  fullscreen.title = fullscreen.disabled ? "Full screen is unavailable in this host." : "Change display mode";
  if (["inline", "fullscreen"].includes(context.displayMode)) {
    mode = context.displayMode;
    document.body.dataset.displayMode = mode;
    fullscreen.textContent = mode === "fullscreen" ? "Exit full screen" : "Full screen";
    fullscreen.setAttribute("aria-pressed", String(mode === "fullscreen"));
  }
}
bridge.onContext = hostContext;

async function load() {
  reload.disabled = true;
  status.classList.remove("error");
  status.textContent = "Loading chart...";
  try {
    await bridge.connect();
    hostContext(bridge.context);
    observer.observe(root);
    const { chart: bundle, depth } = await bridge.call("load_chart", id);
    if (closed) return;
    chart?.destroy();
    chart = createChartView(bundle, {
      depth,
      onDrill: async (request) => (await bridge.call("drill_chart", id, request)).chart,
      onBack: async () => (await bridge.call("back_chart", id)).chart,
    });
    target.replaceChildren(chart.element);
    status.textContent = "Connected to Teams. Filters run locally; drill-down queries the agent.";
  } catch (error) {
    showError(error);
  } finally {
    reload.disabled = false;
  }
}
reload.addEventListener("click", () => { void load(); });
fullscreen.addEventListener("click", () => {
  void (async () => {
    fullscreen.disabled = true;
    try { hostContext({ displayMode: await bridge.displayMode(mode === "inline" ? "fullscreen" : "inline") }); }
    finally { hostContext({}); }
  })().catch(showError);
});
let previousHeight;
const observer = new ResizeObserver(() => {
  const height = root.getBoundingClientRect().height;
  if (mode === "fullscreen" || (height === previousHeight && window.innerHeight >= height)) return;
  previousHeight = height;
  bridge.notify("ui/notifications/size-changed", { height });
});
window.addEventListener("pagehide", () => {
  closed = true;
  observer.disconnect();
  chart?.destroy();
  bridge.dispose();
}, { once: true });
void load();
