# The letter to somebody added to a project of the chat

When a person is added to a project in AeroStator Chat, the chat asks AeroStator to send one letter. AeroStator owns the text: it is fixed,
in English and then the same in Chinese, plain text, with one link, the address of the chat (once in each language). It carries no code
and no token, gives no right and creates no account.

One letter for everybody (2026-12-26): it says to sign in with the AeroStator account or with Google, using the address it went to, and
that somebody without an AeroStator account presses "Sign in with AeroStator", then "Create account", and registers with the same address.
The chat finds the person by that address only when AeroStator or Google has confirmed it.

The calls are signed as described in [CHAT_PROJECT_FILES.md](CHAT_PROJECT_FILES.md). Without `MOTRES_CHAT_CALLS_SECRET` both routes are a
404 and everything else works as before.

## `POST /api/integrations/chat/letters`

    {"letter_id": "<uuid>", "project": "...", "invited_by": "...", "email": "...", "n": "<random, new for every call>"}

| field | |
|---|---|
| `letter_id` | a UUID, one per letter; keep it for a repeat |
| `project`, `invited_by` | 1 to 200 printable characters, no line breaks, no space at either end, nothing a mail program turns into a link (`link_in_name`) |
| `email` | one plain address |

Any other field is refused. The body is at most 8 KB.

The answer is `{"letter_id": "...", "status": "accepted"}`. It is the same whether or not the address has an account here, and also for an
address that gets no mail from us.

A repeat with the same `letter_id` and the same fields (and a new `n`) gets the same answer and sends no second letter, for 90 days. After
`mail_failed` the repeat sends the letter. When the mail server took the letter but its answer was lost, that repeat is a second letter.

| status | code | |
|---|---|---|
| 401 | `bad_signature`, `stale`, `replay` | sign again |
| 409 | `id_reused` | this `letter_id` was used with other fields |
| 413 | `too_large` | |
| 422 | `bad_request`, `link_in_name`, `bad_email` | |
| 429 | `too_many` | 3 letters to one address and 60 in all within 24 hours; `Retry-After` in seconds |
| 502 | `mail_failed` | not sent; ask again with the same `letter_id` |
| 503 | `in_progress`, `unavailable` | the same letter is being sent; or no answer now. Ask again |

## `GET /api/integrations/chat/letters/template?n=<random>`

`{"subject", "text", "url", "fields"}`: the text with `{project}`, `{invited_by}` and `{email}`, so the chat can show it beforehand. The
subject has `{project}` only.

## On the server

- The letter goes out the way every other letter of this server does (`auth_email.deliver`): in a region without a mail server of its own,
  through the other one.
- It is an invitation from one person to another, so mailing topics and unsubscribes do not apply. Agent accounts get no mail. Nor does
  anybody in `mail_do_not_write.txt` beside `users.json`: one address or `@domain` per line, `#` starts a comment. No file: nobody is listed.
- `.chat_letters.json` beside `users.json` holds one row per letter with hashes only. The audit log gets `chat.letter`: the id, the
  project, who invited, the result and the SHA-256 of the address.
