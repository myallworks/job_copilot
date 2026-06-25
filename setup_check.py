#!/usr/bin/env python3
"""setup_check.py — run this first to verify your machine is ready.

Checks, in order:
1. Python version
2. Required packages installed
3. Playwright Chromium browser installed
4. Chrome profile directory found
5. Ollama running + model pulled
"""
from __future__ import annotations
import sys
import subprocess
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

GREEN = "\033[92m"
RED = "\033[91m"
YELLOW = "\033[93m"
RESET = "\033[0m"


def ok(msg):
    print(f"{GREEN}✓{RESET} {msg}")


def fail(msg):
    print(f"{RED}✗{RESET} {msg}")


def warn(msg):
    print(f"{YELLOW}!{RESET} {msg}")


def check_python():
    v = sys.version_info
    if v >= (3, 10):
        ok(f"Python {v.major}.{v.minor}.{v.micro}")
        return True
    fail(f"Python {v.major}.{v.minor} found — need 3.10+")
    return False


def check_packages():
    required = ["playwright", "yaml", "httpx", "rich", "typer", "tenacity"]
    missing = []
    for pkg in required:
        try:
            __import__(pkg)
        except ImportError:
            missing.append(pkg)
    if missing:
        fail(f"Missing packages: {', '.join(missing)}")
        print(f"  Run: pip install -r requirements.txt")
        return False
    ok("All required Python packages installed")
    return True


def check_playwright_browser():
    try:
        result = subprocess.run(
            [sys.executable, "-m", "playwright", "install", "--dry-run", "chromium"],
            capture_output=True, text=True, timeout=30,
        )
        # playwright doesn't have a clean "is installed" check via CLI,
        # so we try actually launching it briefly instead
    except Exception:
        pass
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            browser.close()
        ok("Playwright Chromium browser is installed")
        return True
    except Exception as e:
        fail("Playwright Chromium browser not installed or failed to launch")
        print(f"  Run: playwright install chromium")
        print(f"  ({e})")
        return False


def check_chrome_profile():
    from config.loader import load_settings, resolve_chrome_profile_dir
    cfg = load_settings()
    path = resolve_chrome_profile_dir(cfg["browser"])
    if path.exists():
        ok(f"Chrome profile found: {path}")
        return True
    fail(f"Chrome profile NOT found at: {path}")
    print("  Open Chrome → go to chrome://version → check 'Profile Path'")
    print("  Then edit config/settings.yaml under 'browser:' to match")
    return False


def check_ollama():
    import asyncio
    from core.ollama_client import OllamaClient
    from config.loader import load_settings

    async def _check():
        cfg = load_settings()
        client = OllamaClient(cfg["ollama"])
        if not await client.is_available():
            fail(f"Ollama not reachable at {cfg['ollama']['base_url']}")
            print("  Run: ollama serve")
            return False
        if not await client.model_is_pulled():
            fail(f"Model '{cfg['ollama']['model']}' not pulled")
            print(f"  Run: ollama pull {cfg['ollama']['model']}")
            return False
        ok(f"Ollama running with model '{cfg['ollama']['model']}' pulled")
        return True

    return asyncio.run(_check())


def main():
    print("JobCopilot — Setup Check\n" + "=" * 40)
    results = [
        check_python(),
        check_packages(),
        check_playwright_browser(),
        check_chrome_profile(),
        check_ollama(),
    ]
    print("=" * 40)
    if all(results):
        print(f"{GREEN}All checks passed! Run: python main.py run{RESET}")
    else:
        print(f"{YELLOW}Fix the items marked ✗ above, then re-run this script.{RESET}")
        sys.exit(1)


if __name__ == "__main__":
    main()
