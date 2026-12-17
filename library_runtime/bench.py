"""Small reproducible tests. Responses are data only. Never run model-generated test code."""
import json
import time
from .provider_http import generate, ProviderError

PROMPT = """Respond only with a JSON object. Use the five named keys, integer values.
coding: What is sum(i*i for i in range(1, 6) if i % 2)?
reviewer: A claim says a list was sorted ascending. In [1,3,7,6,9] what is the zero-based
index of the first value smaller than its predecessor?
research: Source 1 speculates. Source 2 cites the primary study. Source 3 is the primary study.
Which source number should be inspected first to verify the actual sample size?
archivist: An old record 12 is replaced by record 18. An unrelated record 21 was added later.
Which record ID should be retrieved for the current fact?
systems: A process runs from 10:58 to 11:07 on the same day. How many minutes elapsed?
reasoning: A bat and ball cost $1.10 total. The bat costs $1.00 more than the ball.
What is the cost of the ball in cents?"""
EXPECTED = {"coding": 35, "reviewer": 3, "research": 3, "archivist": 18, "systems": 9, "reasoning": 42}


def grade(answer):
    value = json.loads(answer.strip().removeprefix("```json").removesuffix("```").strip())
    return [k for k, v in EXPECTED.items() if value.get(k) == v]


def measure(item, call=generate):
    start = time.monotonic()
    limits = {}
    result = {"tested": int(time.time()), "observed": limits, "passes": [], "retry": 0, "error": ""}
    try:
        result["passes"] = grade(call(item, PROMPT, limits))
        if len(result["passes"]) < 3:
            result.update(error="Too few correct answers", retry=int(time.time()) + 86400)
    except Exception as e:
        result.update(error=str(e) if isinstance(e, ProviderError) else type(e).__name__,
                      retry=getattr(e, "until", int(time.time()) + 7200))
    result["ms"] = round((time.monotonic() - start) * 1000)
    return result
