# Custom prompts — workspace and call

A custom prompt is extra instruction text handed to the LLM when it analyses a
meeting. There are two places to set one, and they are **not** an override chain:
when both are set, both are applied.

**There is no prompt for a future meeting or a recurring series.** The catalog
still lists `PUT`/`DELETE` on `/v1/calendar/events/{eventId}/custom-prompt` and
`/v1/calendar/series/{seriesMasterId}/custom-prompt`, and they still return
success, but desktop and mobile recordings don't use those prompts. Don't set
one. Offer a prompt on the call after it is recorded, or, if the user wants it
for every recording in the workspace, the workspace prompt.

## The two levels

| Level | Endpoint | Scope |
|---|---|---|
| Workspace | `GET`/`PUT /api/v1/workspaces/{workspaceId}/settings/custom-prompt` | `workspace-settings:read` / `:write` |
| Call (already recorded) | `PUT`/`DELETE /api/usercall/{id}/custom-prompt` | `recordings:write` |

Body for the call prompt: `{"customPrompt": "…"}`, and `DELETE` clears without a
body.

**The workspace one behaves differently in both directions and there is no
`DELETE` on it:**

```
PUT /api/v1/workspaces/{workspaceId}/settings/custom-prompt
Content-Type: text/plain

Summarise in bullet points and flag budget risks.
```

- the body is a **bare string**, not `{"customPrompt": …}`
- to **clear** it, `PUT` an **empty body** — not `""` and not `null`, both of
  which are stored verbatim as the prompt. `DELETE` on this route is a 405
- `GET` returns the prompt as **plain text**, not JSON. The class says
  `@Produces("application/json")` but the method returns a bare `String`, which
  is written verbatim — `"Summarise in bullet points"` comes back as 26 bytes of
  text, not a quoted JSON string. Read `r.text`; `.json()` raises on any prompt
  that isn't itself valid JSON
- three read shapes, none of them a 404: **200 + text** (set), **200 + empty
  body** (set once, then cleared), **204 No Content** (never set — the service
  returns Java `null` and JAX-RS turns that into a 204). The four-character
  token `null` is never on the wire

Sending `{"customPrompt": "…"}` here does not fail. It is accepted and the
literal text `{"customPrompt": "…"}` becomes the workspace prompt, which is then
prepended to every recording's analysis until someone notices. **Read the current
value before writing it** — there is no history, and the previous text is not
recoverable through the API.

## How the levels combine

Nothing overrides anything. A participant's version of the summary, key points,
action items and enhanced notes is generated from their workspace prompt + their
call prompt + their own notes from the desktop app + the note template those
notes were taken with (general, one_on_one, interview, sales, standup). Changing
any of the four — the template included — moves you to a different version on your
next regenerate.
Nothing is aggregated across participants: two attendees with identical inputs
share one generated version, an attendee with none of them gets the default
version, and no attendee's prompt or notes ever shapes — or is visible in —
another attendee's version.

`GET /usercall/{id}` returns the caller's version in `recordings[0].summary`,
`keyPoints`, `actionItems`, `enhancedNotes`, and only the caller's `userNotes`.
`POST /recording/{id}/regenerate-summary` regenerates the caller's version from
their CURRENT inputs and touches nobody else's.

## Finding the call id

Use `GET /api/usercall/all` or `/api/usercall/search` and take
the outer integer `id`. If several calls could be the one the user means (recurring
meetings share a name), list `call.name` and `call.startTime` and ask which one before
writing (see [calls.md](calls.md)). The prompt comes back as `callSpecificCustomPrompt`
on the `UserCallDTO`.

## When each one takes effect

The workspace prompt applies to the next recording processed.

A call prompt is **stored only**. Setting it on a call that has already been
analysed changes nothing by itself — trigger the re-run explicitly:

```
PUT  /api/usercall/{id}/custom-prompt   {"customPrompt": "Summarise as a decision log"}
POST /api/recording/{recordingId}/regenerate-summary   {"saveToDb": true}
```

Prefer `regenerate-summary` (cheap, reuses the transcript) over `/reprocess`
(re-transcribes, slow and expensive) unless the transcript itself is the problem.

## Footguns

- **Wrapping the workspace prompt in an object.** `/settings/custom-prompt` takes a
  bare string; the call endpoint takes `{"customPrompt": …}`. They differ.
- **Expecting a per-call prompt to re-analyse the call.** It does not. Follow it
  with `regenerate-summary`.
- **Assuming another participant's prompt changes what you see.** It does not:
  versions are per instruction set, and a call prompt only ever reaches the
  version of the user who set it.
