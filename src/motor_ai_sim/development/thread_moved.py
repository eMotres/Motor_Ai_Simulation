"""The cut-over freeze of a project thread (ChatBot stage 4, option A, step 7; owner 2026-12-14 «делай pr2 и 4»).

Opt-in, default off.  Per project: ``project.json`` carries ``thread_moved = {"url", "at"}``, set and cleared by a global admin
(``PUT`` / ``DELETE /api/projects/{id}/thread/moved``).  Global: the environment variable ``MOTRES_THREAD_MOVED_URL`` freezes every
project, a project's own link winning.  While frozen, the thread writers (post, resolve) refuse with «Conversation moved to <url>»
and the project page shows the link instead of the composer; reads stay.  With neither set nothing changes: no key is written,
read or returned."""
from __future__ import annotations

import os
from urllib.parse import urlsplit

KEY = "thread_moved"
ENV = "MOTRES_THREAD_MOVED_URL"
MAX_URL = 2048


def valid_url(value) -> str:
    """The link as stored: an absolute https URL without credentials.  Raises ``ValueError``."""
    url = str(value or "").strip()
    parts = urlsplit(url)
    if (len(url) > MAX_URL or parts.scheme != "https" or not parts.hostname or parts.username or parts.password
            or any(c.isspace() for c in url)):
        raise ValueError("url must be an absolute https link")
    return url


def moved_to(project: dict | None) -> str | None:
    """The link this project's conversation moved to, or None when the thread is not frozen.  A malformed global link still
    freezes (a cut-over must not let a post slip in) but is never shown: ``""``."""
    own = (project or {}).get(KEY)
    if isinstance(own, dict) and own.get("url"):
        return str(own["url"])
    env = os.environ.get(ENV, "").strip()
    if env:
        try:
            return valid_url(env)
        except ValueError:
            return ""
    return None


def refusal(url: str) -> str:
    return "Conversation moved to %s" % url if url else "Conversation moved"
