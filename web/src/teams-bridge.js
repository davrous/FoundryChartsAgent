export class WidgetBridge {
  constructor(host = window, timeout = 30000) {
    this.host = host;
    this.timeout = timeout;
    this.pending = new Map();
    this.receive = (event) => {
      if (event.source !== host.parent || (this.origin && event.origin !== this.origin)) return;
      let message = event.data;
      if (typeof message === "string") {
        try { message = JSON.parse(message); } catch { return; }
      }
      if (!message || message.jsonrpc !== "2.0") return;
      if (this.origin && message.method === "ui/notifications/host-context-changed") {
        this.context = { ...this.context, ...message.params };
        this.onContext?.(message.params);
        return;
      }
      const request = this.pending.get(message.id);
      if (!request) return;
      this.pending.delete(message.id);
      clearTimeout(request.timer);
      if (message.error) {
        request.reject(new Error("Teams could not complete the request. Please retry."));
      } else {
        this.origin ??= event.origin;
        request.resolve(message.result);
      }
    };
    host.addEventListener("message", this.receive);
  }

  notify(method, params) {
    this.host.parent.postMessage(
      { jsonrpc: "2.0", method, params }, this.origin && this.origin !== "null" ? this.origin : "*",
    );
  }

  request(method, params) {
    const id = `chart-widget-${crypto.randomUUID()}`;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error("Teams did not respond. The agent may be waking up; please retry."));
      }, this.timeout);
      this.pending.set(id, { resolve, reject, timer });
      this.host.parent.postMessage(
        { jsonrpc: "2.0", id, method, params }, this.origin && this.origin !== "null" ? this.origin : "*",
      );
    });
  }

  connect() {
    this.connected ??= this.request("ui/initialize", {
      protocolVersion: "2026-01-26",
      appInfo: { name: "Foundry interactive charts", version: "1.0.0" },
      appCapabilities: { availableDisplayModes: ["inline", "fullscreen"] },
    }).then((result) => {
      this.context = result?.hostContext ?? {};
      this.notify("ui/notifications/initialized", {});
      return result;
    }).catch((error) => {
      this.connected = undefined;
      throw error;
    });
    return this.connected;
  }

  async call(name, id, request) {
    await this.connect();
    const result = await this.request("tools/call", {
      name, arguments: { id, ...(request ? { request } : {}) },
    });
    if (result?.isError) {
      const text = result.content?.find((item) => item.type === "text")?.text;
      throw new Error(text || "The chart is unavailable. Request a new chart.");
    }
    const data = result?.structuredContent;
    if (data?.version !== 1 || data.id !== id || !data.chart) {
      throw new Error("The agent returned an invalid chart widget response.");
    }
    return { chart: data.chart, depth: Number.isInteger(data.depth) && data.depth > 0 ? data.depth : 0 };
  }

  async displayMode(mode) {
    await this.connect();
    if (!this.context.availableDisplayModes?.includes(mode)) {
      throw new Error("This Teams host does not support the requested display mode.");
    }
    const result = await this.request("ui/request-display-mode", { mode });
    if (!["inline", "fullscreen"].includes(result?.mode)) {
      throw new Error("Teams returned an unsupported widget display mode.");
    }
    this.context.displayMode = result.mode;
    return result.mode;
  }

  dispose() {
    this.host.removeEventListener("message", this.receive);
    for (const request of this.pending.values()) {
      clearTimeout(request.timer);
      request.reject(new Error("The chart widget was closed."));
    }
    this.pending.clear();
  }
}
