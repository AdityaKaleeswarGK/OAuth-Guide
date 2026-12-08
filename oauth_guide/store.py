"""Where guides are kept: plain JSON files, so anyone can read them.

data/guides   finished guides that come with the project
.state/guides guides made by visitors (on a host, STATE_DIR is a permanent disk)

A saved guide is never overwritten, so a shared link never changes.
"""

import os
import re
from pathlib import Path

from .guide import Guide, slugify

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
    return Guide.model_validate_json(file.read_text(encoding="utf-8")) if file else None


def save(guide: Guide, run_id: str) -> Guide:
    if _file(guide.slug):
        guide = guide.model_copy(update={"slug": f"{guide.slug}-{run_id[:6]}"})
    folder = state_dir() / "guides"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{guide.slug}.json").write_text(guide.model_dump_json(indent=2), encoding="utf-8")
    return guide


def _all_in(folder: Path) -> list[Guide]:
    return [Guide.model_validate_json(f.read_text(encoding="utf-8")) for f in folder.glob("*.json")] if folder.is_dir() else []


def find(app: str, model: str | None = None, effort: str | None = None) -> Guide | None:
    """A guide we already have for this app, made with this model and effort if they matter."""
    slug = slugify(app)
    newest_first = sorted(_all_in(state_dir() / "guides"), key=lambda g: g.created_at, reverse=True)
    for g in _all_in(LIBRARY) + newest_first:
        if slug in (g.slug, slugify(g.app)) and model in (None, g.model) and effort in (None, g.effort):
            return g
    return None


def everything() -> list[Guide]:
    """One guide for each app: ours if it comes with the project, otherwise the newest."""
    found = sorted(_all_in(state_dir() / "guides"), key=lambda g: g.created_at) + _all_in(LIBRARY)
    return sorted({g.app.lower(): g for g in found}.values(), key=lambda g: g.app.lower())
