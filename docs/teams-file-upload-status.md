# Foundry Charts Agent: file upload in Teams, status summary

## Architecture

Foundry Charts Agent is a **Microsoft Foundry hosted agent** written in Python
with Microsoft Agent Framework. Foundry runs the code in a managed container and
provides its identity, scaling and observability.

```text
Custom web chat / MCP Apps --> Web/MCP gateway --+
                                                 |  Responses protocol
Foundry playground / API ------------------------+----------------------+
                                                                        v
Teams / M365 Copilot --> Azure Bot --> Activity protocol -->  Foundry hosted agent
                                                              (model + chart tools)
                                                                        |
                                    synthetic sales data  <-------------+
                                    or an uploaded CSV/XLSX             |
                                                                        v
                                                        Chart rendering (PNG/SVG)
                                                        stored in private Azure Blob
                                                        Storage (read-only SAS links)
```

- **One agent, two protocols.**
  - **Responses** serves the web chat, the MCP gateway and the Foundry playground.
  - **Activity** serves Teams and Microsoft 365 Copilot through an Azure Bot.
- **Tools, not free-form answers.** The model picks a tool and the code computes
  the data and builds the chart deterministically. Two data sources are
  available: a built-in synthetic sales database, or a CSV/XLSX file attached by
  the user.
- **Output adapted to the channel.** Responses callers get image links or an
  interactive SVG. Teams gets a native Adaptive Card chart, or an image when a
  card can't represent the chart.
- **Storage.** Chart images are written to a private Blob container using the
  agent's own managed identity, and shared through short-lived read-only links.

## What we did

1. Re-set up the production agent after it was recreated: storage permissions,
   production settings and the Teams app package with the current bot ID.
2. Added CSV/XLSX file upload: the user attaches a table, and the agent analyses
   it and charts it.
3. Deployed and verified the new version in production.
   - File upload works end to end in the web chat and through the Responses API.
4. Investigated why file upload doesn't work in Teams, adding diagnostic
   logging that records message structure only, never content.

## Current status

| Channel | Charts from synthetic data | Charts from an uploaded file |
|---|---|---|
| Web chat / Responses API | ✅ Works | ✅ Works |
| Teams (personal chat) | ✅ Works | ❌ The file never reaches the agent |

## Teams file upload: what we found

We tested the two ways a Teams message can reach the agent:

- **Foundry's built-in Teams bridge** (agent exposing only Responses): the agent
  receives only the message text, with no file.
- **The agent's own Activity protocol handler:** the incoming message contains
  only a plain HTML copy of the text, with no file attachment, link or file
  reference.

In both cases **Teams doesn't send the file to the agent**. The agent code is
already able to download and read a Teams file attachment once Teams provides
one.

Already ruled out:
- The Teams app manifest declares `supportsFiles: true` and is installed in its
  latest version.
- The tests used the personal chat with the paperclip, with both CSV and XLSX,
  after restarting Teams and switching to the R0 ring.
- WorkIQ or Graph wouldn't help: there's no file reference for them to fetch.

**Main hypothesis (not verified):** the app also declares itself as a Microsoft
365 Copilot custom engine agent on the same bot. Teams may then open the newer
agent chat experience, which may not pass attachments to the bot the way a
classic bot chat does.

## Next steps

1. Test a manifest without the custom engine agent declaration, keeping the
   same app and bot IDs, and check whether Teams then sends the file.
2. If it still fails, raise it with the Teams / Foundry teams. The diagnostic
   logs show exactly what Teams sends.
3. Once settled, remove the diagnostic logging and commit the changes.
