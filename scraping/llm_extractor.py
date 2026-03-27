"""
Local LLM extraction via Ollama.

Sends cleaned HTML + a natural-language query to a locally-running model
(default: qwen2.5:7b) and returns a structured dict of extracted fields.

Data never leaves the machine.  Zero API cost.  Graceful fallback when
Ollama is not running or the requested model is not present.
"""

from __future__ import annotations

import json
import re
from typing import Optional

from utils.logger import logger

# ─── System prompt ─────────────────────────────────────────────────────────────
_SYSTEM_PROMPT = """\
You are a precision data extraction engine. Given HTML content and a natural-language \
query, extract exactly the fields the user requested.

Rules:
1. Return ONLY a valid JSON object — no explanation, no markdown, no code fences.
2. Keys are the field names from the query (use the user's exact wording, lowercase).
3. If a field cannot be found, set it to null.
4. NEVER invent or hallucinate data.
5. For prices, preserve the original format including the currency symbol.
6. If multiple instances of a field exist, return a JSON array for that key.
7. Strip all surrounding whitespace from extracted values.

Example query : "Get the product name, price, and availability"
Example output: {"product name": "Sony WH-1000XM5", "price": "$279.99", "availability": "In Stock"}\
"""

# ─── HTML cleaning ─────────────────────────────────────────────────────────────
_SCRIPT_RE  = re.compile(r'<script[^>]*>.*?</script>', re.DOTALL | re.IGNORECASE)
_STYLE_RE   = re.compile(r'<style[^>]*>.*?</style>',  re.DOTALL | re.IGNORECASE)
_COMMENT_RE = re.compile(r'<!--.*?-->',                re.DOTALL)
_TAG_RE     = re.compile(r'<[^>]+>')
_WS_RE      = re.compile(r'\s+')


def clean_html(html_source: str, max_chars: int = 14000) -> str:
    """Strip scripts/styles/comments, collapse whitespace, truncate."""
    s = _SCRIPT_RE.sub('', html_source)
    s = _STYLE_RE.sub('', s)
    s = _COMMENT_RE.sub('', s)
    # Keep tag structure — the model benefits from seeing element names
    s = _WS_RE.sub(' ', s).strip()
    if len(s) > max_chars:
        s = s[:max_chars] + '…[truncated]'
    return s


# ─── Availability checks ───────────────────────────────────────────────────────
def is_ollama_available() -> bool:
    """Return True if Ollama daemon is reachable (regardless of models)."""
    try:
        import ollama
        ollama.list()
        return True
    except Exception:
        return False


def get_available_models() -> list[str]:
    """Return names of locally-installed Ollama models, or []."""
    try:
        import ollama
        resp = ollama.list()
        # ollama ≥0.2 returns an object with a .models attribute
        models = getattr(resp, 'models', None) or resp.get('models', [])
        return [getattr(m, 'model', m.get('name', '')) for m in models]
    except Exception:
        return []


def best_available_model(preferred: str = "qwen2.5:7b") -> Optional[str]:
    """
    Return *preferred* if installed, else the first available model, else None.
    Tries common small extraction-capable models as fallback chain.
    """
    installed = get_available_models()
    if not installed:
        return None
    # Exact match first
    if preferred in installed:
        return preferred
    # Prefix match (e.g. "qwen2.5" matches "qwen2.5:7b")
    prefix = preferred.split(":")[0]
    for m in installed:
        if m.startswith(prefix):
            return m
    # Fallback chain for extraction tasks
    fallbacks = ["qwen2.5", "phi3", "phi-3", "llama3", "mistral", "gemma"]
    for fb in fallbacks:
        for m in installed:
            if m.startswith(fb):
                return m
    return installed[0]


# ─── Core extraction ───────────────────────────────────────────────────────────
def extract_with_llm(
    html_source: str,
    nl_query: str,
    model: str = "qwen2.5:7b",
    url: str = "",
) -> Optional[dict]:
    """
    Extract structured data from HTML using a local LLM via Ollama.

    Parameters
    ----------
    html_source : Raw HTML of the target page.
    nl_query    : Plain-English description of what to extract,
                  e.g. "product name, price, stock status".
    model       : Ollama model tag.  Falls back via best_available_model().
    url         : Used only for logging.

    Returns
    -------
    dict mapping field names → extracted values, or None on failure.
    """
    if not nl_query.strip():
        return None

    try:
        import ollama  # noqa: F401 — fail fast if not installed
    except ImportError:
        logger.warning("ollama package not installed — run: pip install ollama")
        return None

    # Resolve model
    actual_model = best_available_model(model)
    if actual_model is None:
        logger.warning("No Ollama models available — pull one with: ollama pull qwen2.5:7b")
        return None
    if actual_model != model:
        logger.info(f"LLM: using '{actual_model}' (requested '{model}')")

    cleaned = clean_html(html_source)

    user_message = (
        f"Query: {nl_query}\n\n"
        f"HTML Content:\n{cleaned}\n\n"
        "Extract the requested fields and return as JSON only."
    )

    try:
        import ollama as _ollama
        response = _ollama.chat(
            model=actual_model,
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user",   "content": user_message},
            ],
            options={"temperature": 0.05, "num_predict": 1024},
        )

        raw = response["message"]["content"].strip()

        # Strip accidental markdown code fences
        raw = re.sub(r'^```(?:json)?\s*', '', raw, flags=re.MULTILINE)
        raw = re.sub(r'\s*```$',          '', raw, flags=re.MULTILINE)
        raw = raw.strip()

        # Find the first JSON object in the response
        match = re.search(r'\{.*\}', raw, re.DOTALL)
        if match:
            raw = match.group(0)

        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            logger.warning(f"LLM returned non-dict JSON for {url or 'page'}")
            return None

        # Filter out null values for cleaner output
        result = {k: v for k, v in parsed.items() if v is not None}
        logger.info(f"LLM extracted {len(result)} field(s) from {url or 'page'} via {actual_model}")
        return result

    except json.JSONDecodeError as exc:
        logger.warning(f"LLM returned invalid JSON ({exc}) — raw: {raw[:200]}")
        return None
    except Exception as exc:
        logger.warning(f"LLM extraction failed: {exc}")
        return None


# ─── Batch extraction (multi-page) ────────────────────────────────────────────
def extract_batch(
    pages: list[tuple[str, str]],  # [(html, url), ...]
    nl_query: str,
    model: str = "qwen2.5:7b",
) -> list[tuple[str, dict]]:
    """
    Run extract_with_llm over multiple pages.
    Returns [(url, result_dict), ...] for pages that yielded results.
    """
    out = []
    for html_source, url in pages:
        result = extract_with_llm(html_source, nl_query, model=model, url=url)
        if result:
            out.append((url, result))
    return out
