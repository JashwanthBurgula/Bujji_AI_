"""Privacy-tiered screen perception (L0–L2 local; L3 cloud gated in K4)."""

from kernel.perception.blocklist import BlocklistChecker, BlocklistConfig, load_blocklist
from kernel.perception.presentation import (
    PresentationAction,
    detect_presentation_app,
    parse_presentation_command,
)
from kernel.perception.service import ScreenPerceptionService
from kernel.perception.window import ActiveWindowInfo, get_active_window_info

__all__ = [
    "ActiveWindowInfo",
    "BlocklistChecker",
    "BlocklistConfig",
    "PresentationAction",
    "ScreenPerceptionService",
    "detect_presentation_app",
    "get_active_window_info",
    "load_blocklist",
    "parse_presentation_command",
]
