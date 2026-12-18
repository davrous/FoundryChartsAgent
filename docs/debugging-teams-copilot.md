# Debug a Foundry agent in Teams and Microsoft 365 Copilot

A message typed in Teams or Microsoft 365 Copilot crosses several hops before it
reaches your code, and the reply takes another path back. When "the agent
doesn't answer", the fastest way to the cause is to test **one hop at a time**,
from the inside out:

```text
Teams / Copilot client
   |  (Teams app package: botId, scopes, validDomains)
Teams / Copilot service
   |
Azure Bot (Bot Service, channel registration, Microsoft App ID = agent identity)
   |  POST https://<account>.services.ai.azure.com/api/projects/<project>/agents/<agent>/endpoint/protocols/activityProtocol
Foundry Agent Service (session routing, authentication)
   |  POST /activity/messages
Hosted container: ActivityAgentServerHost -> your handlers -> model and tools
   |  replies, streaming and proactive messages through the connector (activity.serviceUrl)
back to Teams / Copilot
```

| Step | Tool | Proves | Doesn't prove |
|---|---|---|---|
| 1 | [Microsoft 365 Agents Playground](#1-locally-with-microsoft-365-agents-playground) | Your Activity handlers, cards, card actions, `/clear`, progress and errors, with breakpoints. | Authentication, Foundry hosting, Teams-only features (HTML widgets, threads, files), the app manifest. |
| 2 | [Azure Bot **Test in Web Chat**](#2-deployed-agent-with-azure-bot-test-in-web-chat) | Bot registration → Foundry routing → container startup → identity for replies → model, tools and Blob images. | The Teams app package and installation, and anything that depends on the Teams or Copilot client. |
| 3 | [Foundry traces and logs](#3-teams--and-copilot-specific-problems-in-foundry-traces-and-logs) | What actually happened for a real Teams or Copilot message: channel, sub-channel, delivery mode, errors, timings. | Client-side rendering (for example a blocked image); use the client diagnostics for that. |

If step 2 works but Teams doesn't, the problem is in the Teams app package,
the installation or a Teams-specific code path, not in Foundry. If step 2
fails, Teams can't work either: fix that first.

## 1. Locally with Microsoft 365 Agents Playground

[Microsoft 365 Agents Playground](https://learn.microsoft.com/microsoft-365/agents-sdk/test-with-toolkit-project)
is a local channel emulator. It sends Activity protocol messages to your agent
and renders its replies, including Adaptive Cards, with no Azure Bot, tunnel or
app package.

1. Start the agent with the Adaptive Card experience. Playground is anonymous,
   so the default Teams HTML Widget answers with a configuration message
   instead of a chart:

   ```bash
   TEAMS_CHART_EXPERIENCE=adaptive_card ./chartagent dev
   ```

   PowerShell: `$env:TEAMS_CHART_EXPERIENCE='adaptive_card'; ./chartagent.ps1 dev`.
   To set breakpoints instead, start **Charts: hosted agent** from
   [launch.json](../.vscode/launch.json) with the same variable in
   `src/charts_agent/.env`.
2. In another terminal, run `./chartagent playground`. The launcher checks
   `/health`, then runs:

   ```bash
   agentsplayground -e "http://localhost:8088/activity/messages" \
     --service-url "http://localhost:56150/_connector"
   ```

   `-e` is the container route of the Foundry Activity adapter
   (`/api/messages` no longer exists in `azure-ai-agentserver-activity` 1.0).
   `--service-url` is where the agent sends its replies. With
   [azd](https://learn.microsoft.com/azure/foundry/agents/how-to/run-hosted-agent-locally#test-native-activity),
   `azd ai agent run` gives the same setup for a scaffolded project.
3. Check, in order:
   - the welcome message (the agent's `conversationUpdate` handler);
   - "Show 2025 revenue by region as a bar chart": progress messages, then the
     card;
   - **Explore Europe**: an `Action.Submit` that arrives as a `message` with a
     `value` and no text. It's routed without a model call;
   - "Show a heatmap of 2025 revenue by month and region": the PNG fallback card;
   - `/clear`, then a follow-up question, to confirm the history was reset.
4. Use Playground's **mock an activity** options to send Teams-shaped
   activities (`channelId: msteams`, `channelData`). For example, set
   `channelData.productContext` to `COPILOT` to exercise the Copilot branch of
   the channel adaptation layer.

Expected limitations, not bugs:

- **Anonymous identity.** The SDK refuses anonymous proactive messages, so a
  turn longer than 35 seconds stays attached instead of handing off to
  background delivery. HTML Widgets require an authenticated Teams tenant.
- **No real files.** Playground doesn't deliver Teams file download links.
- **No manifest.** Scopes, `supportsFiles`, command lists and `validDomains`
  aren't applied.
- The "Loading" bar can remain after the final message: SDK 1.11 no longer
  sends `streamSequence` on the final stream message, which Teams expects but
  Playground displays differently.

The terminal shows the same diagnostic lines as production; see
[the log reference](#diagnostic-lines-written-by-this-sample).

## 2. Deployed agent with Azure Bot Test in Web Chat

`azd deploy` creates or reuses an **Azure Bot** resource for an agent that
declares the `activity` protocol. Its name and resource group are in the azd
environment:

```bash
azd env get-value AGENT_CHARTS_AGENT_BOT_NAME --environment <env>
azd env get-value AGENT_CHARTS_AGENT_BOT_RESOURCE_GROUP --environment <env>
```

### Check the bot configuration

In the Azure portal, open the Azure Bot, then **Settings > Configuration**, or
use the CLI:

```bash
az bot show -g <bot-resource-group> -n <bot-name> \
  --query "{endpoint:properties.endpoint, appId:properties.msaAppId, type:properties.msaAppType}"
```

| Field | Expected value |
|---|---|
| Messaging endpoint | `https://<account>.services.ai.azure.com/api/projects/<project>/agents/<agent>/endpoint/protocols/activityProtocol?api-version=…`. This is the Foundry public endpoint, not the container route `/activity/messages`. |
| Microsoft App ID | The agent's `instance_identity.client_id` from `azd ai agent show`. Teams' `bots[].botId` in the [app manifest](../m365sideloadmanifest/manifest.json) must be the same value. |
| App type | `SingleTenant`, in the agent's tenant. |

**Channels** must list **Microsoft Teams** as running. Deleting and recreating
the agent can create a new identity: the bot, the manifest and the Blob role
assignments must then all be updated.

### Send a message

Open **Settings > Test in Web Chat**. Send `hello`, then
`Show 2025 revenue by region as a bar chart`.

In this sample, Web Chat is a separate channel (`channelId: webchat`), not Teams.
Expect:

- the welcome message when the conversation starts;
- streamed progress, then an **Adaptive Card** with the chart image and
  **Explore** buttons. HTML Widgets, threads and file uploads are Teams-only;
- after **Start over**, a new conversation with an empty history.

A chart in Web Chat validates a lot at once: the bot's endpoint and identity,
Foundry's routing to the active version, container startup and configuration,
authenticated replies, model access, and the Blob roles of the runtime
identity, because the card image is a signed Blob URL.

| What you see | Look at |
|---|---|
| "There was an error sending this message to your bot", or no reply | Is a version active (`azd ai agent show`)? Is the endpoint the current agent's? Then check container events: `azd ai agent monitor --type system`. |
| The text answer works but the card image is broken | Runtime identity Blob roles and SAS expiry; see the [deployment runbook](deployment.md#5-assign-and-verify-least-privilege-blob-roles). |
| "The chart request failed. Check the agent logs" | An exception in your code: [traces and logs](#3-teams--and-copilot-specific-problems-in-foundry-traces-and-logs). |
| Web Chat works, Teams doesn't | The Teams app package (`botId`), whether the app is installed in the user's tenant, custom app upload policy, and the Teams channel on the bot. |

Web Chat doesn't test the Teams client, the app package, HTML Widgets, threads,
file attachments or the Copilot sub-channel. Those need step 3 with a real client.

## 3. Teams- and Copilot-specific problems in Foundry traces and logs

When the issue only happens in Teams or Copilot, read what the agent actually
received and sent for that message.

### Traces in the Foundry portal

The hosting libraries export OpenTelemetry to the Application Insights resource
[connected to the Foundry project](https://learn.microsoft.com/azure/foundry/observability/how-to/trace-agent-setup).
In the [Foundry portal](https://ai.azure.com), open the project, select
**Agents**, then **Traces**, and filter by time range or search by trace ID.
See [Trace your hosted agent](https://learn.microsoft.com/azure/foundry/observability/quickstarts/quickstart-tracing-hosted-agent).

A Teams or Copilot turn shows:

- **Microsoft 365 Agents SDK spans**: `agents.turn.send_activities`,
  `agents.connector.reply_to_activity` (replies),
  `agents.adapter.continue_conversation` (proactive or threaded delivery),
  `agents.storage.read` / `write` (`FoundryStorage` state) and
  `agents.authentication.get_access_token` (the identity used for replies);
- **Agent Framework spans**: the model call (`chat <deployment>`) and each tool
  call (`get_data_schema`, `create_chart`, …).

A failed send, a 401 on replies or a slow model call is visible here, together
with its timing.

### Container logs with azd

```bash
azd ai agent monitor charts-agent --environment <env> --follow   # console logs
azd ai agent monitor charts-agent --environment <env> --type system  # container start, crash, restart
azd ai agent monitor charts-agent --environment <env> --session-id <session-id> --follow
```

Without `--session-id`, `monitor` uses the last session created by
`azd ai agent invoke`, not a Teams session. Get the session ID of a Teams or
Copilot message from Application Insights (next section). See
[Monitor hosted agent logs](https://learn.microsoft.com/azure/foundry/agents/how-to/monitor-hosted-agent-logs).

### Application Insights queries

Run these in the Application Insights resource connected to the project
(**Logs**). Replace `charts-agent` with your agent name.

Activity turns, with the information needed to tell Teams from Copilot and to
open the matching session and trace:

```kusto
traces
| where timestamp > ago(1d) and cloud_RoleName == "charts-agent"
| where customDimensions.Protocol == "activity" and message startswith "Activity delivery"
| project timestamp, message,
    version = tostring(customDimensions["gen_ai.agent.version"]),
    session_id = tostring(customDimensions["azure.ai.agentserver.session_id"]),
    trace_id = operation_Id
| order by timestamp desc
```

Everything that happened during one turn (use its `trace_id`):

```kusto
union traces, dependencies, exceptions
| where operation_Id == "<trace_id>"
| project timestamp, itemType, name, message, severityLevel, success, duration
| order by timestamp asc
```

Warnings and errors from the Activity path:

```kusto
traces
| where timestamp > ago(1d) and cloud_RoleName == "charts-agent" and severityLevel >= 2
| where customDimensions.Protocol == "activity"
| project timestamp, severityLevel, message, trace_id = operation_Id
| order by timestamp desc
```

### Diagnostic lines written by this sample

The sample logs the shape of each turn without message text, URL query
strings, tokens or file contents. Each line points to a specific Teams or
Copilot behavior:

| Log line | Meaning |
|---|---|
| `Activity delivery: channel=msteams … streaming=True push_available=True threaded=True` | One per turn. `channel=msteams:COPILOT` is Microsoft 365 Copilot; `msteams` is Teams; `webchat` is Test in Web Chat. `streaming=False` in Teams means an agentic request, for which the SDK disables streaming. `push_available=False` means no authenticated identity (Playground) or `expectReplies`, so no background handoff. `threaded=True` means the reply goes to a Teams thread. |
| `Activity chart experience: html_widget (sub-channel=none)` | The channel adaptation decision: `html_widget` in Teams, `adaptive_card` in Copilot (`sub-channel=copilot`) or when `TEAMS_CHART_EXPERIENCE=adaptive_card`. |
| `Activity stream sent: type=informative … / streaming / final attachments=N` | Streaming as the client receives it. A Copilot chart ends with `final attachments=1`; a Teams widget has `attachments=0` and is followed by a separate widget message. |
| `Activity turn handed over to proactive delivery` | The turn exceeded 35 seconds: the user received the handoff notice and the result arrives as a proactive message. |
| `Activity message shape: {…}` | What the client attached: content types, file extension, URL host, `channelData` keys. A Teams file appears as `application/vnd.microsoft.teams.file.download.info`. With no such attachment, the client didn't send the file (group chat, channel or Copilot). |
| `Teams file download: auth=bearer status=200` | How the attachment was downloaded: with the bot's token, or with the `tempauth` URL fallback. |
| `Activity file input rejected: … (cause=…)` | The file arrived but was refused (format, limits, formulas). The text is the message the user saw. |
| `Teams chart widget request rejected (…)` | An HTML Widget call (`htmlwidget/calltool`) was refused: chart expired, cleared, busy or unauthenticated. |
| `Activity chart work or delivery failed (…)` / `Activity background delivery failed (…)` | Unexpected exception, by type. Open the trace for the stack and the failing dependency. |

### Problems that only appear in the client

Some failures leave no trace on the agent side, because the agent sent a
correct message:

- **Copilot shows a card without its image.** Copilot loads images through a
  Microsoft image proxy, and the app's `validDomains` must allow the host it
  uses. Look for `ImageProxyUrlFetched` in the client diagnostics; see the
  [sideload package guide](../m365sideloadmanifest/README.md#retest-copilot-chart-images-with-version-107).
- **The HTML Widget stays blank.** Check that `widget.js` and `widget.css` are
  reachable at `TEAMS_WIDGET_ASSET_BASE_URL` and that the browser console of
  the Teams web client has no CSP error; see the [widget guide](teams-html-widget.md).
- **The answer only appears after switching conversations** in standalone
  Copilot. Compare with Teams and with Copilot inside Teams; the
  [deployment runbook](deployment.md#7-separate-acceptance-checks-and-operational-limits)
  describes the investigation.

When you share captures (HAR, client logs, Application Insights rows), remove
bearer tokens, cookies, signed URLs and message contents first. For support
requests, Foundry asks for the agent version, SDK version, channel and scope,
request time, and the `ConversationId`, `activityId`, `ms-cv` and
`x-agent-session-id` values; see
[native Activity troubleshooting](https://learn.microsoft.com/azure/foundry/agents/how-to/troubleshoot-publish-copilot#resolve-native-activity-issues).
