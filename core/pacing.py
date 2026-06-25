"""core/pacing.py — paced pauses so Claude doesn't outrun what a person can read/review.

These are NOT anti-bot-detection measures. JobCopilot never hides automation
or tries to look like manual input to the platform — it operates your real,
visible, logged-in browser window while you watch and click every Apply/Submit
button yourself. These pauses exist purely so search results, descriptions and
scores appear at a pace you can actually read instead of all at once.
"""
from __future__ import annotations
import asyncio
import random
from typing import Tuple


def _rand(rng: Tuple[float, float]) -> float:
    lo, hi = rng
    return round(random.uniform(lo, hi), 2)


class Pacer:
    def __init__(self, cfg: dict):
        self._cfg = cfg

    async def between_actions(self):
        await asyncio.sleep(_rand(self._cfg["between_page_actions"]))

    async def between_jobs(self):
        await asyncio.sleep(_rand(self._cfg["between_jobs_reviewed"]))

    async def scroll_pause(self):
        await asyncio.sleep(_rand(self._cfg["scroll_pause"]))

    async def gentle_scroll(self, page, steps: int = 3):
        """Scroll down gradually so content has time to lazy-load before reading it."""
        for _ in range(steps):
            await page.mouse.wheel(0, random.randint(250, 450))
            await self.scroll_pause()
