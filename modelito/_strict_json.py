"""Strict native protocol JSON without duplicate keys or non-finite numbers."""

import json
import math
from typing import Any


def loads(value: str | bytes) -> Any:
    def unique_object(pairs):
        result = {}
        for key, item in pairs:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = item
        return result

    def invalid_constant(_value):
        raise ValueError("Non-finite JSON number")

    def finite_float(number):
        parsed = float(number)
        if not math.isfinite(parsed):
            raise ValueError("Non-finite JSON number")
        return parsed

    return json.loads(
        value,
        object_pairs_hook=unique_object,
        parse_constant=invalid_constant,
        parse_float=finite_float,
    )
