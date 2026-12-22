# Authentication

For `dw_live_` credentials, read [workspace integration keys](hub/integration-keys.md). The legacy scope/binding guidance below does not enable their issuance or credential-management access.

## Account personal keys

`du_live_…` keys work across Hub and the suite. Create/manage them in account settings. Discover workspaces and select one per request using `X-Dutify-Workspace`; see [personal-keys.md](personal-keys.md). The workspace-binding rules below describe existing `dk_live_…` workspace keys. For personal keys, the same boundary applies to the workspace selected for this request.


## The header

Every data-access call needs `X-API-Key` with a `dk_live_…` workspace key or a `du_live_…` personal key. Workspace-key example:

```
X-API-Key: dk_live_<rest>
```

Workspace keys start with `dk_live_`; personal keys start with `du_live_` — `dk_test_` keys exist in some environments but production is `dk_live_`.

## Workspace keys: one key, one workspace

A `dk_live_…` workspace key is bound to exactly one workspace at provisioning time. Project Management enforces this on every request:

> A request whose path, query or JSON body names a workspace other than the key's bound one (for a personal key, the selected one) gets `403 WORKSPACE_OUT_OF_SCOPE`.

A workspace in the path is checked before the key's scopes. One in the query or body is checked after them, so a key that also lacks the scope gets `403 ACCESS_DENIED` first. Wiki and Feature Requests answer a workspace other than the key's with `403 ACCESS_DENIED`, not `WORKSPACE_OUT_OF_SCOPE`.

Implications:

- You can't operate across multiple workspaces with one key. To act on a different workspace, provision a separate key. Never pass another workspace's identifier with a workspace key (in the path, `?workspace=` or `?workspaceIdentifier=`): tell the user the key does not reach that workspace.
- The filter does a strict identifier equality check **before** name resolution. So passing a workspace **name** in a path slot that takes the bound workspace will 403, even if the name is correct — you must pass the canonical identifier.
- Some path params (e.g. `/v1/workspaces/{wsRef}/lite/context`) accept names *for resolution* but the scope filter still runs first. In practice: just always use the identifier.

## Finding the bound workspace

If the user gives you a key but you don't know which workspace it belongs to, use the self-introspection endpoint — one call, no probing:

```http
GET https://dutify.ai/mp/api/v1/api-keys/current
X-API-Key: dk_live_…
```

Response (200):

```json
{
  "keyIdentifier": "<key identifier>",
  "keyName": "MCP key for Cursor",
  "workspaceIdentifier": "<workspace identifier>",
  "workspaceName": "Acme Corp",
  "scopes": ["tasks:read", "tasks:write", "spaces:read"],
  "createdByUuid": "…"
}
```

This endpoint is **exempt from the scope filter** — even a key with no `workspaces:read` scope can call it, because otherwise scope discovery itself would be impossible. It is the canonical way to answer "what does this key let me do?" in one HTTP call. Refresh permission and scope metadata when needed; keys, scopes, and memberships can change. Never cache a personal-key access decision.

`/v1/api-keys/current` requires API-key authentication. Calling it with a JWT returns `400` — use the `/v1/users/current` family for JWT-context introspection instead.

Avoid the old workaround of listing `/v1/users/current/workspaces` and probing each workspace until one doesn't 403 — `/v1/api-keys/current` replaces it.

## Workspace identifier vs. name

Some endpoints accept either an identifier (slug-like, stable) or a name. The catalog response will tell you in the parameter description. When in doubt, use the identifier.

**Pass workspace identifiers, never names.** With an API key, a name in the workspace slot always fails: the key's scope filter compares the path value byte-for-byte with the key's workspace identifier before any lookup, so it is `403 WORKSPACE_OUT_OF_SCOPE`. Only signed-in (non-key) callers reach the name fallback: `GET /v1/workspaces/{wsRef}/lite/context` falls back to a name lookup, but it takes the **first match in no defined order**, and it searches **all** workspaces, not only yours. A same-named workspace elsewhere can therefore return `403 ACCESS_DENIED` even when you belong to one with that name; no match is `404`. There is no `AMBIGUOUS_WORKSPACE` error. `?workspace=` on lite task, comment and relationship calls accepts an identifier only, so a name there is denied. Get identifiers from workspace discovery and pass those.

## Where keys come from

Generate keys via the PM UI under workspace settings → API keys. The skill should never invent or guess keys. If the user hasn't supplied one, ask.

You can also list / inspect a workspace's keys (and the scopes each carries) via:

```http
GET https://dutify.ai/mp/api/v1/workspaces/{workspaceIdentifier}/api-keys
X-API-Key: dk_live_…
```

(This itself requires a key with `workspaces:read` scope.)

## Scopes — the second 403 cause

The API-key checks cover **two** things on every call: the workspace (the selected personal-key workspace or the workspace-key binding) AND a per-resource scope. On Project Management a wrong workspace is `403 WORKSPACE_OUT_OF_SCOPE` (Wiki and Feature Requests return `ACCESS_DENIED` for it); a missing scope (for example no `tasks:write`) is `403 ACCESS_DENIED`, and the message names the scope required.

Each request is matched to a scope via the URL's most-specific path segment. `GET /v1/tasks/...` needs `tasks:read`; `POST /v1/tasks/lite` needs `tasks:write`; `POST /v1/spaces/lite` needs `spaces:write`; etc. Read methods (`GET`, `HEAD`, `OPTIONS`) check `:read`; everything else (`POST`, `PUT`, `PATCH`, `DELETE`) checks `:write`.

The complete scope vocabulary (from `ApiKeyScope` enum):

| Resource family | `:read` scope | `:write` scope |
|---|---|---|
| Tasks | `tasks:read` | `tasks:write` |
| Spaces | `spaces:read` | `spaces:write` |
| Lists | `lists:read` | `lists:write` |
| Folders | `folders:read` | `folders:write` |
| Custom fields | `custom_fields:read` | `custom_fields:write` |
| Workspaces | `workspaces:read` | `workspaces:write` |
| Webhooks | `webhooks:read` | `webhooks:write` |
| Sprints / sprint-groups | `sprints:read` | `sprints:write` |
| Tags | `tags:read` | `tags:write` |
| Teams | `teams:read` | `teams:write` |
| Time tracking | `time:read` | `time:write` |
| Forms | `forms:read` | `forms:write` |
| Whiteboards | `whiteboards:read` | `whiteboards:write` |
| Filters | `filters:read` | `filters:write` |
| Relationships / relationship-types | `relationships:read` | `relationships:write` |
| Resource views | `views:read` | `views:write` |
| Automations | `automations:read` | `automations:write` |
| Dashboards | `dashboards:read` | `dashboards:write` |
| Notifications | `notifications:read` | `notifications:write` |
| Activity log | `activity_log:read` | (no write) |
| Users | `users:read` | `users:write` (only your own profile, `POST /v1/users/current`; not with a `dw_live_` key) |
| Imports | `imports:read` (import jobs) | `imports:write` |
| Lookup tables (`custom-field-types`, `custom-field-icon-options`, `status-types`, `access-levels`, …) | `metadata:read` | (no write) |
| Wiki pages | `wiki:pages:read` | `wiki:pages:write` |
| Wiki spaces | `wiki:spaces:read` | `wiki:spaces:write` |
| Wiki comments | `wiki:comments:read` | `wiki:comments:write` |
| Wiki attachments | `wiki:attachments:read` | `wiki:attachments:write` |
| Wiki search | `wiki:search:read` | (no write) |
| Wiki dashboard | `wiki:dashboard:read` | (no write) |
| Wiki settings | `wiki:settings:read` | `wiki:settings:write` |
| Wiki export / import | `wiki:export:read` | `wiki:import:write` |
| Wiki cover images | `wiki:covers:read` | (no write) |
| Roadmarq boards | `feedback:boards:read` | `feedback:boards:write` |
| Roadmarq requests | `feedback:requests:read` | `feedback:requests:write` |
| Roadmarq bugs | `feedback:bugs:read` | `feedback:bugs:write` |
| Roadmarq comments | `feedback:comments:read` | `feedback:comments:write` |
| Roadmarq votes | (no read) | `feedback:votes:write` |
| Roadmarq moderation | (no read) | `feedback:moderation:write` |
| Roadmarq settings | `feedback:settings:read` | `feedback:settings:write` |
| Roadmarq notifications | `feedback:notifications:read` | `feedback:notifications:write` |
| Roadmarq attachments | `feedback:attachments:read` | `feedback:attachments:write` |

**Which scope a PM path needs:** Dutify checks the scope of the *last* resource word in the path, `:read` for GET and `:write` otherwise. So a nested route takes its innermost resource's scope, not its parent's:

- `POST /v1/sprints/{id}/tasks/add` and `…/tasks/remove` need `tasks:write`, and `GET /v1/sprints/{id}/tasks` needs `tasks:read`, not `sprints:*`.
- `/v1/tasks/lite/{ref}/relationships` needs `relationships:*`, not `tasks:*`.
- `GET /v1/workspaces/{ws}/users` (members) needs `users:read`, and `GET /v1/workspaces/{ws}/access-levels` needs `metadata:read`.
- `GET /v1/users/settings/notifications/all` needs `notifications:read`, and `PUT /v1/users/settings/notifications/{module}/{channel}` needs `notifications:write`.

Exceptions to that rule:

- **Views:** `/v1/views/…` and `/v1/resource-views/…` need `views:*`, even when `lists`, `spaces` or `folders` comes later in the path. `/v1/folders/{id}/views` keeps `folders:*`.
- **Form submission export:** `POST /v1/forms/{id}/submissions/export` is a download, so it needs `forms:read`.
- **Activity-log query:** `POST /v1/activity-log/workspace/{ws}/query` changes nothing, so it needs `activity_log:read`.
- **Workspace roles:** creating, renaming or deleting a workspace's own access levels (`POST`/`PUT`/`DELETE` under `/v1/workspaces/{ws}/access-levels`) needs `workspaces:write`. Lookup tables have no write scope.
- **`dw_live_` keys and `/v1/users/…`:** a `dw_live_` key can't make any write request under `/v1/users/`, whatever its scopes. That includes profile and notification-setting updates.
- **Invitations:** with a personal key (`du_live_`) or a `dw_live_` key in either mode, sending or cancelling an invitation (`POST`/`DELETE` under `/v1/workspaces/{ws}/invitations`) needs `invitations:write`. A workspace key (`dk_live_`) can do neither. Which of these keys may send is in [members.md](members.md).

A few endpoints are **hard-denied for API keys regardless of scopes** — `/v1/external-connections/*` and `/v1/internal/*` (which is gated by the separate `X-Internal-Token` shared secret). Don't try to call those with an API key; they always 403.

Two account actions are refused for every API key in the same way, whatever its scopes: changing the account password (`/v1/users/current/password`) and transferring workspace ownership (`POST /v1/workspaces/{ws}/users/transfer-ownership`). Both return `403 ACCESS_DENIED` (a personal key with no workspace selected gets `400 WORKSPACE_REQUIRED` first); the user does them in the Dutify app while signed in.

## Common auth failures

| Status | PM code | What it means | Fix |
|---|---|---|---|
| 401 | (often empty body — Quarkus auth layer) or `AUTHENTICATION_FAILED` | Missing, malformed, or revoked key | Check the header, regenerate the key |
| 401 | as above | Key starts with none of `dk_live_`, `du_live_` or `dw_live_` | Wrong environment or typo |
| 403 | `WORKSPACE_OUT_OF_SCOPE` | Project Management: key is valid but the request (path, query or body) names a workspace other than the selected workspace or workspace-key binding | Don't move the operation to another workspace unasked. A workspace key (`dk_live_`) doesn't reach any other workspace: tell the user. A personal key (`du_live_`) can: if the user has access there, select the intended workspace by sending its identifier in `X-Dutify-Workspace` (on the MCP connector, the tool's `workspace` argument); any workspace in the path, query or body must agree with that selection. If the path, query or body held a name for the intended workspace, pass its identifier instead (see `/v1/users/current/workspaces`) |
| 403 | `ACCESS_DENIED` | Key is valid and workspace matches, but the key's scopes don't cover this endpoint, OR the user lacks the required permission level; on Wiki and Feature Requests, also a workspace other than the key's | Check the key's scopes; the user may need higher access (VIEW/EDIT/ADMIN) on that resource |

There is no `UNAUTHORIZED` / `FORBIDDEN` / `AMBIGUOUS_WORKSPACE` enum value in PM. Workspace name ambiguity does not surface as an error — the resolver picks the first match silently. The API-key scope filter compares `pathWorkspace.equals(boundWorkspaceIdentifier)` byte-for-byte before any name resolution, so passing a workspace **name** in the path slot when the key is bound to an **identifier** fails the comparison and 403s — even if the name would have resolved to the right workspace.

## Storing the key

When scripting against the API, read the key from an environment variable (`DUTIFY_API_KEY`) or a secrets store. Never inline it into source files or commit it to git.

### Personal-key denials

Personal-key authentication uses a flat `{code, message}` response. Check the status and code before suggesting a different key.

| Status | Code | Action |
| --- | --- | --- |
| 400 | `WORKSPACE_REQUIRED` | Discover accessible workspaces and send the selected canonical identifier in `X-Dutify-Workspace`. The key format is valid. |
| 401 | authentication failure | Check for a missing, invalid, expired, or revoked key, including a revoked or expired delegating parent. Both the product's workspace-key prefix and `du_live_` are supported. |
| 402 | `PERSONAL_API_KEY_LIMIT_REACHED` | Workspace keys have priority. Ask an administrator to upgrade capacity or disable personal-key access in workspace Security settings; do not switch workspaces to bypass the limit. |
| 403 | `PERSONAL_API_KEYS_DISABLED` / `PERSONAL_API_KEY_ACCESS_DENIED` / `ACCESS_DENIED` | Check workspace opt-out, current membership, product access, and scopes. (A wrong selected workspace is `403 WORKSPACE_OUT_OF_SCOPE` on Project Management; Wiki and Feature Requests return `ACCESS_DENIED` for it.) Retry only after the relevant condition changes. Downstream products may normalize the code to `PERSONAL_API_KEY_ACCESS_DENIED`. |
| 503 | `PERSONAL_API_KEY_AUTHORITY_UNAVAILABLE` | Authorization could not reach its authority. Retry a read with bounded backoff; report a persistent outage. Never substitute cached authorization or repeat a mutation whose outcome is unknown. |
