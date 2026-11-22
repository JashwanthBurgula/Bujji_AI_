"""
tools/test_orb.py -- Standalone WebSocket test server for Bujji Siri-style Orb overlay.

Starts WebSocket server on ws://127.0.0.1:8765 and broadcasts state + RMS levels:
  {"state": "idle|listening|thinking|speaking", "level": 0.0-1.0}

Usage:
  # Automated state cycle (idle -> listening -> thinking -> speaking):
  python tools/test_orb.py

  # Hold a specific state for visual inspection and fine-tuning:
  python tools/test_orb.py --state listening
  python tools/test_orb.py --state thinking
  python tools/test_orb.py --state speaking
  python tools/test_orb.py --state idle
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import sys
import time
from typing import Set

import websockets

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("test_orb")

BANNER = """
╔══════════════════════════════════════════════════════════════╗
║           B U J J I  —  Orb Visual Test Harness              ║
║         Local WebSocket State & Audio Level Server           ║
╚══════════════════════════════════════════════════════════════╝
"""

CLIENTS: Set[websockets.WebSocketServerProtocol] = set()


async def broadcast(state: str, level: float = 0.0):
    """Sends JSON state payload to all connected Electron overlay clients."""
    if not CLIENTS:
        return
    msg = json.dumps({"state": state, "level": round(max(0.0, min(1.0, level)), 3)})
    # Clean up dead sockets
    dead = set()
    for ws in list(CLIENTS):
        try:
            await ws.send(msg)
        except Exception:
            dead.add(ws)
    CLIENTS.difference_update(dead)


async def register(websocket):
    """Registers new WebSocket clients and logs connections."""
    CLIENTS.add(websocket)
    logger.info("🟢 Orb overlay client connected from %s (Total clients: %d)", websocket.remote_address, len(CLIENTS))
    try:
        await websocket.wait_closed()
    finally:
        CLIENTS.discard(websocket)
        logger.info("🔴 Orb overlay client disconnected (Remaining clients: %d)", len(CLIENTS))


async def simulation_loop(fixed_state: str | None = None):
    """Generates synthetic audio levels and cycles through visual states."""
    t0 = time.time()
    logger.info("Running state simulator (fixed_state=%s)...", fixed_state or "CYCLE MODE")

    # State timeline definition for cycle mode
    # (state, duration_seconds)
    cycle = [
        ("idle", 4.0),
        ("listening", 6.0),
        ("thinking", 4.0),
        ("speaking", 6.0),
    ]

    cycle_idx = 0
    state_start_time = time.time()

    while True:
        await asyncio.sleep(0.033)  # ~30 Hz broadcast rate
        now = time.time()
        elapsed_in_state = now - state_start_time

        if fixed_state:
            current_state = fixed_state
        else:
            state_name, state_dur = cycle[cycle_idx]
            if elapsed_in_state >= state_dur:
                cycle_idx = (cycle_idx + 1) % len(cycle)
                state_start_time = now
                elapsed_in_state = 0.0
                state_name, _ = cycle[cycle_idx]
                logger.info("── Transitioning to state: [%s] ──", state_name.upper())
            current_state = state_name

        # Compute synthetic RMS level depending on state
        level = 0.0
        t = now - t0
        if current_state == "listening":
            # Dynamic human voice pattern: breathing modulation + speech bursts
            carrier = (math.sin(t * 7.5) + math.sin(t * 13.0) + math.sin(t * 2.3)) / 3.0
            envelope = 0.5 + 0.5 * math.sin(t * 1.5)
            level = max(0.05, abs(carrier) * envelope * 0.85)

        elif current_state == "thinking":
            # Thinking is independent of level, but we supply 0.0
            level = 0.0

        elif current_state == "speaking":
            # Energetic, rhythmic speech cadence
            syllables = abs(math.sin(t * 9.0) * math.cos(t * 4.0))
            burst = 0.6 * syllables + 0.4 * abs(math.sin(t * 18.0))
            level = max(0.12, min(0.95, burst))

        elif current_state == "idle":
            level = 0.0

        await broadcast(current_state, level)


async def main():
    parser = argparse.ArgumentParser(description="Bujji Orb WebSocket Test Server")
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="WebSocket host (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="WebSocket port (default: 8765)",
    )
    parser.add_argument(
        "--state",
        choices=["idle", "listening", "thinking", "speaking"],
        default=None,
        help="Lock test server to a single state (default: cycle through all states)",
    )
    args = parser.parse_args()

    print(BANNER)
    logger.info("Starting Orb WebSocket server on ws://%s:%d ...", args.host, args.port)

    server = await websockets.serve(register, args.host, args.port)
    logger.info("✓ Server ready and awaiting Electron overlay connection.")
    if args.state:
        logger.info("🎯 Holding state: [%s]", args.state.upper())
    else:
        logger.info("🔄 State cycle: IDLE (4s) -> LISTENING (6s) -> THINKING (4s) -> SPEAKING (6s)")

    try:
        await simulation_loop(fixed_state=args.state)
    except asyncio.CancelledError:
        pass
    finally:
        server.close()
        await server.wait_closed()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nOrb test server stopped. Goodbye!")
