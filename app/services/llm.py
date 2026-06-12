import json
import logging
from typing import List, Dict, Any, Optional

from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential,
    retry_if_exception_type,
)
import google.generativeai as genai
from app.core.config import settings

logger = logging.getLogger(__name__)

VALID_CATEGORIES = [
    "Food", "Shopping", "Travel", "Transport",
    "Utilities", "Cash Withdrawal", "Entertainment", "Other",
]


def _get_model():
    genai.configure(api_key=settings.GEMINI_API_KEY)
    return genai.GenerativeModel("gemini-2.5-flash")


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=8),
    retry=retry_if_exception_type(Exception),
    reraise=True,
)
def _call_gemini(prompt: str) -> str:
    model = _get_model()
    response = model.generate_content(prompt)
    return response.text


def _strip_fences(raw: str) -> str:
    """Remove markdown code fences that Gemini sometimes adds."""
    return raw.strip().lstrip("```json").lstrip("```").rstrip("```").strip()


def classify_merchants_batch(merchants: List[str]) -> Dict[str, str]:
    """
    Batch-classify merchant names → category.
    Makes ONE Gemini call for all merchants (not one call per row).
    Returns {merchant_name: category}.
    Raises on total failure (caller handles retry/llm_failed logic).
    """
    if not merchants:
        return {}

    unique = list(dict.fromkeys(merchants))  # deduplicate, preserve order
    merchant_list = "\n".join(f"- {m}" for m in unique)
    cats = ", ".join(VALID_CATEGORIES)

    prompt = f"""You are a financial transaction categorizer for an Indian payment platform.

Classify each merchant below into exactly one category from this list: {cats}

Merchants:
{merchant_list}

Rules:
- Swiggy, Zomato, Dominos → Food
- Ola, Uber → Transport
- IRCTC, MakeMyTrip, BookMyShow → Travel or Entertainment as appropriate
- Jio Recharge, HDFC ATM → Utilities or Cash Withdrawal as appropriate
- Amazon, Flipkart → Shopping

Respond ONLY with a valid JSON array. No explanation, no markdown fences.
Format: [{{"merchant": "Name", "category": "Category"}}, ...]
"""
    raw = _call_gemini(prompt)
    cleaned = _strip_fences(raw)

    try:
        data = json.loads(cleaned)
        result = {}
        for item in data:
            m = item.get("merchant", "").strip()
            c = item.get("category", "Other").strip()
            if c not in VALID_CATEGORIES:
                c = "Other"
            result[m] = c
        return result
    except (json.JSONDecodeError, TypeError, AttributeError) as e:
        logger.error(f"LLM classification parse error: {e}\nRaw response: {raw}")
        raise ValueError(f"JSON parse failed: {e}")


def generate_summary(stats: Dict[str, Any]) -> Dict[str, Any]:
    """
    Generate a narrative summary + risk_level from aggregated job stats.
    Returns dict with 'risk_level' and 'narrative'.
    Raises on total failure.
    """
    prompt = f"""You are a financial risk analyst reviewing a set of Indian payment transactions.

Here are the aggregated statistics:
{json.dumps(stats, indent=2)}

Based on these statistics, produce a spending summary and risk assessment.

Respond ONLY with a valid JSON object (no markdown, no code fences) with exactly these fields:
- "risk_level": one of "low", "medium", or "high"
- "narrative": 2-3 sentences summarising spending patterns and flagging any concerns

Risk guidance:
- high: anomaly_count >= 5 OR large outlier amounts detected
- medium: anomaly_count 1-4 OR mix of currencies
- low: no anomalies, clean data

Example output:
{{"risk_level": "medium", "narrative": "Spending is concentrated in food and shopping categories. Two anomalous high-value transactions were detected which may warrant review. Currency inconsistencies in USD transactions with domestic merchants are also flagged."}}
"""
    raw = _call_gemini(prompt)
    cleaned = _strip_fences(raw)

    try:
        data = json.loads(cleaned)
        if data.get("risk_level") not in ("low", "medium", "high"):
            data["risk_level"] = "medium"
        return data
    except (json.JSONDecodeError, TypeError, AttributeError) as e:
        logger.error(f"LLM summary parse error: {e}\nRaw: {raw}")
        raise ValueError(f"JSON parse failed: {e}")
