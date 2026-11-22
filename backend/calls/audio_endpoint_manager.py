"""
calls/audio_endpoint_manager.py -- Automatic Windows Core Audio endpoint routing for VoIP.

Uses Windows IPolicyConfig COM interface to programmatically set
'CABLE Output (VB-Audio Virtual Cable)' as the Windows Default Communications
and Default Recording device when Bujji Remote Companion starts, and automatically
restores the physical microphone upon exit.

Zero user configuration needed: WhatsApp Desktop automatically binds to the
default communications device, ensuring Bujji's synthesized speech flows
directly into the WhatsApp call with 100% digital clarity.
"""
from __future__ import annotations

import atexit
import ctypes
import logging
import warnings
from typing import Optional, Tuple

from comtypes import CLSCTX_ALL, COMMETHOD, GUID, HRESULT, CoCreateInstance, IUnknown

warnings.filterwarnings("ignore")

logger = logging.getLogger("bujji.calls.audio_endpoint_manager")


class IPolicyConfig(IUnknown):
    _iid_ = GUID("{f8679f50-850a-41cf-9c72-430f290290c8}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetMixFormat"),
        COMMETHOD([], HRESULT, "GetDeviceFormat"),
        COMMETHOD([], HRESULT, "ResetDeviceFormat"),
        COMMETHOD([], HRESULT, "SetDeviceFormat"),
        COMMETHOD([], HRESULT, "GetProcessingPeriod"),
        COMMETHOD([], HRESULT, "SetProcessingPeriod"),
        COMMETHOD([], HRESULT, "GetShareMode"),
        COMMETHOD([], HRESULT, "SetShareMode"),
        COMMETHOD([], HRESULT, "GetPropertyValue"),
        COMMETHOD([], HRESULT, "SetPropertyValue"),
        COMMETHOD(
            [],
            HRESULT,
            "SetDefaultEndpoint",
            (["in"], ctypes.c_wchar_p, "wszDeviceId"),
            (["in"], ctypes.c_uint, "eRole"),
        ),
        COMMETHOD([], HRESULT, "SetEndpointVisibility"),
    ]


CLSID_PolicyConfig = GUID("{870af99c-171d-4f9e-af0d-e63df40c2bc9}")

# ERole enumeration values:
# 0 = eConsole (Standard default device)
# 1 = eMultimedia (Multimedia device)
# 2 = eCommunications (VoIP / telephony device used by WhatsApp, Teams, Zoom)
ROLE_CONSOLE = 0
ROLE_COMMUNICATIONS = 2


class AudioEndpointManager:
    """Manages Windows audio endpoint routing for VoIP calls."""

    def __init__(self):
        self._policy = None
        self._cable_output_id: Optional[str] = None
        self._original_mic_id: Optional[str] = None
        self._is_routed: bool = False

        self._init_com()
        self._discover_devices()
        atexit.register(self.restore_defaults)

    def _init_com(self) -> None:
        try:
            self._policy = CoCreateInstance(CLSID_PolicyConfig, IPolicyConfig, CLSCTX_ALL)
        except Exception as e:
            logger.warning("[AudioEndpointManager] Could not instantiate IPolicyConfig: %s", e)

    def _discover_devices(self) -> None:
        """Finds endpoint IDs for CABLE Output and the primary physical microphone."""
        try:
            from pycaw.pycaw import AudioUtilities
            device_enumerator = AudioUtilities.GetDeviceEnumerator()
            # 1 = eCapture, 1 = DEVICE_STATE_ACTIVE
            endpoints = device_enumerator.EnumAudioEndpoints(1, 1)

            for i in range(endpoints.GetCount()):
                dev = endpoints.Item(i)
                dev_id = dev.GetId()
                store = dev.OpenPropertyStore(0)
                for p in range(store.GetCount()):
                    try:
                        val = store.GetValue(store.GetAt(p)).GetValue()
                        if isinstance(val, str):
                            val_l = val.lower()
                            if "cable output" in val_l and self._cable_output_id is None:
                                self._cable_output_id = dev_id
                            elif ("microphone" in val_l or "array" in val_l or "realtek" in val_l) and self._original_mic_id is None:
                                self._original_mic_id = dev_id
                    except Exception:
                        pass
            logger.info(
                "[AudioEndpointManager] Discovered IDs: cable_output=%s, physical_mic=%s",
                self._cable_output_id,
                self._original_mic_id,
            )
        except Exception as e:
            logger.error("[AudioEndpointManager] Discovery error: %s", e)

    def route_to_virtual_cable(self) -> bool:
        """
        Sets CABLE Output as Windows Default Communications and Recording Device.
        Ensures WhatsApp Desktop records directly from VB-Cable with zero configuration.
        """
        if not self._policy or not self._cable_output_id:
            logger.warning("[AudioEndpointManager] Virtual cable not found or policy unavailable.")
            return False

        try:
            # Set for Communications (VoIP apps like WhatsApp)
            self._policy.SetDefaultEndpoint(self._cable_output_id, ROLE_COMMUNICATIONS)
            # Set for Console (standard default)
            self._policy.SetDefaultEndpoint(self._cable_output_id, ROLE_CONSOLE)
            self._is_routed = True
            logger.info("[AudioEndpointManager] Successfully routed Windows Default Mic to CABLE Output.")
            return True
        except Exception as e:
            logger.error("[AudioEndpointManager] Failed to route to CABLE Output: %s", e)
            return False

    def restore_defaults(self) -> bool:
        """Restores physical microphone as Windows Default Recording Device."""
        if not self._is_routed or not self._policy or not self._original_mic_id:
            return True

        try:
            self._policy.SetDefaultEndpoint(self._original_mic_id, ROLE_COMMUNICATIONS)
            self._policy.SetDefaultEndpoint(self._original_mic_id, ROLE_CONSOLE)
            self._is_routed = False
            logger.info("[AudioEndpointManager] Restored Windows Default Mic to physical microphone.")
            return True
        except Exception as e:
            logger.error("[AudioEndpointManager] Failed to restore original microphone: %s", e)
            return False


# Global singleton instance
audio_endpoint_manager = AudioEndpointManager()
