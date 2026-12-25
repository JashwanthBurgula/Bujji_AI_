"""

actions/action_router.py -- Routes ActionIntent to the correct executor.



Never crashes the voice loop: all failures become ActionResult messages.

"""

from __future__ import annotations

import logging

import re

from actions.models import ActionIntent, ActionResult, ActionType

from actions.app_launcher import launch_app, close_app

from actions.camera_launcher import open_camera

from actions.browser_launcher import open_url, search_site, search_youtube

from actions.timer_manager import TimerManager

from actions.alarm_manager import AlarmManager

from actions.system_actions import (

    handle_system_action, lock_screen, take_screenshot,

    mute_audio, unmute_audio, volume_up, volume_down, search_web,

    window_control, scroll_screen, change_brightness, browser_nav, type_text_handsfree,

)

from actions.compound_executor import execute_compound

from actions.music_player import play_music, resume_music, pause_music, next_track, previous_track

from actions.notifications import read_notifications

from memory.reminders import ReminderStore



logger = logging.getLogger("bujji.actions.router")





class ActionRouter:

    def __init__(self, store: ReminderStore):

        self._timer_mgr = TimerManager(store)

        self._alarm_mgr = AlarmManager(store)



    def route(self, intent: ActionIntent) -> ActionResult:

        logger.info("ActionRouter: intent=%s target=%r dur=%s alarm=%r",

                    intent.intent, intent.target, intent.duration_seconds, intent.alarm_time)

        try:

            return self._dispatch(intent)

        except Exception as e:

            logger.error("ActionRouter.route crashed for %s: %s", intent.intent, e, exc_info=True)

            return ActionResult(success=False, action=intent.intent,

                                message="Something went wrong. Please try again.")



    def _dispatch(self, intent: ActionIntent) -> ActionResult:

        a = intent.intent



        if a == ActionType.COMPOUND_OPEN:

            utterance = intent.extra.get("utterance") or intent.target or ""

            return execute_compound(utterance)



        if a == ActionType.OPEN_APP:

            target = (intent.target or "").strip()

            if not target:

                return ActionResult(success=False, action=a,

                                    message="I didn't catch which app to open. Could you repeat?")

            return launch_app(target)



        if a == ActionType.CLOSE_APP:

            target = (intent.target or "").strip()

            if not target:

                return ActionResult(success=False, action=a,

                                    message="Which app would you like me to close?")

            return close_app(target)



        if a == ActionType.OPEN_CAMERA:

            return open_camera()



        if a == ActionType.OPEN_URL:

            target = (intent.target or "").strip()

            if not target:

                return ActionResult(success=False, action=a,

                                    message="I didn't catch the website to open.")

            browser = intent.extra.get("browser")

            site_search = intent.extra.get("site_search")

            if site_search:

                return search_site(site_search, intent.extra.get("query", ""), browser=browser)

            return open_url(target, browser=browser, show_foreground=True)



        if a in (ActionType.PLAY_MUSIC, ActionType.PLAY_TRACK, ActionType.PLAY_SOUNDTRACK):

            query = (intent.target or "").strip()

            return play_music(

                query,

                preferred_app=intent.extra.get("app"),

                kind=intent.extra.get("kind") or (

                    "soundtrack" if a == ActionType.PLAY_SOUNDTRACK

                    else "track" if a == ActionType.PLAY_TRACK

                    else "generic"

                ),

                movie=intent.extra.get("movie"),

            )



        if a == ActionType.RESUME_MUSIC:
            return resume_music()

        if a == ActionType.PAUSE_MUSIC:

            return pause_music()



        if a == ActionType.NEXT_TRACK:

            return next_track()



        if a == ActionType.PREVIOUS_TRACK:

            return previous_track()



        if a == ActionType.READ_NOTIFICATIONS:

            return read_notifications()



        if a == ActionType.ANSWER_CALL:

            from calls.manager import get_call_manager

            return get_call_manager().answer()



        if a == ActionType.DECLINE_CALL:

            from calls.manager import get_call_manager

            return get_call_manager().reject()



        if a == ActionType.SPEAK_ON_CALL:

            from calls.manager import get_call_manager

            return get_call_manager().speak_intro(intent.extra.get("message"))



        if a == ActionType.TAKE_SCREENSHOT:

            return take_screenshot()



        if a == ActionType.LOCK_SCREEN:

            return lock_screen()



        if a == ActionType.MUTE_AUDIO:

            return mute_audio()



        if a == ActionType.UNMUTE_AUDIO:

            return unmute_audio()



        if a == ActionType.CHANGE_VOLUME:

            direction = (intent.extra.get("direction") or "up").lower()

            return volume_up() if direction != "down" else volume_down()



        if a == ActionType.WINDOW_CONTROL:

            return window_control(intent.extra.get("command", ""), target=intent.target or "")



        if a == ActionType.SCROLL:

            return scroll_screen(intent.extra.get("direction", "down"))



        if a == ActionType.BRIGHTNESS:

            return change_brightness(

                direction=intent.extra.get("direction", "up"),

                level=intent.extra.get("level"),

            )



        if a == ActionType.BROWSER_NAV:

            return browser_nav(intent.extra.get("command", ""))



        if a == ActionType.TYPE_TEXT:

            return type_text_handsfree(intent.target or "")



        if a == ActionType.MAKE_CALL:

            from computer.application_agent import application_agent

            recipient = intent.target or intent.extra.get("recipient", "")

            call_type = intent.extra.get("call_type", "voice")

            res = application_agent.make_whatsapp_call(recipient, call_type=call_type)

            return ActionResult(

                success=res.get("success", False),

                action=a,

                target=recipient,

                message=res.get("message", f"Calling {recipient} on WhatsApp."),

                data=res,

            )



        if a == ActionType.SEARCH_CHATGPT:

            import urllib.parse

            from computer.browser_agent import _launch_user_browser, _nudge_chatgpt_submit, formulate_strong_chatgpt_prompt

            query = (intent.target or intent.extra.get("query", "")).strip()

            clean_q = re.sub(r"^(?:for|about|to|on)\s+", "", query, flags=re.I).strip()

            strong_p = formulate_strong_chatgpt_prompt(clean_q) if clean_q else ""

            url = f"https://chatgpt.com/?q={urllib.parse.quote(strong_p)}" if strong_p else "https://chatgpt.com"

            try:

                ok = _launch_user_browser(url)

                if strong_p:

                    _nudge_chatgpt_submit(prompt_text=strong_p)

                logger.info("[ActionRouter] Opened ChatGPT in Chrome: url=%s (prompt=%r)", url, strong_p[:50])

                return ActionResult(

                    success=True, action=ActionType.SEARCH_CHATGPT, target=clean_q,

                    message=f"Searching for {clean_q} on ChatGPT." if clean_q else "Opening ChatGPT.",

                    data={"app": "chatgpt", "url": url, "query": clean_q, "prompt": strong_p},

                )

            except Exception as e:

                logger.error("[ActionRouter] Failed to open ChatGPT: %s", e)

                return ActionResult(success=False, action=ActionType.SEARCH_CHATGPT, target=clean_q, message=f"Could not open ChatGPT: {e}")



        if a == ActionType.SEARCH_YOUTUBE:

            return search_youtube(intent.target or "")



        if a == ActionType.SEARCH_WEB:

            return search_web(intent.target or "")



        if a == ActionType.SET_TIMER:

            secs = intent.duration_seconds

            if not secs:

                return ActionResult(success=False, action=a,

                                    message="I couldn't understand that timer duration.")

            return self._timer_mgr.set_timer(secs)



        if a == ActionType.CANCEL_TIMER:

            return self._timer_mgr.cancel_timer(keyword=intent.target)



        if a == ActionType.GET_TIMER_STATUS:

            return self._timer_mgr.get_status()



        if a == ActionType.SET_ALARM:

            time_str = (intent.alarm_time or intent.target or "").strip()

            if not time_str:

                return ActionResult(success=False, action=a,

                                    message="I couldn't understand the alarm time.")

            return self._alarm_mgr.set_alarm(time_str)



        if a == ActionType.CANCEL_ALARM:

            return self._alarm_mgr.cancel_alarm(keyword=intent.target)



        if a == ActionType.LIST_ALARMS:

            return self._alarm_mgr.list_alarms()



        if a == ActionType.SYSTEM_ACTION:

            return handle_system_action(intent.extra.get("system_action", "unknown"))



        return ActionResult(success=False, action=a,

                            message="I'm not sure how to do that yet.")

