"""Request validation and the 400 error codes."""
import json
import re
from datetime import date, datetime

from .keywords import DECISIONS, EVENT_TYPES, MONEY_IN, MONEY_OUT, REASONS


class Invalid(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


MISSING = object()
TS_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\+06:00")
DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _bad():
    raise Invalid("INVALID_FIELD")


def string(v):
    return v if type(v) is str else _bad()


def boolean(v):
    return v if type(v) is bool else _bad()


def integer(minimum=None):
    def check(v):
        if type(v) is not int or (minimum is not None and v < minimum):
            _bad()
        return v
    return check


def enum(*allowed):
    return lambda v: v if type(v) is str and v in allowed else _bad()


def timestamp(v):
    if type(v) is not str or not TS_RE.fullmatch(v):
        _bad()
    try:
        datetime.fromisoformat(v)
    except ValueError:
        _bad()
    return v


def calendar_date(v):
    if type(v) is not str or not DATE_RE.fullmatch(v):
        _bad()
    try:
        date.fromisoformat(v)
    except ValueError:
        _bad()
    return v


class Nullable:
    """key_required: the key must be present, but null is allowed."""
    def __init__(self, check, key_required):
        self.check, self.key_required = check, key_required


def obj(schema):
    """Check an object and keep only the listed fields."""
    def check(v):
        if type(v) is not dict:
            _bad()
        out = {}
        for key, rule in schema.items():
            value = v.get(key, MISSING)
            if isinstance(rule, Nullable):
                if value is MISSING:
                    if rule.key_required:
                        raise Invalid("MISSING_FIELD")
                    continue
                out[key] = None if value is None else rule.check(value)
                continue
            if value is MISSING or value is None:
                raise Invalid("MISSING_FIELD")
            out[key] = rule(value)
        return out
    return check


def array(item):
    return lambda v: [item(x) for x in v] if type(v) is list else _bad()


CUSTOMER = obj(dict(
    id=string, segment=enum("STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"),
    age_band=enum("18-25", "26-35", "36-45", "46-59", "60+"), account_age_days=integer(0),
    last_active_days=integer(0), avg_monthly_out=integer(0), home_geo=string))
PAYEE = dict(account_id=string, bank=string, name=string)
RULESET = obj(dict(
    version=string, default=obj(dict(decision=enum(*DECISIONS), reason=enum(*REASONS))),
    rules=array(obj(dict(id=string, priority=integer(), enabled=boolean, text=string)))))
CONFIG = obj(dict(
    night_start=timestamp, night_end=timestamp, hold_capacity_per_hour=integer(0),
    gap_timeout_ms=integer(0),
    accounts=array(obj(dict(account_id=string, customer_id=string, balance=integer(0)))),
    rules=RULESET))

MEMO = Nullable(string, False)
MONEY = dict(customer=CUSTOMER, account_id=string, amount=integer(1))
SCHEMAS = {
    "SESSION_START": dict(config=CONFIG),
    "SESSION_END": {},
    "RULES_UPDATE": dict(rules=RULESET),
    "LOGIN": dict(customer=CUSTOMER, device_id=string, geo=string, success=boolean),
    "DEVICE_CHANGE": dict(customer=CUSTOMER, old_device_id=string, new_device_id=string),
    "SIM_SWAP": dict(customer=CUSTOMER),
    "PASSWORD_RESET": dict(customer=CUSTOMER, device_id=string, method=string),
    "BENEFICIARY_ADD": dict(customer=CUSTOMER, beneficiary=obj(PAYEE)),
    "ANALYST_VERDICT": dict(ref_seq=integer(1), verdict=enum("FRAUD", "LEGIT")),
    "TRANSFER": dict(MONEY, rail=enum("NPSB", "BEFTN", "RTGS", "INTERNAL"), device_id=string, geo=string,
                     counterparty=obj(dict(PAYEE, first_seen=Nullable(calendar_date, True))), memo=MEMO),
    "MFS_CASHOUT": dict(MONEY, agent_id=string, geo=string, memo=MEMO),
    "CARD_TXN": dict(MONEY, card_id=string, entry_mode=enum("ONLINE", "POS"),
                     merchant=obj(dict(id=string, category=string, country=string))),
    "BILL_PAY": dict(MONEY, biller_category=string),
    "SALARY_CREDIT": dict(MONEY, source=string),
    "REMITTANCE_IN": dict(MONEY, source_country=string),
}
assert set(SCHEMAS) == set(EVENT_TYPES)
ENVELOPE = obj(dict(session_id=string, seq=integer(1)))
TIMES = obj(dict(ts=timestamp, received_at=timestamp))


def _reject(_):
    raise ValueError("non-standard JSON constant")


def parse(raw):
    try:
        data = json.loads(raw.decode("utf-8"), parse_constant=_reject)
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise Invalid("MALFORMED_JSON")
    if type(data) is not dict:
        raise Invalid("MALFORMED_JSON")
    return data


def check(data, sessions):
    """Return the event reduced to its listed fields."""
    head = ENVELOPE(data)
    etype = data.get("type")
    if etype is None:
        raise Invalid("MISSING_FIELD")
    if type(etype) is not str:
        _bad()
    if etype not in SCHEMAS:
        raise Invalid("UNKNOWN_TYPE")
    times = TIMES(data)
    session = sessions.get(head["session_id"])
    if session is None and etype != "SESSION_START":
        raise Invalid("UNKNOWN_SESSION")
    # ASSUMPTION: the PDFs only say seq = 1 is always SESSION_START.
    if etype == "SESSION_START" and head["seq"] != 1:
        _bad()
    event = {**head, **times, "type": etype, **obj(SCHEMAS[etype])(data)}
    if etype in MONEY_IN or etype in MONEY_OUT:
        accounts = session.balances
        if event["account_id"] not in accounts:
            raise Invalid("UNKNOWN_ACCOUNT")
        if event.get("rail") == "INTERNAL" and event["counterparty"]["account_id"] not in accounts:
            raise Invalid("UNKNOWN_ACCOUNT")
    return event
