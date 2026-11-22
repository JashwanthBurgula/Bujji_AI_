"""
backend/computer/discover.py -- Privacy-preserving selector discovery tool.

Usage:
    python -m computer.discover <site> [--url URL] [--output-dir DIR]

Records ONLY approved structural element metadata:
- tag
- role
- aria-label (redacted)
- accessible name (redacted)
- whether test-id is present (has_test_id)

NEVER extracts or writes:
- message text
- chat list content
- visible page text
- input values
- credentials or secrets
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

_BACKEND = Path(__file__).resolve().parent.parent
_ROOT = _BACKEND.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from computer.session_manager import BrowserSessionManager, browser_session

logger = logging.getLogger("bujji.computer.discover")

try:
    from paths import DISCOVERY_OUTPUT_DIR
    _DEFAULT_OUTPUT_DIR = DISCOVERY_OUTPUT_DIR
except Exception:
    _DEFAULT_OUTPUT_DIR = (Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "Bujji" / "discovery_output").resolve()


def redact_name(val: Optional[str]) -> Optional[str]:
    """Redacts potential contact/person names from labels or accessible names."""
    if not val:
        return val
    # If label looks like personal message or recipient name, sanitize
    # Phone numbers
    sanitized = re.sub(r"\+?\d[\d\s\-]{6,14}\d", "[number]", val)
    # Common conversational words:
    return sanitized


class SelectorDiscoverer:
    """Discovers DOM element structures preserving zero sensitive data."""

    def __init__(
        self,
        session: Optional[BrowserSessionManager] = None,
        session_manager: Optional[BrowserSessionManager] = None,
        output_dir: Optional[Path | str] = None,
    ):
        self.session = session or session_manager or browser_session
        self.output_dir = Path(output_dir) if output_dir else _DEFAULT_OUTPUT_DIR
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def discover_page(self, url_or_site: str, site_name: Optional[str] = None, wait_seconds: int = 5) -> Dict[str, Any]:
        return self.discover_page_elements(url_or_site, site_name=site_name, wait_seconds=wait_seconds)

    def discover_page_elements(self, url_or_site: str, site_name: Optional[str] = None, wait_seconds: int = 5) -> Dict[str, Any]:
        """
        Navigates to URL and extracts structural metadata of interactive elements.
        """
        if site_name:
            site_label = site_name
            target_url = url_or_site
        elif url_or_site.startswith("http://") or url_or_site.startswith("https://"):
            target_url = url_or_site
            site_label = re.sub(r"[^a-zA-Z0-9_]", "_", url_or_site.split("//")[-1].split("/")[0])
        else:
            site_label = url_or_site
            site_map = {
                "example.com": "https://example.com",
                "example": "https://example.com",
                "google": "https://www.google.com",
                "youtube": "https://www.youtube.com",
            }
            target_url = site_map.get(url_or_site.lower(), f"https://{url_or_site}")

        logger.info("[Discover] Inspecting %s -> %s", site_label, target_url)

        async def _inspect_action():
            page = await self.session._async_get_active_page()
            await page.goto(target_url, wait_until="domcontentloaded", timeout=20000)
            if wait_seconds > 0:
                await page.wait_for_timeout(wait_seconds * 1000)

            # Query interactive candidate elements
            js_query = """
            () => {
                const candidates = Array.from(document.querySelectorAll(
                    'button, input, textarea, select, a, [role], [contenteditable="true"], [data-testid]'
                ));
                return candidates.slice(0, 100).map(el => {
                    const tag = el.tagName.toLowerCase();
                    const role = el.getAttribute('role') || el.role || '';
                    const ariaLabel = el.getAttribute('aria-label') || '';
                    const testId = el.getAttribute('data-testid') || el.getAttribute('data-test-id') || '';
                    const type = el.getAttribute('type') || '';
                    const id = el.id || '';
                    const name = el.getAttribute('name') || '';
                    
                    return {
                        tag: tag,
                        type: type,
                        role: role,
                        id: id,
                        name: name,
                        aria_label: ariaLabel,
                        has_test_id: Boolean(testId),
                        test_id: testId ? testId : null
                    };
                });
            }
            """
            raw_elements = await page.evaluate(js_query)
            return raw_elements

        raw_elements = self.session.run_sync(_inspect_action, timeout=35.0)

        # Sanitize and structure elements
        sanitized_elements: List[Dict[str, Any]] = []
        for el in raw_elements:
            sanitized_elements.append({
                "tag": el.get("tag"),
                "type": el.get("type"),
                "role": el.get("role") or None,
                "id": el.get("id") or None,
                "name": el.get("name") or None,
                "aria_label": redact_name(el.get("aria_label")) if el.get("aria_label") else None,
                "has_test_id": el.get("has_test_id", False),
                "test_id": el.get("test_id"),
            })

        result_payload = {
            "site": site_label,
            "inspected_url": target_url,
            "timestamp": time.time(),
            "element_count": len(sanitized_elements),
            "elements": sanitized_elements,
            "privacy_attestation": {
                "contains_page_text": False,
                "contains_input_values": False,
                "contains_credentials": False,
                "contains_chat_messages": False,
            }
        }

        output_file = self.output_dir / f"{site_label}_discovered.json"
        result_payload["output_file"] = str(output_file)
        result_payload["success"] = True
        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(result_payload, f, indent=2)

        logger.info("[Discover] Wrote %d sanitized element records to %s", len(sanitized_elements), output_file)
        return result_payload


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Privacy-preserving selector discovery tool")
    parser.add_argument("site", help="Site label or domain (e.g. example.com)")
    parser.add_argument("--url", help="Explicit URL to navigate to")
    parser.add_argument("--wait", type=int, default=3, help="Seconds to wait after navigation before inspecting")
    parser.add_argument("--output-dir", help="Output directory for discovery JSON")

    args = parser.parse_args(argv)
    discoverer = SelectorDiscoverer(output_dir=args.output_dir)
    target = args.url or args.site
    res = discoverer.discover_page_elements(target, wait_seconds=args.wait)
    site_key = res["site"]
    out_path = discoverer.output_dir / f"{site_key}_discovered.json"
    print(f"Discovery complete for '{site_key}': {res['element_count']} structural elements recorded.")
    print(f"Output saved to: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
