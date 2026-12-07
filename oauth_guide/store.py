"""Where guides are kept: plain JSON files, so anyone can read them.

data/guides   finished guides that come with the project
.state/guides guides made by visitors (on a host, STATE_DIR is a permanent disk)

A saved guide is never overwritten, so a shared link never changes.
"""

import os
import re
from pathlib import Path

from .guide import Guide

LIBRARY = Path(__file__).parent.parent / "data" / "guides"
SAFE_NAME = re.compile(r"^[a-z0-9-]{1,80}$")


def state_dir() -> Path:
    return Path(os.getenv("STATE_DIR", ".state"))


def _file(slug: str) -> Path | None:
    if not SAFE_NAME.match(slug):
        return None
    for folder in (LIBRARY, state_dir() / "guides"):
        if (folder / f"{slug}.json").is_file():
            return folder / f"{slug}.json"
    return None


def load(slug: str) -> Guide | None:
    file = _file(slug)
    return Guide.model_validate_json(file.read_text()) if file else None


def save(guide: Guide, run_id: str) -> Guide:
    if _file(guide.slug):
        guide = guide.model_copy(update={"slug": f"{guide.slug}-{run_id[:6]}"})
    folder = state_dir() / "guides"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{guide.slug}.json").write_text(guide.model_dump_json(indent=2))
    return guide


def _all_in(folder: Path) -> list[Guide]:
    return [Guide.model_validate_json(f.read_text()) for f in folder.glob("*.json")] if folder.is_dir() else []


def library() -> list[Guide]:
    return sorted(_all_in(LIBRARY), key=lambda g: g.app.lower())


def recent(limit: int = 12) -> list[Guide]:
    return sorted(_all_in(state_dir() / "guides"), key=lambda g: g.created_at, reverse=True)[:limit]
