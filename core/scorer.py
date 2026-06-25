"""core/scorer.py — scores a job posting against your profile (0-100) using local AI."""
from __future__ import annotations
import json
import logging
import re
from dataclasses import dataclass, field

from core.ollama_client import OllamaClient

log = logging.getLogger("copilot")

SYSTEM = """You are a job-match scoring assistant.
Given a candidate profile and a job posting, respond with ONLY a JSON object,
nothing else, no markdown fences, no commentary:
{"score": <integer 0-100>, "reason": "<one short sentence>", "missing": ["skill1","skill2"]}"""

_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)


@dataclass
class ScoreResult:
    score: int
    reason: str
    missing: list[str] = field(default_factory=list)
    fallback: bool = False


class JobScorer:
    def __init__(self, client: OllamaClient, profile: dict):
        self._client = client
        self._profile = profile

    def _profile_summary(self) -> str:
        p = self._profile
        skills = (
            p.get("skills", {}).get("languages", [])
            + p.get("skills", {}).get("frameworks", [])
            + p.get("skills", {}).get("databases", [])
        )
        exp_titles = [e["title"] for e in p.get("experience", [])]
        return (
            f"Summary: {p.get('summary','')}\n"
            f"Skills: {', '.join(skills)}\n"
            f"Past roles: {', '.join(exp_titles)}\n"
            f"Desired roles: {', '.join(p.get('preferences', {}).get('desired_roles', []))}\n"
            f"Work mode preference: {p.get('preferences', {}).get('work_mode', 'any')}"
        )

    def _extract_json(self, raw: str) -> dict:
        """Best-effort extraction: strips fences, finds the first {...} block."""
        cleaned = raw.strip()
        cleaned = re.sub(r"^```[a-zA-Z]*", "", cleaned).strip()
        cleaned = re.sub(r"```$", "", cleaned).strip()
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            pass
        match = _JSON_BLOCK.search(cleaned)
        if match:
            return json.loads(match.group(0))
        raise ValueError(f"No JSON object found in model output: {raw[:200]!r}")

    async def score(self, job_title: str, company: str, description: str) -> ScoreResult:
        prompt = (
            f"CANDIDATE PROFILE:\n{self._profile_summary()}\n\n"
            f"JOB POSTING:\nTitle: {job_title}\nCompany: {company}\n"
            f"Description:\n{description[:3000] if description else '(no description available)'}"
        )
        try:
            raw = await self._client.generate(prompt, system=SYSTEM)
            data = self._extract_json(raw)
            score = int(data.get("score", 50))
            score = max(0, min(100, score))   # clamp to valid range
            return ScoreResult(
                score=score,
                reason=str(data.get("reason", "")),
                missing=list(data.get("missing", [])) if isinstance(data.get("missing"), list) else [],
            )
        except Exception as e:
            log.warning(f"Scoring failed for '{job_title}' @ {company}: {e}")
            # Fail open with a neutral score rather than crashing the run —
            # the job still gets shown to you, just flagged as unscored.
            return ScoreResult(score=50, reason="AI scoring unavailable for this job", fallback=True)
