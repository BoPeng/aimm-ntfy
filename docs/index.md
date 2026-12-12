# aimm-ntfy

[ntfy](https://ntfy.sh) notifications for
[AI Marketplace Monitor](https://github.com/BoPeng/aimm-core) (aimm).

aimm searches marketplaces for the items you describe, has an AI rate the listings it finds,
and tells you about the good ones. This plugin publishes those alerts, and the daily digest, to
an ntfy topic: the ntfy app on your phone, or the ntfy web app, shows them.

## Install

```bash
pip install aimm-ntfy
```

## What it provides

- [Notification channel](notification.md): get alerts through ntfy: setting up ntfy, the configuration options, and what you receive
