"""Applies one in-order event to a session."""
from . import evaluator
from .compiler import CompileError, compile_ruleset
from .features import builtin, epoch, feature
from .keywords import FEATURES, MONEY_IN, MONEY_OUT


def ack():
    return 200, {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


async def _load_rules(session, ruleset):
    try:
        rules = await compile_ruleset(ruleset)
    except CompileError:
        return 422, {"error": "COMPILATION_FAILED"}
    session.rules, session.default = rules, ruleset["default"]
    return ack()


def _verdict(session, event):
    ref, fraud = event["ref_seq"], event["verdict"] == "FRAUD"
    if fraud and ref in session.transfers:
        session.fraud_payees.add(session.transfers[ref])
    hold = session.holds.pop(ref, None)
    if hold:
        account, amount, receiver = hold
        if fraud:
            session.balances[account] += amount
        elif receiver:
            session.balances[receiver] += amount


def _money(session, event):
    account, amount = event["account_id"], event["amount"]
    etype = event["type"]
    receiver = event["counterparty"]["account_id"] if event.get("rail") == "INTERNAL" else None
    matched, actions, facts, why = [], [], None, ""

    if etype in MONEY_IN:
        session.balances[account] += amount
        decision, reasons, why = "APPROVE", ["NONE"], "Incoming money is always credited."
    elif account in session.frozen:
        decision, reasons, why = "DECLINE", ["ACCOUNT_FROZEN"], "The source account is frozen."
    elif session.balances[account] < amount:
        decision, reasons, why = "DECLINE", ["INSUFFICIENT_FUNDS"], "Available balance is below the amount."
    else:
        def compute(name):
            if name in FEATURES:
                return feature(name, event, session.history)
            return builtin(name, event, session)

        decision, reasons, matched, freeze, facts = evaluator.run(
            session.rules, session.default, event, compute)
        why = f"Matched rules: {', '.join(matched)}." if matched else "No rule matched; default applied."
        if decision == "HOLD":
            hour = event["ts"][:13]
            if session.holds_used.get(hour, 0) >= session.capacity:
                decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
                why += " Hold capacity for this hour is used up."
            else:
                session.holds_used[hour] = session.holds_used.get(hour, 0) + 1
        if freeze and decision == "DECLINE":
            session.frozen.add(account)
            actions = [{"type": "FREEZE", "account_id": account}]
        if decision in ("APPROVE", "HOLD"):
            session.balances[account] -= amount
        if decision == "HOLD":
            session.holds[event["seq"]] = (account, amount, receiver)
        elif decision == "APPROVE" and receiver:
            session.balances[receiver] += amount

    body = {"decision": decision, "reason_codes": reasons, "matched_rules": matched, "actions": actions,
            "balance_after": session.balances[account]}
    if facts is not None:
        body["facts"] = facts
        why += " Facts: " + ", ".join(f"{k}={v!r}" for k, v in facts.items()) + "." if facts else ""
    body["explanation"] = f"{decision}: {why}"
    return 200, body


async def apply(session, event):
    etype = event["type"]
    if etype == "SESSION_START":
        result = await _load_rules(session, event["config"]["rules"])
    elif etype == "RULES_UPDATE":
        result = await _load_rules(session, event["rules"])
    elif etype in MONEY_IN or etype in MONEY_OUT:
        result = _money(session, event)
    else:
        if etype == "ANALYST_VERDICT":
            _verdict(session, event)
        result = ack()
    if etype == "TRANSFER":
        session.transfers[event["seq"]] = event["counterparty"]["account_id"]
    session.history.append((epoch(event["ts"]), event))
    return result
