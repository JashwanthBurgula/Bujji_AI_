"""
backend/computer/selector_registry.py -- Selector registry and priority strategy engine.

Priority:
1. Role and ARIA
2. Label or text
3. CSS through the selector registry
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("bujji.computer.selectors")

_ROOT = Path(__file__).resolve().parent.parent.parent
_DEFAULT_SELECTORS_DIR = _ROOT / "config" / "selectors"


@dataclass
class SelectorStrategy:
    type: str  # "role", "aria_label", "text", "css"
    value: Optional[str] = None
    role: Optional[str] = None
    name: Optional[str] = None


@dataclass
class ElementSelector:
    name: str
    description: str
    strategies: List[SelectorStrategy]
    verified: bool = False
    last_verified: Optional[str] = None


@dataclass
class SiteConfig:
    site: str
    version: str
    elements: Dict[str, ElementSelector] = field(default_factory=dict)


class SelectorRegistry:
    """Manages site element definitions with fallback priority strategies."""

    def __init__(self, config_dir: Optional[Path | str] = None):
        self.config_dir = Path(config_dir) if config_dir else _DEFAULT_SELECTORS_DIR
        self._sites: Dict[str, SiteConfig] = {}
        self.reload()

    def reload(self) -> None:
        """Loads all site configuration JSON files from config directory."""
        self._sites.clear()
        if not self.config_dir.exists():
            logger.warning("[SelectorRegistry] Directory %s does not exist", self.config_dir)
            return

        for json_file in self.config_dir.glob("*.json"):
            try:
                with open(json_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                site_name = data.get("site", json_file.stem)
                elements_map: Dict[str, ElementSelector] = {}
                for elem_name, elem_data in data.get("elements", {}).items():
                    strategies: List[SelectorStrategy] = []
                    for strat in elem_data.get("strategies", []):
                        strategies.append(SelectorStrategy(
                            type=strat.get("type", "css"),
                            value=strat.get("value"),
                            role=strat.get("role"),
                            name=strat.get("name"),
                        ))
                    elements_map[elem_name] = ElementSelector(
                        name=elem_name,
                        description=elem_data.get("description", ""),
                        strategies=strategies,
                        verified=elem_data.get("verified", False),
                        last_verified=elem_data.get("last_verified"),
                    )
                self._sites[site_name] = SiteConfig(
                    site=site_name,
                    version=data.get("version", "1.0.0"),
                    elements=elements_map,
                )
                logger.debug("[SelectorRegistry] Loaded site %s with %d elements", site_name, len(elements_map))
            except Exception as e:
                logger.error("[SelectorRegistry] Error loading %s: %s", json_file, e)

    def get_site_config(self, site: str) -> Optional[SiteConfig]:
        """Returns the configuration object for a site."""
        return self._sites.get(site)

    def get_element(self, site: str, element_name: str) -> Optional[ElementSelector]:
        site_cfg = self._sites.get(site)
        if not site_cfg:
            return None
        return site_cfg.elements.get(element_name)

    def order_strategies(self, strategies: List[SelectorStrategy]) -> List[SelectorStrategy]:
        """Sorts selector strategies strictly by priority order: role/aria -> label/text -> css."""
        priority_order = {"role": 1, "aria_label": 1, "text": 2, "label": 2, "css": 3}
        return sorted(strategies, key=lambda s: priority_order.get(s.type, 99))

    def get_strategies_in_priority(self, site: str, element_name: str) -> List[SelectorStrategy]:
        """
        Returns selector strategies strictly sorted by priority:
        1. Role and ARIA (type == 'role' or type == 'aria_label')
        2. Label / text (type == 'text' or type == 'label')
        3. CSS (type == 'css')
        """
        elem = self.get_element(site, element_name)
        if not elem:
            return []

        priority_order = {"role": 1, "aria_label": 1, "text": 2, "label": 2, "css": 3}
        return sorted(elem.strategies, key=lambda s: priority_order.get(s.type, 99))

    def list_sites(self) -> List[str]:
        return list(self._sites.keys())


# Global singleton
selector_registry = SelectorRegistry()
