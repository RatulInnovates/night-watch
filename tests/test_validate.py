"""Phase 1: the 400 codes. Event shapes are taken from Problem Statement section 7, not from the code."""
import copy
import json
import sys
import unittest
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent.parent))
from app.main import app

TS = "2026-04-07T21:00:{:02d}+06:00"
CUSTOMER = dict(id="C-51", segment="ELDERLY", age_band="60+", account_age_days=0,
                last_active_days=0, avg_monthly_out=0, home_geo="Khulna")
PAYEE = dict(account_id="X-9", bank="b", name="")
RULESET = dict(version="7", default=dict(decision="APPROVE", reason="NONE"), rules=[])
CONFIG = dict(night_start=TS.format(0), night_end=TS.format(59), hold_capacity_per_hour=0,
              gap_timeout_ms=100, accounts=[dict(account_id="A-51", customer_id="C-51", balance=0)],
              rules=RULESET)
MONEY = dict(customer=CUSTOMER, account_id="A-51", amount=1)
FIELDS = {
    "SESSION_START": dict(config=CONFIG),
    "SESSION_END": {},
    "RULES_UPDATE": dict(rules=dict(RULESET, rules=[dict(id="z", priority=-3, enabled=False, text="")])),
    "LOGIN": dict(customer=CUSTOMER, device_id="D", geo="Khulna", success=False),
    "DEVICE_CHANGE": dict(customer=CUSTOMER, old_device_id="D", new_device_id="E"),
    "SIM_SWAP": dict(customer=CUSTOMER),
    "PASSWORD_RESET": dict(customer=CUSTOMER, device_id="D", method="SMS_OTP"),
    "BENEFICIARY_ADD": dict(customer=CUSTOMER, beneficiary=PAYEE),
    "ANALYST_VERDICT": dict(ref_seq=1, verdict="LEGIT"),
    "TRANSFER": dict(MONEY, rail="NPSB", device_id="D", geo="Khulna",
                     counterparty=dict(PAYEE, first_seen="2024-02-29")),
    "MFS_CASHOUT": dict(MONEY, agent_id="G", geo="Khulna"),
    "CARD_TXN": dict(MONEY, card_id="K", entry_mode="POS", merchant=dict(id="M", category="GROCERY", country="BD")),
    "BILL_PAY": dict(MONEY, biller_category="WATER"),
    "SALARY_CREDIT": dict(MONEY, source="s"),
    "REMITTANCE_IN": dict(MONEY, source_country="MY"),
}
NOT_INTEGERS = (True, False, 1.5, 2.0, "1", [], {})


def event(etype, sid="v1", seq=2):
    return copy.deepcopy(dict(session_id=sid, seq=seq, type=etype, ts=TS.format(seq),
                              received_at=TS.format(seq), **FIELDS[etype]))


def paths(node, prefix=()):
    """Every listed field, including those inside blocks and lists."""
    items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
    for key, value in items:
        if isinstance(node, dict):
            yield prefix + (key,), value
        yield from paths(value, prefix + (key,))


def edit(data, path, *value):
    out = copy.deepcopy(data)
    node = out
    for key in path[:-1]:
        node = node[key]
    if value:
        node[path[-1]] = value[0]
    else:
        del node[path[-1]]
    return out


class Validation(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
        self.sid = f"{self.id()}"
        r = await self.client.post("/decide", json=event("SESSION_START", self.sid, 1))
        self.assertEqual(r.status_code, 200, r.text)

    async def asyncTearDown(self):
        await self.client.aclose()

    async def expect(self, data, code, note=""):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        r = await self.client.post("/decide", content=raw)
        self.assertEqual((r.status_code, r.json()), (400, {"error": code}), note or raw[:200])

    async def test_every_field_missing_null_or_wrong_type(self):
        for etype in FIELDS:
            good = event(etype, self.sid, 1 if etype == "SESSION_START" else 2)
            for path, value in paths(good):
                note = f"{etype} {'.'.join(map(str, path))}"
                key = path[-1]
                wrong = {} if isinstance(value, list) else 5 if isinstance(value, (dict, str)) else []
                await self.expect(edit(good, path, wrong), "INVALID_FIELD", note)
                if key == "first_seen":
                    await self.expect(edit(good, path), "MISSING_FIELD", note)
                    continue
                await self.expect(edit(good, path), "MISSING_FIELD", note)
                await self.expect(edit(good, path, None), "MISSING_FIELD", note)

    async def test_integers_refuse_booleans_floats_and_strings(self):
        for etype in FIELDS:
            good = event(etype, self.sid, 1 if etype == "SESSION_START" else 2)
            for path, value in paths(good):
                if type(value) is int:
                    for bad in NOT_INTEGERS:
                        await self.expect(edit(good, path, bad), "INVALID_FIELD", f"{etype} {path} {bad!r}")

    async def test_impossible_values(self):
        transfer, card = event("TRANSFER", self.sid), event("CARD_TXN", self.sid)
        for data, path, bad in (
                (transfer, ("amount",), 0), (transfer, ("amount",), -1), (transfer, ("seq",), 0),
                (transfer, ("rail",), "SWIFT"), (transfer, ("rail",), "npsb"),
                (card, ("entry_mode",), "ATM"), (card, ("customer", "segment"), "VIP"),
                (card, ("customer", "age_band"), "60"), (card, ("customer", "avg_monthly_out"), -1),
                (event("ANALYST_VERDICT", self.sid), ("verdict",), "MAYBE"),
                (event("ANALYST_VERDICT", self.sid), ("ref_seq",), 0),
                (transfer, ("ts",), "2026-02-30T10:00:00+06:00"), (transfer, ("ts",), "2026-04-07T25:00:00+06:00"),
                (transfer, ("ts",), "2026-04-07T21:00:00Z"), (transfer, ("ts",), "2026-04-07T21:00:00.5+06:00"),
                (transfer, ("received_at",), "2026-04-07T21:00:00+05:30"),
                (transfer, ("counterparty", "first_seen"), "2025-02-29"),
                (transfer, ("counterparty", "first_seen"), "2025-2-9"),
                (event("SESSION_START", self.sid, 1), ("seq",), 2)):
            await self.expect(edit(data, path, bad), "INVALID_FIELD", f"{path} {bad!r}")

    async def test_type_session_and_account_codes(self):
        good = event("TRANSFER", self.sid)
        await self.expect(edit(good, ("type",), "WIRE"), "UNKNOWN_TYPE")
        await self.expect(edit(good, ("type",), "transfer"), "UNKNOWN_TYPE")
        await self.expect(edit(good, ("session_id",), "never-started"), "UNKNOWN_SESSION")
        await self.expect(edit(good, ("account_id",), "A-404"), "UNKNOWN_ACCOUNT")
        internal = edit(good, ("rail",), "INTERNAL")  # payee X-9 is not an account of the night
        await self.expect(internal, "UNKNOWN_ACCOUNT")

    async def test_malformed_bodies(self):
        deep = '{"a":' * 100000 + "1" + "}" * 100000
        for raw in (b"", b"{", b"[1]", b'"x"', b"null", b'{"seq": NaN}', b"\xff\xfe", deep.encode(),
                    b'{"seq":' + b"9" * 5000 + b"}"):
            await self.expect(raw, "MALFORMED_JSON")

    async def test_nested_extra_field_never_500s(self):
        # ignored fields may be anything: either accepted or refused, never a server error
        for depth in (100, 1000, 5000, 20000):
            raw = json.dumps(event("SIM_SWAP", f"{self.sid}-x"))[:-1] + ',"x":' + "[" * depth + "]" * depth + "}"
            r = await self.client.post("/decide", content=raw)
            self.assertIn(r.status_code, (200, 400), depth)

    async def test_absurd_gap_timeout(self):
        data = event("SESSION_START", "huge-gap", 1)
        data["config"]["gap_timeout_ms"] = 10 ** 400
        r = await self.client.post("/decide", json=data)
        self.assertLess(r.status_code, 500, r.text)

    async def test_rejected_events_take_no_seq_and_no_money(self):
        pay = event("SALARY_CREDIT", self.sid)
        await self.expect(edit(pay, ("amount",), "100"), "INVALID_FIELD")
        await self.expect(edit(pay, ("source",)), "MISSING_FIELD")
        r = await self.client.post("/decide", json=dict(pay, amount=250, extra={"anything": [None]}))
        self.assertEqual((r.status_code, r.json()["balance_after"]), (200, 250), r.text)

    async def test_optional_memo_null_first_seen_and_extras(self):
        for seq, extra in enumerate(({}, {"memo": None}, {"memo": ""}, {"surprise": 1}), 2):
            data = dict(event("TRANSFER", self.sid, seq), **extra)
            data["counterparty"].update(first_seen=None, extra=True)
            r = await self.client.post("/decide", json=data)
            self.assertEqual(r.status_code, 200, r.text)


if __name__ == "__main__":
    unittest.main()
