const frame = document.querySelector("#widget");
window.widgetCalls = [];
window.widgetErrors = false;
const initialRows = [
  { x: "Europe", y: 300, series: "Online", units: 8 },
  { x: "Europe", y: 180, series: "Retail", units: 5 },
  { x: "Americas", y: 200, series: "Online", units: 4 },
  { x: "Americas", y: 120, series: "Retail", units: 3 },
];
let current;
const stack = [];

function bundle(request, drilled = false) {
  const rows = drilled ? [
    { x: "France", y: 200, series: "Online", units: 5 },
    { x: "Germany", y: 100, series: "Retail", units: 3 },
  ] : initialRows;
  return {
    id: "fixture-chart", title: request.title, summary: "Deterministic synthetic fixture.",
    request, rows,
    vega_lite: {
      width: 650, height: 340, background: "#ffffff", title: request.title,
      data: { name: "table", values: rows }, mark: "bar",
      encoding: {
        x: { field: "x", type: "nominal" }, xOffset: { field: "series" },
        y: { field: "y", type: "quantitative" },
        color: { field: "series", type: "nominal" },
        tooltip: [{ field: "x" }, { field: "series" }, { field: "y" }],
      },
    },
  };
}
current = bundle({
  kind: "grouped_bar", title: "Revenue by region", target: 1000,
  query: { metric: "revenue", group_by: "region", series: "channel", filters: {}, start_month: "2025-01", end_month: "2025-12" },
});

window.addEventListener("message", (event) => {
  if (event.source !== frame.contentWindow || event.origin !== location.origin) return;
  const request = event.data;
  if (request?.jsonrpc !== "2.0") return;
  window.widgetCalls.push(request);
  if (!request.id) {
    if (request.method === "ui/notifications/size-changed") frame.height = String(Math.ceil(request.params.height));
    return;
  }
  let result;
  if (request.method === "ui/initialize") {
    result = {
      protocolVersion: "2026-01-26",
      hostContext: { theme: "light", displayMode: "inline", availableDisplayModes: ["inline", "fullscreen"] },
      hostCapabilities: {},
    };
  } else if (request.method === "tools/call") {
    if (request.params.name === "drill_chart") {
      stack.push(current);
      current = bundle(request.params.arguments.request, true);
    } else if (request.params.name === "back_chart" && stack.length) {
      current = stack.pop();
    }
    result = window.widgetErrors
      ? { isError: true, content: [{ type: "text", text: "This chart expired or was cleared. Request a new chart." }] }
      : { structuredContent: { version: 1, id: request.params.arguments.id, chart: current, depth: stack.length }, isError: false };
  } else if (request.method === "ui/request-display-mode") {
    result = { mode: request.params.mode };
    frame.height = result.mode === "fullscreen" ? "1000" : "820";
  } else {
    throw new Error(`Unexpected widget method: ${request.method}`);
  }
  frame.contentWindow.postMessage({ jsonrpc: "2.0", id: request.id, result }, location.origin);
});
