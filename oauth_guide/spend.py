"""A hard stop on AI spending, kept on disk so it survives restarts."""

import json
import math
import os
from pathlib import Path

from filelock import FileLock


class SpendLimitReached(RuntimeError):
    pass


class SpendLimit:
    def __init__(self, file: Path | None = None, cap: float | None = None):
        self.file = file or Path(os.getenv("STATE_DIR", ".state")) / "spend.json"
        self.cap = float(os.getenv("SPEND_CAP_USD", "1.25")) if cap is None else cap

        # Several runs may finish together, so they take turns using the file.
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self._one_at_a_time = FileLock(self.file.with_suffix(".lock"))

    def total(self) -> float:
        try:
            with self._one_at_a_time:
                value = float(json.loads(self.file.read_text(encoding="utf-8"))["totalUsd"])
            return value if math.isfinite(value) else self.cap
        except FileNotFoundError:
            return 0.0
        except (ValueError, KeyError, TypeError, OSError):
            return self.cap  # damaged record: stop rather than overspend

    def assert_can_spend(self, reserve: float = 0.01) -> None:
        spent = self.total()
        if spent + reserve > self.cap:
            raise SpendLimitReached(f"AI spending limit reached (${spent:.2f} of ${self.cap:.2f})")

    def record(self, usd: float) -> None:
        with self._one_at_a_time:
            total = self.total() + max(0.0, usd)
            # Write a new file and swap it in, so nobody ever reads a half-written one.
            new = self.file.with_suffix(".new")
            new.write_text(json.dumps({"totalUsd": total}), encoding="utf-8")
            new.replace(self.file)
