"""core/ollama_client.py — async Ollama API wrapper for local AI scoring/drafting."""
from __future__ import annotations
import logging
import httpx
from tenacity import retry, stop_after_attempt, wait_exponential

log = logging.getLogger("copilot")


class OllamaUnavailableError(RuntimeError):
    pass


class OllamaClient:
    def __init__(self, cfg: dict):
        self._base = cfg["base_url"].rstrip("/")
        self._model = cfg["model"]
        self._timeout = cfg.get("timeout", 120)
        self._temperature = cfg.get("temperature", 0.7)

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
    async def generate(self, prompt: str, system: str = "") -> str:
        payload = {
            "model": self._model,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": self._temperature},
        }
        if system:
            payload["system"] = system

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(f"{self._base}/api/generate", json=payload)
            resp.raise_for_status()
            data = resp.json()
            return data.get("response", "").strip()

    async def is_available(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                r = await client.get(f"{self._base}/api/tags")
                return r.status_code == 200
        except Exception:
            return False

    async def list_models(self) -> list[str]:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(f"{self._base}/api/tags")
            r.raise_for_status()
            return [m["name"] for m in r.json().get("models", [])]

    async def model_is_pulled(self) -> bool:
        models = await self.list_models()
        # Ollama tags often include a ":latest" suffix
        return any(self._model == m or m.startswith(self._model + ":") for m in models)
