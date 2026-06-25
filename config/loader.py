"""config/loader.py — loads settings.yaml and profile yaml, resolves OS-specific paths."""
from __future__ import annotations
import os
import platform
import re
import yaml
from pathlib import Path

_ROOT = Path(__file__).parent.parent


def load_settings(path: str | Path | None = None) -> dict:
    path = Path(path) if path else (_ROOT / "config" / "settings.yaml")
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_profile(path: str | Path | None = None) -> dict:
    path = Path(path) if path else (_ROOT / "profiles" / "my_profile.yaml")
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _expand_windows_vars(raw: str) -> str:
    """Expand %VAR% style Windows env vars regardless of host OS.

    os.path.expandvars only understands %VAR% syntax when actually running
    on Windows (it uses $VAR on POSIX) — so we handle %VAR% manually to make
    this resolve correctly when run on Windows itself.
    """
    def _replace(match: re.Match) -> str:
        var_name = match.group(1)
        return os.environ.get(var_name, match.group(0))
    return re.sub(r"%([^%]+)%", _replace, raw)


def resolve_chrome_profile_dir(browser_cfg: dict) -> Path:
    """Pick the right Chrome user-data-dir for the current OS, expanding env vars/~."""
    system = platform.system()  # 'Darwin', 'Windows', 'Linux'
    if system == "Darwin":
        raw = browser_cfg["user_data_dir_mac"]
    elif system == "Windows":
        raw = browser_cfg["user_data_dir_windows"]
    else:
        raw = browser_cfg["user_data_dir_linux"]

    raw = _expand_windows_vars(raw)
    expanded = os.path.expandvars(os.path.expanduser(raw))
    return Path(expanded)


def get_chrome_profiles(user_data_dir: Path) -> dict[str, dict[str, str]]:
    """Parse Chrome's Local State file to extract profile directory names, profile names, and emails.

    Returns a dict mapping directory name (e.g. 'Default', 'Profile 1') to a dict containing:
    - name: User's profile name (e.g. 'Mahesh')
    - email: User's email (if logged in, e.g. 'mahesh@example.com')
    """
    import json
    local_state_path = user_data_dir / "Local State"
    profiles = {}
    if not local_state_path.exists():
        return profiles
    try:
        with open(local_state_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        info_cache = data.get("profile", {}).get("info_cache", {})
        for folder_name, info in info_cache.items():
            profiles[folder_name] = {
                "name": info.get("name", ""),
                "email": info.get("user_name", "")
            }
    except Exception:
        # Avoid crashing if Local State is locked or corrupted
        pass
    return profiles


def find_profile_by_email(profiles: dict[str, dict[str, str]], target_email: str) -> str | None:
    """Find the best matching profile directory based on the target email.

    Tries to match:
    1. Direct case-insensitive email match.
    2. Matches the email's prefix (before the @) against the profile name or directory name.
    """
    if not target_email:
        return None
    target_email = target_email.lower().strip()
    email_prefix = target_email.split("@")[0].lower()

    # Phase 1: Try exact/case-insensitive email match
    for folder, info in profiles.items():
        email = info.get("email", "").lower().strip()
        if email == target_email:
            return folder

    # Phase 2: Try email prefix matching profile name
    for folder, info in profiles.items():
        name = info.get("name", "").lower().strip()
        if name == email_prefix:
            return folder

    # Phase 3: Try email prefix matching directory folder name
    for folder in profiles:
        if folder.lower() == email_prefix:
            return folder

    return None

