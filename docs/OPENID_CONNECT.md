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
| `GET /oauth/logout` | RP-initiated logout: `id_token_hint` (required, may be expired), `post_logout_redirect_uri` (exact), `state` |

Scopes: `openid email profile`. The ID token is signed with RS256 and lives 10 minutes.

| claim | meaning |
|---|---|
| `sub` | the permanent random id of the account; not the address, not a hash of it. The key an application stores |
| `email`, `email_verified` | scope `email`. `true` only when the account record says the address was confirmed; an old record without the field gives `false`. Never link accounts by an address that is not `true` |
| `name` | scope `profile`, when the person gave one |
| `auth_time` | when the person really signed in (password or Google), not the last renewal |
| `auth_method` | `password` or `google` |
| `amr` | `["pwd"]` after a password; absent after Google, which does not tell how it checked the person |
| `sid` | id of this sign-on (for logging), not the AeroStator session |

There is no second factor, so no claim says there was one.

## Applications

`CLIENTS` in `oidc.py`: exact return addresses, reviewed as code. They are not in the table that `/oauth/register` writes, so a
self-registered app cannot take their name or their scopes. There is no consent page: these are our own applications.

| client | refresh token |
|---|---|
| `chat` | yes, rotated at every use, 7 days, at most 30 days from the sign-in |
| `shop` | no |
| `erp` | no |

An application without a refresh token asks again with `prompt=none` (answer: a new code, or `login_required`).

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
| password change or reset, session revoked by an administrator | the same |
| account disabled or deleted | the same |
| AeroStator closed the session for idling | the applications go on (the person may be working there); `prompt=none` answers `login_required` |
| the account store cannot be read | 503 `temporarily_unavailable`; nothing is revoked |

So an application must ask at least once a day. The access token lives 15 minutes and is checked against the account at every use.
There is no back-channel logout.

## The cookie

`__Secure-es_sso`: HttpOnly, Secure, SameSite=Lax, only for `/oauth/authorize`. It names the AeroStator session and is signed; no
other route reads it, so it opens nothing in the API. It is set by `GET /api/me` and by the sign-on itself, and cleared at sign-out.
