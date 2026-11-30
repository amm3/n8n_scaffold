import json
from pathlib import Path
from typing import Any


def load_json(path: Path) -> Any:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def dumps_json(obj: Any) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


def dump_json(obj: Any, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dumps_json(obj), encoding="utf-8")


def write_text_file(path: Path, content: str) -> None:
    """Write a sidecar text file verbatim -- no newline added or stripped.

    This has to be a lossless identity transform: n8n parameter strings
    sometimes already end in '\\n' and sometimes don't, and a "normalize to
    exactly one trailing newline" scheme silently eats real content in the
    former case. Editors occasionally warning about a missing EOF newline is
    an acceptable cost; silently corrupting a prompt's trailing whitespace on
    every round-trip is not.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def read_text_file(path: Path) -> str:
    """Inverse of write_text_file: read back exactly what's on disk."""
    return path.read_text(encoding="utf-8")
