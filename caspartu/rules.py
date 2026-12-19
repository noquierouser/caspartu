"""Navigation rules, free of Qt dependencies so they can be tested on their own."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# The parameter avoids the "Opening in the desktop app" screen at startup.
HOME_URL = "https://www.canva.com/?continue_in_browser=true"

_CANVA_HOST = re.compile(r"(?:^|\.)canva\.com$")
_OAUTH_HOSTS = (
    re.compile(r"^accounts\.google\.[a-z.]{2,6}$"),
    re.compile(r"^accounts\.youtube\.com$"),
    re.compile(r"^(?:www\.|m\.)?facebook\.com$"),
    re.compile(r"^appleid\.apple\.com$"),
    re.compile(r"^login\.microsoftonline\.com$"),
    re.compile(r"^(?:login|account)\.live\.com$"),
)
_CANVA_AUTH_PATH = re.compile(r"^/(?:login|signup|oauth|sso)(?:/|$)")
_DESIGN_ID = re.compile(r"^/design/(D[A-Za-z0-9_-]{10})(?:/|$)")
_INTERNAL_SCHEMES = {"about", "blob", "data"}
_EXTERNAL_SCHEMES = {"http", "https", "mailto", "tel"}

# Results of classify_new_window
POPUP = "popup"
TAB = "tab"
EXTERNAL = "external"
BLOCK = "block"
# Additional result of classify_navigation
ALLOW = "allow"


def _split(url: str):
    try:
        return urlsplit(url)
    except ValueError:
        return None


def is_web_scheme(scheme: str) -> bool:
    """Schemes loaded inside the app; anything else is never handed to the system unchecked."""
    return scheme in ("http", "https") or scheme in _INTERNAL_SCHEMES


def is_blank(url: str) -> bool:
    return url in ("", "about:blank", "about:srcdoc")


def is_canva(url: str) -> bool:
    parts = _split(url)
    return bool(parts and parts.scheme == "https" and parts.hostname and _CANVA_HOST.search(parts.hostname.lower()))


def is_oauth_provider(url: str) -> bool:
    parts = _split(url)
    if not parts or parts.scheme != "https" or not parts.hostname:
        return False
    host = parts.hostname.lower()
    return any(pattern.match(host) for pattern in _OAUTH_HOSTS)


def is_canva_auth(url: str) -> bool:
    parts = _split(url)
    return bool(parts and is_canva(url) and _CANVA_AUTH_PATH.match(parts.path))


def design_id(url: str) -> str | None:
    """Design identifier in /design/<id>/... paths, or None if it is not a design."""
    parts = _split(url)
    if not parts or not is_canva(url):
        return None
    match = _DESIGN_ID.match(parts.path)
    return match.group(1) if match else None


_COPY_ACTIONS = ("remix",)


def dedupe_id(url: str) -> str | None:
    """Identifier used to avoid opening the same design twice.

    Like the official app, only the id is compared: a view link to a design that is already
    open focuses its tab. The exception is `/remix`, which creates a new copy from that id.
    """
    found = design_id(url)
    if not found:
        return None
    parts = _split(url)
    last = parts.path.rstrip("/").rsplit("/", 1)[-1].lower()
    return None if last in _COPY_ACTIONS else found


def classify_new_window(url: str, is_dialog: bool) -> str:
    """Decide where a new window requested by the page goes."""
    if is_dialog:
        return POPUP
    if is_blank(url):
        return TAB  # provisional: decided once its first real URL is known
    if is_oauth_provider(url) or is_canva_auth(url):
        return POPUP
    if is_canva(url):
        return TAB
    parts = _split(url)
    if parts and parts.scheme in ("http", "https"):
        return EXTERNAL
    return BLOCK


def classify_navigation(url: str, *, link_click: bool, fresh: bool) -> str:
    """Decide whether a tab may navigate to `url` inside the app.

    `fresh` means the tab has not shown any Canva page yet.
    """
    if is_blank(url) or is_canva(url) or is_oauth_provider(url):
        return ALLOW
    parts = _split(url)
    if not parts:
        return BLOCK
    if parts.scheme in _INTERNAL_SCHEMES:
        return ALLOW
    if parts.scheme in _EXTERNAL_SCHEMES:
        # Redirects and form submissions (payments, SSO) stay inside;
        # only link clicks and newly created tabs go out to the browser.
        return EXTERNAL if (link_click or fresh) else ALLOW
    return BLOCK


def continue_in_browser(url: str) -> str | None:
    """URL that skips the handoff to the desktop app, or None if it does not apply.

    Canva shows "Opening in the desktop app" and tries a canva:// link when the
    account prefers the app. With this parameter it stays in the same window.
    """
    parts = _split(url)
    if not parts or not is_canva(url):
        return None
    query = parse_qsl(parts.query, keep_blank_values=True)
    if any(key == "continue_in_browser" for key, _value in query):
        return None
    query.append(("continue_in_browser", "true"))
    return urlunsplit(parts._replace(query=urlencode(query)))


# Paths that the official Canva app accepts in canva://url/<path> links.
# `*` is any single segment and `**` any remainder of the path.
_DEEPLINK_PATTERNS = tuple(
    tuple(pattern.strip("/").split("/")) if pattern != "/" else ()
    for pattern in (
        "/design", "/design/*", "/design/*/edit", "/design/*/*/edit", "/design/*/remix", "/design/*/*/remix",
        "/design/*/view", "/design/*/*/view", "/design/*/watch", "/design/*/*/watch",
        "/", "/verifyEmail", "/account/**", "/assistant/**", "/brand/**", "/discover/**", "/folder/**",
        "/help/**", "/icons/**", "/login/switch", "/menu/**", "/planner/**", "/photos/**", "/projects/**",
        "/screens/**", "/search/**", "/settings/**", "/teams/**", "/templates/**", "/p/templates/**", "/rewards/**",
    )
)


def _path_allowed(path: str) -> bool:
    if "\\" in path or "%" in path or "//" in path:
        return False
    segments = tuple(segment for segment in path.strip("/").split("/") if segment)
    if any(segment in (".", "..") for segment in segments):
        return False
    for pattern in _DEEPLINK_PATTERNS:
        if pattern and pattern[-1] == "**":
            if segments[: len(pattern) - 1] == pattern[:-1]:
                return True
        elif len(pattern) == len(segments) and all(p in ("*", s) for p, s in zip(pattern, segments)):
            return True
    return False


def resolve_link(link: str | None) -> str | None:
    """Turn a launch argument into a Canva URL that can be opened.

    Accepts `canva://url/<path>` (only the paths the official app supports) and
    canva.com https links. Returns None for everything else.
    """
    if not link:
        return None
    parts = _split(link)
    if not parts:
        return None
    if parts.scheme == "canva":
        if (parts.hostname or "") != "url" or not _path_allowed(parts.path or "/"):
            return None
        return urlunsplit(("https", "www.canva.com", parts.path or "/", parts.query, parts.fragment))
    return link if is_canva(link) else None


def is_provisional_title(title: str) -> bool:
    """Transient titles that appear while a page loads and are better not shown."""
    text = title.strip()
    if not text:
        return True
    lowered = text.lower()
    # A URL shown without its scheme: one unbroken word with a host and a path.
    host = lowered.split("/", 1)[0]
    if " " not in lowered and "/" in lowered and "." in host and len(lowered) > 20:
        return True
    return (
        lowered.startswith(("http://", "https://", "about:", "redirecting"))
        or "canva.com/" in lowered
        or lowered in ("canva.com", "www.canva.com")
    )


def redact(url: str) -> str:
    """URL without query or fragment, safe for the log."""
    parts = _split(url)
    if not parts or parts.scheme not in ("http", "https"):
        return url.split("?", 1)[0].split("#", 1)[0][:80]
    return f"{parts.scheme}://{parts.hostname or ''}{parts.path}"
