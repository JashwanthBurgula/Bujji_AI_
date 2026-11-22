import time
import numpy as np
import soundcard as sc

def get_call_recording_mic():
    """Finds the best mic for recording WhatsApp incoming call audio."""
    # First priority: Realtek Speakers loopback (captures caller audio from WhatsApp)
    for m in sc.all_microphones(include_loopback=True):
        if m.isloopback and "realtek" in m.name.lower():
            return m
    # Second priority: Default speaker loopback
    try:
        def_spk = sc.default_speaker()
        return sc.get_microphone(id=str(def_spk.name), include_loopback=True)
    except Exception:
        pass
    # Fallback: Default physical mic
    return sc.default_microphone()

mic = get_call_recording_mic()
print("Selected call recording device:", mic.name, "isloopback:", mic.isloopback)
