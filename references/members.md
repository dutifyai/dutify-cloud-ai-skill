# Workspace members + invitations

There's no `(Lite)` tag for member management — these surfaces are non-lite. Most agents won't need them, but anything that provisions team members or onboards users will.

## List / remove / role-change workspace members

```http
GET    /v1/workspaces/{workspaceIdentifier}/users                              # list current members
PUT    /v1/workspaces/{workspaceIdentifier}/users                              # change a user's role
DELETE /v1/workspaces/{workspaceIdentifier}/users?deletionUserUuid=<uuid>      # remove a user from the workspace
POST   /v1/workspaces/{workspaceIdentifier}/users/transfer-ownership           # move owner-flag to another member
POST   /v1/workspaces/{workspaceIdentifier}/users/leave                        # the calling user leaves the workspace
```

The PUT body is `UpdateWorkspaceUserRequest` — typically `{userUuid, workspaceAccessLevelId}`. The DELETE path puts the target user's UUID in a query parameter, not the path. The `/leave` endpoint affects the *caller*, not someone you specify.

> **Not available with an API key.** Dutify refuses API keys on the role change (PUT), removal (DELETE), `transfer-ownership` and `leave` calls above with **403 `ACCESS_DENIED`**. A workspace admin (or, for ownership transfer, the owner; for leaving, the member) does these in the Dutify app while signed in. Listing members (GET) works with a key.

### The GET returns a paginated ENVELOPE, not an array

> ⚠️ **Breaking change (live since 2026-07-25).** `GET /v1/workspaces/{workspaceIdentifier}/users` used to return a bare `WorkspaceUserDTO[]`. It now returns a **paginated envelope**. Code that does `response.map(...)` on it will fail with `.map is not a function` — this shape change white-screened two products on release. The members are under **`users`**:

```json
{
  "users": [ /* WorkspaceUserDTO — uuid, email, full name, workspace access level */ ],
  "totalCount": 158,
  "page": 0,
  "size": 20,
  "totalPages": 8
}
```

Query parameters:

| Param | Notes |
|---|---|
| `page` | **0-based**. `@Min(0)`. |
| `size` | `@Min(1) @Max(100)` — **`size` ≥ 101 fails bean validation with a 400**, it is not clamped. |
| `search` | Optional case-insensitive substring over first name / last name / email. Applied **before** the page cut, so `totalCount` reflects the matching set. |
| `sortColumn` / `sortDirection` | Optional sort. |

> ⚠️ **`size` defaults to 20 when omitted** — this is the sneaky one. Omitting `size` does **not** return the whole roster; you silently get the first 20 members and no error. This has always been the behaviour, independent of the envelope change. **To enumerate every member, page until you've collected `totalCount`** (or pass `size` explicitly, max 100, and keep paging) — never assume one call gave you everyone.

Members whose underlying account no longer resolves are excluded **before** paging, so `totalCount` is an honest count of resolvable members and pages are a consistent size. (Previously they were dropped *after* the page cut, which produced variable-length pages.)

Scope: `users:read`. Role changes and removals aren't available with a key (see above); invitations use `invitations:write` (see below).

## Sending and managing invitations

Workspace owner side (the workspace that's inviting):

```http
GET    /v1/workspaces/{workspaceIdentifier}/invitations                              # list pending invitations
POST   /v1/workspaces/{workspaceIdentifier}/invitations                              # send a new invitation
DELETE /v1/workspaces/{workspaceIdentifier}/invitations/{invitationIdentifier}       # cancel a pending invitation
```

Body for `POST` is `CreateInvitationRequest`:

```json
{
  "email": "alice@example.com",
  "workspaceAccessLevelId": 2
}
```

**Watch out:** the field is `workspaceAccessLevelId`, a numeric `Long` that **differs per workspace**: another workspace's "Member" has a different id. Resolve it with `GET /v1/workspaces/{ws}/access-levels` (scope `metadata:read`) and read the `id` field. Each entry has `id`, `name`, `description`, `accessOrder`, `isDefault` (the role new members get), `isGuest`, `isMandatory` and `permissions`. The roles are Admin, Member, Guest and any custom roles; ownership is a flag on the member, not a role. Don't use `GET /v1/access-levels`: it lists entity levels (VIEW/COMMENT/EDIT/FULL) for resource grants, and their ids usually give `404 ACCESS_LEVEL_NOT_FOUND` here. If one happens to equal a role id in this workspace, the invitation silently gets that unrelated role. In the MCP this lookup is `pm_list_workspace_access_levels`.

**Who can send:** the invitation goes out in the name of the calling member, and you can't grant a level above your own unless you are the workspace owner. Sending (`POST`) therefore needs a key that acts as a member, with scope `invitations:write`: a personal key (`du_live_`) or a `dw_live_` key in member mode (`actorMode: MEMBER`). A `dw_live_` key in workspace-actor mode (`actorMode: WORKSPACE`) gets **403 `ACCESS_DENIED`** on `POST`. Cancelling (`DELETE`) needs scope `invitations:write` and works with a member key or a `dw_live_` key in workspace-actor mode, but only for its own workspace's invitations. A workspace key (`dk_live_`) can neither send nor cancel: both get **403 `ACCESS_DENIED`**. With a member key, the member also needs the `MANAGE_USERS` workspace permission to list, send or cancel invitations. A successful `POST` returns **201 with no body**: to cancel the invitation later, find its `identifier` with the `GET` above (scope `users:read`).

## Accept / decline (invitee side)

The invitee uses a separate resource that's **path-prefixed `/invitations` without `/v1`**:

```http
GET  /invitations                                                    # current user's pending invitations
POST /invitations/{invitationIdentifier}/accept
POST /invitations/{invitationIdentifier}/decline
```

This resource needs JWT auth — it's typically called by the invitee logged into Dutify, not via API key (an API key is bound to a workspace they're not in yet, so the call would 403). Surface invitations to the user and let them act in the UI; the accept/decline is more useful as a programmatic surface inside Dutify itself than via this skill.
