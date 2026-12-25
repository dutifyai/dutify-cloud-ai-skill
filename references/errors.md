# Error handling

The lite endpoints return structured JSON errors so you can self-correct without re-listing every reference table. Two on-the-wire shapes — handle both.

## Two error shapes

**FR (Roadmarq) and Wiki (Codexum)** — flat:

```json
{
  "code": "BAD_REQUEST",
  "message": "status 'in pogress' not found. Valid options: To Do, In Progress, Done",
  "field": "status",
  "provided": "in pogress",
  "validOptions": ["To Do", "In Progress", "Done"]
}
```

**Project Management** — nested under `details`:

```json
{
  "errorCode": "VALIDATION_ERROR",
  "message": "status 'in pogress' not found. Valid options: To Do, In Progress, Done",
  "details": {
    "field": "status",
    "providedName": "in pogress",
    "validOptions": ["To Do", "In Progress", "Done"]
  }
}
```

The PM `errorCode` is a stable enum value, not the HTTP reason phrase. See the table below for the real values — there is no `BAD_REQUEST` / `NOT_FOUND` / `RATE_LIMITED` / `SERVER_ERROR` codes; PM uses domain-specific names.

Normalize them on the way in. A small helper:

```python
def normalize_error(payload, status):
    code = payload.get("code") or payload.get("errorCode") or f"HTTP_{status}"
    details = payload.get("details") or {}
    return {
        "status": status,
        "code": code,
        "message": payload.get("message", "(no message)"),
        "field": payload.get("field") or details.get("field"),
        "provided": payload.get("provided") or details.get("providedName"),
        "validOptions": payload.get("validOptions") or details.get("validOptions"),
    }
```

## Self-correction policy

When `validOptions` is present:

0. If the `message` says the name is **ambiguous** (several names differ only in case), don't choose between them yourself: send the exact name from `lite/context`, or ask the user which one they meant.
1. Look at `provided` vs. `validOptions`. The user (or the LLM that built the payload) typed something close to a real value.
2. Pick the closest match (case-insensitive substring or smallest Levenshtein distance is usually obvious).
3. Retry the call **once** with the corrected value.
4. If the retry also fails, surface the error to the user. Do not loop.

When `validOptions` is absent (network errors, 401s, 500s), don't retry blindly — the problem is structural, not a typo.

## Status code reference

These are the actual `errorCode` enum values PM emits, not HTTP reason phrases. Roadmarq / Wiki use the same conventions but their codes live under the flat `code` field rather than `errorCode`.

| Status | Typical PM `errorCode` | Meaning | What to do |
|---|---|---|---|
| 400 | `VALIDATION_ERROR` | Validation, bad enum, missing required field, bad input shape | Check `details.field` (and `details.validOptions` for a name that didn't match) when present; otherwise the `message` names the problem. On a lite task create (`POST /v1/tasks/lite`), a blank title, neither list nor parent, an unknown list and a blank assignee entry are named there (`title`, `list`, `assignees`), as is a full update (`PUT`) that sends a name-based field without `list` (`list`). That holds when it is the body's only problem; with several, don't rely on `details.field`: fix what the `message` says. Retry once |
| 400 | `OPERATION_NOT_ALLOWED` | Business-logic refusal (e.g. can't delete SYSTEM type, can't move to closed list) | Read `message`; do not blind-retry |
| 401 | `AUTHENTICATION_FAILED` | Bad / missing key, expired token | Stop — ask the user for a valid `dk_live_…` workspace key, `du_live_…` personal key or `dw_live_…` integration key. Don't retry or switch credentials |
| 402 | `QUOTA_EXCEEDED` | Plan limit hit (seats, lists, automations, …) | Surface to user; cannot retry without upgrade |
| 403 | `WORKSPACE_OUT_OF_SCOPE` | The request named a workspace other than the personal-key selection or workspace-key binding | Don't move the operation unasked. Workspace key: it doesn't reach that workspace, so tell the user. Personal key: if the user has access there, select the intended workspace by sending its identifier in `X-Dutify-Workspace`; the path, query or body workspace must agree with it. If you sent a name for the intended workspace, pass its identifier |
| 403 | `ACCESS_DENIED` | Required scope or permission missing, or an endpoint API keys can't use. On Wiki and Feature Requests, also a workspace other than the key's. On lite folder or list create, also no EDIT access to the space, or to the named folder for a list (nothing is created) | Check the key's scopes; for folder or list create, the caller needs EDIT access there (ask a space or folder admin). Don't retry with other credentials |
| 404 | resource-specific (`TASK_NOT_FOUND`, `WORKSPACE_NOT_FOUND`, `TASK_TYPE_NOT_FOUND`, `LIST_NOT_FOUND`, …) | Resource doesn't exist or isn't visible to this key | Verify the identifier; list to confirm |
| 409 | `ALREADY_EXISTS` / `NAME_ALREADY_EXISTS` | Duplicate name, key, or unique constraint hit | User may want to update instead |
| 409 | `CONCURRENT_MODIFICATION` | Someone else changed the resource between your fetch and write | Re-fetch and re-apply |
| 409 | `DUPLICATE_REQUEST` | Idempotency key collision | Drop or change the idempotency key |
| 409 | `ENTITY_IN_USE` | Trying to delete something with dependents (e.g. a custom field with values) | Detach dependents first, or use the reassignment flow |
| 429 | `RATE_LIMIT_EXCEEDED` | Slow down | Exponential backoff; check `Retry-After` if present |
| 5xx | `INTERNAL_ERROR` / `SERVICE_UNAVAILABLE` / `EXTERNAL_SERVICE_TIMEOUT` | Backend or downstream issue | Don't retry more than once or twice; surface to user |

**403 vs 404 on task routes:** some non-lite `/v1/tasks/{taskIdentifier}/…` routes need more than view access: COMMENT, EDIT or FULL. Examples are custom-field votes (COMMENT) and custom-field file uploads (EDIT). If the caller can view the task but has a lower access level than the route needs, the answer is `403 ACCESS_DENIED`. Don't retry; ask for a higher access level on the task. A `404` about the task itself means the task doesn't exist or the caller can't view it. A `404` whose `errorCode` names a nested resource, such as `CUSTOM_FIELD_VALUE_NOT_FOUND`, is about that resource, not the task. This rule doesn't cover the `/v1/tasks/lite/…` routes.

There is **no** `BAD_REQUEST`, `UNAUTHORIZED`, `NOT_FOUND`, `CONFLICT`, `RATE_LIMITED`, `SERVER_ERROR`, or `AMBIGUOUS_WORKSPACE` code in PM. Workspace name collisions don't fail — `LiteWorkspaceContextService` silently picks the first match by `name`. To target a specific workspace deterministically, use the **identifier** in the path (and when a key is bound, the identifier MUST equal the bound one or you get `403 WORKSPACE_OUT_OF_SCOPE` from the API-key scope filter, before any name resolution happens).

## Rate-limit response

When a per-IP / per-key rate ceiling is hit, the call returns:

```http
HTTP/1.1 429 Too Many Requests
Retry-After: 47
Content-Type: application/json

{ "message": "Too many requests. Try again later.", "errorCode": "RATE_LIMIT_EXCEEDED" }
```

`Retry-After` is in seconds. Default ceilings (configurable per deployment via `dutify.rate-limit.*` properties):

| Surface | Default cap |
|---|---|
| API key (per key) | 300 req/min |
| Authenticated JWT (per user) | 600 req/min |
| Public share / public form (per IP) | 30 req/min |
| Login | 10 req/min |
| Register | 5 req/min |
| Password change | 5 req/min |

Specific Roadmarq lite endpoints add their own per-method caps (e.g. `/requests/lite/{id}` DELETE is 30/min via `@RateLimit`) — these stack on top of the global cap.

## Network-level errors

If the request never gets a response — DNS failure, connection refused, timeout — that's not a Dutify error, it's an infrastructure error. Surface it as such; don't pretend the API said something it didn't.

## What to tell the user when something fails

- A typo or bad enum: explain what they typed and what the valid options were. Often you can just retry quietly.
- An auth failure: distinguish an invalid/expired/revoked key (401) from missing selection (400), workspace capacity (402), and policy/access denial (403). A valid `du_live_` prefix is not an authentication error.
- A permission failure: name the resource and the access level required.
- A 5xx: say the backend errored, don't speculate about why.

### Personal-key denials

Personal-key authentication uses a flat `{code, message}` response. Check the status and code before suggesting a different key.

| Status | Code | Action |
| --- | --- | --- |
| 400 | `WORKSPACE_REQUIRED` | Discover accessible workspaces and send the selected canonical identifier in `X-Dutify-Workspace`. The key format is valid. |
| 401 | authentication failure | Check for a missing, invalid, expired, or revoked key, including a revoked or expired delegating parent. Both the product's workspace-key prefix and `du_live_` are supported. |
| 402 | `PERSONAL_API_KEY_LIMIT_REACHED` | Workspace keys have priority. Ask an administrator to upgrade capacity or disable personal-key access in workspace Security settings; do not switch workspaces to bypass the limit. |
| 403 | `PERSONAL_API_KEYS_DISABLED` / `PERSONAL_API_KEY_ACCESS_DENIED` / `ACCESS_DENIED` | Check workspace opt-out, current membership, product access, and scopes. (A wrong selected workspace is `403 WORKSPACE_OUT_OF_SCOPE` on Project Management; Wiki and Feature Requests return `ACCESS_DENIED` for it.) Retry only after the relevant condition changes. Downstream products may normalize the code to `PERSONAL_API_KEY_ACCESS_DENIED`. |
| 503 | `PERSONAL_API_KEY_AUTHORITY_UNAVAILABLE` | Authorization could not reach its authority. Retry a read with bounded backoff; report a persistent outage. Never substitute cached authorization or repeat a mutation whose outcome is unknown. |
