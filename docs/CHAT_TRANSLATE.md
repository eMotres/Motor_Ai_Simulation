# A message of the chat in another language

In AeroStator Chat everybody writes in their own language and may read the messages in English, Russian or Chinese. The chat asks AeroStator for the
translation, because the key of the model is here. AeroStator keeps nothing: the chat stores a translation once for all who read in that language, shows it
only to those who may read the message, and counts what it has cost.

## `POST /api/integrations/chat/translate`

Signed as described in [CHAT_PROJECT_FILES.md](CHAT_PROJECT_FILES.md). Without `MOTRES_CHAT_CALLS_SECRET` the route is a 404.

    {"text": "<the message>", "to": "en", "about": "<the message it answers>", "names": ["Vadim", "Opus blue"], "n": "<random, new for every call>"}

| field | |
|---|---|
| `text` | 1 to 16000 characters |
| `to` | `en`, `ru` or `zh` |
| `about` | may be left out; at most 1000 characters. It only helps to understand; the chat sends a text that every reader of the message may read |
| `names` | may be left out; at most 60: people and agents of the chat, as their names are written |

Any other field is refused. The body is at most 128 KB. The answer, `Cache-Control: no-store`:

    {"text": "...", "numbers": true, "model": "claude-haiku-5-5", "usd": 0.00046}

- `numbers` is `false` when the digits of the translation are not those of the message, after a second try too. The chat says so beside the text. A month may
  be named in one language and a number in the other (28 December, 28.12, 12月28日).
- `usd` is what the calls of the model cost by the public price list, both tries together.

| status | code | |
|---|---|---|
| 401 | `bad_signature`, `stale`, `replay` | sign again |
| 413 | `too_large` | |
| 422 | `bad_request`, `too_long` | |
| 429 | `too_many` | six translations are being made, or too many calls; `Retry-After` in seconds |
| 503 | `unavailable` | no key, no answer of the model, or an answer in another language |

`too_long` and `unavailable` have `usd` too when a model was asked. The log has the language, the number of characters, the model and the price, never a text
or a name.

## Models

Claude Haiku 5.5 with thinking (`CHAT_TRANSLATE_MODEL`). When its answer is not in the language or has other digits, Claude Sonnet 5.5 is asked once
(`CHAT_TRANSLATE_SECOND_MODEL`). A model without a price in `chat_translate.PRICES` is not used. The commercial API of Anthropic does not train on what is
sent. The terms are in `chat_translate.GLOSSARY`; their Chinese is that of `web/src/locales/GLOSSARY.md`.

Trial of 2026-12-26 with 20 real messages: Haiku without thinking left up to half of them in Russian, depending on the wording of the instruction, and
turned one statement round. With thinking and the instruction as it is now, all 20 were right in English; in Chinese the check sent 3 to Sonnet.
