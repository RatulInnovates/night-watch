"""Declarative keyword tables (Rule Language, section 2)."""

EVENT_TYPES = (
    "SESSION_START", "SESSION_END", "RULES_UPDATE", "LOGIN", "DEVICE_CHANGE", "SIM_SWAP",
    "PASSWORD_RESET", "BENEFICIARY_ADD", "ANALYST_VERDICT", "TRANSFER", "MFS_CASHOUT",
    "CARD_TXN", "BILL_PAY", "SALARY_CREDIT", "REMITTANCE_IN",
)
MONEY_IN = ("SALARY_CREDIT", "REMITTANCE_IN")
MONEY_OUT = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")

EVENT_FACTS = frozenset("event." + p for p in (
    "type amount account_id customer.id customer.segment customer.age_band "
    "customer.account_age_days customer.last_active_days customer.avg_monthly_out customer.home_geo "
    "geo device_id rail memo counterparty.account_id counterparty.bank counterparty.name "
    "counterparty.first_seen agent_id card_id merchant.id merchant.category merchant.country "
    "entry_mode biller_category source source_country success old_device_id new_device_id method "
    "beneficiary.account_id beneficiary.bank beneficiary.name ref_seq verdict"
).split())

BUILTINS = frozenset((
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
))

ACC, CUST, CARD, DEV, CP = "account_id", "customer.id", "card_id", "device_id", "counterparty.account_id"
TR, MFS, CTX, BILL, LOGIN = "TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "LOGIN"


def _failed(e):
    return e.get("success") is False


def F(kind, types, key, window=None, field=None, where=None, current=False):
    return dict(kind=kind, types=types, key=key, window=window, field=field, where=where, current=current)


FEATURES = {
    "f.agents_90m": F("distinct", (MFS,), ACC, 90, "agent_id", current=True),
    "f.bills_20m": F("count", (BILL,), ACC, 20),
    "f.card_30m": F("count", (CTX,), CARD, 30),
    "f.card_cnt_5m": F("count", (CTX,), CARD, 5),
    "f.card_count_10m": F("count", (CTX,), CARD, 10),
    "f.card_txn_15m": F("count", (CTX,), CARD, 15),
    "f.card_max_120m": F("max", (CTX,), CARD, 120, "amount", current=True),
    "f.card_max_30m": F("max", (CTX,), CARD, 30, "amount"),
    "f.cash_count_60m": F("count", (MFS,), CUST, 60),
    "f.cash_max_45m": F("max", (MFS,), ACC, 45, "amount"),
    "f.cashouts_10m": F("count", (MFS,), ACC, 10),
    "f.cp_senders_30m": F("distinct", (TR,), CP, 30, "account_id", current=True),
    "f.cust_amt_60m": F("sum", (TR, LOGIN), CUST, 60, "amount"),
    "f.dev_big_60m": F("count", (TR, MFS), DEV, 60, where=lambda e: e.get("amount", 0) >= 10000),
    "f.dev_fail_30m": F("count", (LOGIN,), DEV, 30, where=_failed),
    "f.dev_people_60m": F("distinct", (LOGIN, TR), DEV, 60, "customer.id"),
    "f.devices_60m": F("distinct", (LOGIN,), CUST, 60, "device_id"),
    "f.failed_25m": F("count", (LOGIN,), CUST, 25, where=_failed),
    "f.last_memo": F("last", (TR,), ACC, field="memo"),
    "f.last_out_memo": F("last", (TR, MFS), ACC, field="memo"),
    "f.last_reset_method": F("last", ("PASSWORD_RESET",), CUST, field="method"),
    "f.new_device": F("last", ("DEVICE_CHANGE",), CUST, field="new_device_id"),
    "f.mins_since_device_change": F("since", ("DEVICE_CHANGE",), CUST),
    "f.mins_since_fail": F("since", (LOGIN,), CUST, where=_failed),
    "f.mins_since_login": F("since", (LOGIN,), CUST, where=lambda e: e.get("success") is True),
    "f.mins_since_out": F("since", MONEY_OUT, ACC),
    "f.mins_since_reset": F("since", ("PASSWORD_RESET",), CUST),
    "f.mins_since_sim_swap": F("since", ("SIM_SWAP",), CUST),
    "f.out_cnt_60m": F("count", MONEY_OUT, ACC, 60),
    "f.out_new_sum_90m": F("sum", (TR,), ACC, 90, "amount",
                           where=lambda e: e.get("counterparty", {}).get("first_seen") is None),
    "f.out_sum_30m_inc": F("sum", MONEY_OUT, ACC, 30, "amount", current=True),
    "f.payers_60m": F("distinct", (TR,), CP, 60, "account_id"),
    "f.senders_15m": F("distinct", (TR,), CP, 15, "account_id", current=True),
    "f.senders_to_cp_60m": F("distinct", (TR,), CP, 60, "account_id", current=True),
    "f.small_card_10m": F("count", (CTX,), CARD, 10, where=lambda e: e.get("amount", 101) <= 100),
    "f.tr_max_60m": F("max", (TR,), ACC, 60, "amount"),
}
for n in (20, 30, 45, 60):
    FEATURES[f"f.failed_logins_{n}m"] = F("count", (LOGIN,), CUST, n, where=_failed)
for n in (10, 15, 20, 25, 30):
    FEATURES[f"f.out_count_{n}m"] = F("count", MONEY_OUT, ACC, n)
for n in (15, 30, 60, 90):
    FEATURES[f"f.out_sum_{n}m"] = F("sum", MONEY_OUT, ACC, n, "amount")

KNOWN_FACTS = EVENT_FACTS | BUILTINS | frozenset(FEATURES)
OPERATORS = ("eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing")
DECISIONS = ("APPROVE", "HOLD", "DECLINE")
REASONS = ("ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
           "DORMANT_REACTIVATION", "NONE")

assert len(EVENT_TYPES) == 15 and len(EVENT_FACTS) == 36 and len(BUILTINS) == 8
assert len(FEATURES) == 49, len(FEATURES)
