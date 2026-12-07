"""A hard stop on AI spending, kept on disk so it survives restarts."""

import fcntl
import json
import math
import os
from contextlib import contextmanager
from pathlib import Path


class SpendLimitReached(RuntimeError):
    pass


class SpendLimit:
    def __init__(self, file: Path | None = None, cap: float | None = None):
        self.file = file or Path(os.getenv("STATE_DIR", ".state")) / "spend.json"
        self.cap = float(os.getenv("SPEND_CAP_USD", "1.25")) if cap is None else cap

    @contextmanager
    def _one_at_a_time(self):
        """Several runs may finish together, so they take turns changing the file."""
        self.file.parent.mkdir(parents=True, exist_ok=True)
        with self.file.with_suffix(".lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def total(self) -> float:
        try:
            value = float(json.loads(self.file.read_text())["totalUsd"])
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
        with self._one_at_a_time():
            total = self.total() + max(0.0, usd)
            # Write a new file and swap it in, so nobody ever reads a half-written one.
            new = self.file.with_suffix(".new")
            new.write_text(json.dumps({"totalUsd": total}))
            new.replace(self.file)
