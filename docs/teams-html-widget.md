# Interactive HTML Widgets in Teams

The Activity adapter now defaults to **HTML Widgets on Teams**. It reuses the
same SVG chart component as the web chat and MCP App: hover details, category
and series filters, reset, SVG download, and in-place drill-down. It also offers
reload, host-supported full screen, responsive sizing, and host theme updates.
There is no Teams tab, new model, new MCP server, or declarative-agent change.

This ports the transport pattern from
[blenderagent, branch IgniteDemo](https://github.com/davrous/blenderagent/tree/IgniteDemo):
a complete `extendedmarkdown` message containing an `html-widget` JSON fence,
followed by authenticated `htmlwidget/calltool` invokes.
See Microsoft's [Send HTML widgets](https://learn.microsoft.com/microsoftteams/platform/html-widgets/send-html-widgets)
for the preview protocol.

## Select the experience

| Runtime setting | Behavior |
|---|---|
| `TEAMS_CHART_EXPERIENCE=html_widget` | Default, including an unset or empty value. Teams receives interactive HTML Widgets. Microsoft 365 Copilot (Teams channel with the `COPILOT` sub-channel / `productContext`) doesn't render HTML Widgets and always receives Adaptive Cards. |
| `TEAMS_CHART_EXPERIENCE=adaptive_card` | Previous Teams experience: native Adaptive Card charts or PNG fallback cards, with card drill actions. |
| `TEAMS_WIDGET_ASSET_BASE_URL` | Required in widget mode: the public HTTPS directory containing `widget.js` and `widget.css`, typically ending in `/teams-widget/v1`. |

Set these in the agent process environment, or its local `.env`, then restart.
For hosting, both settings are declared in [azure.yaml](../azure.yaml);
set them in the approved production azd environment and follow the
[deployment runbook](deployment.md). Setting local variables alone does not
reconfigure an existing immutable hosted-agent version.

Missing/invalid asset configuration produces an explicit Teams error explaining
how to configure the URL or select Adaptive Cards. There is no silent fallback
that claims the widget is enabled. The adapter does not infer a client's widget
support: use the flag for clients or tenants without this preview.
Non-Teams Activity clients, Responses, web chat and MCP Apps retain their existing
contracts. Uploaded charts support local filtering and SVG download; explore
other file columns with follow-up questions, not fictional-sales drill-down.

## Build and publish the static assets

From the repository root:

```powershell
npm --prefix web run build
```

Publish **only** these public, credential-free files to an approved HTTPS static
host, keeping their names:

- `web/dist/teams-widget/v1/widget.js` (`text/javascript`)
- `web/dist/teams-widget/v1/widget.css` (`text/css`)

The directory URL becomes `TEAMS_WIDGET_ASSET_BASE_URL`. Assets must be reachable
without a login prompt. Use revalidation (`Cache-Control: no-cache,
must-revalidate`) for these stable filenames when replacing a build. Keep the
versioned directory available for messages that already reference it.
Do not expose the demo gateway, web chat, source tree, local fixture server, or
environment files. Hosting these two files does not require making any chart
container public or deploying the MCP gateway.

As in the Blender reference, the HTML bootstrap stays inside the Python service;
the larger Vega renderer is an external, prebuilt JavaScript asset. The payload
allows only the asset origin in `resourceDomains`, with no `connectDomains`,
frames, or base-URI origins. No chart data, model key, file contents, or Blob SAS
is embedded in the HTML or public assets. Chart data and drill results travel
through Teams' tool-call channel; the browser never calls Foundry or Blob.
Consequently this widget needs no new Blob CORS rule or Blob permissions.

If your asset host enforces CORS or cross-origin resource policies, allow the
**exact** Teams renderer origin for your bot, obtained with the
[widget domain tool](https://widgettool.z19.web.core.windows.net/), using the bot
MRI (`28:` followed by the actual bot application ID). Do not copy Blender's
origin or use a wildcard. Add the actual asset hostname to the Activity app's
`validDomains` if required by the target client/tenant; no hostname is invented
or added to the checked-in manifest.

HTML Widgets are currently a Teams **preview**. Verify client availability and
tenant policy with a controlled audience. The Blender reference uses a
`devPreview` app manifest; this implementation preserves the existing package
and identities rather than silently changing its distribution policy.
If the target environment requires a developer-preview package, prepare it
according to the [preview manifest guidance](https://learn.microsoft.com/microsoftteams/platform/developer-preview-features#developer-preview-app-manifest)
and verify tenant acceptance. Do not assume a declarative-agent/MCP package
enables the custom-engine Activity path or that Teams availability implies
standalone Microsoft 365 Copilot availability.

## Runtime and isolation

- The normal summary completes first. Each chart then arrives as a separate,
  complete `extendedmarkdown` message, never a streamed fragment. The same
  rule applies after proactive handoff.
- The widget completes `ui/initialize` / `ui/notifications/initialized`, then
  calls `load_chart`. `drill_chart` passes a validated `ChartRequest` through
  the existing deterministic agent middleware, without a model call.
- Filters operate only on downloaded aggregate rows; drill-down makes a new
  query and updates Activity follow-up history. Reload retrieves the latest
  successful result for that widget; it does not rerun the model.
- Each widget keeps a navigation trail of up to eight previous drill levels.
  **← Back to previous chart** calls `back_chart`, which restores the prior
  level from that trail without a model call or new query. The trail is stored
  with the widget record, so Back still works after **Reload chart** or an
  idle resume. Web chat and MCP Apps keep the trail locally in the renderer.
- The server requires an SDK-authenticated Teams activity and binds a random
  widget ID to tenant, bot and conversation. Teams may relay widget invokes
  through a different regional service URL, so that URL is not part of the
  binding. It does not use
  `activity.from` as proof of the invoking user's identity. Anyone who can
  interact with a chart already shared in that conversation can explore it;
  this is not per-user Entra authorization for a private data backend.
- A bounded in-process cache serves at most 32 widgets per conversation slot.
  Each mock-database widget also records its chart data (without image URLs,
  Adaptive Card or SAS credentials) in Activity conversation state. When
  hosted (`FOUNDRY_HOSTING_ENVIRONMENT` set), the Activity host's default
  `FoundryStorage` persists that state in Foundry, so
  **Reload chart** keeps working after the session idles and resumes in a new
  container. Locally, state stays in memory. `/clear` removes the
  conversation's widget records; older widgets beyond 32 are evicted. Charts
  from uploaded files are not persisted and still expire with the process.
  This sample adds no multi-instance session routing.
- `/clear` invalidates in-flight drill results. Busy, malformed, missing,
  unauthorized and failed requests return explicit tool errors. Already
  displayed/downloaded chart data cannot be revoked retroactively.
- The widget accepts messages only from its parent and pins that parent's
  origin after initialization. The shared Vega renderer disables dynamic
  evaluation and external chart-resource loading.

## Local verification and tenant acceptance

```powershell
.\chartagent.ps1 test tests\test_activity_delivery.py tests\test_protocols.py -q
npm --prefix web test
npm --prefix web run build
npm --prefix web run test:teams-host
```

The last command starts a **loopback-only simulated host** at
`http://127.0.0.1:8193`. It serves the real bootstrap and built assets, uses a
small deterministic chart fixture, simulates host/tool responses, and forbids
network connections and `unsafe-eval` with CSP. It does not contact Foundry,
use credentials, or validate the real Teams/Foundry invoke relay.

Before calling a rollout complete, request a fresh chart in the real target:

1. Check automatic chart loading, readable axes/legend, and hover values.
2. Filter categories and series, reset, and download an SVG.
3. Drill Europe into countries and follow up in chat about that selection.
4. Test supported full screen, narrow layouts, theme changes, and reload, in
   Teams desktop or web and in Teams mobile.
5. Test `/clear` and verify the old widget reports that it is unavailable.
6. Set `TEAMS_CHART_EXPERIENCE=adaptive_card`, restart/redeploy as appropriate,
   and confirm native cards, image fallbacks and card drill actions still work.

These are separate from local tests, static-asset publication, agent deployment,
app installation and Microsoft 365 Copilot tenant acceptance. None is implied
by successful compilation or a simulated-host browser check.
