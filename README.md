# Foundry Charts Agent

A reference **Python Microsoft Foundry hosted agent** that shows how to expose a
Foundry agent to **Microsoft Teams** and **Microsoft 365 Copilot** with the
Activity Protocol. It turns natural-language questions into charts and delivers
the right experience to each client: an interactive HTML Widget in Teams, a
native Adaptive Card chart in Copilot, a static image through the Responses API,
and an interactive SVG in a web chat or an MCP App.

## Watch the demo: Foundry + M365: Beyond Static Charts

See the agent in action: static images through the Responses API, Adaptive Cards
in Teams and Microsoft 365 Copilot, and interactive SVG charts in the custom web
chat and in Microsoft 365 Copilot through a declarative agent with MCP Apps
integration. **Click the thumbnail below to watch on YouTube.**

[![Watch Foundry + M365: Beyond Static Charts on YouTube](https://img.youtube.com/vi/i0YYFLNNSTM/hqdefault.jpg)](https://youtu.be/i0YYFLNNSTM)

## What this sample answers

Each question has its own section, with the code that implements it.

| Question | Short answer | Code |
|---|---|---|
| [Why and how should I implement the Activity Protocol?](#why-and-how-to-implement-the-activity-protocol) | With native Activity, your code receives card actions, widget calls, conversation events, files and thread metadata, and controls streaming and delivery. Foundry's Responses channel translation only exchanges messages. | [activity_bridge.py](src/charts_agent/activity_bridge.py), [activity_delivery.py](src/charts_agent/activity_delivery.py) |
| [How do I handle attachments?](#handle-attachments) | Read the Teams file attachment, download it with the bot's identity, parse it into a bounded table and give the model deterministic tools, never the raw file. | [file_inputs.py](src/charts_agent/file_inputs.py), [tabular.py](src/charts_agent/tabular.py) |
| [How do I handle Teams threads?](#handle-teams-threads) | Read `channelData.replyChain.id`, reply through the `/replyChains` route, and keep history per thread. | [activity_delivery.py](src/charts_agent/activity_delivery.py) (`TeamsThread`) |
| [How do I send Teams HTML Widgets?](#send-teams-html-widgets) | Send an `extendedmarkdown` message with an `html-widget` block, then answer the widget's `htmlwidget/calltool` invokes. | [teams_widget.py](src/charts_agent/teams_widget.py), [teams-widget.js](web/src/teams-widget.js) |
| [How do I adapt the answer to Teams or Copilot?](#adapt-the-response-to-the-calling-client) | Build one typed result, then let a per-request caller context choose its representation: widget, Adaptive Card, image or interactive payload. | [agent.py](src/charts_agent/agent.py) (`Caller`), [teams_widget.py](src/charts_agent/teams_widget.py) (`enabled`) |
| [How do I debug it in Teams and Copilot?](#debug-in-teams-and-copilot) | Agents Playground locally, then Azure Bot **Test in Web Chat**, then Foundry traces and logs. | [Debugging guide](docs/debugging-teams-copilot.md) |

The agent queries a fictional sales database through a mock HTTP API, or
analyzes a CSV/Excel table the user attaches. Users can ask for an overview,
compare metrics, and drill from regions into countries or from categories into
products. The same pattern applies to **other dynamic content**: keep data
retrieval and business logic in the agent, and adapt only the presentation to
each protocol and host. There is no Teams tab.

## What you can build

### One agent, multiple protocols and rendering levels

| Client | Connection | Experience |
|---|---|---|
| Responses API client | Foundry hosted agent, Responses protocol | Static PNG image link and downloadable SVG. This is the default output. |
| Teams with HTML Widget support | Foundry hosted agent, Activity Protocol | **Default:** interactive SVG, hover details, local filters, SVG download and drill-down. Set `TEAMS_CHART_EXPERIENCE=adaptive_card` for the previous card experience. |
| Other Activity clients, or Teams in Adaptive Card mode | Foundry hosted agent, Activity Protocol | Native Adaptive Card charts when the chart can be represented; otherwise a PNG image card. Cards can include drill-down actions. |
| Custom web chat | Web gateway calling the agent's Responses API | Interactive SVG with hover details, client-side filters, SVG download, and drill-down queries. |
| MCP Apps-capable client | MCP gateway calling the same Responses API | The same interactive component embedded in the host conversation as an MCP App. |

The hosted agent exposes **Responses and Activity**. The optional gateway adds
web and MCP interfaces; it is an adapter, not a second charting agent.
Native chart controls and MCP Apps support depend on the client and its version.
The Microsoft 365 integration paths remain separate: the Activity app now sends
HTML Widgets in compatible Teams clients (or cards with the flag), while an MCP
App integration renders the shared component through a declarative agent.
HTML Widgets require public static assets and preview support; see the
[Teams HTML Widget guide](docs/teams-html-widget.md).

**In this guide:** [Experiences](#experiences) · [Architecture](#architecture) ·
[Activity Protocol](#why-and-how-to-implement-the-activity-protocol) ·
[Attachments](#handle-attachments) · [Threads](#handle-teams-threads) ·
[HTML Widgets](#send-teams-html-widgets) ·
[Channel adaptation](#adapt-the-response-to-the-calling-client) ·
[Debugging](#debug-in-teams-and-copilot) · [Run locally](#configure-and-run-locally) ·
[Deploy](#deploy-to-production) · [Extend the sample](#technical-guide-and-customization) ·
[References](#references)

## Experiences

The original examples use **synthetic 2025 sales data**. File uploads can contain
other tabular data and are not automatically labeled synthetic. Screenshots show the running
sample in the identified client; they do not require access to the original
deployment.

### Interactive HTML Widgets in Teams

Teams defaults to the full shared interactive renderer, with hover details,
category/series filters, SVG download and drill-down, plus reload and supported
full screen. Set `TEAMS_WIDGET_ASSET_BASE_URL` to the published widget asset
directory. See [how it works](#send-teams-html-widgets) and the
[configuration, hosting and verification guide](docs/teams-html-widget.md).
The existing MCP Apps and declarative-agent integrations are unchanged.

### Native charts in Teams and Microsoft 365 (Adaptive Card mode)

Ask **"Compare monthly 2025 revenue by region as a line chart."**
With `TEAMS_CHART_EXPERIENCE=adaptive_card`, the Activity integration returns a native Adaptive Card chart rather than a
web page or custom tab.

![Foundry Charts in Teams, displaying a native Adaptive Card line chart with a regional revenue tooltip](docs/screenshots/teams-adaptivecard-linechart.png)

*Teams connected to a Foundry-hosted agent. The chart is rendered by the
client's Adaptive Card controls, not the custom web renderer.*

Cards can also include **Explore** buttons. For example, a revenue-by-region
chart offers a country-level query for the selected region.

### Static output and automatic image fallback

An ordinary Responses caller receives a PNG and an SVG download for
**"Show revenue by region as a bar chart."** The SVG is a scalable artifact;
it is not the interactive chat widget.

![Static Responses output showing revenue bars for Americas, Asia Pacific and Europe](docs/screenshots/responses-static-chart.png)

In Adaptive Card mode, the Activity integration also uses images when a chart has no suitable native
control. For **"Show a heatmap of revenue by month and region."**, it returns
an image card with a fallback explanation and data preview.

![M365 Agents Playground displaying a heatmap image card with its native-chart fallback explanation](docs/screenshots/playground-image-fallback.png)

### Interactive exploration in the custom web chat

Ask **"Show revenue by region split by channel as a grouped bar chart."**
Hover over marks, select categories or series, download the SVG, and drill into
a region without leaving the conversation.

![Custom web chat with an interactive grouped SVG chart, hover tooltip, filters and country drill-down controls](docs/screenshots/web-interactive-overview.png)

<details>
<summary>Explore drill-down, heatmaps, and local filtering</summary>

Select **Europe** under **Explore country within**, then choose **Drill down**.
The agent queries country-level data for Europe while retaining the channel
breakdown, and the chart updates in place. **← Back to …** returns to the
previous level without another query.

![Country-level drill-down showing France and Germany split by Online and Retail, with a hover tooltip](docs/screenshots/web-europe-drilldown.png)

The heatmap that uses an image fallback in Activity remains interactive in
the custom client, with SVG marks and hover details.

![Interactive monthly regional revenue heatmap with a tooltip for Europe](docs/screenshots/web-heatmap-hover.png)

Use **Series** to keep only **Europe**. These filters operate on the rows
already returned to the client: they do not call the agent or query the API.
**Reset filters** restores the original selection.

![Heatmap filtered locally to Europe's twelve months, with the Series controls visible](docs/screenshots/web-local-filter.png)

Local filtering and drill-down are deliberately different. Filtering changes
the view of existing rows; drill-down retrieves a new aggregation. The summary
describes the original query, not a locally filtered subset.

</details>

### The same interactive component in an MCP App

An MCP Apps-capable client can display the shared widget directly in its chat.
The gateway exposes chart tools and a self-contained HTML resource; the host
connects tool results and subsequent drill-down calls to that resource.

![Interactive chart embedded in Claude Desktop through the sample's MCP App gateway](docs/screenshots/claude-interactive-mcpapp.png)

*Shown in Claude Desktop. Host chrome, permissions, and widget availability
depend on the MCP client. See the [Copilot integration](#copilot-integration)
section for the Microsoft 365 deployment path.*

## Architecture

The Python agent uses **Microsoft Agent Framework** and `FoundryChatClient`.
A combined `ResponsesHostServer` / `ActivityAgentServerHost` serves the two
hosted protocols. Both paths share data access, validation, rendering and
artifact storage.

```text
Responses clients -----------------------------+
                                               |
Teams / M365 Copilot -- Activity / Azure Bot ---+--> Foundry hosted agent
                                               |      |
Custom web chat ---+                           |      +-- Caller context + tools
                   +--> Web / MCP gateway -----+      |
MCP Apps host -----+    (Responses upstream)           v
                                                 ChartRequest
                                                      |
                                               HTTP data API
                                            (mock seeded SQLite)
                                                      |
                                                 ChartRow[]
                                                      |
                                    +-----------------+-----------------+
                                    |                                   |
                             Vega-Lite spec                      Native card mapper
                             + static PNG/SVG                    or image fallback
                                    |                                   |
                                    +-----------------+-----------------+
                                                      |
                              ChartBundle (request, rows, spec, URLs, card)
                                                      |
                                         Protocol-specific formatting
                                          /                        \
                            Responses: image links           Activity: card
                            or interactive payload
                                      |
                             Web / MCP client renders SVG
                             (interactive payload only)
```

1. **Understand the request.** The agent discovers the data schema and
   produces a validated `ChartRequest`, rather than executable plotting code
   or model-generated SQL.
2. **Query the data.** The chart service calls an HTTP API for aggregate rows.
   The sample API owns a deterministic SQLite dataset.
3. **Build a shared result.** `ChartBundle` contains the request, rows, summary,
   Vega-Lite specification, image URLs and Adaptive Card representation.
4. **Adapt delivery.** Responses defaults to static links; the gateway requests
   interactive output for web and MCP clients; Activity sends an HTML Widget in
   Teams and an Adaptive Card in Copilot and other channels. See
   [Adapt the response to the calling client](#adapt-the-response-to-the-calling-client).

The native card mapper consumes the same request and rows as Vega-Lite; it
does not attempt to embed SVG or Vega inside an Adaptive Card.

For local development, `httpx` uses an ASGI transport to call the mock API
in-process. This preserves the HTTP boundary without requiring a third
service. Set `MOCK_API_URL` to use a separately hosted API.

The gateway has two upstream modes: **local**, forwarding to the development
agent, and **foundry**, invoking a deployed hosted agent with an
`agent_reference`. The same frontend works with either.

## Why and how to implement the Activity Protocol

Teams and Microsoft 365 Copilot talk to agents with the
[Activity Protocol](https://learn.microsoft.com/microsoft-365/agents-sdk/activity-protocol):
messages, card actions, invokes and conversation events exchanged through an
Azure Bot registration. A Foundry hosted agent can receive that traffic in
[two ways](https://learn.microsoft.com/azure/foundry/agents/concepts/native-activity-adapter):

| Path | What your container handles | Good fit |
|---|---|---|
| Responses with Foundry channel translation | Foundry converts each channel message into a Responses request, and your reply back into a message. | A conversational agent that answers with text. |
| **Native Activity** (this sample) | Every activity reaches your [Microsoft 365 Agents SDK](https://learn.microsoft.com/microsoft-365/agents-sdk/) handlers: messages, card actions, invokes and conversation events. | Interactive cards, widgets, files, threads and custom delivery. |

Publishing a Responses agent to Teams doesn't turn it into a native Activity
agent. A chart is more than text, and every feature below needs a native handler:

| Need | Activity feature | Where |
|---|---|---|
| Drill into a region from a card | `Action.Submit` arrives as a `message` with a `value` and no text. It's routed without calling the model. Python has no Adaptive Card routing helpers yet, so the handler checks `value.action`. | `ActivityTurns.handle` |
| Load and drill an HTML Widget | `invoke` activities named `htmlwidget/calltool`, answered with an `invokeResponse` | `ActivityTurns.handle_widget` |
| Welcome the user | `conversationUpdate` with `membersAdded` | `ActivityTurns.welcome` |
| Show progress while tools run | SDK `StreamingResponse`: informative updates, then text, then the final message with attachments | `ActivityDelivery` |
| Choose the chart format for each client | `channelId` and its sub-channel (`msteams:COPILOT`) | `teams_widget.enabled` |
| Reply in the right Teams thread | `channelData.replyChain` and the `/replyChains` route | `TeamsThread`, `ProactiveSender` |
| Read an attached spreadsheet | Teams file attachments | `file_inputs.activity_file` |
| Finish long work after the HTTP turn | A proactive message through `continue_conversation_with_claims` | `ProactiveSender` |

The Responses protocol stays useful: the same container serves it to the Foundry
playground, the API, the custom web chat and the MCP gateway.

### How it's wired

[azure.yaml](azure.yaml) declares both protocols for the `charts-agent` service:

```yaml
protocols:
  - protocol: responses
    version: 2.0.0
  - protocol: activity
    version: 2.0.0
```

One process serves both. [activity_bridge.py](src/charts_agent/activity_bridge.py)
composes the two Foundry hosts and registers the handlers on the Agents SDK's
`AgentApplication`:

```python
class ChartAgentHost(ResponsesHostServer, ActivityAgentServerHost):
    """Responses and Activity protocols composed with cooperative multiple inheritance."""

def build_host(agent: Agent) -> ChartAgentHost:
    host = ChartAgentHost(agent)
    host.activity_turns = ActivityTurns(agent, ActivityOptions.from_env())
    host.agent_app.activity("message")(host.activity_turns.handle)
    host.agent_app.conversation_update("membersAdded")(host.activity_turns.welcome)
    host.agent_app.add_route(
        lambda context: context.activity.type == "invoke" and context.activity.name == widgets.INVOKE_NAME,
        host.activity_turns.handle_widget, is_invoke=True,
    )
```

A Teams or Copilot message then travels:

```text
Teams / Copilot -> Azure Bot -> Foundry .../agents/<agent>/endpoint/protocols/activityProtocol
                -> container POST /activity/messages -> AgentApplication handlers
                -> replies through the connector (activity.serviceUrl)
```

- **Bot registration.** For an agent that declares `activity`, `azd deploy`
  creates or reuses an **Azure Bot**. Its Microsoft App ID is the agent's runtime
  identity (`instance_identity.client_id`): the same ID authenticates replies,
  is the `botId` in the Teams [app manifest](m365sideloadmanifest/manifest.json),
  and downloads Teams files. Deployment also generates
  `src/charts_agent/TEAMS_APP_SETUP.md` for packaging and sideloading.
- **Routes.** The container route is `POST /activity/messages`;
  `azure-ai-agentserver-activity` 1.0 removed `/api/messages`. The Azure Bot points
  at Foundry's public endpoint, never at the container.
- **What the adapter does for you.** It handles authentication, health checks and
  tracing. The Agents SDK removes the bot's @mention from channel messages and
  shows a typing indicator.
- **State.** The Activity host persists `TurnState` in `FoundryStorage` when
  hosted and in memory locally. The sample stores bounded chart history per
  conversation or thread, and the chart widgets without their signed URLs. Model
  calls use `store=False`: the application, not the model service, owns the
  history. Saved state doesn't resume interrupted work.
- **Reset.** `/clear`, or Teams' `/foundry_new_preview`, clears the history,
  uploaded table and widgets of the current conversation or thread and cancels
  its pending work.

Versions used: `azure-ai-agentserver-activity` 1.0.0, Microsoft 365 Agents SDK
(`microsoft-agents-*`) 1.11.0 and Microsoft Agent Framework 1.28 with
`agent-framework-foundry` 2.1. Microsoft also offers the
[Teams SDK](https://learn.microsoft.com/microsoftteams/platform/teams-sdk/welcome)
for Teams-only agents; the Foundry Activity adapter integrates the Microsoft 365
Agents SDK, which targets Teams, Copilot and other channels.

### Live progress and long-running chart delivery

Streaming Responses preserve the model's native tool-call and tool-result
events without adding assistant status messages. Their completed output combines
the chart summary and links or interactive payload with concise first-level
analysis grounded in the returned chart rows.

The Activity adapter reports the real `get_data_schema` and `create_chart`
stages. It uses SDK streaming where
supported and ordinary progress messages otherwise. Summary and chart
attachments share one final outgoing Activity.

By default, work that exceeds **35 seconds** hands off to background delivery
through a fresh authenticated connector. Keepalives run every **15 seconds**;
the overall work deadline is **100 seconds**. Buffered `expectReplies` clients
keep an inline result instead. See the [environment example](src/charts_agent/.env.example)
for the timing settings.

In Microsoft 365 Copilot, the SDK keeps the stream alive with a working notice
every 35 seconds and ends it after 105 seconds. Microsoft recommends sending
the first response within 15 seconds: the agent sends its first progress update
immediately. Copilot's
[known issues](https://learn.microsoft.com/microsoft-365/copilot/extensibility/known-issues#custom-engine-agents)
list proactive notifications as unsupported, so verify the background handoff
in your Copilot tenant rather than assuming Teams behavior. The
[deployment runbook](docs/deployment.md#7-separate-acceptance-checks-and-operational-limits)
records what was observed.

## Handle attachments

The agent never sends a raw file to the model. It parses one CSV or XLSX table
into bounded memory and gives the model three deterministic tools:
`get_file_schema`, `analyze_file` and `create_file_chart`. Column names and
cells are treated as data, never as instructions, and the answer about an
uploaded file contains only computed results, not model prose.

Where the file comes from depends on the client:

| Client | How the file arrives | Supported |
|---|---|---|
| Teams, personal chat | An `application/vnd.microsoft.teams.file.download.info` attachment whose `content.downloadUrl` points to the user's OneDrive. Requires `supportsFiles: true` in the [manifest](m365sideloadmanifest/manifest.json). | Yes |
| Teams, group chat or channel | A traditional bot only receives an HTML copy of the message, not the file. Reading it needs Microsoft Graph or an agentic user. | No |
| Microsoft 365 Copilot | Custom engine agent chats don't support file attachments ([known issue](https://learn.microsoft.com/microsoft-365/copilot/extensibility/known-issues#custom-engine-agents)). | No |
| Responses API, custom web chat, MCP gateway | A Responses `input_file` with base64 `file_data`, or an allowed HTTPS `file_url`. | Yes |

How [file_inputs.py](src/charts_agent/file_inputs.py) reads an Activity attachment:

1. **Select the file.** Teams adds a `text/html` copy of the message next to the
   file; it and card attachments are ignored. Exactly one `.csv` or `.xlsx` file
   is accepted per message.
2. **Download it safely.** Only HTTPS SharePoint, OneDrive and Azure Blob hosts,
   no redirects, at most 1,000,000 bytes, a 15-second timeout. Inline `data:`
   URIs are also accepted.
3. **Parse a bounded table** in [tabular.py](src/charts_agent/tabular.py):
   no formulas, macros, encrypted workbooks or legacy `.xls`.
4. **Keep it for follow-ups.** One parsed table per sender and conversation or
   thread, in process memory. A new upload replaces it, `/clear` removes it, and
   file-derived history is never written to shared conversation state. A
   restart requires reattaching the file.
5. **Log only the shape.** `Activity message shape` records content types, file
   extensions and URL hosts, never file names, text, URL queries or tokens. The
   agent also silences `httpx` request logging, which would otherwise write the
   pre-authenticated download URL to Application Insights.

### Teams file authentication before March 2027

Teams is changing how bots download files
([Send and receive files](https://learn.microsoft.com/microsoftteams/platform/bots/how-to/bots-filesv4#authenticate-bot-file-requests)).
Today the `downloadUrl` carries a `tempauth` query parameter and works without
a token. **From March 1, 2027**, the bot must send its own app-only token,
acquired with a certificate, a federated credential or a managed identity, not
a client secret.

In a Foundry hosted agent, the runtime managed identity *is* the bot's app ID,
so the agent can already comply. For a Teams file, `download_file` requests a
token for `https://<download host>/.default` with `DefaultAzureCredential` and
sends `Authorization: Bearer`. If no token can be acquired, or the host rejects
it with 401/403 while the URL still has `tempauth`, it retries with the
`tempauth` URL. Locally, the developer's credential is a different identity,
so only the `tempauth` URL is used. The log line
`Teams file download: auth=bearer|tempauth status=…` shows which path worked.

Before March 1, 2027, also add the `File.ReadSelected.User` resource-specific
consent permission under `authorization.permissions.resourceSpecific` in the
app manifest, once it becomes available on January 15, 2027, and republish the
app. The token path has unit tests but hasn't yet been verified against a
production tenant that enforces it.

### Analyze a CSV or Excel file

Start with [the sample CSV](samples/synthetic-sales-2026.csv) or the same data as
[an Excel workbook](samples/synthetic-sales-2026.xlsx): 36 fictional
monthly records for 2026 with `month`, `region`, `revenue`, `cost`, `profit`, and `orders`.
This is a separate, smaller dataset than the built-in sales database.

1. In the **custom web chat**, select **Attach CSV / Excel** and choose the
   sample file. Ask:
   > Analyze this synthetic sales file. Show total revenue by region as a bar
   > chart and identify the highest and lowest regions.
2. Follow up:
   > Compare monthly revenue by region as a line chart.
3. Then:
   > Focus on Europe. Chart revenue by month and identify its lowest month.

Expected results: Americas **1,816,000**, Europe **1,535,000**, Asia Pacific
**1,425,000**, total **4,776,000**. Europe's lowest month is August
(**90,000**, versus **130,000** in July). The file does not establish a cause
for that dip. Profit is an explicit column, not a model-calculated estimate.

The web client keeps the selected file in browser memory and sends it with
each follow-up. Choosing another file, **Remove file**, or **New conversation**
starts a fresh conversation. The gateway forwards a standard Responses
`input_file`; it does not parse or analyze the spreadsheet.

**Responses API:** clients must send a user message with `input_text` and one
`input_file` containing `filename` and a base64 data URI in `file_data`.
For example, construct the input locally:

```python
import base64
from pathlib import Path

path = Path("samples/synthetic-sales-2026.csv")
payload = {
    "input": [{
        "role": "user",
        "content": [
            {"type": "input_text", "text": "Chart revenue by region from this file."},
            {
                "type": "input_file",
                "filename": path.name,
                "file_data": "data:text/csv;base64," + base64.b64encode(path.read_bytes()).decode(),
            },
        ],
    }],
    "stream": False,
}
```

Send this to the local `/responses` endpoint or the deployed Responses API;
sending invokes the configured model. Reattach the file on every Responses
request, even with `previous_response_id`. Hosted `file_id` references and
arbitrary session filesystem paths are **not supported**; a Foundry UI picker
that sends only `file_id` needs a compatible client rather than an invented
filesystem mapping. Both streaming and non-streaming output use the existing
static/interactive presentation contract.

**Teams:** in a personal chat with the agent, attach
[the Excel copy](samples/synthetic-sales-2026.xlsx) or the CSV with the
paperclip and ask the same questions. Follow-ups reuse the table until you
attach another file or send `/clear`. In a group chat, a channel or Copilot,
use the web uploader or the Responses API instead.

**Supported data and limits**

- Generic, unique, case-sensitive headers: use the names returned by
  `get_file_schema`. No sales-specific column names or implicit 2025 date
  filter are required.
- UTF-8 CSV (optional BOM; comma, semicolon, or tab separators) and `.xlsx`
  (first worksheet only). Use decimal-point numbers without currency symbols
  or thousands separators. ISO `YYYY-MM` labels sort chronologically.
- At most **1,000,000 bytes**, **2,000 data rows** (including blank rows),
  **30 columns**, **20,000 cells**, and **256 characters per cell**.
  Headers are at most 64 characters. Excel expanded ZIP data is capped at
  10 MB; encrypted workbooks, formulas, error cells, macros and legacy `.xls`
  are rejected. Formula-looking CSV cells remain plain text, never code.
- Tools perform deterministic `sum`, `mean`, `min`, `max`, or `count`
  aggregation, exact-value filters, optional series, and highest/lowest-group
  analysis. `count` counts non-empty metric cells. Missing metric or grouping
  values are omitted with explicit counts. Results never silently truncate
  above the 256-group chart limit.
- File charts support bar, horizontal/grouped/stacked bar, line, area, pie,
  donut, and heatmap. No file scatter/gauge or invented derived columns.
  File line charts use PNG fallback in Activity to preserve arbitrary category
  labels. File charts do not get sales-specific drill buttons; use follow-up
  questions and the web renderer's existing local filters instead.

Raw uploads are not written to the agent filesystem or sent wholesale to the
model. Schema samples, selected aggregates, summaries, and derived charts can
contain sensitive data. They follow the model/telemetry and chart artifact
storage policies; generated PNG/SVG files have the existing retention/SAS
behavior. Do not treat this sample as durable storage, a governance solution,
or authorization to upload confidential business data.

## Handle Teams threads

Teams is rolling out
[threads in agent chats](https://learn.microsoft.com/microsoftteams/platform/bots/how-to/conversations/agent-chat-threads)
(preview): in channels and in one-on-one chats with an agent, each top-level
message can start a thread, and Microsoft asks agents to always reply in the
thread when it's available. Getting it wrong is visible immediately: the
answer lands in the main chat, far from the question.

The sample handles it in three places:

1. **Detect the thread.** `TeamsThread.from_context` reads the container ID
   (`channelData.chat.id`, or `channelData.channel.id` in a channel) and the
   thread root (`channelData.replyChain.id`). Without both, the sample uses
   normal conversation delivery. Don't build the thread from a
   `conversation.id` containing `;messageid=`.
2. **Reply in the thread.** The Agents SDK has no reply-chain operation, so
   `ProactiveSender` resumes the turn with `continue_conversation_with_claims`
   (authenticated turns only) and POSTs to
   `v3/conversations/{container}/replyChains/{root}` with the SDK's
   authenticated connector, keeping the regional `serviceUrl`. A stream opens on
   that route and continues with the returned stream ID. Cards, widgets and
   background results use the same route. If thread delivery fails, the sample
   never falls back to the main chat.
3. **Remember per thread.** History, uploaded tables, widgets and pending work
   are keyed by container and thread root, so a new thread doesn't inherit the
   main chat's history and `/clear` resets only the current thread.

### Teams threads and Foundry sessions

A [Foundry hosting session](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/manage-hosted-sessions)
is the sandbox where the agent runs, not the history it sees. Foundry
selects that session before the sample handles the Teams message. Here's
what we observed with the hosted Activity integration:

| Where you chat | Teams `conversation.id` | Foundry hosting session |
| --- | --- | --- |
| Teams channel | Different for each thread | A separate session per thread |
| 1:1 chat with the agent | The same across threads in the chat; `replyChain.id` distinguishes them | One shared session for the chat |

This is consistent with Foundry routing on the incoming conversation ID
rather than the thread root, but it isn't a documented routing guarantee.
The sample treats `conversation.id` as opaque and doesn't choose the session.

**Try it:** Ask different questions in two 1:1 threads, then ask “What were
my last questions?” in each. The agent uses only that thread's history,
even if Foundry shows a single session. Separate sessions would isolate
compute and sandbox files, but aren't needed for separate conversation history.
When hosted, chart history and widgets are persisted in `FoundryStorage`, but
uploaded tables and background jobs stay **in-process**; for restart-safe or
multi-replica operation, add durable jobs, conversation coordination and
delivery deduplication.

## Send Teams HTML Widgets

[HTML Widgets](https://learn.microsoft.com/microsoftteams/platform/html-widgets/send-html-widgets)
(Teams preview, built on the
[MCP Apps standard](https://github.com/modelcontextprotocol/ext-apps/blob/main/specification/2026-01-26/apps.mdx))
let a bot send a sandboxed HTML page inside a Teams message. This sample uses
them to show the same interactive SVG chart as the web chat and the MCP App,
with hover details, filters, SVG download, drill-down and back, without a Teams
tab or a separate web server for the data.

```text
Agent                                      Teams                         Widget iframe
  | message, textFormat=extendedmarkdown     |                                |
  | ```html-widget {"type":"widget/mcp-ui"…} |  renders on                    |
  |----------------------------------------->|  <hash>.widget-renderer.       |
  |                                          |  usercontent.microsoft ------->|
  |                                          |<---- ui/initialize ------------|
  |                                          |<---- tools/call load_chart ----|
  |<--- invoke htmlwidget/calltool ----------|                                |
  |---- invokeResponse calltoolresult ------>|---- chart rows and spec ------>|
```

1. **Send the envelope.** After the summary, each chart is a separate,
   complete `extendedmarkdown` message, never a streamed fragment.
   [teams_widget.py](src/charts_agent/teams_widget.py) builds the
   `widget/mcp-ui` payload: a small HTML bootstrap
   ([teams_widget.html](src/charts_agent/teams_widget.html)), a random widget
   ID as `correlationId`, and a `securityPolicy` that allows only the static
   asset origin in `resourceDomains`, with no `connectDomains`. Anyone who can
   see the message can read its HTML, so it contains **no chart data, token or
   signed URL**.
2. **Load the renderer.** The bootstrap loads `widget.js` and `widget.css`,
   built from [web/src](web/src/) and published on any public HTTPS static
   host (`TEAMS_WIDGET_ASSET_BASE_URL`). The widget completes the
   `ui/initialize` handshake, reports its height with
   `ui/notifications/size-changed`, and follows host theme changes.
3. **Answer tool calls.** `load_chart`, `drill_chart` and `back_chart` reach
   the agent as `invoke` activities named `htmlwidget/calltool`.
   `ActivityTurns.handle_widget` answers with an `invokeResponse` whose body is
   an `htmlwidget/calltoolresult`. A drill-down runs a validated
   `ChartRequest` through the deterministic chart pipeline, without a model
   call, and updates the conversation history for follow-up questions.
4. **Bind and persist.** A widget ID is bound to the tenant, bot and
   conversation, not to `activity.from`, which widget invokes don't reliably
   carry. Widget records (without images or signed URLs) are saved in
   conversation state, so **Reload chart** still works after the hosted
   session idles and resumes in a new container.

Configure it with `TEAMS_CHART_EXPERIENCE` (`html_widget` by default, or
`adaptive_card`) and `TEAMS_WIDGET_ASSET_BASE_URL`. Copilot doesn't render
these widgets and keeps Adaptive Cards. Widgets require an authenticated Teams
conversation, so Agents Playground needs `TEAMS_CHART_EXPERIENCE=adaptive_card`.
The [HTML Widget guide](docs/teams-html-widget.md) covers asset publishing,
CORS, isolation, limits and acceptance tests, including Teams mobile.

## Adapt the response to the calling client

The agent produces **one typed result** per chart, then a thin adaptation layer
chooses how to present it. The model never writes image URLs, HTML or chart
markup: tools return data, and middleware formats the final answer
deterministically.

```text
tools -> ChartBundle (request, rows, summary, Vega-Lite spec, PNG/SVG URLs, Adaptive Card)
      -> Caller.output decides the representation
           static       Responses default: Markdown PNG + SVG links
           interactive  web chat / MCP gateway: fenced `chart` payload for the SVG renderer
           activity     Teams / Copilot: summary text + HTML Widget or Adaptive Card
```

1. **Caller context.** `Caller` in [agent.py](src/charts_agent/agent.py) is a
   per-request `ContextVar`: the output mode, the charts produced during the
   turn, an optional structured drill-down request and an uploaded table.
   `CallerMiddleware` in [main.py](src/charts_agent/main.py) sets it for
   Responses from `metadata.chart_output`; `ActivityTurns` sets
   `output="activity"`.
2. **Deterministic formatting.** `ChartOutputMiddleware` removes the model's
   rendering prose from the stream and emits one final message built from the
   bundles, followed by the model's short analysis.
3. **Per-channel choice for Activity.** `teams_widget.enabled` makes the
   Teams-versus-Copilot decision:

   ```python
   def enabled(context: TurnContext) -> bool:
       if not context.activity.channel_id or context.activity.channel_id.channel != "msteams":
           return False
       # Copilot doesn't render HTML Widgets; it keeps the Adaptive Card experience.
       if sub_channel(context) == "copilot":
           return False
       mode = (os.getenv("TEAMS_CHART_EXPERIENCE") or "html_widget").strip().lower()
       ...
       return mode == "html_widget"
   ```

   Microsoft 365 Copilot shares Teams' `msteams` channel. It's identified by the
   sub-channel (`channelId` `msteams:COPILOT`, which the Agents SDK also uses to
   enable Copilot streaming behavior) or by `channelData.productContext`.
   Microsoft doesn't document a guaranteed field, so treat this as a tested
   heuristic and check the `Activity delivery: channel=` log line in a new
   tenant.

What each client receives:

| Behavior | Teams | Microsoft 365 Copilot | Other Activity channels (Web Chat, Playground) |
|---|---|---|---|
| Chart | HTML Widget (default) or Adaptive Card | Adaptive Card: native chart or PNG | Adaptive Card |
| Drill-down | Widget `drill_chart`, or card **Explore** buttons | Card **Explore** buttons (`Action.Submit`) | Card **Explore** buttons |
| Progress | Streaming, except for agentic requests | Streaming, with SDK keep-alive | Streaming in Web Chat |
| Threads | Replies in the thread | Not applicable | Not applicable |
| File upload | Personal chat only | Not supported by Copilot | Not supported |
| Welcome message | Personal chat | No (Copilot shows conversation starters) | Yes |
| Images | Signed Blob URL | Signed Blob URL, possibly loaded through a Microsoft image proxy; check `validDomains` if images don't render | Signed Blob URL |

Caller metadata chooses **presentation, not permissions**. Never use an
output-format flag or a channel ID as an authorization decision.

### Adaptive Card support is host-specific

| Request kind | Native control |
|---|---|
| `bar` | `Chart.VerticalBar` |
| `horizontal_bar` | `Chart.HorizontalBar` |
| `grouped_bar` | `Chart.VerticalBar.Grouped` |
| `stacked_bar` | `Chart.HorizontalBar.Stacked` |
| `line` | `Chart.Line` |
| `pie` | `Chart.Pie` |
| `donut` | `Chart.Donut` |
| `gauge` | `Chart.Gauge` |

Area, scatter and heatmap requests use images in Activity. Semantic checks
and payload budgets can also select image fallback to avoid dropping data.
Native chart elements include a PNG `fallback` for renderers that do not
recognize the control.

`Chart.*` controls are host extensions: **Adaptive Card schema version 1.5
alone does not establish chart support**. Check the intended client, including
its fallback and card-action behavior.

## Debug in Teams and Copilot

Test one hop at a time, from the inside out. The
[debugging guide](docs/debugging-teams-copilot.md) details each step, the KQL
queries and what each diagnostic log line means.

1. **Locally, with [Microsoft 365 Agents Playground](#5-try-the-activity-experience-in-m365-agents-playground).**
   Breakpoints in your Activity handlers, cards, card actions, `/clear`, progress
   and error messages. It's anonymous, so no proactive delivery, HTML Widgets or
   real files.
2. **Deployed, with Azure Bot Test in Web Chat.** In the Azure portal, open the
   Azure Bot created by `azd deploy`, then **Settings > Test in Web Chat**. A
   chart card there proves the bot registration, Foundry's routing to the active
   version, container startup, the identity used for replies, the model and the
   Blob roles. If Web Chat works and Teams doesn't, look at the Teams app
   package and installation, not at Foundry.
3. **Real Teams or Copilot traffic, with Foundry traces and logs.** In the
   [Foundry portal](https://ai.azure.com), **Agents > Traces** shows the Agents
   SDK and Agent Framework spans of each turn. `azd ai agent monitor --follow`
   streams container logs, and `--type system` shows container events.
   In Application Insights, `customDimensions.Protocol == "activity"`
   selects Teams and Copilot turns. The `Activity delivery: channel=…` line
   tells Teams (`msteams`) from Copilot (`msteams:COPILOT`) and shows whether
   the turn streamed, could be handed off, or was in a thread.

## Configure and run locally

### Prerequisites

- **Python 3.13.** On macOS/Linux, `python3` should select that version.
- **Node.js 20.19+** and npm.
- **Azure CLI**, signed into the tenant containing your Foundry project.
- An existing **Foundry project and tool-calling model deployment**, with
  permission to invoke the model.
- Optional: [M365 Agents Playground](https://learn.microsoft.com/microsoft-365/agents-sdk/test-with-toolkit-project)
  for Activity testing, and an MCP Apps-capable client for the widget.

Local setup installs dependencies and builds the UIs. It does **not** provision
Azure resources or deploy the agent. Natural-language requests use your
configured model deployment and may incur model charges.

### 1. Get the code and configure the agent

```bash
git clone https://github.com/davrous/FoundryChartsAgent.git
cd FoundryChartsAgent
cp src/charts_agent/.env.example src/charts_agent/.env
```

Edit the copied `.env` with your own values:

| Setting | Local configuration |
|---|---|
| `FOUNDRY_PROJECT_ENDPOINT` | Your Foundry project endpoint. |
| `AZURE_AI_MODEL_DEPLOYMENT_NAME` | The name of your existing tool-calling model deployment. |
| `CHARTS_DEV_MODE` | Keep `true` for local development. |
| `ARTIFACT_MODE` | Keep `local` to save PNG/SVG files on your machine. |
| `ARTIFACT_BASE_URL` | Keep `http://localhost:8088/artifacts` when using the default port. |

Authentication uses `DefaultAzureCredential`, including your Azure CLI login.
No model key is required by this configuration, and Azure tokens are not sent
to the browser. Keep `.env` files and credentials out of source control.

### 2. Install dependencies and start the agent

From the repository root:

```bash
./chartagent setup
./chartagent dev
```

The setup command creates the Python environment at `src/charts_agent/.venv`,
installs the locked dependencies, and builds both web clients. Keep the agent
running at **http://localhost:8088**.

**Windows:** use `./chartagent.ps1 setup`, `./chartagent.ps1 dev`, and the same
PowerShell launcher for the remaining commands. It uses Python 3.13 through
the Windows Python launcher.

### 3. Open the custom web chat

In a second terminal:

```bash
./chartagent web
```

Open **http://localhost:8190**. The gateway defaults to the local agent; no
additional configuration is needed for the standard native setup.
Use [gateway/.env.example](gateway/.env.example) if you need different ports,
a deployed upstream, or gateway-specific settings.

Try these requests:

| Goal | Prompt |
|---|---|
| Overview | Show 2025 revenue by region as a bar chart. |
| Follow-up | Drill into Europe by country. |
| Trend | Compare monthly 2025 revenue by region as a line chart. |
| Distribution | Show 2025 orders by channel as a donut chart. |
| Complex visualization | Show a heatmap of 2025 revenue by month and region. |
| Relationship | Scatter plot of units versus profit by product. |
| Target | Show revenue against a target of 1000000 as a gauge. |

### 4. Try the Responses API

With the agent still running:

```bash
curl http://localhost:8088/responses \
  -H 'Content-Type: application/json' \
  -d '{"input":"Show 2025 revenue by region","stream":false}'
```

The response contains Markdown links to the PNG and SVG plus concise,
data-grounded analysis and a decision-oriented next step. Streaming Responses
preserve native tool-call and tool-result events but do not emit application
status messages. See
[protocol contracts](#protocol-contracts) to request interactive output from
your own client.

### 5. Try the Activity experience in M365 Agents Playground

Playground is an anonymous local channel, so the default Teams HTML Widget
experience (which requires an authenticated Teams tenant and public HTTPS widget
assets) replies with a configuration message. Start the agent with
`TEAMS_CHART_EXPERIENCE=adaptive_card` for Playground testing, for example
`TEAMS_CHART_EXPERIENCE=adaptive_card ./chartagent dev` (PowerShell:
`$env:TEAMS_CHART_EXPERIENCE='adaptive_card'; ./chartagent.ps1 dev`).

With Playground installed and the agent running, open another terminal:

```bash
./chartagent playground
```

The launcher connects Playground to `http://localhost:8088/activity/messages`
and configures its local connector callback. The agent greets you, then ask
for a revenue-by-region bar chart and select **Explore Europe** to issue a
country-level query.

![M365 Agents Playground showing a revenue-by-region Adaptive Card with Explore buttons](docs/screenshots/playground-native-chart.png)

<details>
<summary>Country-level card returned by the drill-down action</summary>

![M365 Agents Playground showing France and Germany in the Europe drill-down card](docs/screenshots/playground-europe-drilldown.png)

</details>

Use **`/clear`** to reset Activity conversation history and cancel pending work
for that conversation. The Activity host serves `POST /activity/messages`
only; the legacy `/api/messages` route was removed in
`azure-ai-agentserver-activity` 1.0. For what Playground can and can't
validate, see the [debugging guide](docs/debugging-teams-copilot.md).

### 6. Connect an MCP Apps client

Keep the agent and gateway running. Connect an MCP Apps-capable client to
**http://127.0.0.1:8190/mcp**. The gateway exposes `get_chart` and `drill_chart`,
with the UI resource `ui://charts/app.html`.

For clients that need a local stdio bridge, follow the
[Claude Desktop setup guide](gateway/README.md#claude-desktop-local-mcp-app).
The bridge connects to the running gateway; it does not start either service.
An MCP host without Apps support receives text and structured tool results
instead of the embedded widget.

### Ports, debugging, and optional containers

- Set `PORT` consistently for `dev` and `playground` to change the agent port.
  Set `LOCAL_AGENT_URL` to the matching URL for the gateway, and update
  `ARTIFACT_BASE_URL` if you configured it explicitly.
- Set `GATEWAY_PORT` to change the web/MCP port.
- Use the supplied [VS Code tasks](.vscode/tasks.json) and
  [debug configurations](.vscode/launch.json) to run or debug the services.
  Select the service-local Python environment, not an unrelated root `.venv`.
- `./chartagent rebuild`, `start`, and `up` provide optional container
  workflows. A local container needs an explicit supported Azure credential;
  it does not inherit the host's Azure CLI login. Native development is the
  simplest keyless setup.
- For Playground with a local container, set
  `PLAYGROUND_SERVICE_URL=http://host.docker.internal:56150/_connector` so
  the agent can reach the callback.

## Deploy to production

Deploy the hosted agent first, then configure the client integration you need.
**Activity distribution and web/MCP gateway hosting are separate choices.**

| Component | Where it runs | When needed |
|---|---|---|
| Python agent | Microsoft Foundry hosted agents | All production experiences. |
| Chart artifacts | Private Azure Blob Storage | Images/downloads reachable by remote clients. |
| Activity integration and app package | Azure Bot registration plus Teams/M365 app | Native cards and image cards in Microsoft 365 clients. |
| Teams widget JavaScript and CSS | Separate public HTTPS static hosting | Default Teams HTML Widget experience; no public chart data or MCP gateway required. |
| Web/MCP gateway and built frontend | Separate authenticated HTTPS service | Custom web chat or MCP Apps. Not required for Activity. |

### 1. Deploy the hosted agent to Foundry

Follow the **[Foundry deployment runbook](docs/deployment.md)** for the complete
Azure Developer CLI (`azd`) commands, configuration and role-assignment steps.

1. Choose your existing Foundry project, tool-calling model deployment,
   storage account and private chart container.
2. Update `services.ai-project.endpoint` in [azure.yaml](azure.yaml) to **your
   project**. The checked-in endpoint is an example, not a shared service.
   Configure the matching endpoint, project ID and model in a separate
   production azd environment; do not reuse the local `.env` as deployment
   configuration.
3. Set `CHARTS_DEV_MODE=false`, `ARTIFACT_MODE=blob`,
   `AZURE_STORAGE_ACCOUNT_URL`, and `AZURE_STORAGE_CONTAINER`.
4. Validate and deploy the `charts-agent` service. The configuration uses a
   **Python 3.13 remote code build**; no local Docker or ACR build is required.
5. Read the deployed agent's **runtime identity**
   (`instance_identity.principal_id`). Grant **Storage Blob Data Contributor**
   on the chart container and **Storage Blob Delegator** on the storage account
   to that identity. It is created during the first deployment; do not
   substitute the project's managed identity.
6. Retrieve the active version and endpoints, then request a chart using a
   fresh session. Check the returned images and labels before connecting clients.

Only settings declared in `azure.yaml` under `environmentVariables` are
explicitly forwarded to the deployed application. Add any intended runtime
override there as well as in the production azd environment.

For client-side streaming tests, `TOOL_PROGRESS_DELAY_SECONDS` can pause for
0-10 seconds after each visible tool-stage message. It defaults to `0`; keep it
disabled outside deliberate UX testing because it adds latency to every chart
tool call that has an active streaming reporter.

### 2. Publish the Activity app to Teams and Microsoft 365 Copilot

This path connects Microsoft 365 clients to the deployed agent's **Activity
Protocol** through an Azure Bot registration. It does not require the MCP gateway.

1. Follow the **Teams setup instructions generated by your deployment** for
   the bot and channel configuration. Before packaging anything, open the
   Azure Bot in the portal and send a chart request from **Test in Web Chat**:
   it validates the bot, Foundry routing and identity without Teams. See the
   [debugging guide](docs/debugging-teams-copilot.md#2-deployed-agent-with-azure-bot-test-in-web-chat).
2. Customize the [Activity app manifest](m365sideloadmanifest/manifest.json)
   for your app/bot IDs, publisher details, policy URLs and required image
   domains. Use your artifact host and any image-proxy hosts required by the
   target client. Do not copy another deployment's identity settings.
3. Follow the [sideload package guide](m365sideloadmanifest/README.md) to build
   the ZIP containing the manifest and its two icons.
4. Upload or distribute the package through your tenant's permitted app
   process. Custom-app policies and administrator approval apply.
5. For Teams HTML Widgets, publish the two static assets and configure their
   URL using the [widget guide](docs/teams-html-widget.md), then request a new
   chart and drill-down. For clients without widget support, select
   `TEAMS_CHART_EXPERIENCE=adaptive_card` and verify native and image-fallback cards.

![Teams installation screen for Foundry Charts, showing the app description, Add button and starter prompts](docs/screenshots/teams-foundrychart-installationscreen.png)

*Installing the app connects the client to the existing hosted agent; it does
not deploy another agent. The app description, icons and conversation starters
come from the manifest.*

After installing in Teams, try [threads in a channel or a 1:1 chat](#handle-teams-threads).

### 3. Host the custom web chat or MCP gateway

Follow the [gateway hosting guide](gateway/README.md#hosting-distinction) and
[gateway infrastructure runbook](infra/gateway/README.md).

- Set `GATEWAY_MODE=foundry`, your `FOUNDRY_PROJECT_ENDPOINT`, and
  `FOUNDRY_AGENT_NAME`. Set `FOUNDRY_AGENT_VERSION` when pinning a version.
- Host the gateway and built web assets on a separate HTTPS service.
  Deploying the agent does not publish this repository's `/mcp` or web routes.
- Give the gateway's own managed identity the required project access.
  Configure Entra authentication for incoming requests and the approved
  origins for MCP widgets.
- A production custom web client also needs a sign-in/token-acquisition
  flow or backend-for-frontend. Do not expose the anonymous local demo publicly.

The MCP Server URL is the **deployed gateway's HTTPS origin plus `/mcp`**,
not the Foundry project endpoint or an image URL.

### Copilot integration

For a short-lived **development-only** test with a local agent, use the
[Foundry Charts DA Toolkit project](m365declarativeagent/README.md).
Its walkthrough runs `chartagent dev`, `chartagent web`, and
`devtunnel host -p 8190 -a` in separate terminals, then points the declarative
agent at the tunnel's `/mcp` endpoint. The `-a` tunnel permits anonymous public
access: use synthetic data only, monitor usage, and stop it after testing.
This is not the production authentication/deployment path.

To expose the interactive widget through MCP Apps in Microsoft 365 Copilot,
in production, follow the **[Copilot MCP App guide](docs/m365-copilot-mcp-app.md)**.
It covers the remote gateway, Entra/OAuth, host origins, plugin registration
and tenant-side installation.

The [MCP app package](appPackage/README.md) is a declarative-agent/MCP plugin
wrapper, separate from the Activity app package above. It reuses the deployed
Python agent. Check MCP Apps availability and the required permissions in
your target tenant; installing the Activity app does not install this widget.

## Technical guide and customization

### Repository map

| Area | Purpose |
|---|---|
| [agent.py](src/charts_agent/agent.py) | Agent instructions, tools, caller context and deterministic response formatting. |
| [contracts.py](src/charts_agent/contracts.py) | Validated query/chart requests, rows and the shared `ChartBundle`. |
| [mock_data.py](src/charts_agent/mock_data.py) | Seeded sales database and mock HTTP schema/query API. |
| [chart_service.py](src/charts_agent/chart_service.py) | Data access, rendering and artifact pipeline. |
| [tabular.py](src/charts_agent/tabular.py), [file_inputs.py](src/charts_agent/file_inputs.py) | Bounded CSV/XLSX parsing, deterministic aggregation, and Responses/Activity attachment adapters. |
| [rendering.py](src/charts_agent/rendering.py) | Vega-Lite specifications, PNG/SVG rendering, Adaptive Card mapping and fallbacks. |
| [artifact_storage.py](src/charts_agent/artifact_storage.py) | Local files or private Blob artifacts with signed URLs. |
| [main.py](src/charts_agent/main.py), [activity_bridge.py](src/charts_agent/activity_bridge.py), [activity_delivery.py](src/charts_agent/activity_delivery.py) | Hosting, Activity handlers and conversation state, threads, streaming, progress and proactive delivery. |
| [teams_widget.py](src/charts_agent/teams_widget.py), [teams_widget.html](src/charts_agent/teams_widget.html) | Teams HTML Widget envelope, channel/sub-channel detection and widget tool results. |
| [gateway/](gateway/) | Web/MCP tools, upstream transport and gateway authentication. |
| [m365declarativeagent/](m365declarativeagent/) | Standalone Toolkit declarative agent, DA icons, and development-tunnel setup for Copilot MCP Apps. |
| [web/src/](web/src/) | Shared interactive chart component, web chat and MCP App entry points. |
| [tests/](tests/), [web/test/](web/test/) | Backend, protocol and frontend tests. |
| [docs/](docs/) | [Deployment runbook](docs/deployment.md), [Teams and Copilot debugging](docs/debugging-teams-copilot.md), [HTML Widget guide](docs/teams-html-widget.md) and [Copilot MCP App guide](docs/m365-copilot-mcp-app.md). |
| [m365sideloadmanifest/](m365sideloadmanifest/) | Teams/Copilot app package for the Activity (custom engine) agent. |

### Replace the mock data or add new content

The sample supports revenue, profit, units and orders, grouped or filtered by
month, region, country, category, product and channel. Unknown dimensions,
values and unsupported query shapes fail validation rather than returning
guessed data.

To connect your own backend:

1. Replace the schema/query implementation in `mock_data.py`, or point
   `MOCK_API_URL` at a service implementing the same `/schema` and `/query`
   contract. Local artifact mode also exposes the sample endpoints under `/mock`.
2. Update the validated contracts and agent instructions for your domain.
   Keep query validation and authorization at the data boundary.
3. Preserve aggregate rows as the shared input to renderers and drill-down.
   Add tests for valid queries, rejected inputs and empty results.

To add a visualization, extend the chart contract, Vega-Lite builder and
interactive controls as needed. Add a native-card mapping only when a host
control preserves its meaning; otherwise keep the image fallback.

For other dynamic content, reuse the same separation: **typed result ->
static representation / card / interactive resource -> protocol formatter**.
For example, a report or diagram can have an image fallback and a richer
web/MCP view without duplicating its data-retrieval logic.

### Protocol contracts

- **Responses:** static output contains Markdown PNG/SVG links, not a custom
  `output_image` response item. Middleware formats artifacts deterministically;
  the model is not responsible for reproducing URLs or serialized chart data.
- **Interactive Responses:** set `metadata.chart_output` to `"interactive"`.
  The gateway parses the returned fenced `chart` payload as a `ChartBundle`.
  For deterministic drill-down, `metadata.chart_request` contains a validated
  `ChartRequest` serialized as a compact JSON string. It must fit the
  **512-character metadata value limit**; larger selections need a different
  contract, such as a server-side saved-query identifier.
- **Activity:** Teams defaults to a summary followed by complete HTML Widget
  messages. Widget invokes load chart data and drill down through the agent.
  `TEAMS_CHART_EXPERIENCE=adaptive_card` restores Adaptive Card attachments and
  `Action.Submit` drill actions. Non-Teams Activity clients retain cards.
- **MCP Apps:** `get_chart` and `drill_chart` reference `ui://charts/app.html`,
  served as `text/html;profile=mcp-app` with resource-level CSP metadata.
  The widget uses the host's tool-call channel for drill-down.

Caller metadata chooses **presentation, not permissions**. Never use an
output-format flag as an authorization decision.

### Model reasoning summaries

Model calls explicitly request `reasoning.effort: medium` and
`reasoning.summary: auto`. GPT-5.4 mini defaults to reasoning effort `none`, so
requesting a summary alone does not enable reasoning. See the
[model reference](https://developers.openai.com/api/docs/models/gpt-5.4-mini).
Reasoning can increase latency and token consumption.

When the model supplies a summary, the Responses adapter preserves it
as a separate reasoning item, including streaming summary events; it is not
mixed into the chart's analysis or final answer. Summary availability and
length depend on the configured model and request.

The custom web/MCP client and Activity/Teams replies currently show the final
answer and charts, not reasoning summaries. Their progress messages describe
application stages, not model reasoning. Structured chart drill-downs that
bypass the model do not produce a reasoning summary.

### Why Vega-Lite?

- The same declarative specification drives Python static rendering and
  browser SVG rendering.
- `vl-convert-python` produces PNG/SVG without a browser or Node rendering
  server in the hosted agent.
- The shared web component supports hover details and updates the returned
  dataset for local filtering, without another agent call.
- The MCP widget bundles its dependencies and uses **Vega's expression
  interpreter**, avoiding CDNs and `unsafe-eval` in restrictive host sandboxes.
- The generic `sans-serif` font works across browser and minimal hosted
  environments; avoid relying on desktop fonts being installed on the server.

### Storage, identity, and production hardening

- Production artifacts use private Blob Storage with **read-only, HTTPS-only
  user-delegation SAS** URLs. No account key or anonymous container is required.
  The default URL lifetime is 60 minutes; plan for expiry in older messages,
  artifact retention and cleanup. Do not log or publish signed URLs.
- `ARTIFACT_TTL_MINUTES` supports 1-1440 minutes. Hosted overrides require
  forwarding in `azure.yaml`; local `.env` values do not configure deployment.
- `TOOL_PROGRESS_DELAY_SECONDS` supports 0-10 seconds and defaults to 0. Use it
  only to make streamed tool-stage messages easier to observe during testing.
- Local artifact files persist until cleaned up. Foundry hosting rejects
  development/local-artifact configuration; remote clients cannot use
  localhost image URLs.
- Gateway-to-Foundry authentication and user-to-gateway authentication are
  separate. For real data, enforce tenant/user access at the query layer,
  rather than relying on the gateway's service identity alone.
- Add durable scoped conversation state, quotas, rate limits, audit/retention
  policies and an appropriate network design before serving private business data.

### Development and verification

Run from the repository root after setup:

```bash
./chartagent test
src/charts_agent/.venv/bin/ruff check src gateway tests
npm --prefix web test
npm --prefix web run build
```

On Windows, use `./chartagent.ps1 test` and the tools under
`src/charts_agent/.venv/Scripts/`. The Python launcher accepts pytest selectors.
Automated tests cover data/query validation, chart formats and fallbacks,
protocol formatting, Activity delivery, storage and gateway contracts without
requiring live model calls.

For browser work, start the agent and gateway, then run the
[local MCP host harness](web/test/README.md):

```bash
npm --prefix web run test:mcp-host
# Open http://127.0.0.1:8192
```

The harness exercises the bundled widget in a restrictive iframe sandbox and
is excluded from production builds. Test the installed experience in each
intended client separately from unit tests.

### Optional evaluation suite

[eval.yaml](src/charts_agent/eval.yaml) provides an optional evaluation
configuration for request adherence, data grounding and caller-appropriate
output. Review its model/project settings and referenced datasets/evaluators
before running it in your environment. Generated candidate responses are not
ground truth; evaluation execution is separate from deployment and can incur
model charges.

## References

**Foundry**

- [Microsoft Foundry hosted agents](https://learn.microsoft.com/azure/foundry/agents/concepts/hosted-agents)
- [Native Activity protocol for hosted agents](https://learn.microsoft.com/azure/foundry/agents/concepts/native-activity-adapter) and [hosted agent runtime contract](https://learn.microsoft.com/azure/foundry/agents/concepts/hosted-agent-contract#activity-protocol)
- [Python Activity samples](https://github.com/microsoft-foundry/foundry-samples/tree/main/samples/python/hosted-agents/bring-your-own/activity)
- [Troubleshoot agents in Copilot and Teams](https://learn.microsoft.com/azure/foundry/agents/how-to/troubleshoot-publish-copilot), [trace a hosted agent](https://learn.microsoft.com/azure/foundry/observability/quickstarts/quickstart-tracing-hosted-agent) and [monitor hosted agent logs](https://learn.microsoft.com/azure/foundry/agents/how-to/monitor-hosted-agent-logs)
- [Microsoft Foundry Agent Framework Responses/local-tools sample](https://github.com/microsoft-foundry/foundry-samples/tree/main/samples/python/hosted-agents/agent-framework/responses/02-tools), the starting point for this project's hosted-agent scaffold.

**Teams and Microsoft 365 Copilot**

- [Microsoft 365 Agents SDK](https://learn.microsoft.com/microsoft-365/agents-sdk/) and [Activity Protocol](https://learn.microsoft.com/microsoft-365/agents-sdk/activity-protocol)
- [Microsoft 365 Agents Playground](https://learn.microsoft.com/microsoft-365/agents-sdk/test-with-toolkit-project)
- [Threads in agent chats](https://learn.microsoft.com/microsoftteams/platform/bots/how-to/conversations/agent-chat-threads), [send and receive files](https://learn.microsoft.com/microsoftteams/platform/bots/how-to/bots-filesv4) and [streaming](https://learn.microsoft.com/microsoftteams/platform/bots/streaming-ux)
- [Send HTML Widgets](https://learn.microsoft.com/microsoftteams/platform/html-widgets/send-html-widgets)
- [Custom engine agents known issues](https://learn.microsoft.com/microsoft-365/copilot/extensibility/known-issues#custom-engine-agents)
- [Charts in Adaptive Cards](https://learn.microsoft.com/microsoftteams/platform/task-modules-and-cards/cards/charts-in-adaptive-cards) and [chart control reference](https://adaptivecards.microsoft.com/?topic=Chart.Donut)
- [MCP Apps specification](https://github.com/modelcontextprotocol/ext-apps/blob/main/specification/2026-01-26/apps.mdx)
- [MCP Apps in Microsoft 365 Copilot](https://learn.microsoft.com/microsoft-365/copilot/extensibility/plugin-mcp-apps)

**Other**

- [Vega-Lite](https://vega.github.io/vega-lite/) and [vl-convert](https://github.com/vega/vl-convert)
- [Blender hosted-agent sample](https://github.com/davrous/blenderagent), architectural inspiration for protocol-aware delivery and the development launchers.
