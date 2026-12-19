"""Rules an appliance publishes with its capabilities.

Two kinds are used: what the selected programme allows (values of programUID) and "triggers",
which change another property once a condition on this one is met.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

PROGRAM = "userSelections/programUID"


def _number(value: Any) -> float | None:
    """'40_CELSIUS' -> 40, 'COLD' -> 0; None when the value has no order."""
    if isinstance(value, (int, float)):
        return float(value)
    if value == "COLD":
        return 0.0
    head = str(value).split("_")[0]
    return float(head) if head.isdigit() else None


def matches(condition: Any, value: Any) -> bool:
    """Evaluate a trigger condition for the current value of its property."""
    if not isinstance(condition, dict):
        return False
    operator = condition.get("operator")
    if operator in ("and", "or"):
        results = [matches(condition.get(k), value) for k in ("operand_1", "operand_2")]
        return all(results) if operator == "and" else any(results)
    if condition.get("operand_1") != "value" or value is None:
        return False
    wanted = condition.get("operand_2")
    if operator == "eq":
        return value == wanted
    if operator == "ne":
        return value != wanted
    a, b = _number(value), _number(wanted)
    if a is None or b is None:
        return False
    return {"lt": a < b, "le": a <= b, "gt": a > b, "ge": a >= b}.get(operator, False)


def triggered(capability: Any, value: Any) -> Iterator[dict[str, Any]]:
    """Actions ({path: changes}) of the triggers that apply to this value."""
    for trigger in (capability or {}).get("triggers") or []:
        if matches(trigger.get("condition"), value):
            yield trigger.get("action") or {}
