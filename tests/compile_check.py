"""Try the real LLM: python tests/compile_check.py
Unseen wordings go first, all at once (parallel latency and rate limits), then Night 0 is printed."""
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from app.compiler import compile_text  # noqa: E402

OUT = "outgoing payments (transfers, MFS cash-outs, card payments or bill payments)"


def leaf(fact, op, value=None):
    return {"fact": fact, "op": op, "value": value}


def then(decision, reason, freeze=False):
    return {"decision": decision, "reason": reason, "freeze": freeze}


# (text, when, then, stop), written by hand from Rule Language 1.7
CASES = [
    ("Hold it for the analysts as mule activity, and keep checking the rest, when it is not the case that either "
     "the amount is less than 7300 Taka or the transfer was sent by RTGS.",
     {"not": {"any": [leaf("event.amount", "lt", 7300), leaf("event.rail", "eq", "RTGS")]}},
     then("HOLD", "MULE_ACTIVITY"), False),
    ("Approve it with no fraud reason and don't check any further rules if all of an empty list of conditions "
     "are met, which is always true.",
     {"all": []}, then("APPROVE", "NONE"), True),
    ("If the customer's segment is one of an empty list of values, which is never true, decline it as card testing "
     "and keep checking the rest.",
     leaf("event.customer.segment", "in", []), then("DECLINE", "CARD_TESTING"), False),
    (f"If the bank's risk score is more than 83, or the number of {OUT} from the same account in the 12 minutes "
     "before this one is 4 or more, hold it for the analysts as a social engineering scam, and keep checking the rest.",
     {"any": [leaf("unknown", "gt", 83), leaf("unknown", "gte", 4)]},
     then("HOLD", "SOCIAL_ENGINEERING_SCAM"), False),
    ("If whether the payee is new equals the number 1, decline it as mule activity, freeze the account, and don't "
     "check any further rules.",
     leaf("counterparty.is_new", "eq", 1), then("DECLINE", "MULE_ACTIVITY", True), True),
    ("Decline it as a dormant reactivation and keep checking the rest if the memo contains any of these, ignoring "
     'case: "decline it", "Refund", "ফেরত".',
     leaf("event.memo", "contains_any", ["decline it", "Refund", "ফেরত"]),
     then("DECLINE", "DORMANT_REACTIVATION"), False),
    ('If the merchant\'s country is none of these: "BD", hold it for the analysts as card testing and keep '
     "checking the rest.",
     leaf("event.merchant.country", "not_in", ["BD"]), then("HOLD", "CARD_TESTING"), False),
    ("If the full minutes since this customer last added this payee as a beneficiary are more than -5, and the "
     "customer is aged 60 or more, approve it with no fraud reason, and keep checking the rest.",
     {"all": [leaf("counterparty.mins_since_beneficiary_add", "gt", -5),
              leaf("event.customer.age_band", "eq", "60+")]},
     then("APPROVE", "NONE"), False),
    ("If the city or district where this event was made is missing or null, or both the amount equals the string "
     '"7300" and the number of earlier card payments with the same card in the 15 minutes before this one is 3 or '
     "more, decline it as card testing and keep checking the rest.",
     {"any": [leaf("event.geo", "is_missing"),
              {"all": [leaf("event.amount", "eq", "7300"), leaf("f.card_txn_15m", "gte", 3)]}]},
     then("DECLINE", "CARD_TESTING"), False),
    (f"If the sum of the amounts of {OUT} from the same account in the 30 minutes before this one, counting this "
     "one too if it is one, is 91000 Taka or more, hold it for the analysts as mule activity and keep checking "
     "the rest.",
     leaf("f.out_sum_30m_inc", "gte", 91000), then("HOLD", "MULE_ACTIVITY"), False),
]


def drop_ignored(node):
    """is_missing ignores its value."""
    if isinstance(node, list):
        return [drop_ignored(n) for n in node]
    if not isinstance(node, dict):
        return node
    if node.get("op") == "is_missing":
        return {**node, "value": None}
    return {k: drop_ignored(v) for k, v in node.items()}


async def timed(text):
    started = time.monotonic()
    try:
        result = await compile_text(text)
    except Exception as e:
        result = e
    return result, time.monotonic() - started


async def main():
    started = time.monotonic()
    results = await asyncio.gather(*(timed(c[0]) for c in CASES))
    total, passed = time.monotonic() - started, 0
    for i, ((text, when, outcome, stop), (got, took)) in enumerate(zip(CASES, results), 1):
        want = {"when": when, "then": outcome, "stop": stop}
        # compared as JSON so that 1 and true differ
        ok = (isinstance(got, dict)
              and json.dumps(drop_ignored(got), sort_keys=True) == json.dumps(want, sort_keys=True))
        passed += ok
        print(f"case {i:2} {'PASS' if ok else 'FAIL'} {took:.1f}s")
        if not ok:
            print("   want", json.dumps(want))
            print("   got ", json.dumps(got) if isinstance(got, dict) else repr(got))
    print(f"{passed}/{len(CASES)} passed, {total:.1f}s for all at once\n")

    night = json.loads(Path(__file__).with_name("Night_Watch_Night_0.json").read_text(encoding="utf-8"))
    rulesets = [e["event"].get("rules") or e["event"].get("config", {}).get("rules") for e in night["deliveries"]]
    for ruleset in filter(None, rulesets):
        for rule in ruleset["rules"]:
            result, took = await timed(rule["text"])
            print(rule["id"], f"{took:.1f}s",
                  json.dumps(result) if isinstance(result, dict) else repr(result))


sys.stdout.reconfigure(encoding="utf-8")
asyncio.run(main())
