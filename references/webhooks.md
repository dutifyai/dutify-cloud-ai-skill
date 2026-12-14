# Webhooks, real-time updates, activity log

Three different ways to find out what happened: **webhooks** push events to your URL, **WebSocket** streams them to an open connection, **activity log** is a queryable read of past events.

## Subscribing to events (webhooks)

The `webhooks` scope lets a key manage webhook subscriptions for its workspace. Tag is **Webhook Resource** in the catalog (non-lite). All endpoints live under `/v1/workspaces/{workspaceIdentifier}/webhooks`:

```http
POST   /v1/workspaces/{ws}/webhooks                                 # create subscription
GET    /v1/workspaces/{ws}/webhooks                                 # list subscriptions
GET    /v1/workspaces/{ws}/webhooks/usage                           # plan-quota usage
GET    /v1/workspaces/{ws}/webhooks/event-types                     # every subscribable event, its product and allowed scope types
GET    /v1/workspaces/{ws}/webhooks/{webhookIdentifier}             # one subscription
PUT    /v1/workspaces/{ws}/webhooks/{webhookIdentifier}             # update url / events / active flag / rotate secret
DELETE /v1/workspaces/{ws}/webhooks/{webhookIdentifier}
POST   /v1/workspaces/{ws}/webhooks/{webhookIdentifier}/test        # fire a synthetic test delivery now
GET    /v1/workspaces/{ws}/webhooks/{webhookIdentifier}/deliveries  # delivery log (?page=&size=)
POST   /v1/workspaces/{ws}/webhooks/{id}/deliveries/{deliveryIdentifier}/replay
```

Subscription body:

```json
{
  "url": "https://yourapp.example.com/dutify-webhook",
  "secret": "<32+ random hex bytes, generated client-side>",  // REQUIRED, non-blank, ≤500 chars
  "name": "task lifecycle into Slack relay",
  "eventTypes": ["task-created", "task-deleted", "task-status-changed", "comment-added"],
  "scopeType": "TASK",            // optional, narrows the events to one entity (see below)
  "scopeEntityIdentifier": "<task identifier>" // required when scopeType is set
}
```

`scopeType` values: `SPACE`, `FOLDER`, `TASK_LIST`, `TASK` (Project Management), `WIKI_SPACE`, `WIKI_PAGE` (wiki), `FEEDBACK_BOARD`, `FEEDBACK_REQUEST`, `FEEDBACK_BUG` (feature requests). Every event type in `eventTypes` must belong to the scope's product. On `PUT`, send `"clearScope": true` to remove a scope. `includeSecurityBugs` (feature requests) can be turned on only by a workspace admin signed in as a person, not with an API key.

`eventTypes` is an array of dash-cased event addresses (matching `EventAddress` enum). There are 130+ events; common ones include `task-created`, `task-deleted`, `task-status-changed`, `task-priority-changed`, `task-assignee-added`, `task-assignee-removed`, `task-due-date-updated`, `task-start-date-updated`, `comment-added`, `comment-updated`, `comment-deleted`, `reaction-added`, `custom-field-value-updated`, `status-created`, `priority-created`, `space-deleted`, `folder-deleted`, `task-list-deleted`, `workspace-user-role-changed`. Get the full list, with each event's product and allowed scope types, from `GET /v1/workspaces/{ws}/webhooks/event-types`.

### The `secret` is your input, not the server's output

`secret` is a **required input** on `POST` — `@NotBlank @Size(max = 500)`. Generate it yourself client-side before the call (e.g. 32+ bytes of crypto-random hex from `crypto.randomBytes(32).toString('hex')` in Node, `secrets.token_hex(32)` in Python). The server stores it and uses it to sign outgoing deliveries' `X-Webhook-Signature-256` header.

`WebhookSubscriptionDTO` (the response on create and on every read) does **not** include `secret` — there's no field for it. So the practical rule is: **keep your own copy at generation time**, because the server will never echo it back.

Rotation: `PUT /v1/workspaces/{ws}/webhooks/{webhookIdentifier}` accepts an optional `secret` field; if you supply a new value, it replaces the stored one. There is no dedicated "regenerate secret" endpoint — rotation is just a PUT with a new client-generated value.

### Validate your setup with a test delivery

`POST /v1/workspaces/{ws}/webhooks/{webhookIdentifier}/test` fires a synthetic delivery to the registered URL immediately, without waiting for a real workspace event. The body is `{"test": true, "message": "This is a test webhook delivery"}` sent as event type `webhook-test`, signed with the same `X-Webhook-Signature-256` HMAC as live deliveries. Use it right after creating a subscription to confirm your endpoint is reachable and your signature-verification code is correct. The response is the resulting delivery record (status, attempt count, timestamps) — also visible in the delivery log.

## Outgoing webhook payload — what your endpoint receives

When a subscribed event fires, your URL receives a `POST` with `Content-Type: application/json` and this envelope:

```json
{
  "version": "1",
  "id": "wd_<delivery-identifier>",
  "type": "task-created",
  "timestamp": "2026-05-08T12:00:00Z",
  "workspaceIdentifier": "<workspace identifier>",
  "data": { "...event-specific payload..." }
}
```

Headers carried alongside:

```
X-Webhook-Signature-256: sha256=<hex>     # HMAC-SHA256(secret, full body); note "sha256=" prefix
X-Webhook-Event:          task-created
X-Webhook-Delivery:       wd_<delivery-identifier>
Content-Type:             application/json
User-Agent:               Dutify-Webhooks/1.0
```

Verify the signature with `HMAC-SHA256(secret, raw-request-body)` and compare against the value **after** stripping the `sha256=` prefix.

**Retries:** failed deliveries are reattempted at +0s / +1min / +5min (3 attempts total). 2xx responses count as success; 4xx and 5xx both count as failures and trigger retry. After all 3 attempts fail, the delivery row stays in the log marked failed, and you can manually `POST .../deliveries/{deliveryId}/replay` to retry.

**Deliveries follow the subscription creator's access.** A subscription created by a member (signed in, or with a key that acts for a named member) only receives events about things that member can view, in every product: Project Management, wiki and feature requests. Events about something they can't see are skipped, not sent redacted. Deletions follow the same rule, judged on the item's visibility just before the delete: deleting a private list, folder, space, task, wiki page, feature request or bug only notifies subscriptions whose creator could see it. A `task-deleted` body's `descendantIdentifiers` lists only the subtasks the creator could view.

## Real-time updates via WebSocket

PM exposes a workspace-scoped real-time channel for live UI updates. Two-step ticket flow (no JWT in the WebSocket URL):

1. `POST /v1/websocket/ticket/{workspaceIdentifier}` (over plain HTTP with `X-API-Key` or JWT) → returns `{"ticket": "<random>"}`. **30-second TTL**, **single-use**.
2. Open WebSocket to `wss://dutify.ai/mp/api/websocket/workspace/{workspaceIdentifier}/{ticket}`. The ticket is consumed on connection.

Lose the ticket / take longer than 30 s? Just request a fresh one. Server pushes JSON messages typed by `WebsocketEventType` (`task_created`, `task_status_changed`, etc. — same event addresses as webhooks but **underscore-cased instead of dash-cased** on this channel). No client-to-server messages are accepted — read-only.

**Frames are filtered per member.** Each connection only learns about things its member can see:
- `task_moved_from_list` and `task_added_to_the_list` carry `listIdentifier: null` when the member can't view that list (e.g. a task moved out of, or into, a private list they have no access to). Treat that null as "not visible to you", not as "no list"; don't try to resolve it.
- `nextToFollowTaskIdentifier` on `task_added_to_the_list` is null in three cases: the task has no neighbour (e.g. it was moved to the end of the list), the neighbour has been deleted, or the member can't view the neighbour. The frame alone can't tell these apart, so on null, place the task by your own ordering (e.g. at the end) or re-fetch the list order.
- `task_deleted` reaches only the members who could view the task before it was deleted, in a single or bulk delete, so a viewer of the list may get no frame for a private task in it. A single delete's frame lists in `descendantIdentifiers` only the subtasks that member could view. Subtasks removed along with a bulk-deleted parent each get their own `task_deleted` (with no title), sent only to members who could view that subtask.

Webhook vs WebSocket choice: webhooks for a server-to-server pipeline (durable, retried), WebSocket for a UI-style "connection that's always open" pattern.

## Activity log read shape

Each entry from the `/v1/activity-log/...` endpoints is an `ActivityLogDTO`:

```json
{
  "id": 12345,
  "activityType": "TASK_STATUS_CHANGED",
  "activityLevel": "TASK",
  "entityIdentifier": "<task identifier>",
  "fullPath": "<workspace id>/<space id>/<list id>/<task id>",
  "userIdentifier": "<uuid>",
  "userName": "Alice Example",
  "entityName": "Fix login bug",
  "description": "Changed status from Open to In Progress",
  "data": "{\"oldStatus\":\"Open\",\"newStatus\":\"In Progress\"}",
  "createdAt": "2026-05-08T12:00:00Z"
}
```

**Watch out:** the `data` field is a **JSON-encoded string**, not a nested object. To use it programmatically you have to `JSON.parse(entry.data)` after receiving the response. The shape inside `data` varies by `activityType` — there's no single schema; consult the catalog or just inspect by activity type.

**Automation-triggered events.** When an automation rule causes a side-effect (e.g. SET_STATUS changes a status), the resulting activity entry has `userIdentifier: null` (no human actor) and the parsed `data` carries `"triggeredByAutomation": true` plus `"automationName": "<rule name>"`. Don't fall back to the task creator as the actor when `userIdentifier` is null — render the automation as the actor instead.

**Feeds are filtered for the caller.** Every activity feed (and `POST /v1/activity-log/workspace/{workspaceIdentifier}/query`) is cut to what the member your key acts for can see. A `dw_live_` integration key whose `actorMode` is `WORKSPACE` (no named member) is not filtered and sees the whole workspace:
- A row whose `data` names a list, folder, task or custom field you can't view is **left out entirely**, not shown with the id blanked. For example, a task moved out of a private list you have no access to has no "moved from list" row for you. Expect a feed to have fewer rows than events happened, and page with the cursor rather than counting rows. Exception: references to items that have since been **deleted** are not checked (except a deleted private list, which stays hidden from everyone but the workspace owner and the member who performed that action), so a row can still name a deleted folder, task, field or public list in `data` and `fullPath`.
- `fullPath` is a `/`-joined chain of identifiers (workspace, space, folders, list, entity). It leaves out folders and lists you can't view, so a path can skip a level. Don't parse it into a fixed depth; use it as a display hint.

Endpoints:

```http
GET /v1/activity-log/workspace/{workspaceIdentifier}/full
GET /v1/activity-log/workspace/{workspaceIdentifier}/own
GET /v1/activity-log/space/{spaceIdentifier}/full
GET /v1/activity-log/space/{spaceIdentifier}/own
GET /v1/activity-log/folder/{folderIdentifier}/full
GET /v1/activity-log/folder/{folderIdentifier}/own
GET /v1/activity-log/list/{listIdentifier}/full
GET /v1/activity-log/list/{listIdentifier}/own
GET /v1/activity-log/task/{taskIdentifier}/full
GET /v1/activity-log/task/{taskIdentifier}/own
GET /v1/activity-log/user/own
POST /v1/activity-log/workspace/{workspaceIdentifier}/query
```

`full` returns activity on that entity and everything beneath it; `own` returns activity on that entity only (not "my actions": use `/v1/activity-log/user/own` for those). The GET feeds are cursor-paginated with `?cursor=` and `?size=` (1-100). The query route takes everything in its JSON body instead: `{"activityTypes": [...], "userIdentifier": "...", "startDate": "...", "endDate": "...", "cursor": "...", "size": 50}`, all optional. Scope: `activity_log:read`.

## Choosing between the three

- **Activity log** — past tense; query when you need history.
- **Webhooks** — push, durable. Use when you have a stable HTTP endpoint and want server-to-server notifications. Includes retries.
- **WebSocket** — push, ephemeral. Use for live UI updates inside a session. No retries — drop and reconnect on close.
