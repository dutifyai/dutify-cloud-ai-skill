# recordings.md — Recording-level operations

A **Recording** is the underlying media + transcript for a UserCall (see [calls.md](calls.md) for the metadata layer above it). Recording IDs are **integers** (`Long`); they're surfaced as `recordings[].id` on `GET /usercall/{id}` responses.

Two scopes:
- `recordings:read` — progress + signed URLs to download the media
- `recordings:write` — reprocess + regenerate-summary

## Read endpoints

### Processing progress

```
GET /api/recording/{recordingId}/progress
```

Returns a bare integer 0-100. Useful while waiting for a new recording to be analysed. It doesn't show a `reprocess` call (see below). There's no terminal "done" sentinel; 100 means done.

### Signed audio URL

```
GET /api/recording/{recordingId}/audio-url?expiryMinutes=30
```

Returns a JSON-quoted string — the full Azure Blob SAS URL to download the audio (typically MP3 / WAV / M4A depending on source). The URL is valid for `expiryMinutes` minutes (default 30; Hub may cap it). **Don't cache** — request a fresh URL each time you need to download.

```python
url = requests.get(
    f"https://dutify.ai/api/recording/{rid}/audio-url?expiryMinutes=15",
    headers={"X-API-Key": key},
).json()   # bare quoted string — a vendor-blob SAS URL ending in ?sv=…&sig=…

# Then download with no auth (the SAS URL is the auth):
audio = requests.get(url).content
```

### Signed media URL (video + audio)

```
GET /api/recording/{recordingId}/media-url?expiryMinutes=30
```

Same shape as `/audio-url` but returns the FULL recording (video track when present, falls back to audio-only). Use this when the user wants to "see" the call, not just hear it.

### Signed preview URL

```
GET /api/recording/{recordingId}/preview-url?expiryMinutes=30
```

Same shape; returns a thumbnail / short looping clip suitable for embedding as a card preview.

## Write endpoints

### Re-generate summary only

```
POST /api/recording/{recordingId}/regenerate-summary
Content-Type: application/json

{"saveToDb": true}
```

Re-runs summary generation against the **existing transcript** without re-transcribing. Also rewrites the caller's key points, action items and enhanced notes. Body `saveToDb` (default `true`) — when `false`, returns the new summary without persisting it (preview mode, useful for "show me what a fresh summary would look like" UX).

Returns the new summary text wrapped in a `ServiceResult` envelope. Read `data` (the summary) when `success: true`.

### Reprocess: extract the tasks again

```
POST /api/recording/{recordingId}/reprocess
Content-Type: application/json

{}
```

Extracts **the caller's tasks** (`changedTasks`) again from the **existing transcript** and replaces the caller's current ones. It does **not** transcribe again and does **not** change the summary or key points: use `regenerate-summary` for those. Nothing in this reference redoes an existing transcript, so if the transcript is wrong (language, speakers), tell the user that.

- **Confirm first:** the caller's current tasks on this recording are deleted every time and replaced by what the new run finds; if it finds none, they end up with none. Tell the user before calling.
- **It is slow and answers only when finished.** `/progress` doesn't show it: an already processed recording stays at 100.
- **Never repeat it by yourself after any 5xx or a client timeout.** The work may still be running, and a second call starts it again. Read the call again later: new `changedTasks` IDs mean it finished; unchanged IDs prove nothing, so ask the user before starting it again.

Returns the updated `RecordingDTO`. Errors: 409 or 402, see [errors.md](errors.md#error-code-vocabulary).

Some imported recordings never get tasks; for them nothing changes.

### Transcribe a recording that has no transcript

```
POST /api/recording/{recordingId}/schedule-reprocess
Content-Type: application/json

{}
```

For an **uploaded or desktop recording** that `reprocess` refuses with `RECORDING_TRANSCRIPT_MISSING`. No response field tells you reliably how a recording was made, so ask the user if it isn't clear; for any other recording, don't promise a transcript. It queues the transcription, then summary, key points and tasks, and returns 200 with no body: queued, not finished. Follow it with `GET /api/recording/{recordingId}/processing-status` until `processed` is `true` or `mediaState` is `FAILED`, `QUOTA_BLOCKED` or `NO_MEDIA`, and tell the user the result. If it is still running after about 30 minutes, stop polling and say so. If it failed, don't start it again unasked.

- **Only when the user explicitly asks for it**, never as an automatic next step. It uses the workspace's transcription minutes and replaces the task suggestions of **everyone** in the meeting, not only the caller's. Say both before calling.
- **Never repeat it by yourself after any 5xx or a client timeout.** It may have been queued, and a second run uses minutes and replaces everyone's task suggestions again. Read `processing-status` first: `mediaState` `PROCESSING` means it is running, so wait. Otherwise tell the user what you see and ask before starting it again.
- It doesn't redo an existing transcript, so it's no fix for a wrong language or wrong speakers. The key's user must be a participant of the call.

## Patterns

### Get audio for an Acme call

```python
# search_all: see calls.md. Search order is unspecified, so calls[0] is not the newest.
calls, complete = search_all("Acme")
user_asked_for_latest = False  # True only when the user said "the latest Acme call"
if complete and user_asked_for_latest:
    calls = [max(calls, key=lambda c: c["call"]["startTime"])]
if not complete or len(calls) != 1:
    # Incomplete results, or several calls (recurring meetings share a name): show
    # call.name + call.startTime and ask the user which one. Never pick one yourself.
    raise SystemExit(("incomplete search" if not complete else f"{len(calls)} matches",
                      [(c["id"], c["call"]["name"], c["call"]["startTime"]) for c in calls]))
call = calls[0]
recording_id = call["call"]["recordings"][0]["id"]   # integer

audio_url = requests.get(
    f"https://dutify.ai/api/recording/{recording_id}/audio-url",
    headers={"X-API-Key": key},
).json()

with open("acme.mp3", "wb") as f:
    f.write(requests.get(audio_url).content)
```

### Reprocess once, without repeating it

```python
def task_ids(call, recording_id):
    rec = next(r for r in call["call"]["recordings"] if r["id"] == recording_id)
    return {t["id"] for t in rec.get("changedTasks") or []}

before = task_ids(requests.get(f"https://dutify.ai/api/usercall/{call_id}", headers={"X-API-Key": key}).json(), rid)
try:
    r = requests.post(f"https://dutify.ai/api/recording/{rid}/reprocess",
                      headers={"X-API-Key": key}, json={}, timeout=300)
    unsure = r.status_code >= 500
except (requests.Timeout, requests.ConnectionError):
    unsure = True

if unsure:
    # Still running or finished: nothing reports which. Do NOT post again.
    # Later, read the call once more: task IDs that differ from `before` mean it finished.
    print("No answer yet. I'll check the tasks again later instead of starting it twice.")
else:
    r.raise_for_status()
```

## Gotchas

- The `/audio-url` etc. responses are **JSON-encoded strings** (quoted), not raw URLs. `response.json()` gives you the URL; `response.text` gives you `"https://..."` with the surrounding quotes still in.
- A recording ID for a call that's been deleted returns 404 — even if the underlying blob still exists momentarily.
- Don't loop on `reprocess`: every call runs the task extraction again, and nothing reports whether an earlier one is still running.
- The signed URLs are tied to Azure Blob Storage. If they 403 on download, the SAS token already expired — request a fresh URL with a longer `expiryMinutes` (or refetch right before the download).
