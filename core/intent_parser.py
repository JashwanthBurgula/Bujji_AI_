import json
from pydantic import BaseModel, Field
from typing import Dict, List, Optional
from loguru import logger
from core.llm_engine import llm

class Intent(BaseModel):
    text: str
    language: str
    category: str
    action: str
    entities: Dict = Field(default_factory=dict)
    confidence: float
    requires_tools: List[str] = Field(default_factory=list)
    requires_web: bool = False
    is_question: bool = False
    sentiment: str = 'neutral'

class IntentParser:
    def __init__(self):
        self.categories = ['computer', 'file', 'browser', 'weather', 'memory', 'calendar', 'note', 'code', 'general', 'automation']

    def parse(self, text: str, language: str = 'auto') -> Intent:
        if language == 'auto':
            language = llm.detect_language(text)

        # Keyword-based fast path
        fast_intent = self._fast_parse(text, language)
        if fast_intent:
            return fast_intent

        prompt = f"""
Analyze the following text and extract the intent into JSON format.
Text: "{text}"

The JSON should have these fields:
- category: one of {self.categories}
- action: specific action (e.g., 'open_app', 'search_web')
- entities: dictionary of extracted entities (e.g., {{"app": "chrome"}})
- confidence: float between 0 and 1
- requires_tools: list of tool names needed
- requires_web: boolean
- is_question: boolean
- sentiment: 'positive', 'negative', or 'neutral'

Respond ONLY with the JSON object.
"""
        system_prompt = "You are an intent parsing engine. Return only valid JSON."
        try:
            response = llm.generate(prompt=prompt, system=system_prompt, stream=False)
            
            # Basic cleanup in case of markdown formatting
            if "```json" in response:
                response = response.split("```json")[1].split("```")[0].strip()
            elif "```" in response:
                response = response.split("```")[1].split("```")[0].strip()
                
            data = json.loads(response)
            
            return Intent(
                text=text,
                language=language,
                category=data.get('category', 'general'),
                action=data.get('action', 'unknown'),
                entities=data.get('entities', {}),
                confidence=float(data.get('confidence', 0.5)),
                requires_tools=data.get('requires_tools', []),
                requires_web=bool(data.get('requires_web', False)),
                is_question=bool(data.get('is_question', False)),
                sentiment=data.get('sentiment', 'neutral')
            )
        except Exception as e:
            logger.error(f"Error parsing intent with LLM: {e}")
            return Intent(
                text=text,
                language=language,
                category=self.classify_category(text),
                action='unknown',
                entities={},
                confidence=0.1,
                requires_tools=[],
                requires_web=False,
                is_question="?" in text,
                sentiment='neutral'
            )

    def classify_category(self, text: str) -> str:
        text_lower = text.lower()
        if any(word in text_lower for word in ['open', 'close', 'run', 'app', 'system']):
            return 'computer'
        elif any(word in text_lower for word in ['weather', 'temperature', 'rain']):
            return 'weather'
        elif any(word in text_lower for word in ['search', 'google', 'browser', 'web']):
            return 'browser'
        elif any(word in text_lower for word in ['remember', 'recall', 'what did i say']):
            return 'memory'
        elif any(word in text_lower for word in ['file', 'folder', 'directory']):
            return 'file'
        return 'general'

    def _fast_parse(self, text: str, language: str) -> Optional[Intent]:
        text_lower = text.lower()
        if text_lower.startswith("open "):
            app = text_lower[5:].strip()
            return Intent(
                text=text,
                language=language,
                category='computer',
                action='open_app',
                entities={'app': app},
                confidence=0.9,
                requires_tools=['system_tool'],
                requires_web=False,
                is_question=False,
                sentiment='neutral'
            )
        return None

intent_parser = IntentParser()
