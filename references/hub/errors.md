# errors.md — Hub error responses

Hub errors use one envelope (the API catalog documents it, and the backend pins it with `HubApiErrorShapeHttpTest`):

```json
{"message": "Recording not found: 42", "errorCode": "NOT_FOUND"}
```

Branch on **`errorCode`** (UPPER_SNAKE), not on the message text, and show `message` to the user. The one exception is a personal-key authentication denial, which comes back flat as `{code, message}` (see [Personal-key denials](#personal-key-denials)). So read `errorCode`, and fall back to `code`. It is simpler than PM's nested `{errorCode, message, details:{field, providedName, validOptions}}`.

Codes you will meet with an API key:

- `403 FORBIDDEN` — the key lacks the scope or the workspace, or the endpoint isn't open to API keys. On Lens, it means the key has no `lens:chat` scope.
- `403 WORKSPACE_OUT_OF_SCOPE` — e.g. setting the default workspace to one the key is not bound to.
- `402 AI_COWORKER_USAGE_EXHAUSTED` — Lens (`POST /api/lens/chat`) when the workspace has no AI Coworker usage left. Not retryable until `total` is above 0: an owner adds usage (a top-up counts as soon as `total` is above 0) or changes the plan (applies at the next reset), or the monthly allowance resets. See [lens-chat.md](lens-chat.md) for the 0-allowance and negative-balance cases.

Bean-validation failures are `400` with `errorCode: "BAD_REQUEST"` and `message: "Constraint Violation"`; the detail is in `violations: [{field, message}]`, where `field` is `method.argument.property` (for example `processConversationalRagChat.request.history`). Read `violations`: the message alone doesn't say what to fix. Example: `POST /api/lens/chat` with more than 20 `history` entries gives `History cannot exceed 20 messages`. The MCP adds each violation to its error message and sets `field` to the last path segment.

## Status code vocabulary

| Status | Meaning | Typical fix |
|---|---|---|
| 400 | Bad request — malformed body, validation failure, missing query param | Read the message; fix the input |
| 401 | API key missing or wrong format (supports `dh_live_` workspace keys, `du_live_` personal keys and `dw_live_` integration keys), or key revoked | Check expiry/revocation; reissue from workspace or account settings as appropriate |
| 402 | `AI_COWORKER_USAGE_EXHAUSTED`: Lens has no AI Coworker usage left | Read `GET /api/v1/lens/credits/by-workspace/{workspaceId}`; retry only once `total` is above 0. An owner top-up restores Lens once it brings `total` above 0; a plan change applies at the next `cycleResetsAt`; with a monthly allowance of 0 the reset alone never helps. For `TRANSCRIPTION_QUOTA_EXCEEDED` see below |
| 403 | Missing scope, another workspace, or an endpoint that isn't open to API keys ("Endpoint is not exposed to API keys"; no scope fixes that one) | See [auth.md](auth.md) — message tells you which |
| 404 | The referenced resource doesn't exist, or the caller can't see it | Check the ID and which kind of ID it is; don't guess another one |
| 409 | Conflict, for example a recording that can't be reprocessed now | Read `errorCode`; see below |
| 429 | Rate limited | Retry with backoff |
| 500 | Server error | Repeat a read (`GET`) as described below; don't repeat a write by yourself, tell the user |
| 504 | Backend timeout (most likely on `/lens/chat` for synthesis-heavy queries) | Lens: retry once; if it persists, break the query into smaller pieces. `reprocess` and `schedule-reprocess`: never repeat them by yourself after any 5xx, see [recordings.md](recordings.md) |

## Error code vocabulary

Specific `errorCode` values beyond the HTTP-level ones above:

| Code | Where it appears | What to do |
|---|---|---|
| `WORKSPACE_OUT_OF_SCOPE` | `PUT /user/settings/default-workspace` from API key with mismatched workspaceId | Use the bound workspace UUID (or null to clear). See `auth.md` |
| `WORKFLOW_IN_PROGRESS` (409) | `POST /recording/{id}/reprocess` or `/schedule-reprocess` | The recording is still being processed. Follow it with `processing-status` and stop as described in [recordings.md](recordings.md#transcribe-a-recording-that-has-no-transcript); `/progress` never reaches 100 if the run fails |
| `RECORDING_TRANSCRIPT_MISSING` (409) | `POST /recording/{id}/reprocess` | There is no transcript, and `reprocess` doesn't make one. **An uploaded or desktop recording can still be transcribed**; for any other recording, don't promise it. Tell the user so, and see [recordings.md](recordings.md#transcribe-a-recording-that-has-no-transcript) before starting it |
| `RECORDING_MEDIA_MISSING` / `RECORDING_MEDIA_EXPIRED` (409); `UNSUPPORTED_CALL_TYPE` (409, `schedule-reprocess` and `regenerate-summary` only) | `POST /recording/{id}/reprocess`, `/schedule-reprocess` or `/regenerate-summary` | From `reprocess`: there is neither a transcript nor a file. From `schedule-reprocess`: the file is gone (a transcript may still exist), or, for `UNSUPPORTED_CALL_TYPE`, there is no uploaded file and Hub can't process this type of call (its summary can't be regenerated either). Either way it **cannot** be transcribed from here. Tell the user and don't retry; if they still have the file, they can upload it as a new recording |
| `TRANSCRIPTION_QUOTA_EXCEEDED` (402) | `POST /recording/{id}/reprocess` or `/schedule-reprocess` on a recording that was never transcribed | The workspace has no transcription minutes left; tell the user, don't retry |

## When the body isn't JSON

Hub's own errors reach API-key callers as JSON. If a body isn't JSON (an invalid or expired key, or an error from the proxy in front of Hub), go by the HTTP status.

## What to do in code

- Parse the response body as JSON.
- If parsing fails, go by the HTTP status and show the raw text.
- Read `errorCode` (or `code` on a personal-key denial) to decide what to do, and `message` to tell the user.
- Log `errorCode`; agents need it to self-correct (e.g. on `WORKSPACE_OUT_OF_SCOPE`, don't retry with another workspace unasked: a workspace key doesn't reach that workspace, so tell the user; with a personal key (`du_live_`), ask the user first, then select it in `X-Dutify-Workspace` if they have access there).
- Don't retry on 400 / 401 / 402 / 403 / 404. Repeat a read (`GET`) once on 429 / 504, and with backoff on other 5xx. Don't repeat a write by yourself after a 5xx or a client timeout, unless its section says it is safe (`POST /videos/complete`, and `POST /lens/chat` once on 504). That includes `POST /recording/{id}/reprocess`, `/schedule-reprocess` and `/regenerate-summary`: they may have run, so read the call or its `processing-status` first (see [recordings.md](recordings.md)).

## Network-layer errors

A `502 Bad Gateway` or `503 Service Unavailable` from Hub's ingress means the backend pod is restarting or hasn't come up yet — retry reads with exponential backoff (initial 1s, max ~30s, give up after a minute). Don't surface these to the user as Hub failures; they're transient infrastructure events. Not for `reprocess`, `schedule-reprocess` or `regenerate-summary`: the work may already have started, so don't repeat them.

A connection timeout (no response within 30s for non-Lens endpoints, 90s for Lens) means the request never reached the backend or the backend hung. Same retry policy, except for `reprocess` and `schedule-reprocess`: the work may still be running, so don't repeat them.

## Common silent-failure modes

These don't error — they return 2xx but with empty/null payloads:

- `GET /v1/workspaces/{id}/settings/custom-prompt` never emits the token `null`. Never set is **204 No Content**; cleared is **200 with an empty body**; set is **200 with the prompt as plain text**. All three mean "nothing went wrong" — see [prompts.md](prompts.md).
- `GET /usercall/search?query=` with no matching results returns `[]`, not 404.
- `GET /usercall/{id}` for a deleted call returns 404, not 200 with `{deleted: true}` — check status, not body.
- The Jira, ClickUp and Airtable `selection` endpoints return `true` when the destination is **stored**. They create no task in that product, so never report it as sent or queued (see [calls.md](calls.md#jira-clickup-and-airtable-only-a-stored-destination)).

### Personal-key denials

Personal-key authentication uses a flat `{code, message}` response. Check the status and code before suggesting a different key.

| Status | Code | Action |
| --- | --- | --- |
| 400 | `WORKSPACE_REQUIRED` | Discover accessible workspaces and send the selected canonical identifier in `X-Dutify-Workspace`. The key format is valid. |
| 401 | authentication failure | Check for a missing, invalid, expired, or revoked key, including a revoked or expired delegating parent. Both the product's workspace-key prefix and `du_live_` are supported. |
| 402 | `PERSONAL_API_KEY_LIMIT_REACHED` | Workspace keys have priority. Ask an administrator to upgrade capacity or disable personal-key access in workspace Security settings; do not switch workspaces to bypass the limit. |
| 403 | `PERSONAL_API_KEYS_DISABLED` / `PERSONAL_API_KEY_ACCESS_DENIED` / `ACCESS_DENIED` | Check workspace opt-out, current membership, product access, selected workspace, and scopes. Retry only after the relevant condition changes. Downstream products may normalize the code to `PERSONAL_API_KEY_ACCESS_DENIED`. |
| 503 | `PERSONAL_API_KEY_AUTHORITY_UNAVAILABLE` | Authorization could not reach its authority. Retry a read with bounded backoff; report a persistent outage. Never substitute cached authorization or repeat a mutation whose outcome is unknown. |
