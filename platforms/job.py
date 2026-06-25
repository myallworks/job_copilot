"""platforms/job.py — shared data structure for a discovered job listing."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Job:
    platform: str
    title: str
    company: str
    url: str
    location: str = ""
    description: str = ""
    extra: dict[str, Any] = field(default_factory=dict)
