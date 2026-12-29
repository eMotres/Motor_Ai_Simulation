# Project files for the chat

A chat project is a project in AeroStator; its documents and 3-D models stay in AeroStator and the chat shows them. Server to server,
never from a browser. Code: `src/motor_ai_sim/routes/chat_integration.py` (routes), `chat_calls.py` (signature, person).

**AeroStator decides who sees what**, on every call, for the named person and file, by the rules of the project page. A role in the chat
adds nothing. The chat keeps no copy and no cached preview: a right that was taken away must stop working at once.

## Switching on

1. `MOTRES_CHAT_CALLS_SECRET` (32 characters or more) on both servers. Not set: every route is a 404.
2. Admin > Projects > the project > "Files in the chat" (`PUT /api/admin/projects/{id}/chat` with `{"linked": true}`). Default off.
   Off, a closed project and an archived project answer like a project that does not exist. A project that was archived because its
   customer had not opened it for 30 days (`motor_ai_sim.project_auto_archive`) is Active again with the first call for that owner in
   person, before the answer; a call of an agent or for another member does not wake it.

## The call

| header | value |
|---|---|
| `X-Aerostator-Timestamp` | unix seconds, at most 300 s off |
| `X-Aerostator-Signature` | `sha256=` + hex HMAC-SHA256(secret, text) |

    text = "chat>aerostator" "\n" METHOD "\n" path with query, exactly as sent "\n" timestamp "\n" sha256 hex of the body

The body of a GET is empty, its SHA-256 is `e3b0c442…b855`.

| query field | |
|---|---|
| `person` | the `sub` of the person from the single sign-in ([OPENID_CONNECT.md](OPENID_CONNECT.md)), never an e-mail address |
| `agent` | only when an agent asks for that person: its name, 80 characters at most. The answer is then what an agent of this person may see: no internal files |
| `n` | random, 16 to 64 of `A-Z a-z 0-9 _ -`, new for every call, also for a repeat |
| `view` | `glb`, only for the bytes of a model |

Any other or repeated field is refused. A call signed before the AeroStator server started is refused as `stale`: sign it again.

## Routes

### `GET /api/integrations/chat/projects/{id}/files`

`{"project_id", "title", "files": [...]}`, newest first. One file:

| field | |
|---|---|
| `id` | `d-…` a document, `m-…` a model |
| `kind` | `document` or `model` |
| `name`, `folder`, `revision`, `size`, `sha256`, `uploaded_at` | `folder` is null for a model |
| `uploader` | a name, never an address |
| `internal` | true only in the list of our staff; do not show such a row in a room |
| `current` | the revision that counts now: a document that no later revision replaces, the newest model this person sees |
| `superseded` | an old revision of a document |
| `download` | may this person take the file |
| `view` | is there a 3-D view (`view=glb`) |

Files with prices and archived files are not in the list, for anybody.

### `GET /api/integrations/chat/projects/{id}/files/{file_id}`

The bytes as an attachment, `Cache-Control: no-store`. A model: the STEP; with `view=glb` its 3-D view (`model/gltf-binary`), which needs
no NDA. Every answer with bytes is a row in the traced download log (person, file, SHA-256, `via: chat`, the agent's name); when the row
cannot be written the file is not served.

### `POST /api/integrations/chat/projects/activity`

When the last message was written in the room of a project: `{"n": "<random>", "projects": {"<project id>": "<ISO time>" | null}}`, null
for a room without a message, 200 projects at most, signed over the body like every call. Answer `{"ok": true}`. Send it once a day for
every project that has a room, to the EU server (the other one answers 503 `unavailable`). "Files in the chat" does not matter for this
call. Only these times are kept; an unknown id is dropped, and when nothing of a report could be kept the server log says so. A project
with a message in the last 30 days is not archived. When the newest report of all is older than 3 days, the chat is silent and every
reported project stays. A project missing for 3 days from reports that still come has no room any more: like a project that was never
reported, it stays only with "Files in the chat" on.

### `POST /api/integrations/chat/projects/productions`

Which pages of this site stand beside the room of a project for one person: `{"n": "<random>", "person": "<sub>", "project": "<project id>"}`,
signed over the body. `email` instead of `person` while the chat knows only the address Google has confirmed. Answer

    {"project": true, "productions": [{"die": "…", "config": "…"}]}

`project`: this person may open the project page. `productions`: the productions of the motors linked to the project, and those linked by hand,
that this person may open: a member of the production (the factory), an administrator, our staff who are members of the project. The answer
grants nothing, the pages decide again themselves, and it never carries the id or the title of a project. A project that does not exist
answers `{"project": false, "productions": []}`, like one this person has nothing to do with. "Files in the chat" does not matter for this
call.

### `POST /api/integrations/chat/projects/of-production`

Behind the link "Chat" on a production page (`https://chat.aerostator.com/#production=<die>/<config>`): the link names the production only, and
the chat finds the room. `{"n", "person" or "email", "die", "config", "projects": ["<project id>", …]}` with the projects of the rooms this
person is in, 200 at most. Answer `{"project": "<one of them>" | null}`; null when the production belongs to none of them or this person may
not open it. An id that was not sent is never in the answer.

## Refusals

`{"error": "<code>"}`

| status | code | |
|---|---|---|
| 401 | `bad_signature`, `stale`, `replay` | sign again with a new time and a new `n` |
| 403 | `no_person` | no such account, disabled, not confirmed, or its home is another region |
| 403 | `nda_required` | the STEP needs a signed NDA and a verified application; the 3-D view does not |
| 403 | `superseded` | an old revision, closed for this person |
| 404 | `no_project` | not a member, not linked to the chat, closed or archived: one answer for all |
| 404 | `no_file` | |
| 413 | `too_large` | no 3-D view of a file this big |
| 422 | `bad_request` | |
| 429 | `too_many` | |
| 503 | `log_unavailable`, `unavailable` | try later |
| other | `view_failed`, `failed` | |
