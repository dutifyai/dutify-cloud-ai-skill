# integrations.md — Listing connected vendor integrations

```
GET /api/v1/workspaces/{workspaceId}/integrations
```

Scope: `integrations:read`. Returns the list of vendor toolkits the workspace has connected — Slack, Jira, ClickUp, Airtable, Notion, Gmail, Google Calendar, GitHub, Linear, Confluence, Atlassian, etc.

Read-only via API key. Connect / disconnect / OAuth flows are intentionally JWT-only because they require interactive consent screens that don't fit non-interactive callers.

## Response shape

A bare array of `AuthorizedServiceDto` — verified against prod, only two fields per entry:

```json
[
  {"integrationSystem": "JIRA",     "status": "CONNECTED"},
  {"integrationSystem": "CLICKUP",  "status": "CONNECTED"},
  {"integrationSystem": "AIRTABLE", "status": "CONNECTED"},
  {"integrationSystem": "PM",       "status": "ERROR"}
]
```

Field-level rules:

- **`integrationSystem`** — IntegrationSystem enum value. Common: `JIRA`, `CLICKUP`, `AIRTABLE`, `SLACK`, `NOTION`, `GMAIL`, `GCAL`, `GITHUB`, `LINEAR`, `CONFLUENCE`, `ATLASSIAN`, `PM`. Pull the authoritative full list from the catalog (`Workspace Settings` tag → `IntegrationSystem` schema).
- **`status`** — usually `CONNECTED`. Other values (`REVOKED`, `INITIATED`, `ERROR`) appear when the connection is in a bad state.

That's it. **Vendor-specific identifiers (`cloudId`, `selectedListId`, `baseId`, etc.) are NOT exposed via this endpoint** — Hub deliberately doesn't reveal them to API-key callers. The endpoint only tells you which integrations exist and whether they're healthy. A connected Jira, ClickUp or Airtable doesn't mean you can send a call's tasks there: you can't from here, see [calls.md](calls.md#jira-clickup-and-airtable-only-a-stored-destination).

## What this is for

Answering which tools are connected and whether a connection is healthy:

```python
integrations = requests.get(
    f"https://dutify.ai/api/v1/workspaces/{ws}/integrations",
    headers={"X-API-Key": key},
).json()
print([(i["integrationSystem"], i["status"]) for i in integrations])
```

If the user says "send the action items somewhere", don't offer Jira, ClickUp or Airtable as targets because they are connected: say: **"From here, I can't send a call's tasks to Jira, ClickUp or Airtable. Hub creates new tasks from calls in Dutify Cloud."**

## What you can't do via API key

- **Connect a new integration** — needs OAuth consent. Direct the user to Hub UI → Integrations.
- **Disconnect an integration** — `DELETE /v1/workspaces/{id}/integrations/{system}` is JWT-only (`integrations:write` is intentionally not in the API-key scope catalog). User must do it from the UI.
- **Refresh tokens** — handled automatically by Hub's scheduled refresher; nothing to do from your side.
- **Read tokens** — Hub never exposes vendor access tokens via the API. An API key can't create tasks in Jira, ClickUp or Airtable either.

## Common patterns

### Check whether a specific integration is connected

```python
def has_integration(system: str) -> bool:
    integrations = requests.get(
        f"https://dutify.ai/api/v1/workspaces/{ws}/integrations",
        headers={"X-API-Key": key},
    ).json()
    return any(i["integrationSystem"] == system and i["status"] == "CONNECTED" for i in integrations)

if not has_integration("SLACK"):
    print("Slack is not connected to this workspace. You can connect it in the Hub UI.")
```

## Footgun: `integrationSystem` is case-sensitive

The IntegrationSystem enum values are uppercase (`JIRA`, not `jira` or `Jira`). String comparison against the response field is byte-for-byte. If you're matching against user input, normalize with `.upper()` first.
