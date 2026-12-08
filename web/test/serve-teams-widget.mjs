import { createServer } from "node:http";
import { readFile } from "node:fs/promises";

const port = Number(process.env.TEAMS_WIDGET_TEST_PORT || 8193);
const paths = new Map([
  ["/", [new URL("./teams-widget-host.html", import.meta.url), "text/html"]],
  ["/host.js", [new URL("./teams-widget-host.js", import.meta.url), "text/javascript"]],
  ["/widget", [new URL("../../src/charts_agent/teams_widget.html", import.meta.url), "text/html"]],
  ["/assets/widget.js", [new URL("../dist/teams-widget/v1/widget.js", import.meta.url), "text/javascript"]],
  ["/assets/widget.css", [new URL("../dist/teams-widget/v1/widget.css", import.meta.url), "text/css"]],
]);
const server = createServer(async (request, response) => {
  const path = paths.get(request.url);
  if (!path || request.method !== "GET") { response.writeHead(404).end(); return; }
  try {
    let data = await readFile(path[0]);
    if (request.url === "/widget") {
      data = Buffer.from(data.toString().replaceAll("__ASSET_BASE__", "/assets").replaceAll("__WIDGET_ID__", "fixture-widget"));
    }
    response.writeHead(200, {
      "Content-Type": path[1],
      "Cache-Control": "no-store",
      "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src data: blob:; connect-src 'none'; frame-src 'self'; frame-ancestors 'self'; object-src 'none'; base-uri 'none'",
      "X-Content-Type-Options": "nosniff",
    });
    response.end(data);
  } catch (error) {
    console.error(error.message);
    response.writeHead(500).end("Cannot read the fixture. Run npm --prefix web run build first.");
  }
});
server.listen(port, "127.0.0.1", () => console.log(`Teams widget fixture: http://127.0.0.1:${port}`));
