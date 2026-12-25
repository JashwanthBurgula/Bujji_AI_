"""
llm/hedged_stream.py -- Gemini SSE token streamer with 1.8s hedge to warm Ollama qwen2.5:3b.

Architecture:
  - Streams tokens from Gemini (`generate_content_stream`) immediately.
  - Starts a 1.8s hedge timer (`BUJJI_LLM_HEDGE_MS=1800`). If Gemini produces its first token
    before 1.8s, the hedge never fires. If Gemini stalls/errors, warm local Ollama `qwen2.5:3b`
    (`trust_env=False` so local HTTP proxies never intercept 127.0.0.1!) takes over immediately.
  - Yields incremental string chunks directly into `StreamingTTSPlayer.stream_tokens()`.
  - Reports real `winner` ('gemini' | 'ollama_3b') and `first_token_ms`.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
from typing import Callable, Iterator, Optional

import requests

logger = logging.getLogger("bujji.llm.hedged_stream")

_DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
_DEFAULT_OLLAMA_MODEL = "qwen2.5:3b"
BREVITY_SYSTEM_PROMPT = (
    "You are Bujji, a concise voice assistant. "
    "Reply in at most 2 to 3 short, natural spoken sentences. "
    "No numbered lists, bullet points, or markdown."
)


def get_hedge_ms() -> float:
    raw = os.environ.get("BUJJI_LLM_HEDGE_MS", "1800").strip()
    try:
        return max(100.0, float(raw))
    except ValueError:
        return 1800.0


def ollama_stream_tokens(
    prompt: str,
    *,
    system_prompt: str = "",
    model: str = _DEFAULT_OLLAMA_MODEL,
    url: str = _DEFAULT_OLLAMA_URL,
    cancel_event: Optional[threading.Event] = None,
    timeout_s: float = 15.0,
    num_predict: int = 85,
) -> Iterator[str]:
    """Stream tokens from local Ollama bypassing environment proxies (`trust_env=False`)."""
    messages = []
    eff_system = (system_prompt or "").strip() or BREVITY_SYSTEM_PROMPT
    messages.append({"role": "system", "content": eff_system})
    messages.append({"role": "user", "content": prompt})

    payload = {
        "model": model,
        "messages": messages,
        "stream": True,
        "keep_alive": "10m",
        "options": {"num_ctx": 1024, "num_thread": 4, "num_predict": int(num_predict)},
    }
    session = requests.Session()
    session.trust_env = False
    try:
        with session.post(url, json=payload, stream=True, timeout=timeout_s) as resp:
            resp.raise_for_status()
            for raw_line in resp.iter_lines():
                if cancel_event is not None and cancel_event.is_set():
                    return
                if not raw_line:
                    continue
                data = json.loads(raw_line)
                tok = data.get("message", {}).get("content", "")
                if tok:
                    yield tok
                if data.get("done"):
                    return
    finally:
        session.close()


def warmup_ollama_async(
    model: str = _DEFAULT_OLLAMA_MODEL,
    url: str = _DEFAULT_OLLAMA_URL,
) -> threading.Thread:
    """Ping local Ollama qwen2.5:3b in a daemon thread so hedges get ~106ms first token."""

    def _warm() -> None:
        t0 = time.perf_counter()
        try:
            for _ in ollama_stream_tokens(
                "hi", model=model, url=url, timeout_s=30.0
            ):
                break
            logger.info("Ollama %s warmed in %.0fms.", model, (time.perf_counter() - t0) * 1000.0)
        except Exception as exc:
            logger.debug("Ollama warmup skipped: %s", exc)

    t = threading.Thread(target=_warm, name="bujji-ollama-warmup", daemon=True)
    t.start()
    return t


class HedgedLLMStreamer:
    """Races primary cloud SSE stream against a delayed local Ollama qwen2.5:3b hedge."""

    def __init__(
        self,
        *,
        primary_stream_fn: Optional[Callable[[str, threading.Event], Iterator[str]]] = None,
        hedge_stream_fn: Optional[Callable[[str, threading.Event], Iterator[str]]] = None,
        hedge_delay_ms: Optional[float] = None,
        ollama_model: str = _DEFAULT_OLLAMA_MODEL,
    ) -> None:
        self._primary_fn = primary_stream_fn
        self._hedge_fn = hedge_stream_fn
        self.hedge_delay_s = (
            get_hedge_ms() / 1000.0 if hedge_delay_ms is None else max(0.05, float(hedge_delay_ms) / 1000.0)
        )
        self.ollama_model = ollama_model
        self.last_winner: str = ""
        self.last_first_token_ms: Optional[float] = None

    def stream(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
        cancel_event: Optional[threading.Event] = None,
        on_first_token: Optional[Callable[[str, float], None]] = None,
    ) -> Iterator[str]:
        """Yield tokens from whichever provider delivers first (primary immediate, hedge @ 1.8s)."""
        t0 = time.perf_counter()
        out_q: queue.Queue[tuple[str, Optional[str], Optional[Exception]]] = queue.Queue()
        winner_lock = threading.Lock()
        winner: list[str] = []
        primary_done = threading.Event()
        primary_cancel = threading.Event()
        hedge_cancel = threading.Event()
        first_reported = False

        def _claim_winner(source: str) -> bool:
            with winner_lock:
                if not winner:
                    winner.append(source)
                    if source == "primary":
                        hedge_cancel.set()
                    else:
                        primary_cancel.set()
                    return True
                return winner[0] == source

        def _run_primary() -> None:
            p_first = False
            try:
                if self._primary_fn is None:
                    raise RuntimeError("No primary stream configured")
                logger.info("[HedgedLLM] primary_started t=0ms hedge_delay_ms=%.0f", self.hedge_delay_s * 1000.0)
                for tok in self._primary_fn(prompt, primary_cancel):
                    if primary_cancel.is_set() or (cancel_event is not None and cancel_event.is_set()):
                        break
                    if tok:
                        if not p_first:
                            p_first = True
                            logger.info(
                                "[HedgedLLM] primary_first_chunk_ms=%.1f",
                                (time.perf_counter() - t0) * 1000.0,
                            )
                        if _claim_winner("primary"):
                            out_q.put(("primary", tok, None))
                if not p_first and not primary_cancel.is_set():
                    logger.warning(
                        "[HedgedLLM] primary_ended_empty after %.1fms",
                        (time.perf_counter() - t0) * 1000.0,
                    )
                out_q.put(("primary", None, None))
            except Exception as exc:
                logger.warning(
                    "[HedgedLLM] primary_error after %.1fms: %s",
                    (time.perf_counter() - t0) * 1000.0,
                    exc,
                )
                out_q.put(("primary", None, exc))
            finally:
                primary_done.set()

        def _run_hedge() -> None:
            # Wait hedge delay unless primary already failed or caller cancelled
            if primary_done.wait(timeout=self.hedge_delay_s):
                with winner_lock:
                    if winner and winner[0] == "primary":
                        return
            else:
                with winner_lock:
                    if winner and winner[0] == "primary":
                        return
            if hedge_cancel.is_set() or (cancel_event is not None and cancel_event.is_set()):
                return
            logger.info("[HedgedLLM] Firing local %s hedge after %.0fms.", self.ollama_model, self.hedge_delay_s * 1000.0)
            try:
                gen = (
                    self._hedge_fn(prompt, hedge_cancel)
                    if self._hedge_fn is not None
                    else ollama_stream_tokens(
                        prompt,
                        system_prompt=system_prompt,
                        model=self.ollama_model,
                        cancel_event=hedge_cancel,
                    )
                )
                for tok in gen:
                    if hedge_cancel.is_set() or (cancel_event is not None and cancel_event.is_set()):
                        break
                    if tok and _claim_winner("ollama_3b"):
                        out_q.put(("ollama_3b", tok, None))
                out_q.put(("ollama_3b", None, None))
            except Exception as exc:
                logger.warning("[HedgedLLM] Hedge stream failed: %s", exc)
                out_q.put(("ollama_3b", None, exc))

        t_prim = threading.Thread(target=_run_primary, name="bujji-llm-primary", daemon=True)
        t_hdg = threading.Thread(target=_run_hedge, name="bujji-llm-hedge", daemon=True)
        t_prim.start()
        t_hdg.start()

        finished_sources: set[str] = set()
        while len(finished_sources) < 2:
            if cancel_event is not None and cancel_event.is_set():
                primary_cancel.set()
                hedge_cancel.set()
                return
            try:
                src, tok, _err = out_q.get(timeout=0.05)
            except queue.Empty:
                with winner_lock:
                    if winner and winner[0] in finished_sources:
                        return
                continue

            if tok is None:
                finished_sources.add(src)
                with winner_lock:
                    if winner and winner[0] == src:
                        return
                continue

            if not first_reported:
                first_reported = True
                ft_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                self.last_winner = src
                self.last_first_token_ms = ft_ms
                if on_first_token is not None:
                    try:
                        on_first_token(src, ft_ms)
                    except Exception:
                        pass
            yield tok
