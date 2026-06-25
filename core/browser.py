"""core/browser.py — launches YOUR real, visible Chrome window using your existing profile.

Uses Playwright's launch_persistent_context pointed at your actual Chrome user-data
directory, so every login you already have (LinkedIn, Naukri, Indeed) just works —
no credentials are ever read, stored, or typed by this tool.

The browser is always headed (visible) and always slowed down (slow_mo) so every
action you see happening is something you can watch, pause, or take over at any time.
"""
from __future__ import annotations
import logging
import shutil
from pathlib import Path

from playwright.async_api import async_playwright, BrowserContext

from config.loader import resolve_chrome_profile_dir

log = logging.getLogger("copilot")


class ProfileLockedError(RuntimeError):
    """Raised when Chrome is already running and holding a lock on the profile dir."""


class BrowserManager:
    def __init__(self, cfg: dict):
        self._cfg = cfg
        self._pw = None
        self._browser = None
        self._context: BrowserContext | None = None
        self._is_cdp = False

    async def start(self, cdp_url: str | None = None) -> BrowserContext:
        self._pw = await async_playwright().start()
        
        if cdp_url:
            self._is_cdp = True
            try:
                self._browser = await self._pw.chromium.connect_over_cdp(cdp_url)
                if self._browser.contexts:
                    self._context = self._browser.contexts[0]
                else:
                    self._context = await self._browser.new_context(
                        viewport={
                            "width": self._cfg["viewport_width"],
                            "height": self._cfg["viewport_height"],
                        }
                    )
                log.info(f"Browser connected over CDP: {cdp_url}")
                return self._context
            except Exception as e:
                await self._pw.stop()
                self._pw = None
                raise RuntimeError(f"Failed to connect to browser over CDP: {e}")

        self._is_cdp = False
        user_data_dir = resolve_chrome_profile_dir(self._cfg)
        profile_name = self._cfg.get("profile_directory", "Default")
        real_profile_path = user_data_dir / profile_name

        if not user_data_dir.exists():
            raise FileNotFoundError(
                f"Chrome user data directory not found: {user_data_dir}\n"
                "Open chrome://version in your real Chrome and check the "
                "'Profile Path' field, then update config/settings.yaml accordingly."
            )

        if not real_profile_path.exists():
            raise FileNotFoundError(
                f"Chrome profile directory not found: {real_profile_path}\n"
                "Please verify the profile name in settings.yaml."
            )

        # Check lock file in the actual profile directory
        lock_file = real_profile_path / "SingletonLock"
        if lock_file.exists() or lock_file.is_symlink():
            raise ProfileLockedError(
                "Your Chrome profile is currently in use by an open Chrome window.\n"
                "Close ALL Chrome windows first, then re-run this tool — Chrome only "
                "allows one process to use a profile at a time."
            )

        # Create a temporary user data directory for Playwright
        temp_user_data_dir = Path(__file__).parent.parent / ".chrome_temp_user_data"
        temp_user_data_dir.mkdir(parents=True, exist_ok=True)

        temp_default_profile = temp_user_data_dir / "Default"
        if temp_default_profile.exists() or temp_default_profile.is_symlink():
            if temp_default_profile.is_symlink():
                temp_default_profile.unlink()
            else:
                shutil.rmtree(temp_default_profile)

        # Create symlink 'Default' pointing to the real profile directory
        temp_default_profile.symlink_to(real_profile_path)

        # Copy Local State file to temp user data directory to preserve cookie decryption keys (especially on macOS/Windows)
        real_local_state = user_data_dir / "Local State"
        temp_local_state = temp_user_data_dir / "Local State"
        if real_local_state.exists():
            try:
                shutil.copy2(real_local_state, temp_local_state)
            except Exception as e:
                log.warning(f"Could not copy Local State file to temp directory: {e}")

        try:
            self._context = await self._pw.chromium.launch_persistent_context(
                user_data_dir=str(temp_user_data_dir),
                headless=False,                      # always visible — you are present
                channel=self._cfg.get("channel", "chrome"),
                slow_mo=self._cfg.get("slow_mo_ms", 120),
                viewport={
                    "width": self._cfg["viewport_width"],
                    "height": self._cfg["viewport_height"],
                },
                ignore_default_args=["--enable-automation"],
                args=["--disable-blink-features=AutomationControlled"],
            )
        except Exception as e:
            if "existing browser session" in str(e) or "profile is already in use" in str(e):
                await self._pw.stop()
                self._pw = None
                raise ProfileLockedError(
                    "Your Chrome profile is currently in use by an open Chrome window.\n"
                    "Close ALL Chrome windows first, then re-run this tool — Chrome only "
                    "allows one process to use a profile at a time."
                ) from e
            raise e
        log.info(f"Browser launched using {profile_name} (linked to Playwright Default context)")
        return self._context

    async def stop(self):
        # If connected via CDP, do NOT close the browser (keep tabs open)
        if self._is_cdp:
            if self._context:
                # Just close pages we might have opened, but do not close the context/browser
                pass
        else:
            if self._context:
                await self._context.close()
            if self._browser:
                await self._browser.close()
        if self._pw:
            await self._pw.stop()
        log.info("Browser closed")


    @property
    def context(self) -> BrowserContext:
        if not self._context:
            raise RuntimeError("Browser not started — call start() first")
        return self._context
