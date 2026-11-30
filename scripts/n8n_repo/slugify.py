import re

_SMART_QUOTES = re.compile(r"['‘’“”]")
_NON_SLUG = re.compile(r"[^a-z0-9_]+")
_DASH_RUN = re.compile(r"-{2,}")


def slugify(text: str) -> str:
    """Deterministic, lossy-but-stable slug: lowercase, spaces/punctuation -> '-',
    underscores preserved (n8n tool node names are often already snake_case)."""
    text = _SMART_QUOTES.sub("", text.strip().lower())
    text = _NON_SLUG.sub("-", text)
    text = _DASH_RUN.sub("-", text).strip("-")
    return text or "unnamed"


def node_stem(name: str, node_id: str) -> str:
    """Filename stem for a node's exploded files: '<slug>__<id8>'."""
    return f"{slugify(name)}__{node_id[:8]}"
