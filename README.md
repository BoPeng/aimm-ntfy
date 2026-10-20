# aimm-ntfy

[ntfy](https://ntfy.sh) notifications for
[AI Marketplace Monitor](https://github.com/BoPeng/ai-marketplace-monitor) (aimm).

aimm searches marketplaces for the items you describe, has an AI rate the listings it finds,
and tells you about the good ones. This plugin publishes those alerts, and the daily digest, to
an ntfy topic: the ntfy app on your phone, or the ntfy web app, shows them.

## Install

```bash
pip install aimm-ntfy
```

## Set up ntfy

1. Install the ntfy app ([Android](https://play.google.com/store/apps/details?id=io.heckel.ntfy),
   [iOS](https://apps.apple.com/app/ntfy/id1625396347)) or open <https://ntfy.sh/app>.
2. Pick a topic name and subscribe to it in the app. On the public server, topics have no
   password: anyone who knows the name can read it, so choose one hard to guess, such as
   `aimm-alice-x7k2q9`.
3. Optional: to keep the topic private, create an ntfy account, reserve the topic, and create
   an access token (web app, **Account › Access tokens**). Put it in an environment variable,
   e.g. `export NTFY_TOKEN=tk_...`. A self-hosted server with access control works the same way.

## Configure

```toml
[notification.ntfy]
type = "ntfy"
# ntfy_server = "https://ntfy.sh"     # the default; or your own server
# ntfy_token = "${NTFY_TOKEN}"        # only for a protected topic

[user]
ntfy_topic = "aimm-alice-x7k2q9"
```

The server and the token are how messages are sent, so they belong in the `[notification.*]`
section (of the base config, if you run several tenants: a tenant file may not set a secret).
The topic says who receives, so it belongs in `[user]`; a section may set its own `ntfy_topic`
to publish to another topic.

| Option | Where | Meaning |
| --- | --- | --- |
| `ntfy_server` | `[notification.*]` | The ntfy server (default `https://ntfy.sh`). |
| `ntfy_token` | `[notification.*]` | An access token, for a topic that needs a login (secret: use `${VAR}`). |
| `ntfy_topic` | `[user]` | The topic: up to 64 letters, digits, `-` and `_`. |
| `message_format` | either | `markdown` (default) or `plain_text`. Set `plain_text` if your ntfy app shows the Markdown marks instead of formatting them. |
| `ntfy_per_listing` | `[notification.*]` | `true` for one notification per listing, with its photo; tapping it opens the listing. |
| `ntfy_actions` | `[notification.*]` | Up to three [action buttons](https://docs.ntfy.sh/publish/#action-buttons) on each listing's notification (turns on `ntfy_per_listing`). |

Every option aimm's channels share works too: `with_description`, `max_retries`,
`retry_delay`, `rate_limit_enabled`, and `digest_at` for a daily digest.

`ntfy_token` is sent only to an `https://` server (or to `localhost`): a token over plain
`http://` would travel unencrypted.

### One notification per listing, with buttons

With `ntfy_per_listing = true`, each listing is a notification of its own: titled with the
listing (with "Price drop:", "Updated:" or "Another look:" when that applies), with its photo
attached, its price and location, the AI's rating, the seller's status and the description
(`with_description` applies), and opening the listing when tapped.

`ntfy_actions` adds buttons to these notifications, written as ntfy actions in TOML tables.
`{url}` (the listing's link), `{id}`, `{title}`, `{price}` and `{location}` in their values are
replaced by the listing's; other braces are kept, so a JSON `body` needs no escaping. `view` and
`http` actions need a `url`, `copy` a `value`. For example, a button that opens the listing and
one that posts it to another topic, for a script of yours to act on:

```toml
[notification.ntfy]
type = "ntfy"
ntfy_actions = [
  { action = "view", label = "Open", url = "{url}" },
  { action = "http", label = "Ask seller", url = "https://ntfy.sh/my-commands", body = '{"cmd": "ask", "url": "{url}"}' },
]
```

## In aimm's configure chat

With [aimm-configure](https://github.com/BoPeng/aimm-configure) installed, the chat suggests a
hard-to-guess topic with `ntfy.suggest_topic`, checks the server, the token and the topic
without publishing anything with `ntfy.check_server`, and `ntfy.send_test` publishes a test
message once you agree.

## What you receive

- One notification for each batch of listings, titled e.g. "Found 2 new bikes from facebook".
  Tapping it opens the first listing, and the first listing's photo is attached. With
  `ntfy_per_listing` (or `ntfy_actions`), one notification for each listing instead.
- ntfy takes at most 4096 bytes a message: a longer one is sent in parts ("(1/2)", "(2/2)"),
  each with as many whole listings as fit.
- The daily digest (with `digest_at = "08:00"`) is aimm's short digest.

If the server refuses a message (a wrong token, a topic you may not write to, an invalid
action, or the server's rate limit), aimm tries it again (`max_retries`), then reports it
failed with the server's error; it never logs the token.
