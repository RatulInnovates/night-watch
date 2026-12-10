"""Built-in facts and history features."""
from datetime import date, datetime

from .keywords import FEATURES, MONEY_OUT


def get(event, path):
    for part in path.split("."):
        if not isinstance(event, dict):
            return None
        event = event.get(part)
    return event


def epoch(ts):
    return int(datetime.fromisoformat(ts).timestamp())


def _matches(spec, e):
    return e["type"] in spec["types"] and (spec["where"] is None or spec["where"](e))


def feature(name, event, history):
    """history: list of (epoch, event) in seq order, current event excluded."""
    spec = FEATURES[name]
    key = get(event, spec["key"])
    if key is None:
        return None
    now = epoch(event["ts"])
    window = spec["window"]
    kind, field = spec["kind"], spec["field"]
    hits = []
    for t, e in reversed(history):
        if window is not None and t < now - window * 60:
            break  # ts rises with seq, so everything earlier is outside too
        if _matches(spec, e) and get(e, spec["key"]) == key:
            hits.append((t, e))
            if kind in ("last", "since"):
                break
    if spec["current"] and _matches(spec, event):
        hits.append((now, event))
    if kind == "count":
        return len(hits)
    if kind == "since":
        return (now - hits[0][0]) // 60 if hits else None
    if kind == "last":
        return get(hits[0][1], field) if hits else None
    values = [v for v in (get(e, field) for _, e in hits) if v is not None]
    if kind == "distinct":
        return len({(type(v).__name__, v) for v in values})
    if kind == "sum":
        return sum(values)
    return max(values) if values else None


def builtin(name, event, session):
    etype = event["type"]
    if etype not in MONEY_OUT:
        return None
    if name == "account.balance":
        return session.balances[event["account_id"]]
    if name == "txn.hour":
        return int(event["ts"][11:13])
    if name == "txn.geo_is_home":
        geo = event.get("geo")
        return None if geo is None else geo == event["customer"]["home_geo"]
    if name == "txn.amount_pct_of_monthly_avg":
        return event["amount"] * 100 // max(1, event["customer"]["avg_monthly_out"])
    if etype != "TRANSFER":
        return None
    cp = event["counterparty"]
    if name == "counterparty.is_new":
        return cp["first_seen"] is None
    if name == "counterparty.first_seen_days":
        if cp["first_seen"] is None:
            return None
        return (date.fromisoformat(event["ts"][:10]) - date.fromisoformat(cp["first_seen"])).days
    if name == "counterparty.confirmed_fraud":
        return cp["account_id"] in session.fraud_payees
    if name == "counterparty.mins_since_beneficiary_add":
        for t, e in reversed(session.history):
            if (e["type"] == "BENEFICIARY_ADD" and e["customer"]["id"] == event["customer"]["id"]
                    and e["beneficiary"]["account_id"] == cp["account_id"]):
                return (epoch(event["ts"]) - t) // 60
    return None
