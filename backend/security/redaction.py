"""
backend/security/redaction.py -- PII and Secret Redaction Filter.

Redacts phone numbers (showing only the last 2 digits), API keys, bearer tokens,
passwords, cookies, and excludes message bodies at INFO level.
"""
from __future__ import annotations

import logging
import re
from typing import Any

# Phone numbers (E.164 and local 10-digit Indian numbers)
PHONE_REGEX = re.compile(r'(\+?91[\s\-]?[6-9]\d{9}|\b[6-9]\d{9}\b|\+\d{1,3}[\s\-]?\d{6,14})')

# API keys and secrets
BEARER_REGEX = re.compile(r'(Bearer\s+)[A-Za-z0-9\-\._~\+\/]+=*', re.IGNORECASE)
JWT_REGEX = re.compile(r'\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b')
GEMINI_KEY_REGEX = re.compile(r'\bAIza[0-9A-Za-z\-_]{35}\b')
MASKED_API_KEY_REGEX = re.compile(r'\bAIza[0-9A-Za-z\-_]{2,}\.{2,}[0-9A-Za-z\-_]{2,}\b')
OPENAI_KEY_REGEX = re.compile(r'\bsk-[a-zA-Z0-9_-]{20,}\b')
GROQ_KEY_REGEX = re.compile(r'\bgsk_[a-zA-Z0-9_-]{20,}\b')
GH_TOKEN_REGEX = re.compile(r'\bghp_[a-zA-Z0-9]{20,}\b')
PARAM_SECRET_REGEX = re.compile(
    r'(password|secret|token|api[-_]?key|cookie|x-admin-key)\s*[:=]\s*([\'"][^\'"]+[\'"]|[^\s,&]+)',
    re.IGNORECASE,
)
URL_TEXT_PARAM_REGEX = re.compile(r'([?&]text=)([^&\s\'"]+)', re.IGNORECASE)

# Quoted message bodies
QUOTED_BODY_REGEX = re.compile(r'(?:message|text|body|prompt)\s*[:=]\s*([\'"])(.*?)\1', re.IGNORECASE)
INIT_MSG_BODY_REGEX = re.compile(r'(Initiating message to\s+[^:]+:\s*)([\'"])(.*?)\2', re.IGNORECASE)


def mask_phone_number(match: re.Match) -> str:
    raw = match.group(0)
    digits = re.sub(r'\D', '', raw)
    if len(digits) >= 2:
        return f"+91 ******{digits[-2:]}"
    return "******"


def redact_text(text: str, level: int = logging.INFO) -> str:
    """
    Applies redaction rules to a string:
    - Phone numbers -> +91 ******<last 2 digits>
    - Secrets / API keys / Tokens -> [REDACTED]
    - URL-encoded message text params -> text=[REDACTED]
    - Message bodies at INFO level -> [message body masked, len=N]
    """
    if not isinstance(text, str):
        text = str(text)

    # 1. Redact URL-encoded message bodies before other patterns
    text = URL_TEXT_PARAM_REGEX.sub(r'\1[REDACTED]', text)

    # 2. Redact phone numbers
    text = PHONE_REGEX.sub(mask_phone_number, text)

    # 3. Redact secrets
    text = BEARER_REGEX.sub(r'\1[REDACTED]', text)
    text = JWT_REGEX.sub('[JWT_TOKEN_REDACTED]', text)
    text = GEMINI_KEY_REGEX.sub('[API_KEY_REDACTED]', text)
    text = MASKED_API_KEY_REGEX.sub('[API_KEY_REDACTED]', text)
    text = OPENAI_KEY_REGEX.sub('[API_KEY_REDACTED]', text)
    text = GROQ_KEY_REGEX.sub('[API_KEY_REDACTED]', text)
    text = GH_TOKEN_REGEX.sub('[API_KEY_REDACTED]', text)
    text = PARAM_SECRET_REGEX.sub(r'\1=[REDACTED]', text)

    # 4. Message body exclusion at INFO level (or higher, unless DEBUG)
    if level >= logging.INFO:
        def mask_body(m: re.Match) -> str:
            content = m.group(2)
            prefix = m.group(0).split(m.group(1))[0]
            quote = m.group(1)
            return f"{prefix}{quote}[message body masked, len={len(content)}]{quote}"

        def mask_init_body(m: re.Match) -> str:
            prefix, quote, content = m.group(1), m.group(2), m.group(3)
            return f"{prefix}{quote}[message body masked, len={len(content)}]{quote}"

        text = QUOTED_BODY_REGEX.sub(mask_body, text)
        text = INIT_MSG_BODY_REGEX.sub(mask_init_body, text)

    return text


class PIIRedactionFilter(logging.Filter):
    """Logging filter that intercepts and sanitizes log record messages."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if isinstance(record.msg, str):
                record.msg = redact_text(record.msg, level=record.levelno)
            if record.args:
                if isinstance(record.args, dict):
                    record.args = {
                        k: redact_text(v, level=record.levelno) if isinstance(v, str) else v
                        for k, v in record.args.items()
                    }
                elif isinstance(record.args, (list, tuple)):
                    record.args = tuple(
                        redact_text(arg, level=record.levelno) if isinstance(arg, str) else arg
                        for arg in record.args
                    )
        except Exception:
            # Redaction failure must never crash the application logging
            pass
        return True
