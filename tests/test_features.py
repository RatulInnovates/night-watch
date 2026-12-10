"""Phase 2: features and built-ins. TABLE is transcribed from Rule Language section 2, not from the code."""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent.parent))
from app.features import builtin, epoch, feature
from app.keywords import BUILTINS, EVENT_FACTS, EVENT_TYPES, FEATURES

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=timezone(timedelta(hours=6)))
OUT = "TRANSFER MFS_CASHOUT CARD_TXN BILL_PAY"
ACC, CUST, CARD, DEV, PAYEE = "account_id", "customer.id", "card_id", "device_id", "counterparty.account_id"

# name: (kind, event types, key, window, field, current event counts)
TABLE = {
    "agents_90m": ("distinct", "MFS_CASHOUT", ACC, 90, "agent_id", True),
    "bills_20m": ("count", "BILL_PAY", ACC, 20, None, False),
    "card_30m": ("count", "CARD_TXN", CARD, 30, None, False),
    "card_cnt_5m": ("count", "CARD_TXN", CARD, 5, None, False),
    "card_count_10m": ("count", "CARD_TXN", CARD, 10, None, False),
    "card_max_120m": ("max", "CARD_TXN", CARD, 120, "amount", True),
    "card_max_30m": ("max", "CARD_TXN", CARD, 30, "amount", False),
    "card_txn_15m": ("count", "CARD_TXN", CARD, 15, None, False),
    "cash_count_60m": ("count", "MFS_CASHOUT", CUST, 60, None, False),
    "cash_max_45m": ("max", "MFS_CASHOUT", ACC, 45, "amount", False),
    "cashouts_10m": ("count", "MFS_CASHOUT", ACC, 10, None, False),
    "cp_senders_30m": ("distinct", "TRANSFER", PAYEE, 30, "account_id", True),
    "cust_amt_60m": ("sum", "TRANSFER LOGIN", CUST, 60, "amount", False),
    "dev_big_60m": ("count", "TRANSFER MFS_CASHOUT", DEV, 60, None, False),
    "dev_fail_30m": ("count", "LOGIN", DEV, 30, None, False),
    "dev_people_60m": ("distinct", "LOGIN TRANSFER", DEV, 60, "customer.id", False),
    "devices_60m": ("distinct", "LOGIN", CUST, 60, "device_id", False),
    "failed_25m": ("count", "LOGIN", CUST, 25, None, False),
    "last_memo": ("last", "TRANSFER", ACC, None, "memo", False),
    "last_out_memo": ("last", "TRANSFER MFS_CASHOUT", ACC, None, "memo", False),
    "last_reset_method": ("last", "PASSWORD_RESET", CUST, None, "method", False),
    "mins_since_device_change": ("since", "DEVICE_CHANGE", CUST, None, None, False),
    "mins_since_fail": ("since", "LOGIN", CUST, None, None, False),
    "mins_since_login": ("since", "LOGIN", CUST, None, None, False),
    "mins_since_out": ("since", OUT, ACC, None, None, False),
    "mins_since_reset": ("since", "PASSWORD_RESET", CUST, None, None, False),
    "mins_since_sim_swap": ("since", "SIM_SWAP", CUST, None, None, False),
    "new_device": ("last", "DEVICE_CHANGE", CUST, None, "new_device_id", False),
    "out_cnt_60m": ("count", OUT, ACC, 60, None, False),
    "out_new_sum_90m": ("sum", "TRANSFER", ACC, 90, "amount", False),
    "out_sum_30m_inc": ("sum", OUT, ACC, 30, "amount", True),
    "payers_60m": ("distinct", "TRANSFER", PAYEE, 60, "account_id", False),
    "senders_15m": ("distinct", "TRANSFER", PAYEE, 15, "account_id", True),
    "senders_to_cp_60m": ("distinct", "TRANSFER", PAYEE, 60, "account_id", True),
    "small_card_10m": ("count", "CARD_TXN", CARD, 10, None, False),
    "tr_max_60m": ("max", "TRANSFER", ACC, 60, "amount", False),
}
for n in (20, 30, 45, 60):
    TABLE[f"failed_logins_{n}m"] = ("count", "LOGIN", CUST, n, None, False)
for n in (10, 15, 20, 25, 30):
    TABLE[f"out_count_{n}m"] = ("count", OUT, ACC, n, None, False)
for n in (15, 30, 60, 90):
    TABLE[f"out_sum_{n}m"] = ("sum", OUT, ACC, n, "amount", False)

SUCCESS = {"mins_since_login": True}
AMOUNT = {"dev_big_60m": 10000, "small_card_10m": 100}
# a value that fails the feature's filter
REJECTED = {"dev_big_60m": dict(amount=9999), "small_card_10m": dict(amount=101),
            "mins_since_login": dict(success=False), "mins_since_fail": dict(success=True),
            "dev_fail_30m": dict(success=True), "failed_25m": dict(success=True),
            "out_new_sum_90m": dict(counterparty=dict(account_id="P", first_seen="2025-01-01")),
            **{f"failed_logins_{n}m": dict(success=True) for n in (20, 30, 45, 60)}}


def event(etype, seconds_ago=0, **over):
    """Carries every field, so only the type, key, filter and window can exclude it."""
    base = dict(type=etype, ts=(NOW - timedelta(seconds=seconds_ago)).isoformat(), account_id="A",
                customer=dict(id="C", home_geo="Dhaka", avg_monthly_out=0), card_id="K", device_id="D",
                counterparty=dict(account_id="P", first_seen=None), amount=50, agent_id="G", geo="Dhaka",
                success=False, memo="m", method="SMS", new_device_id="N")
    return {**base, **over}


def history(*events):
    return [(epoch(e["ts"]), e) for e in events]


class Table(unittest.TestCase):
    def test_keyword_counts(self):
        self.assertEqual((len(EVENT_TYPES), len(EVENT_FACTS), len(BUILTINS), len(FEATURES)), (15, 36, 8, 49))
        self.assertEqual({"f." + n for n in TABLE}, set(FEATURES))

    def test_every_feature(self):
        for name, (kind, types, key, window, field, current) in TABLE.items():
            with self.subTest(name):
                self.check(name, kind, types.split(), key, window, field, current)

    def check(self, name, kind, types, key, window, field, current):
        good = dict(success=SUCCESS.get(name, False), amount=AMOUNT.get(name, 50))
        none = 0 if kind in ("count", "sum", "distinct") else None
        now = event(types[0], **good)

        def value(cur, *past):
            return feature("f." + name, cur, history(*past))

        def one(seconds_ago, cur):
            expected = {"count": 1, "distinct": 1, "sum": good["amount"], "max": good["amount"],
                        "since": seconds_ago // 60}
            if kind != "last":
                return expected[kind]
            return event("x")[field]

        alone = one(0, now) if current else none
        self.assertEqual(value(now), alone, "current event")
        for etype in EVENT_TYPES:  # which types count
            past = event(etype, 60, **good)
            # a transfer or other payment with a different current type, so inclusion does not interfere
            cur = event("SESSION_END", **good)
            self.assertEqual(value(cur, past), one(60, cur) if etype in types else none, etype)
        cur = event("SESSION_END", **good)
        if window:
            edge = window * 60
            self.assertEqual(value(cur, event(types[0], edge, **good)), one(edge, cur), "exactly t-W")
            self.assertEqual(value(cur, event(types[0], edge + 1, **good)), none, "one second too old")
        else:
            self.assertEqual(value(cur, event(types[0], 7259, **good)), one(7259, cur), "no window")
        other = {ACC: dict(account_id="Z"), CUST: dict(customer=dict(id="Z")), CARD: dict(card_id="Z"),
                 DEV: dict(device_id="Z"), PAYEE: dict(counterparty=dict(account_id="Z", first_seen=None))}[key]
        self.assertEqual(value(cur, event(types[0], 60, **{**good, **other})), none, "other key")
        if name in REJECTED:
            self.assertEqual(value(cur, event(types[0], 60, **{**good, **REJECTED[name]})), none, "filter")
        root = key.split(".")[0]
        without = {k: v for k, v in cur.items() if k != root}
        self.assertIsNone(value(without, event(types[0], 60, **good)), "current event lacks the key")


class Details(unittest.TestCase):
    def test_current_event_joins_the_total(self):
        past = history(event("BILL_PAY", 60, amount=7), event("TRANSFER", 30, amount=5))
        self.assertEqual(feature("f.out_sum_30m_inc", event("CARD_TXN", amount=100), past), 112)
        self.assertEqual(feature("f.out_sum_30m", event("CARD_TXN", amount=100), past), 12)
        self.assertEqual(feature("f.out_sum_30m_inc", event("LOGIN", amount=100), past), 12)

    def test_distinct_and_types(self):
        past = history(event("MFS_CASHOUT", 90, agent_id="1"), event("MFS_CASHOUT", 60, agent_id=1),
                       event("MFS_CASHOUT", 30, agent_id="1"))
        self.assertEqual(feature("f.agents_90m", event("MFS_CASHOUT", agent_id="2"), past), 3)

    def test_latest_event_wins_even_without_the_field(self):
        older = event("TRANSFER", 120, memo="old")
        for newest, expected in (({"memo": None}, None), ({"memo": ""}, "")):
            past = history(older, event("TRANSFER", 60, **newest))
            self.assertEqual(feature("f.last_memo", event("TRANSFER"), past), expected)
        bare = event("TRANSFER", 60)
        del bare["memo"]
        self.assertIsNone(feature("f.last_memo", event("TRANSFER"), history(older, bare)))

    def test_minutes_round_down(self):
        past = history(event("SIM_SWAP", 3599))
        self.assertEqual(feature("f.mins_since_sim_swap", event("TRANSFER"), past), 59)

    def test_builtins(self):
        session = SimpleNamespace(balances={"A": 900}, fraud_payees={"P"}, history=history(
            event("BENEFICIARY_ADD", 600, beneficiary=dict(account_id="P")),
            event("BENEFICIARY_ADD", 179, beneficiary=dict(account_id="P")),
            event("BENEFICIARY_ADD", 10, beneficiary=dict(account_id="OTHER"))))
        payee = dict(account_id="P", first_seen="2026-05-31")
        transfer = event("TRANSFER", counterparty=payee, amount=7)
        expected = {"account.balance": 900, "txn.hour": 12, "txn.geo_is_home": True,
                    "txn.amount_pct_of_monthly_avg": 700, "counterparty.is_new": False,
                    "counterparty.first_seen_days": 1, "counterparty.confirmed_fraud": True,
                    "counterparty.mins_since_beneficiary_add": 2}
        self.assertEqual({n: builtin(n, transfer, session) for n in BUILTINS}, expected)
        for etype in EVENT_TYPES:
            values = {n: builtin(n, event(etype, counterparty=payee), session) for n in BUILTINS}
            if etype not in OUT.split():
                self.assertEqual(set(values.values()), {None}, etype)
            elif etype != "TRANSFER":
                self.assertEqual({v for n, v in values.items() if n.startswith("counterparty.")}, {None}, etype)
        card = event("CARD_TXN")
        del card["geo"]
        self.assertIsNone(builtin("txn.geo_is_home", card, session))
        self.assertIs(builtin("txn.geo_is_home", event("TRANSFER", geo="dhaka"), session), False)
        pct = event("BILL_PAY", amount=999, customer=dict(id="C", avg_monthly_out=1000))
        self.assertEqual(builtin("txn.amount_pct_of_monthly_avg", pct, session), 99)
        new = event("TRANSFER", counterparty=dict(account_id="Q", first_seen=None))
        self.assertEqual([builtin("counterparty." + n, new, session) for n in
                          ("is_new", "first_seen_days", "mins_since_beneficiary_add")], [True, None, None])


if __name__ == "__main__":
    unittest.main()
