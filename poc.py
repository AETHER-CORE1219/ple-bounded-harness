# SPDX-License-Identifier: Apache-2.0
"""Deterministic, closed-set engineering smoke harness; not a PLE benchmark score."""

import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext
from typing import Callable


D = Decimal
UNIT = {
    "mm": ("length", D("0.001")), "cm": ("length", D("0.01")), "m": ("length", D("1")),
    "L": ("volume", D("0.001")), "m3": ("volume", D("1")),
    "L/s": ("flow", D("0.001")), "L/min": ("flow", D("0.001") / 60),
    "m3/min": ("flow", D("1") / 60), "m3/s": ("flow", D("1")),
    "s": ("time", D("1")), "min": ("time", D("60")), "h": ("time", D("3600")),
    "W": ("power", D("1")), "kW": ("power", D("1000")),
}
OPS = {
    "area": (("width", "height"), ("length", "length"), "m2", D("1")),
    "fill_time": (("volume", "flow"), ("volume", "flow"), "min", D("60")),
    "energy": (("power", "duration"), ("power", "time"), "kWh", D("3600000")),
    "throughput": (("flow", "duration"), ("flow", "time"), "L", D("0.001")),
}
AMOUNT = re.compile(r"[+]?(?:[0-9]{1,11}(?:\.[0-9]{1,10})?|\.[0-9]{1,10})")


@dataclass(frozen=True)
class Case:
    id: str
    operation: str
    text: str

    @property
    def unit(self):
        return OPS[self.operation][2]


@dataclass(frozen=True)
class Reply:
    text: str
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class Result:
    answer: Decimal | None
    status: str
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    counterexamples: tuple[str, ...] = ()

    @property
    def tokens(self):
        return self.input_tokens + self.output_tokens


Model = Callable[[str, int], Reply]
CASES = (
    Case("panel_actual", "area", "width: 2400 mm\nheight: 1.30 m\nstock width: 2550 mm"),
    Case("clean_fill", "fill_time", "volume: 2.5 m3\nflow: 0.08 m3/min\nmaximum flow: 0.1 m3/min"),
    Case("metered_heat", "energy", "power: 2.4 kW\nduration: 35 min\nmaximum power: 3.6 kW"),
    Case("supply_volume", "throughput", "flow: 1.4 L/s\nduration: 4.5 min\npeak flow: 1.8 L/s"),
    Case("frame_cut", "area", "width: 85 cm\nheight: 1250 mm\nshipping height: 1300 mm"),
    Case("workshop_power", "energy", "power: 750 W\nduration: 2.25 h\nrated input: 1200 W"),
)


def amount(value):
    raw = str(value)
    if not AMOUNT.fullmatch(raw):
        raise ValueError("invalid_decimal")
    num = D(raw)
    if num <= 0:
        raise ValueError("nonpositive_value")
    return num


def source_rows(case):
    labels = OPS[case.operation][0]
    rows = []
    for label in labels:
        pattern = rf"^{re.escape(label)}:[ \t]*([^\s]+)[ \t]+([^\s]+)[ \t]*$"
        dig = re.findall(pattern, case.text, re.MULTILINE | re.IGNORECASE)
        if len(dig) != 1:
            raise ValueError(f"missing_or_conflicting_source:{label}")
        value, unit = dig[0]
        rows.append((amount(value), unit))
    return tuple(rows)


def compute(operation, rows):
    _, dimensions, _, divisor = OPS[operation]
    if len(rows) != 2:
        raise ValueError("requires_two_quantities")
    si = []
    with localcontext() as ctx:
        ctx.prec = 34
        for (value, unit), expected in zip(rows, dimensions, strict=True):
            dimension, scale = UNIT.get(unit, (None, None))
            if dimension != expected:
                raise ValueError("unit_dimension_mismatch")
            si.append(amount(value) * scale)
        raw = si[0] / si[1] if operation == "fill_time" else si[0] * si[1]
        return (raw / divisor).quantize(D("0.000000001")).normalize()


def decode(text):
    if len(text) > 2048:
        raise ValueError("oversize_model_output")
    try:
        return json.loads(text, parse_float=D, parse_int=D)
    except (ValueError, InvalidOperation) as exc:
        raise ValueError("invalid_json") from exc


def validate_plan(case, text):
    try:
        candidate = decode(text)
        if isinstance(candidate, dict) and set(candidate) == {"a", "b"}:
            a, b = candidate["a"], candidate["b"]
            if not all(isinstance(pair, list) and len(pair) == 2 for pair in (a, b)):
                return "wrong_shape", None
            candidate = a + b
        if not isinstance(candidate, list) or len(candidate) != 4:
            return "wrong_shape", None
        rows = ((amount(candidate[0]), candidate[1]), (amount(candidate[2]), candidate[3]))
        expected = source_rows(case)
        for label, row, src in zip(OPS[case.operation][0], rows, expected, strict=True):
            if row != src:
                return f"wrong_source:{label}", None
        return None, rows
    except ValueError as exc:
        return str(exc), None


def rule_only(case):
    try:
        return Result(compute(case.operation, source_rows(case)), "ok")
    except ValueError as exc:
        return Result(None, str(exc))


def run_case(case, mode, model: Model, total_budget=650):
    if mode == "rules":
        return rule_only(case)
    if mode not in ("hybrid", "direct"):
        raise ValueError("unknown_arm")
    labels = OPS[case.operation][0]
    facts = f"Task: compute {case.operation}, output {case.unit}. Use {labels[0]} and {labels[1]}, not reference rows.\n{case.text}"
    action = ('Return compact JSON {"value": number, "unit": string}. Calculate the result.' if mode == "direct"
              else 'Return JSON {"a":[first value, first unit],"b":[second value, second unit]}. Copy those rows without converting.')
    errors = []
    ins = outs = calls = 0
    for attempt in range(1 if mode == "direct" else 2):
        remaining = total_budget - ins - outs
        if remaining < 48:
            return Result(None, "budget_stop", calls, ins, outs, tuple(errors))
        correction = f"\nFix only this failed constraint: {errors[-1]}." if errors else ""
        response = model(f"{facts}\n{action}{correction}", min(88, remaining - 24))
        calls += 1
        ins += response.input_tokens
        outs += response.output_tokens
        if ins + outs > total_budget:
            return Result(None, "actual_budget_exceeded", calls, ins, outs, tuple(errors))
        try:
            if mode == "direct":
                obj = decode(response.text)
                if not isinstance(obj, dict) or obj.get("unit") != case.unit:
                    raise ValueError("invalid_answer")
                answer = amount(obj.get("value"))
            else:
                err, rows = validate_plan(case, response.text)
                if err:
                    errors.append(err)
                    continue
                answer = compute(case.operation, rows)
            return Result(answer, "ok", calls, ins, outs, tuple(errors))
        except ValueError:
            return Result(None, "invalid_answer", calls, ins, outs, tuple(errors))
    return Result(None, "unresolved_counterexample", calls, ins, outs, tuple(errors))


def protocol_result(message):
    """Handle the explicitly supported quantity format with local arithmetic."""
    if not isinstance(message, dict) or message.get("type") != "task" or message.get("protocol") != 1:
        return {"type": "error", "message": "unsupported_protocol"}
    prompt = message.get("instruction")
    if not isinstance(prompt, str) or len(prompt) > 1600:
        return {"type": "done", "final_message": "unsupported_input"}
    match = re.fullmatch(r"operation: ([a-z_]+)\n(.+)", prompt, re.DOTALL)
    if not match or match[1] not in OPS:
        return {"type": "done", "final_message": "unsupported_input"}
    case = Case("protocol", match[1], match[2])
    checked = rule_only(case)
    if checked.answer is not None:
        return {"type": "done", "final_message": f"{checked.answer} {case.unit}"}
    return {"type": "done", "final_message": f"abstained:{checked.status}"}
