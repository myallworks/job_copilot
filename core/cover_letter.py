"""core/cover_letter.py — drafts a cover letter for you to review and edit before sending.

Nothing here is ever submitted automatically. The draft is saved to disk and
displayed for you to copy, tweak, or discard — you decide what (if anything)
gets pasted into an application.
"""
from __future__ import annotations
import logging
import re
from pathlib import Path

from core.ollama_client import OllamaClient

log = logging.getLogger("copilot")

SYSTEM = """You are an expert career coach drafting a cover letter DRAFT for a human
to review and edit before they send it themselves. Write plain text (no markdown),
3 short paragraphs max:
1) why this specific role is a good fit
2) two concrete achievements relevant to the role
3) brief, genuine closing
Avoid generic phrases like "I am writing to express my interest". Be specific."""


class CoverLetterGenerator:
    def __init__(self, client: OllamaClient, profile: dict, output_dir: str):
        self._client = client
        self._profile = profile
        self._out = Path(output_dir)
        self._out.mkdir(parents=True, exist_ok=True)

    def _profile_context(self) -> str:
        p = self._profile
        bullets = [
            f"- {b}"
            for e in p.get("experience", [])
            for b in e.get("bullets", [])
        ]
        skills = (
            p.get("skills", {}).get("languages", [])
            + p.get("skills", {}).get("frameworks", [])
        )
        return (
            f"My name: {p['personal']['full_name']}\n"
            f"Summary: {p.get('summary','')}\n"
            f"Key achievements:\n" + "\n".join(bullets[:6]) + "\n"
            f"Top skills: {', '.join(skills[:10])}\n"
            f"Tone: {p.get('form_answers', {}).get('cover_letter_tone', 'professional')}"
        )

    async def generate(self, job_title: str, company: str, description: str) -> str:
        prompt = (
            f"MY PROFILE:\n{self._profile_context()}\n\n"
            f"JOB:\nTitle: {job_title}\nCompany: {company}\n"
            f"Description (excerpt):\n{(description or '')[:2000]}\n\n"
            "Write the cover letter draft now:"
        )
        letter = await self._client.generate(prompt, system=SYSTEM)

        safe_name = re.sub(r"[^\w\-]", "_", f"{company}_{job_title}")[:80] or "draft"
        path = self._out / f"{safe_name}.txt"
        path.write_text(letter, encoding="utf-8")
        log.info(f"Cover letter draft saved → {path}")
        return letter
