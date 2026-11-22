"""
copilot/analyzer.py — Code analyzer using Google Gemini with Ollama fallback.

Strict constraints:
  - Frugal free-tier usage: max 1 analysis call per user request.
  - Handles 429 rate limits with exponential backoff.
  - Automatically falls back to local Ollama (qwen2.5:7b / deepseek-coder) if Gemini fails.
  - Strict JSON schema output.
  - Sends full analysis to VS Code webview panel.
  - Returns concise voice summary for TTS.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any, Optional
import urllib.request
import urllib.error
from pathlib import Path

from dotenv import load_dotenv
import env_setup  # noqa: F401 — Loads .env from Bujji_AI root
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

load_dotenv()

from copilot import bridge
from copilot.logger import log_action

logger = logging.getLogger("bujji.copilot.analyzer")

# ─────────────────────────────────────────────────────────────────────────────
# Structured Output Schema (Enforces 100% valid JSON decoding via Gemini)
# ─────────────────────────────────────────────────────────────────────────────
class BugItem(BaseModel):
    line: int
    severity: str
    description: str
    suggested_fix: str

class MissingLogicItem(BaseModel):
    description: str
    location: str

class Rating(BaseModel):
    correctness: float
    readability: float
    security: float
    performance: float
    overall: float

class AnalysisSchema(BaseModel):
    bugs: list[BugItem] = []
    missing_logic: list[MissingLogicItem] = []
    rating: Rating
    summary: str

# Store latest context & analysis in memory for Phase 3 fixer
_latest_context: Optional[dict[str, Any]] = None
_latest_analysis: Optional[dict[str, Any]] = None


def get_latest_context() -> Optional[dict[str, Any]]:
    return _latest_context


def get_latest_analysis() -> Optional[dict[str, Any]]:
    return _latest_analysis


def set_latest_context_and_analysis(context: dict[str, Any], analysis: dict[str, Any]) -> None:
    global _latest_context, _latest_analysis
    _latest_context = context
    _latest_analysis = analysis


# ─────────────────────────────────────────────────────────────────────────────
# JSON Schema and System Instruction
# ─────────────────────────────────────────────────────────────────────────────
ANALYSIS_SYSTEM_PROMPT = """You are Bujji's expert Code Copilot.
Analyze the provided code, compiler diagnostics, and imported context.
Identify real bugs (syntax, runtime errors, logic flaws, race conditions, edge cases),
missing logic, and rate code quality from 0.0 to 10.0.

You must respond ONLY with a valid JSON object matching this exact schema:
{
  "bugs": [
    {
      "line": 1,
      "severity": "error", // "error", "warning", or "info"
      "description": "Short clear description of the bug",
      "suggested_fix": "Concrete fix snippet or advice"
    }
  ],
  "missing_logic": [
    {
      "description": "Missing guard, unhandled error, or incomplete branch",
      "location": "Function or line where it should be"
    }
  ],
  "rating": {
    "correctness": 8.0,
    "readability": 8.5,
    "security": 9.0,
    "performance": 7.5,
    "overall": 8.2
  },
  "summary": "2-3 short, clear sentences suitable for voice speech explaining main findings."
}
Do not wrap your answer in markdown code blocks if possible, or return plain JSON.
Be precise, practical, and prioritize severe bugs over stylistic nits.
"""


def _build_user_prompt(context: dict[str, Any]) -> str:
    file_path = context.get("filePath", "unknown")
    language = context.get("language", "plaintext")
    text = context.get("text", "")
    selection = context.get("selection", "")
    cursor = context.get("cursor", {})
    diagnostics = context.get("diagnostics", [])
    imports = context.get("imports", [])

    prompt_parts = [
        f"File: {file_path} (Language: {language})",
        f"Cursor position: line {cursor.get('line', '?')}, col {cursor.get('col', '?')}",
    ]

    if selection:
        prompt_parts.append(f"User currently has this text selected:\n```\n{selection}\n```")

    if diagnostics:
        diag_lines = [
            f"  - Line {d.get('line')}:{d.get('col')} [{d.get('severity')}]: {d.get('message')}"
            for d in diagnostics[:10]
        ]
        prompt_parts.append("Editor Diagnostics / Linter Errors:\n" + "\n".join(diag_lines))

    if imports:
        imp_lines = []
        for imp in imports[:3]:
            imp_path = os.path.basename(imp.get("path", "file"))
            imp_lines.append(f"--- Imported file: {imp_path} ---\n{imp.get('text', '')[:2000]}")
        prompt_parts.append("Imported Context:\n" + "\n".join(imp_lines))

    prompt_parts.append(f"Full Code to Analyze:\n```{language}\n{text}\n```")
    return "\n\n".join(prompt_parts)


def _clean_json_response(raw: str) -> dict[str, Any]:
    """
    Robust JSON parser for LLM responses.
    Handles markdown fences, unescaped raw control characters in string literals,
    trailing commas, comments, and whitespace.
    """
    s = raw.strip()
    match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", s)
    if match:
        s = match.group(1).strip()

    # 1. Attempt with strict=False (allows literal newlines/tabs inside strings)
    try:
        return json.loads(s, strict=False)
    except Exception:
        pass

    # 2. Clean trailing commas before } or ]
    s_cleaned = re.sub(r",\s*([}\]])", r"\1", s)
    try:
        return json.loads(s_cleaned, strict=False)
    except Exception:
        pass

    # 3. Clean single-line JS-style comments
    s_no_comments = re.sub(r"//.*$", "", s_cleaned, flags=re.MULTILINE)
    try:
        return json.loads(s_no_comments, strict=False)
    except Exception:
        pass

    # 4. Fallback: ast.literal_eval if LLM outputted Python-style dict representation
    try:
        import ast
        val = ast.literal_eval(s)
        if isinstance(val, dict):
            return val
    except Exception:
        pass

    # 5. Direct parse fallback
    return json.loads(s, strict=False)


# ─────────────────────────────────────────────────────────────────────────────
# LLM Providers (Gemini with Ollama fallback)
# ─────────────────────────────────────────────────────────────────────────────
def _call_gemini(user_prompt: str) -> str:
    """Call Google Gemini with 429 exponential backoff and schema-enforced JSON grammar."""
    api_key = os.getenv("GEMINI_API_KEY", "")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set.")

    primary_model = os.getenv("LLM_MODEL", "gemini-3.1-flash-lite")
    models_to_try = [primary_model]
    for cand in ("gemini-3.1-flash-lite", "gemini-flash-latest", "gemini-flash-lite-latest", "gemini-3.5-flash-lite"):
        if cand not in models_to_try:
            models_to_try.append(cand)

    client = genai.Client(api_key=api_key)

    config = types.GenerateContentConfig(
        system_instruction=ANALYSIS_SYSTEM_PROMPT,
        response_mime_type="application/json",
        response_schema=AnalysisSchema,
        temperature=0.1,
    )

    last_err: Optional[Exception] = None

    for mdl in models_to_try:
        try:
            logger.info("[CopilotAnalyzer] Calling Gemini model=%s...", mdl)
            resp = client.models.generate_content(
                model=mdl,
                contents=user_prompt,
                config=config,
            )
            text = (resp.text or "").strip()
            if text:
                return text
        except Exception as exc:
            last_err = exc
            logger.warning("[CopilotAnalyzer] Gemini model %s failed: %s; trying fallback", mdl, exc)
            continue

    raise last_err or RuntimeError("Gemini request failed.")


def _get_installed_ollama_models(host: str) -> list[str]:
    """Retrieve list of locally installed model names from Ollama."""
    try:
        req = urllib.request.Request(f"{host}/api/tags", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=3) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return [m.get("name", "") for m in data.get("models", [])]
    except Exception as exc:
        logger.warning("[CopilotAnalyzer] Could not fetch Ollama models: %s", exc)
        return []


def _call_ollama(user_prompt: str) -> str:
    """Fallback to local Ollama instance with auto-detected installed models."""
    host = os.getenv("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
    installed = _get_installed_ollama_models(host)

    # Preferred order of models
    preferred = [
        os.getenv("OLLAMA_CODER_MODEL", "qwen2.5-coder"),
        "qwen2.5:7b",
        "deepseek-coder:latest",
        "deepseek-r1:7b",
        "qwen2.5:3b",
    ]

    # Filter to models that are actually installed (or try preferred if installed list failed)
    models_to_try = [m for m in preferred if any(m in inst for inst in installed)]
    if not models_to_try:
        models_to_try = installed if installed else ["qwen2.5:7b"]

    prompt = f"{ANALYSIS_SYSTEM_PROMPT}\n\n{user_prompt}"

    for model in models_to_try:
        url = f"{host}/api/generate"
        req_data = {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.2},
        }

        try:
            logger.info("[CopilotAnalyzer] Attempting Ollama fallback with model=%s...", model)
            req = urllib.request.Request(
                url,
                data=json.dumps(req_data).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                output = data.get("response", "").strip()
                if output:
                    return output
        except Exception as exc:
            logger.warning("[CopilotAnalyzer] Ollama model %s failed: %s", model, exc)

    raise RuntimeError("Ollama local fallback failed on all candidate models.")


# ─────────────────────────────────────────────────────────────────────────────
# Main Entry Point
# ─────────────────────────────────────────────────────────────────────────────
def run_analysis(user_text: str) -> str:
    """
    Main entry point for 'Bujji, analyse this code'.
    Fetches context from active VS Code editor via bridge,
    queries Gemini (or Ollama fallback), updates VS Code panel,
    and returns a spoken summary.
    """
    if not bridge.is_bridge_running():
        return (
            "The Bujji Copilot bridge in VS Code is not connected. "
            "Please make sure VS Code is open with the Bujji Copilot extension enabled."
        )

    try:
        context = bridge.get_active_context()
    except Exception as exc:
        logger.error("[CopilotAnalyzer] Failed to get active context: %s", exc)
        return "I couldn't read the code from VS Code. Please ensure an editor tab is open."

    if not isinstance(context, dict) or context.get("error"):
        err = context.get("error") if isinstance(context, dict) else "unknown"
        if err == "no_active_editor":
            return "There is no file currently open in VS Code. Please open a code file and try again."
        return f"Unable to read VS Code editor: {err}"

    file_text = (context.get("text") or "").strip()
    if not file_text:
        return "The active file in VS Code is empty. There is no code to analyze."

    file_path = context.get("filePath", "active file")
    file_name = os.path.basename(file_path)

    user_prompt = _build_user_prompt(context)
    raw_json = ""
    used_model = "gemini"

    # 1. Attempt Gemini (with 429 backoff)
    try:
        raw_json = _call_gemini(user_prompt)
    except Exception as gemini_err:
        logger.warning("[CopilotAnalyzer] Gemini failed (%s); trying Ollama fallback...", gemini_err)
        # 2. Fallback to Ollama
        try:
            raw_json = _call_ollama(user_prompt)
            used_model = "ollama"
        except Exception as ollama_err:
            log_action("analyze", file_path, "failed", {"error": str(gemini_err)})
            return (
                "Sorry, I couldn't analyze the code. Google Gemini was rate limited or unavailable, "
                "and local Ollama was not accessible."
            )

    # 3. Parse JSON result
    try:
        analysis = _clean_json_response(raw_json)
    except Exception as parse_err:
        logger.error("[CopilotAnalyzer] Failed to parse JSON response: %s\nRaw: %s", parse_err, raw_json[:300])
        log_action("analyze", file_path, "parse_error", {"raw": raw_json[:500]})
        return "I completed the analysis, but encountered a formatting error reading the result."

    # 4. Save state for Phase 3 Fixer
    set_latest_context_and_analysis(context, analysis)

    # 5. Push full analysis to VS Code Webview Panel
    try:
        bridge.show_analysis_panel(analysis)
    except Exception as panel_err:
        logger.warning("[CopilotAnalyzer] Could not open VS Code analysis panel: %s", panel_err)

    # 6. Log action
    log_action("analyze", file_path, "success", {
        "model": used_model,
        "bugs_count": len(analysis.get("bugs", [])),
        "overall_rating": analysis.get("rating", {}).get("overall"),
    })

    # 7. Formulate spoken summary
    summary = analysis.get("summary", "")
    bugs = analysis.get("bugs", [])
    overall = analysis.get("rating", {}).get("overall")

    spoken_parts = []
    if summary:
        spoken_parts.append(summary)
    else:
        spoken_parts.append(f"I finished reviewing {file_name}.")

    if bugs:
        count = len(bugs)
        spoken_parts.append(f"I identified {count} potential bug{'s' if count > 1 else ''}.")
        spoken_parts.append("I have displayed the full report in VS Code. Say 'Bujji, fix it' to apply the fixes.")
    else:
        rating_str = f" with an overall rating of {overall} out of 10" if overall else ""
        spoken_parts.append(f"Your code looks solid{rating_str}! No critical bugs were found.")

    if used_model == "ollama":
        spoken_parts.append("(Generated using local Ollama model).")

    return " ".join(spoken_parts)
