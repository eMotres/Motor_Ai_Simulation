# One sign-in for our applications (OpenID Connect)

AeroStator is the identity provider of the chat, the shop and the ERP. The code is `src/motor_ai_sim/oidc.py`, on top of the
OAuth 2.1 server for AI apps (`oauth.py`, docs/MCP_2026-09-28.md). An application learns who signed in and nothing else: its tokens
open no `/api` route and no MCP tool, and carry no permission. What a person may do in an application is decided there; what the
application may read from AeroStator is a separate server-to-server request.

## Endpoints

Issuer: `https://aerostator.com` (`PUBLIC_BASE_URL`). One issuer for all regions: the switch stays off on every other server.
An account whose home is another region, or which two regions both name as their own, cannot sign on yet: the page says so, and the
second case is written to the log (`error`, with the workspace id of the account).

| endpoint | note |
|---|---|
| `GET /.well-known/openid-configuration` | the OAuth metadata that MCP clients read there; the OpenID Connect fields are added while `OIDC_ENABLED` is on. `scopes_supported` stays the list for AI apps |
| `GET /oauth/jwks` | public signing keys |
| `GET /oauth/authorize` | code + PKCE S256; `prompt` = `none` or `login`; `max_age`; `state`, `nonce` |
| `POST /oauth/token` | `client_secret_basic` or `client_secret_post` |
| `GET /oauth/userinfo` | Bearer access token |
| `POST /oauth/revoke` | RFC 7009 |
| `POST /oauth/logout` | RP-initiated logout, a form the browser sends: `id_token_hint` (required, may be expired), `post_logout_redirect_uri` (exact), `state`. `GET` works too, but leaves the address and the name of the person in the access logs on the way: use `POST` |

Sign-ins in progress are limited: 1000 for everybody, 20 for one address (IPv6: one /64); more answer `temporarily_unavailable`. A
`prompt=none` request is answered at once and does not count.

Scopes: `openid email profile`. The ID token is signed with RS256 and lives 10 minutes.

| claim | meaning |
|---|---|
| `sub` | the permanent random id of the account; not the address, not a hash of it. The key an application stores |
| `email`, `email_verified` | scope `email`. `true` only when the person has shown that the mailbox is theirs: a mailed link, a password reset or Google. An administrator's approval does not count, and an old record without the field gives `false` until the next Google sign-in or password reset. Never link accounts by an address that is not `true` |
| `name` | scope `profile`, when the person gave one |
| `auth_time` | when the person really signed in (password or Google), not the last renewal. A password changed inside a session sets it anew |
| `auth_method` | `password`, `google` or `region_handoff` (arrived signed in from our other region's server); absent when the session does not say |
| `amr` | `["pwd"]` after a password, otherwise absent: Google does not tell how it checked the person |
| `sid` | id of this sign-on (for logging), not the AeroStator session |

There is no second factor, so no claim says there was one.

`max_age` and `prompt=login` are answered only by a password or by a Google credential issued within the last 5 minutes; a Google
credential signs a person in once.

## Applications

`CLIENTS` in `oidc.py`: exact return addresses, reviewed as code. They are not in the table that `/oauth/register` writes, so a
self-registered app cannot take their name or their scopes. There is no consent page: these are our own applications.

| client | refresh token |
|---|---|
| `chat` | no: it keeps its own session and asks for the state of its people (below) |
| `shop` | no |
| `erp` | no |

Such an application asks again with `prompt=none` (answer: a new code, or `login_required`). The server can give out refresh tokens
(`refresh` in `CLIENTS`: rotated at every use, 7 days, at most 30 days from the sign-in); no client uses them now.

## Switches (`/etc/motres/api.env`)

`OIDC_ENABLED`, `OIDC_COOKIE`, `OIDC_CLIENTS=chat,shop,erp`, `OIDC_CLIENT_<NAME>_SECRET_SHA256`. All are off by default, and a client
without its hash is off.

To switch an application on, on the server, inside the API container's environment:

1. `python -m motor_ai_sim.oidc init` makes the signing key if there is none (the first request would do the same).
2. `python -m motor_ai_sim.oidc secret erp <new file>` writes a new secret into a 0600 file and prints only the hash line for `api.env`.
   The file goes into the application's own environment file on its server and is deleted. The secret never goes into a message.
3. Add the client to `OIDC_CLIENTS`, restart the API.

## Signing keys

`oidc_keys.json` beside `users.json`, 0600. It is never replaced when it cannot be read: sign-ons answer 503 until it can.

* `python -m motor_ai_sim.oidc list`
* `python -m motor_ai_sim.oidc rotate`: the new key is published at once and signs after 2 hours; the old one stays published for 31 days.
* `python -m motor_ai_sim.oidc rotate --now`: the old key leaked. It disappears at once; people sign in again.

The key file and the account ids belong in the backup of the account store, and not in the copy that goes to another region's server.

## When access ends

| event | what follows |
|---|---|
| sign-out in AeroStator, or `/oauth/logout` | the session and every sign-on made from it end; an application sees it at its next refresh, `userinfo` or `prompt=none` |
| password change or reset, session revoked by an administrator | the same; the session in which the person changed the password goes on with a new `auth_time` and answers the applications when they ask again |
| "Sign out everywhere" | the same for every session |
| the same with "the account was taken over" (the person's or an administrator's own word) | also its agent keys and connected AI apps; `keys_since` moves (below) |
| account disabled or deleted | the same as a sign-out, for good: enabling the account again gives no old sign-in or key back |
| an administrator set the password | also no sign-on to an application until the person sets a password of their own through the mailed link |
| AeroStator closed the session for idling | the applications go on (the person may be working there); `prompt=none` answers `login_required` |
| the account store cannot be read | 503 `temporarily_unavailable`; nothing is revoked |

So an application must ask at least once a day. The access token lives 15 minutes and is checked against the account at every use.
There is no back-channel logout.

## The state of the people of the chat

`POST /api/integrations/chat/people/status`, server to server, signed as described in `chat_calls.py`. Body: `{"subs": [at most 200],
"n": "<random, used once>"}`, at most 64 KB (else `413`). Without `MOTRES_CHAT_CALLS_SECRET` the route is a 404 and everything else works
as before.

    {"people": {"<sub>": {"state": "active", "sessions_since": 1790000000, "keys_since": null}}}

One entry for every `sub` asked. Times are whole seconds of this server's clock, the one `auth_time` comes from, or `null`.

| field | meaning |
|---|---|
| `state` | `active`; `disabled` (may not sign in now); `deleted`; `moved` (the home of the account is the other region); `unknown` (this `sub` never signed in to the chat, nothing else is said about it) |
| `sessions_since` | sign-ins with an earlier `auth_time` are over: password changed or reset, signed out everywhere, disabled |
| `keys_since` | keys the application gave out before this moment are over too. Moves only when the person or an administrator says that the account was taken over, never by an ordinary password change |

An address that changes keeps its `sub`; an account deleted and registered again is a new one. `503` = no answer now, ask again;
nothing follows from it.

## The cookie

`__Host-es_sso`: HttpOnly, Secure, SameSite=Lax, `Path=/`, no `Domain`: the browser takes it only from this host, so no other
subdomain can set it. It names the AeroStator session and is signed; only `/oauth/authorize` reads it, so it opens nothing in the API. It is set by `GET /api/me` and by the sign-on itself, and cleared at sign-out.
