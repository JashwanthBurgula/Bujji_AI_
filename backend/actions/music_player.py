"""
actions/music_player.py — Local music playback via installed apps (no paid APIs).

Resolution order:
  1. Spotify desktop  → spotify:search:{query}  (plays search results)
  2. YouTube Music web in default browser
  3. Groove / Windows Media Player / VLC (device scan)

Spotify URI scheme is free and requires no API key when Spotify is installed.
"""
from __future__ import annotations

import logging
import os
import platform
import subprocess
import urllib.parse
import webbrowser
from typing import Optional

from actions.device_index import find_music_app, find_installed_app, normalize
from actions.models import ActionResult, ActionType

logger = logging.getLogger("bujji.actions.music_player")


def _launch_spotify_search(query: str, *, kind: str, spoken: str) -> ActionResult:
    encoded = urllib.parse.quote(query.strip())
    uri = f"spotify:search:{encoded}"
    try:
        if platform.system() == "Windows":
            os.startfile(uri)
        else:
            subprocess.Popen(["xdg-open", uri], shell=False)
        logger.info(
            "[MUSIC] service=spotify method=search_and_play query=%r kind=%s uri=%s result=SUCCESS",
            query, kind, uri,
        )
        _nudge_play(1.8)
        return ActionResult(
            success=True,
            action=ActionType.PLAY_MUSIC if kind == "generic" else ActionType.PLAY_TRACK,
            target=query,
            message=spoken,
            data={
                "status": "SUCCESS",
                "app": "spotify",
                "uri": uri,
                "kind": kind,
                "resolved_track": query,
                "execution_method": "spotify_search_and_play",
            },
        )
    except Exception as e:
        logger.warning("[MUSIC] Spotify URI failed: %s", e)
        return ActionResult(
            success=False, action=ActionType.PLAY_MUSIC, target=query,
            message=f"I couldn't open Spotify: {e}",
            data={"status": "RUNTIME_ERROR", "kind": kind},
        )


def _get_youtube_video_or_short(query: str, is_shorts: bool = False) -> Optional[str]:
    """Fetch the top YouTube video ID or short ID to trigger direct playback."""
    import urllib.request
    import urllib.parse
    import re
    try:
        clean = (query or "").strip()
        if not clean or clean.lower() in ("music", "some music", "a song", "songs", "video", "a video", "tunes", "today's top hits"):
            search_query = "trending shorts" if is_shorts else "trending music"
        else:
            search_query = clean

        encoded = urllib.parse.quote(search_query)
        search_url = f"https://www.youtube.com/results?search_query={encoded}"
        req = urllib.request.Request(
            search_url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}
        )
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            html = resp.read().decode("utf-8", errors="ignore")

        if is_shorts:
            short_ids = (
                re.findall(r"/shorts/([a-zA-Z0-9_-]{11})", html)
                or re.findall(r'"videoId"\s*:\s*"([a-zA-Z0-9_-]{11})"', html)
            )
            if short_ids:
                return f"https://www.youtube.com/shorts/{short_ids[0]}"

        video_ids = (
            re.findall(r"/watch\?v=([a-zA-Z0-9_-]{11})", html)
            or re.findall(r'"videoId"\s*:\s*"([a-zA-Z0-9_-]{11})"', html)
        )
        if video_ids:
            return f"https://www.youtube.com/watch?v={video_ids[0]}"
    except Exception as e:
        logger.warning("[MUSIC] YouTube direct video scrape failed: %s", e)
    return None


def _launch_youtube(query: str, *, kind: str = "generic", spoken: str = "") -> ActionResult:
    import re
    clean_q = (query or "").strip()
    norm = normalize(clean_q)
    is_shorts = any(w in norm for w in ("short", "shorts"))

    if is_shorts:
        search_term = re.sub(r"\bshorts?\b", "", clean_q, flags=re.I).strip()
        play_url = _get_youtube_video_or_short(search_term or "trending shorts", is_shorts=True)
        if play_url:
            url = play_url
            msg = spoken or ("Opening YouTube Shorts." if not search_term else f"Playing {search_term} shorts on YouTube.")
        elif search_term and search_term.lower() not in ("a", "the", "some"):
            url = f"https://www.youtube.com/results?search_query={urllib.parse.quote(search_term)}+shorts"
            msg = spoken or f"Opening {search_term} shorts on YouTube."
        else:
            url = "https://www.youtube.com/shorts"
            msg = spoken or "Opening YouTube Shorts."
    elif not clean_q or norm in ("music", "some music", "a song", "songs", "tunes", "video", "a video", "videos", "today's top hits"):
        play_url = _get_youtube_video_or_short("trending music", is_shorts=False)
        url = play_url or "https://www.youtube.com/results?search_query=trending+music"
        msg = spoken or "Playing music on YouTube."
    else:
        search_term = clean_q
        play_url = _get_youtube_video_or_short(search_term, is_shorts=False)
        url = play_url or f"https://www.youtube.com/results?search_query={urllib.parse.quote(search_term)}"
        msg = spoken or f"Playing {clean_q} on YouTube."

    try:
        from actions.browser_launcher import open_url
        res = open_url(url)
        logger.info("[MUSIC] service=youtube query=%r url=%s success=%s", clean_q, url, res.success)
        return ActionResult(
            success=res.success,
            action=ActionType.PLAY_MUSIC if kind == "generic" else ActionType.PLAY_TRACK,
            target=clean_q or "YouTube",
            message=msg if res.success else res.message,
            data={"status": "SUCCESS" if res.success else "LAUNCH_FAILED", "app": "youtube", "url": url, "kind": kind},
        )
    except Exception as e:
        logger.error("[MUSIC] Failed to open YouTube: %s", e)
        return ActionResult(
            success=False, action=ActionType.PLAY_MUSIC, target=query,
            message=f"Could not open YouTube: {e}",
        )


def _launch_youtube_music(query: str) -> ActionResult:
    encoded = urllib.parse.quote(query.strip())
    url = f"https://music.youtube.com/search?q={encoded}"
    try:
        from actions.browser_launcher import open_url
        res = open_url(url)
        return ActionResult(
            success=res.success,
            action=ActionType.PLAY_MUSIC,
            target=query,
            message=f"Searching for {query!r} on YouTube Music." if res.success else res.message,
            data={"app": "youtube_music", "url": url},
        )
    except Exception as e:
        return ActionResult(
            success=False, action=ActionType.PLAY_MUSIC, target=query,
            message=f"Could not open YouTube Music: {e}",
        )


def _launch_appid(appid: str, app_label: str, query: str) -> ActionResult:
    try:
        uri = f"shell:AppsFolder\\{appid}"
        os.startfile(uri)
        return ActionResult(
            success=True,
            action=ActionType.PLAY_MUSIC,
            target=query,
            message=f"Opened {app_label}. Search for {query!r} inside the app.",
            data={"app": app_label},
        )
    except Exception as e:
        return ActionResult(
            success=False, action=ActionType.PLAY_MUSIC, target=query,
            message=f"Could not open {app_label}: {e}",
        )


def _nudge_play(delay_sec: float = 2.0) -> None:
    """After opening a music app, focus window and navigate to top result to trigger playback."""
    import threading
    from actions.media_controls import MediaKey, send_media_key

    def _go():
        import time
        time.sleep(delay_sec)
        try:
            from computer.windows_agent import windows_agent
            windows_agent.focus_window("Spotify")
            time.sleep(0.3)
            # Press Enter to confirm search query
            windows_agent.press_key("enter")
            time.sleep(0.3)
            # Move focus from search bar to Top Result / Play button
            windows_agent.press_key("tab")
            time.sleep(0.2)
            windows_agent.press_key("enter")
            time.sleep(0.2)
            windows_agent.press_key("space")
            time.sleep(0.3)
        except Exception as e:
            logger.warning("[MUSIC] Spotify keyboard navigation failed: %s", e)

        # Also trigger global media Play/Pause key
        send_media_key(MediaKey.PLAY_PAUSE)

    threading.Thread(target=_go, daemon=True).start()


def play_music(
    query: str,
    preferred_app: Optional[str] = None,
    kind: str = "generic",
    movie: Optional[str] = None,
) -> ActionResult:
    """
    Launch and play music on a local app.
    Supports generic music, specific tracks, and movie soundtracks.
    """
    raw_query = (query or "").strip()
    kind = (kind or "generic").lower()

    def _clean_query(raw: str) -> str:
        import re as _re
        s = _re.sub(r",?\s*\bbujji\b[!?.]*", "", (raw or "").strip(), flags=_re.IGNORECASE).strip(" ,.!?")
        s = _re.sub(
            r"\s+(?:on|in|from)\s+(?:youtube\s+music|youtube|spotify)\s*$",
            "",
            s,
            flags=_re.IGNORECASE,
        ).strip()
        s = _re.sub(r"^(?:some)\s+", "", s, flags=_re.IGNORECASE).strip()
        s = _re.sub(
            r"^(?:a|an)\s+(?=(?:[a-z]+\s+){0,2}(?:song|songs|music|tune|tunes|track|tracks|video|videos|short|shorts)\b)",
            "",
            s,
            flags=_re.IGNORECASE,
        ).strip()
        return s

    query = _clean_query(raw_query)

    if kind == "soundtrack":
        import re
        movie = _clean_query(movie or raw_query)
        movie = re.sub(r"\b(?:on|in)\s+(?:youtube|spotify)\b", "", movie, flags=re.I).strip()
        movie = re.sub(r"\s+(?:movie|film)\s*$", "", movie, flags=re.I).strip()
        if not movie:
            return ActionResult(
                success=False, action=ActionType.PLAY_SOUNDTRACK,
                message="Which movie's soundtrack should I search for?",
                data={"status": "INVALID_REQUEST"},
            )
        search_q = f"{movie} song" if (preferred_app and "youtube" in preferred_app.lower()) else f"{movie} soundtrack"
        app_disp = "YouTube" if (preferred_app and "youtube" in preferred_app.lower()) else "Spotify"
        spoken = f"Playing songs from {movie} on {app_disp}."
        action = ActionType.PLAY_SOUNDTRACK
    elif kind == "track":
        if not query or normalize(query) in ("music", "some music", "a song", "song", "songs", "tunes"):
            return ActionResult(
                success=False, action=ActionType.PLAY_TRACK,
                message="Which song should I play?",
                data={"status": "INVALID_REQUEST"},
            )
        search_q = query
        spoken = f"Playing {query} on Spotify."
        action = ActionType.PLAY_TRACK
    else:
        clean_q = query.strip() if query else ""
        if clean_q and normalize(clean_q) not in ("music", "some music", "a song", "song", "songs", "tunes"):
            search_q = clean_q
            spoken = f"Playing {clean_q} on Spotify."
        else:
            search_q = "today's top hits"
            spoken = "Playing music on Spotify."
        action = ActionType.PLAY_MUSIC
        kind = "generic"

    logger.info(
        "[MUSIC] kind=%s title=%r movie=%r service=%r search=%r",
        kind, query, movie, preferred_app, search_q,
    )

    def _with_action(result: ActionResult) -> ActionResult:
        result.action = action
        result.target = query or movie or search_q
        return result

    # If app is explicitly YouTube or query mentions YouTube
    pref_app = (preferred_app or "").lower()
    if not pref_app and any(w in raw_query.lower() for w in ("youtube", "in youtube", "on youtube")):
        pref_app = "youtube"

    if pref_app:
        if "spotify" in pref_app:
            return _with_action(_launch_spotify_search(search_q, kind=kind, spoken=spoken))
        if "youtube" in pref_app:
            if "music" in pref_app:
                r = _launch_youtube_music(search_q)
            else:
                spoken_yt = spoken.replace("Spotify", "YouTube") if "Spotify" in spoken else f"Playing {search_q} on YouTube."
                r = _launch_youtube(search_q, kind=kind, spoken=spoken_yt)
            return _with_action(r)

    found = find_music_app(preferred_app)
    if found:
        label, rtype, target = found
        if label == "spotify" or (rtype == "protocol" and "spotify" in str(target)):
            return _with_action(_launch_spotify_search(search_q, kind=kind, spoken=spoken))
        if rtype == "url":
            url = target.format(query=urllib.parse.quote(search_q))
            from actions.browser_launcher import open_url
            res = open_url(url)
            return ActionResult(
                success=res.success, action=action, target=query or movie,
                message=spoken.replace("Spotify", label) if res.success else res.message,
                data={"status": "PARTIAL_SUCCESS" if res.success else "LAUNCH_FAILED", "app": label, "url": url, "kind": kind},
            )
        if rtype == "appid" and target:
            if "spotify" in label.lower():
                return _with_action(_launch_spotify_search(search_q, kind=kind, spoken=spoken))
            return _with_action(_launch_appid(target, label, search_q))
        if rtype == "protocol":
            try:
                os.startfile(target)
                return ActionResult(
                    success=True, action=action, target=query,
                    message=f"Opened {label}. Search for {search_q}.",
                    data={"status": "PARTIAL_SUCCESS", "kind": kind},
                )
            except Exception as e:
                logger.warning("MusicPlayer protocol %s failed: %s", target, e)

    yt = _launch_youtube_music(search_q)
    yt.action = action
    yt.message = spoken.replace("Spotify", "YouTube Music")
    yt.data["status"] = "PARTIAL_SUCCESS" if kind != "generic" else "SUCCESS"
    return yt


def resume_music() -> ActionResult:
    from actions.media_controls import send_media_key, MediaKey
    ok = send_media_key(MediaKey.PLAY_PAUSE)
    if ok:
        return ActionResult(
            success=True, action=ActionType.RESUME_MUSIC,
            message="Resuming playback.",
        )
    return ActionResult(
        success=False, action=ActionType.RESUME_MUSIC,
        message="Could not send play command to the media player.",
    )


def pause_music() -> ActionResult:
    from actions.media_controls import send_media_key, MediaKey
    ok = send_media_key(MediaKey.PLAY_PAUSE)
    if ok:
        return ActionResult(
            success=True, action=ActionType.PAUSE_MUSIC,
            message="Music paused.",
        )
    return ActionResult(
        success=False, action=ActionType.PAUSE_MUSIC,
        message="Could not send pause command to the media player.",
    )


def next_track() -> ActionResult:
    from actions.media_controls import send_media_key, MediaKey
    ok = send_media_key(MediaKey.NEXT)
    if ok:
        return ActionResult(
            success=True, action=ActionType.NEXT_TRACK,
            message="Skipping to next track.",
        )
    return ActionResult(
        success=False, action=ActionType.NEXT_TRACK,
        message="Could not skip track.",
    )


def previous_track() -> ActionResult:
    from actions.media_controls import send_media_key, MediaKey
    ok = send_media_key(MediaKey.PREVIOUS)
    if ok:
        return ActionResult(
            success=True, action=ActionType.PREVIOUS_TRACK,
            message="Going to previous track.",
        )
    return ActionResult(
        success=False, action=ActionType.PREVIOUS_TRACK,
        message="Could not go to previous track.",
    )
