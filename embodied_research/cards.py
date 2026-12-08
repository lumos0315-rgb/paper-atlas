"""Read a JSON answer returned by the research model."""

import json
import re


def parse_json_answer(answer):
    text = answer.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    return json.loads(text)
