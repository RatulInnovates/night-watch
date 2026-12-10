"""Two-valued condition evaluation and rule ordering."""
import unicodedata

from .features import get
from .keywords import BUILTINS, FEATURES

RANK = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def _norm(s):
    return unicodedata.normalize("NFC", s).lower()


def _same(a, b):
    return type(a) is type(b) and a == b


def leaf(value, op, target):
    if op == "is_missing":
        return value is None
    if value is None:
        return False
    if op in ("eq", "neq"):
        return type(value) is type(target) and (value == target) == (op == "eq")
    if op in ("gt", "gte", "lt", "lte"):
        if type(value) is not int or type(target) is not int:
            return False
        return {"gt": value > target, "gte": value >= target,
                "lt": value < target, "lte": value <= target}[op]
    if not isinstance(target, list):
        return False
    if op == "in":
        return any(_same(value, x) for x in target)
    if op == "not_in":
        return not any(_same(value, x) for x in target)
    if op == "contains_any":
        return type(value) is str and any(type(x) is str and _norm(x) in _norm(value) for x in target)
    return False


def evaluate(cond, lookup):
    if "all" in cond:
        return all(evaluate(c, lookup) for c in cond["all"])
    if "any" in cond:
        return any(evaluate(c, lookup) for c in cond["any"])
    if "not" in cond:
        return not evaluate(cond["not"], lookup)
    return leaf(lookup(cond["fact"]), cond["op"], cond.get("value"))


def fact_names(cond):
    for key in ("all", "any"):
        if key in cond:
            for child in cond[key]:
                yield from fact_names(child)
            return
    if "not" in cond:
        yield from fact_names(cond["not"])
        return
    yield cond["fact"]


def run(rules, default, event, compute):
    """compute(name) returns the value of a built-in fact or feature."""
    ordered = sorted(rules, key=lambda r: (r["priority"], r["id"]))
    facts = {}
    for rule in ordered:
        for name in fact_names(rule["when"]):
            if name not in facts and (name in BUILTINS or name in FEATURES):
                facts[name] = compute(name)

    def lookup(name):
        if name in facts:
            return facts[name]
        if name.startswith("event."):
            return get(event, name[6:])
        return None

    matched = []
    for rule in ordered:
        if evaluate(rule["when"], lookup):
            matched.append(rule)
            if rule["stop"]:
                break
    if not matched:
        return default["decision"], [default["reason"]], [], False, facts

    # Organizer clarification: the strictest matched decision wins, and reasons
    # come only from the matched rules with that decision.
    decision = max((r["then"]["decision"] for r in matched), key=RANK.get)
    reasons = list(dict.fromkeys(r["then"]["reason"] for r in matched
                                 if r["then"]["decision"] == decision and r["then"]["reason"] != "NONE"))
    freeze = decision == "DECLINE" and any(
        r["then"]["decision"] == "DECLINE" and r["then"]["freeze"] for r in matched)
    return decision, reasons or ["NONE"], [r["id"] for r in matched], freeze, facts
