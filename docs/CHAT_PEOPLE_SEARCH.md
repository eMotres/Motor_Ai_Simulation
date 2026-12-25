# Suggestions while a name or an address is typed in the chat

When an administrator adds a person to a project in AeroStator Chat, the chat asks AeroStator for the accounts that fit the letters typed so
far. The accounts stay in AeroStator: there is no list of all people, and the chat keeps neither the letters nor the answers, only the
address the administrator chose.

## `POST /api/integrations/chat/people/search`

Signed as described in [CHAT_PROJECT_FILES.md](CHAT_PROJECT_FILES.md). Without `MOTRES_CHAT_CALLS_SECRET` the route is a 404 and everything
else works as before.

    {"person": "<sub>", "q": "<what was typed>", "n": "<random, new for every call>"}

| field | |
|---|---|
| `person` | the `sub` of the person who types, from the single sign-in ([OPENID_CONNECT.md](OPENID_CONNECT.md)) |
| `email` | instead of `person` while the single sign-in is off: the address the person signed in to the chat with, confirmed by Google |
| `q` | 1 to 64 printable characters, spaces at the ends not counted; one letter is enough |

Exactly one of `person` and `email`; the chat sends `person` as soon as it has one. Any other field is refused. The body is at most 4 KB.
An agent does not ask: the chat sends this call only from the browser session of a person who signed in through Google.

    {"people": [{"name": "Ann Example", "email": "ann@example.com"}]}

- At most 8 people, `Cache-Control: no-store`. `name` is `""` for an account without a name.
- A person fits when the address begins with `q`, or when every word of `q` begins a part of the name, in any order. Capitals and marks
  above letters make no difference (`jose` finds José). In a Chinese name every character may be the beginning.
- First those whose whole name or address begins with `q`, then the others, each by the alphabet.
- Only accounts in order: not disabled, with a confirmed address, at home on this server; never an agent account.
- **AeroStator checks that the one who types is one of its administrators.** For anybody else, also for an unknown or disabled account, the answer is
  the one of a search without a match: `{"people": []}`.

| status | code | |
|---|---|---|
| 401 | `bad_signature`, `stale`, `replay` | sign again |
| 413 | `too_large` | |
| 422 | `bad_request` | |
| 429 | `too_many` | 120 calls a minute for one `person` or `email`; `Retry-After` in seconds |
| 503 | `unavailable` | no answer now, ask again |

The log has the id of the person who asked and the number of people found, never the letters, a name or an address. The chat waits about
200 ms after the last letter and drops an answer that arrives after a newer one.
