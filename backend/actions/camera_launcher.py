"""actions/camera_launcher.py -- Open the Windows Camera app."""
from __future__ import annotations
import logging, os, platform
from actions.models import ActionResult, ActionType

logger = logging.getLogger("bujji.actions.camera_launcher")
_CAMERA_PROTOCOL = "microsoft.windows.camera:"

def open_camera() -> ActionResult:
    logger.info("CameraLauncher: opening camera")
    if platform.system() != "Windows":
        return ActionResult(success=True, action=ActionType.OPEN_CAMERA, message="[mock] Opening camera.")
    try:
        os.startfile(_CAMERA_PROTOCOL)
        return ActionResult(success=True, action=ActionType.OPEN_CAMERA, message="Opening the camera.")
    except Exception as e:
        logger.error("Camera launch failed: %s", e)
        return ActionResult(success=False, action=ActionType.OPEN_CAMERA,
                            message=f"I couldn't open the camera on Windows: {e}")
