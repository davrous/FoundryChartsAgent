# Foundry Charts sideload package

This is the **Activity/custom-engine agent** package for Teams and Microsoft 365
Copilot, not the separate declarative-agent/MCP example in
[appPackage](../appPackage/). It references the existing deployed bot; no Teams
tab or extra hosting is added.

Version **1.0.6** updated the description/disclaimer for optional CSV/XLSX
input without changing app/bot identities. `supportsFiles` remains enabled.
This manifest does not deploy the new runtime or enable Graph access.
Teams delivers file attachments to a bot only in **personal chats**; Microsoft
365 Copilot custom engine agent chats don't support file attachments. See the
[file input walkthrough and limits](../README.md#analyze-a-csv-or-excel-file).
Rebuild and reinstall the package only after deploying the file-aware agent
and verifying the actual target bot identity and tenant experience.

**Before March 1, 2027:** Teams will require the bot's own app-only token to
download attachments, and from January 15, 2027 the manifest can declare the
`File.ReadSelected.User` RSC permission under
`authorization.permissions.resourceSpecific`. Add it (and bump the version)
once the schema accepts it. The agent already sends the token; see
[Teams file handling](../README.md#teams-file-authentication-before-march-2027).

The six natural-language starters are in `bots[].commandLists`, scoped to
personal, team, group chat and Copilot. Their descriptions contain the complete
prompts sent to the agent by M365; titles provide the user-facing labels.
The agent processes these prompts without a new command handler. Clients choose how many
starters to display and where to surface them. No unsupported
`conversation_starters` field is added to the custom-engine manifest.

## Icons

Both icons are original chart artwork. The editable SVGs in
[icon-sources](icon-sources/) are design sources only; the package uses PNGs.

| File | Requirements implemented |
|---|---|
| [default-color-icon.png](default-color-icon.png) | Exactly 192 x 192; fully opaque, flat indigo background; square corners; no outer border; centered mark wholly inside 96 x 96 |
| [default-outline-icon.png](default-outline-icon.png) | Exactly 32 x 32; white-only visible pixels with transparency; no added outer padding or colored/opaque background |

The color mark fits both the current 120 x 120 safe area and the more
conservative 96 x 96 balance guidance. Do not round the canvas corners; the host
applies its own mask. Outline antialiasing uses alpha, not gray pixels.
The manifest accent color matches the color icon's background.

Official references:

- [Microsoft 365 / Teams icon requirements](https://learn.microsoft.com/microsoftteams/platform/concepts/design/design-teams-app-icon-store-appbar)
- [Agent color and white/transparent outline requirements](https://learn.microsoft.com/microsoft-365/copilot/extensibility/agents-are-apps#app-icons)
- [App packaging requirements](https://learn.microsoft.com/microsoftteams/platform/concepts/build-and-test/apps-package)
- [Exact v1.29 manifest schema](https://developer.microsoft.com/json-schemas/teams/v1.29/MicrosoftTeams.schema.json)

## Regenerate and package

Run from the repository root after the normal `./chartagent setup`. The
[builder](build_package.py) uses the existing `vl-convert-python` renderer and
Python's standard library; no new image dependencies are needed. It normalizes
the outline's RGB values to pure white without changing alpha coverage, checks
the rendered pixels, and packages only the three required files.

```bash
src/charts_agent/.venv/bin/python -m m365sideloadmanifest.build_package
./chartagent test tests/test_m365_package.py -q
```

On Windows use `src/charts_agent/.venv/Scripts/python.exe -m m365sideloadmanifest.build_package` and
`./chartagent.ps1 test tests/test_m365_package.py -q`.
For editor analysis, select the same service-local Python environment. An
unrelated root `.venv` can produce Pylance `reportMissingImports` for `vl_convert`
even though this builder and its tests run successfully in the service environment.

Upload **`build/foundry-charts.zip`**, not a ZIP of this entire folder. Its root
must contain only the manifest and the two referenced PNGs, with no enclosing
directory, SVG sources, README or macOS metadata. Increment the manifest's app version when distributing an update. Preserve the
Teams app ID, and preserve the bot ID unless the Foundry agent was deleted and
recreated with a new Bot Service registration.

Validate against the exact schema and check the PNG dimensions, color-icon
opacity/safe area and white-only outline pixels after regenerating artwork.
Local schema and image checks do not guarantee Microsoft service-side or tenant
acceptance.

The existing identity, scopes and authentication settings are preserved.
`webApplicationInfo.resource` is still the supplied `api://example.com`;
confirm the actual registered Application ID URI before relying on SSO.
The supplied privacy and terms URLs both point to the publisher's homepage;
use real policy pages before a store submission. Do not invent identity or
policy URLs to make a validator appear successful.

## Retest Copilot chart images with version 1.0.7

Version **1.0.7** keeps the existing Teams app ID and artwork while targeting
the current `charts-agent67160` Bot Service registration with bot ID
`4f198b0b-0d4d-4e30-8d54-0ed11f6cdd9c`. Its live `msaAppId` and Activity
endpoint were verified against `charts-agent` in `proj-dav` (North Central US).
The same bot ID is used in `bots`, `webApplicationInfo` and
`copilotAgents.customEngineAgents`.

The [manifest](manifest.json) lists only the chart artifact host in `validDomains`:

- `msdavrous.blob.core.windows.net`: the private chart artifact host.

Versions 1.0.5 and 1.0.6 also listed `us-prod.asyncgw.teams.microsoft.com`, the
Microsoft image proxy hostname observed in delivered Copilot cards (see the
diagnostic below). Version 1.0.7 intentionally removes it. If image cards stop
rendering in Copilot for your tenant, check `ImageProxyUrlFetched` in the client
diagnostics and add the **exact** proxy hostname it reports, then republish.

Only exact hostnames are included: no wildcard, scheme, path or SAS query.
Keep the artifact hostname aligned with your storage account. Other tenants
or regions may use a different proxy hostname; inspect their delivered card
and diagnostics instead of broadly allowing all Microsoft domains.
This does not make the Blob container public or change SAS permissions or expiry.

Microsoft documents this allowlist requirement for images returned by
[API plugins and declarative agents](https://learn.microsoft.com/microsoft-365/copilot/extensibility/api-plugin-adaptive-cards#add-domains-to-your-app-manifest).
**Diagnostic result (2026-09-20):** version 1.0.4 allowed only the Blob host
and did not fix rendering. A comparison of Teams and Copilot HAR captures
found a successful Teams proxy request, but no corresponding Copilot image
request. Copilot telemetry explicitly reports `ImageProxyUrlFetched` with
`success: false` and **"Image URL is not in the app's valid domains"**.
The delivered card contains the proxy URL, whose hostname was not allowlisted.

**Verified result (2026-09-20):** version **1.0.5** adds that observed proxy
hostname and resolves the reported issue in the tested Copilot environment.
The follow-up HAR identifies package 1.0.5 and records:

- An image-proxy GET returning **200**, `image/png`, **92,585 bytes**, **960 x 540**.
- A successful **204** preflight allowing `https://copilot.cloud.microsoft`.
- `ImageProxyUrlFetched` with `success: "true"` and no domain-rejection events
  of that type in the capture.

The captured PNG is byte-for-byte identical to the previously inspected
heatmap. The developer confirms both visible PNG image cards and native
Adaptive Card charts now work in Copilot. The supplied HAR verifies the
heatmap/image path; native-chart recovery is separately user-confirmed.
No hosted-agent redeployment or change to Blob authentication was needed.

Keep the known-working exact-domain configuration. Wildcard matching and
other regional proxy hosts have not been tested. These results establish
this tenant/client configuration, not universal host or store acceptance.
Use the following steps to reproduce the check for your deployment:

1. Regenerate the package using the commands above, then upload
   [build/foundry-charts.zip](build/foundry-charts.zip) through the same custom
   app upload flow used for the existing agent. Update the existing app when
   offered; its Teams app ID is unchanged.
2. Confirm the installed package is **1.0.7**, then refresh/reopen Copilot.
   A local manifest edit does not update an already installed package.
3. Start a new agent conversation and ask:
   **"Show a heatmap of 2025 revenue by month and region."**
   Heatmaps deliberately use a PNG image rather than a native chart control,
   so this isolates the image path from native-chart compatibility.
4. Check the fresh response in Copilot and Teams. Do not reuse an old chart
   message or SAS URL: old links can have expired.
5. If Copilot still shows no image, check `ImageProxyUrlFetched` in client
   diagnostics and whether the image request is now sent. Verify the installed
   app's resolved `validDomains`, not only the local manifest or version label.
   Record client/build, package version and a screenshot. Do not share raw HARs,
   tokens, cookies or SAS query strings in public issues.

No hosted-agent redeployment, new app registration or MCP gateway deployment
is required for this manifest-only test.
