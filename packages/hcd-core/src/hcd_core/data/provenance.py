"""Provenance records — SOW §4.1 principle 3 (every number is traceable) and R2."""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field


@dataclass
class Provenance:
    layer: str
    source: str
    url: str
    vintage: str
    licence: str
    positional_accuracy_m: float | None
    n_features: int = 0
    study_area: str = ""
    notes: list[str] = field(default_factory=list)
    fetched_utc: str = field(
        default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    )
    from_cache: bool = False

    def note(self, msg: str) -> None:
        self.notes.append(msg)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> Provenance:
        return cls(**d)
