"""Reglas de navegación, sin dependencias de Qt para poder probarlas solas."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# El parámetro evita la pantalla «Abriendo en la app para escritorio» al iniciar.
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

# Resultados de classify_new_window
POPUP = "popup"
TAB = "tab"
EXTERNAL = "external"
BLOCK = "block"
# Resultado adicional de classify_navigation
ALLOW = "allow"


def _split(url: str):
    try:
        return urlsplit(url)
    except ValueError:
        return None


def is_web_scheme(scheme: str) -> bool:
    """Esquemas que se cargan dentro de la app; el resto nunca se entrega al sistema sin revisar."""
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
    """Identificador del diseño en rutas /design/<id>/..., o None si no es un diseño."""
    parts = _split(url)
    if not parts or not is_canva(url):
        return None
    match = _DESIGN_ID.match(parts.path)
    return match.group(1) if match else None


_COPY_ACTIONS = ("remix",)


def dedupe_id(url: str) -> str | None:
    """Identificador para no abrir dos veces el mismo diseño.

    Como la app oficial, se compara solo el id: un enlace de vista de un diseño ya abierto
    enfoca su pestaña. La excepción es `/remix`, que crea una copia nueva a partir de ese id.
    """
    found = design_id(url)
    if not found:
        return None
    parts = _split(url)
    last = parts.path.rstrip("/").rsplit("/", 1)[-1].lower()
    return None if last in _COPY_ACTIONS else found


def classify_new_window(url: str, is_dialog: bool) -> str:
    """Decide dónde va una ventana nueva pedida por la página."""
    if is_dialog:
        return POPUP
    if is_blank(url):
        return TAB  # provisional: se decide al conocer su primera URL real
    if is_oauth_provider(url) or is_canva_auth(url):
        return POPUP
    if is_canva(url):
        return TAB
    parts = _split(url)
    if parts and parts.scheme in ("http", "https"):
        return EXTERNAL
    return BLOCK


def classify_navigation(url: str, *, link_click: bool, fresh: bool) -> str:
    """Decide si una pestaña puede navegar a `url` dentro de la app.

    `fresh` indica que la pestaña aún no ha mostrado ninguna página de Canva.
    """
    if is_blank(url) or is_canva(url) or is_oauth_provider(url):
        return ALLOW
    parts = _split(url)
    if not parts:
        return BLOCK
    if parts.scheme in _INTERNAL_SCHEMES:
        return ALLOW
    if parts.scheme in _EXTERNAL_SCHEMES:
        # Las redirecciones y envíos de formularios (pagos, SSO) siguen dentro;
        # solo los clics en enlaces y las pestañas recién creadas salen al navegador.
        return EXTERNAL if (link_click or fresh) else ALLOW
    return BLOCK


def continue_in_browser(url: str) -> str | None:
    """URL para saltarse el traspaso a la app de escritorio, o None si no aplica.

    Canva muestra «Abriendo en la app para escritorio» e intenta un enlace canva://
    cuando la cuenta prefiere la app. Con este parámetro sigue en la misma ventana.
    """
    parts = _split(url)
    if not parts or not is_canva(url):
        return None
    query = parse_qsl(parts.query, keep_blank_values=True)
    if any(key == "continue_in_browser" for key, _value in query):
        return None
    query.append(("continue_in_browser", "true"))
    return urlunsplit(parts._replace(query=urlencode(query)))


# Rutas que la app oficial de Canva acepta en enlaces canva://url/<ruta>.
# `*` es un segmento cualquiera y `**` cualquier resto de la ruta.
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
    """Convierte un argumento de lanzamiento en una URL de Canva que se pueda abrir.

    Acepta `canva://url/<ruta>` (solo las rutas que admite la app oficial) y enlaces
    https de canva.com. Devuelve None para todo lo demás.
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
    """Títulos de paso que aparecen mientras una página carga y no conviene mostrar."""
    text = title.strip()
    if not text:
        return True
    lowered = text.lower()
    return (
        lowered.startswith(("http://", "https://", "about:", "redirecting"))
        or "canva.com/" in lowered
        or lowered in ("canva.com", "www.canva.com")
    )


def redact(url: str) -> str:
    """URL sin parámetros ni fragmento, apta para el registro."""
    parts = _split(url)
    if not parts or parts.scheme not in ("http", "https"):
        return url.split("?", 1)[0].split("#", 1)[0][:80]
    return f"{parts.scheme}://{parts.hostname or ''}{parts.path}"
