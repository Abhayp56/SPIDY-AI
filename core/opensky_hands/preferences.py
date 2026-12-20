"""
core/opensky_hands/preferences.py — Speed Profiles, Review Policy & Default App Preferences.

Reads user preferences from `config/api_keys.json` (via `memory.config_manager`)
with safe defaults and Dependency Injection support for testing.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, Optional


@dataclass(frozen=True)
class SpeedSettings:
    """Timing parameters for GUI actuation based on speed profile."""
    name: str
    move_duration: float
    settle_delay: float
    step_delay: float


_SPEED_PROFILES: Dict[str, SpeedSettings] = {
    "deliberate": SpeedSettings("deliberate", move_duration=0.35, settle_delay=0.15, step_delay=0.25),
    "balanced": SpeedSettings("balanced", move_duration=0.15, settle_delay=0.05, step_delay=0.06),
    "fast": SpeedSettings("fast", move_duration=0.02, settle_delay=0.01, step_delay=0.01),
}

_DEFAULT_APP_PREFS: Dict[str, str] = {
    "browser": "chrome",
    "editor": "vscode",
    "mail": "mail",
    "chat": "whatsapp",
}


def _default_config_loader() -> dict:
    try:
        from memory.config_manager import load_api_keys
        return load_api_keys()
    except Exception:
        return {}


def get_speed_settings(config_loader: Optional[Callable[[], dict]] = None) -> SpeedSettings:
    """Return SpeedSettings for configured `speed_profile` ('deliberate' | 'balanced' | 'fast')."""
    cfg = (config_loader or _default_config_loader)()
    raw = str(cfg.get("speed_profile", "balanced") or "balanced").strip().lower()
    return _SPEED_PROFILES.get(raw, _SPEED_PROFILES["balanced"])


def get_ask_before_policy(config_loader: Optional[Callable[[], dict]] = None) -> str:
    """Return configured `ask_before` policy ('never' | 'high_only' | 'sensitive' | 'always')."""
    cfg = (config_loader or _default_config_loader)()
    raw = str(cfg.get("ask_before", "never") or "never").strip().lower()
    return raw if raw in ("never", "high_only", "sensitive", "always") else "never"


def resolve_preferred_app(
    alias: str,
    config_loader: Optional[Callable[[], dict]] = None,
) -> str:
    """Resolve generic app categories ('browser', 'editor', 'mail', 'chat') to user preference."""
    key = (alias or "").strip().lower()
    cfg = (config_loader or _default_config_loader)()
    prefs = cfg.get("preferred_apps") if isinstance(cfg.get("preferred_apps"), dict) else {}
    if key in prefs and isinstance(prefs[key], str) and prefs[key].strip():
        return prefs[key].strip().lower()
    return _DEFAULT_APP_PREFS.get(key, key)
