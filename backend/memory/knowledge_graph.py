"""
memory/knowledge_graph.py -- Lightweight Personal Knowledge Graph for Bujji.

Stores Subject-Predicate-Object triplets for relationship-aware cognitive retrieval:
- Jashwanth -> studies -> Computer Science
- Jashwanth -> works_on -> Bujji AI
- Jashwanth -> brother -> Ravi
- Ravi -> alias -> Annaya
- Jashwanth -> OS -> Windows 11
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import env_setup

logger = logging.getLogger("bujji.memory.kg")

_DEFAULT_TRIPLETS = [
    {"subject": "Jashwanth", "predicate": "studies", "object": "Computer Science & Engineering"},
    {"subject": "Jashwanth", "predicate": "works_on", "object": "Bujji AI"},
    {"subject": "Jashwanth", "predicate": "works_on", "object": "AI Marketing Platform"},
    {"subject": "Jashwanth", "predicate": "brother", "object": "Ravi"},
    {"subject": "Ravi", "predicate": "alias", "object": "Annaya"},
    {"subject": "Ravi", "predicate": "alias", "object": "Anna"},
    {"subject": "Jashwanth", "predicate": "uses", "object": "Windows"},
    {"subject": "Bujji", "predicate": "assistant_to", "object": "Jashwanth"},
    {"subject": "Bujji", "predicate": "voice", "object": "Mother's Voice"},
]


@dataclass
class Triplet:
    subject: str
    predicate: str
    object: str

    def to_dict(self) -> dict:
        return {"subject": self.subject, "predicate": self.predicate, "object": self.object}


class KnowledgeGraph:
    """Lightweight persistent personal knowledge graph."""

    def __init__(self, storage_path: Optional[Path] = None):
        self.storage_path = storage_path or (env_setup.DATA_DIR / "knowledge_graph.json")
        self._triplets: List[Triplet] = []
        self._load()

    def _load(self) -> None:
        if not self.storage_path.exists():
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            self._triplets = [Triplet(**t) for t in _DEFAULT_TRIPLETS]
            self._save()
            return
        try:
            with open(self.storage_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                self._triplets = [Triplet(**t) for t in data]
        except Exception as e:
            logger.error("Failed to load knowledge graph: %s", e)
            self._triplets = [Triplet(**t) for t in _DEFAULT_TRIPLETS]

    def _save(self) -> None:
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.storage_path, "w", encoding="utf-8") as f:
                json.dump([t.to_dict() for t in self._triplets], f, indent=2)
        except Exception as e:
            logger.error("Failed to save knowledge graph: %s", e)

    def add_fact(self, subject: str, predicate: str, obj: str) -> None:
        """Add or update a knowledge triplet."""
        s, p, o = subject.strip(), predicate.strip().lower(), obj.strip()
        # Avoid duplicate
        for t in self._triplets:
            if t.subject.lower() == s.lower() and t.predicate == p and t.object.lower() == o.lower():
                return
        self._triplets.append(Triplet(subject=s, predicate=p, object=o))
        self._save()
        logger.info("[KnowledgeGraph] Added triplet: %s - %s -> %s", s, p, o)

    def query(self, entity: str) -> List[Tuple[str, str]]:
        """Return all (predicate, object) or (subject, predicate) connected to entity."""
        e = entity.strip().lower()
        results: List[Tuple[str, str]] = []
        for t in self._triplets:
            if t.subject.lower() == e:
                results.append((t.predicate, t.object))
            elif t.object.lower() == e:
                results.append((f"is_{t.predicate}_of", t.subject))
        return results

    def get_context_for_prompt(self, query: str) -> str:
        """Extract relevant facts for prompt augmentation."""
        words = set(query.lower().split())
        matched_facts: List[str] = []
        for t in self._triplets:
            if (
                t.subject.lower() in words
                or t.object.lower() in words
                or any(w in t.subject.lower() for w in words if len(w) > 3)
            ):
                matched_facts.append(f"{t.subject} {t.predicate} {t.object}")
        if matched_facts:
            return "Known Personal Facts:\n" + "\n".join(f"- {f}" for f in matched_facts[:6])
        return ""


# Global singleton
knowledge_graph = KnowledgeGraph()
