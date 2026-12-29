"""Dedicated Bujji browser profile enforcement (Chrome 136+ blocks CDP on default profile)."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict


def default_bujji_profile_dir() -> Path:
    return Path(__file__).resolve().parents[4] / "data" / "browser_profile"


class BrowserProfileConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    profile_dir: Path = default_bujji_profile_dir()
    headless: bool = False
    allow_payments: bool = False
    allow_captcha_bypass: bool = False


def validate_bujji_profile_dir(profile_dir: Path | str) -> Path:
    """Reject Chrome/Edge default User Data profile directories; require isolated Bujji profile."""
    resolved = Path(profile_dir).expanduser().resolve()
    parts_low = [p.lower() for p in resolved.parts]
    joined = "/".join(parts_low)
    forbidden_markers = (
        "google/chrome/user data",
        "microsoft/edge/user data",
        "bravesoftware/brave-browser/user data",
    )
    if any(m in joined for m in forbidden_markers):
        raise ValueError(
            "Refusing to attach remote debugging to the browser's default User Data profile; "
            "use the dedicated data/browser_profile directory."
        )
    return resolved
