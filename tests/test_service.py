"""Offline tests with a fake LLM: python -m unittest discover tests"""
import asyncio
import json
import sys
import unittest
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent))
import replay
from app import compiler, evaluator
from app.main import app


def leaf(fact, op, value):
    return {"fact": fact, "op": op, "value": value}


NIGHT0 = {
    "R-ATO-02": {"when": {"all": [
        leaf("f.mins_since_sim_swap", "lte", 60), leaf("counterparty.is_new", "eq", True),
        {"any": [leaf("event.amount", "gte", 50000), leaf("f.out_count_10m", "gte", 1)]}]},
        "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True}, "stop": True},
    "R-ATO-03": {"when": {"all": [
        leaf("f.failed_logins_45m", "gte", 2), leaf("f.mins_since_sim_swap", "lte", 60)]},
        "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}, "stop": False},
}
HOLD_BIG = ("If the amount is 1000 Taka or more, hold it for the analysts as mule activity, "
            "and keep checking the rest.")
CANNED = {HOLD_BIG: {"when": leaf("event.amount", "gte", 1000),
                     "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False}, "stop": False}}


async def fake_llm(messages, timeout):
    text = messages[0]["content"]
    if text in CANNED:
        return json.dumps(CANNED[text])
    key = "R-ATO-03" if "log in" in text else "R-ATO-02"
    return json.dumps(NIGHT0[key])


compiler.llm_call = fake_llm
TS = "2026-01-05T10:{:02d}:00+06:00"
CUSTOMER = dict(id="C-1", segment="GENERAL", age_band="26-35", account_age_days=10,
                last_active_days=1, avg_monthly_out=1000, home_geo="Dhaka")


def start(sid, capacity=5, balance=10000, rules=(HOLD_BIG,), gap=200, default=("APPROVE", "NONE")):
    return dict(session_id=sid, seq=1, type="SESSION_START", ts=TS.format(0), received_at=TS.format(0),
                config=dict(night_start=TS.format(0), night_end=TS.format(59), gap_timeout_ms=gap,
                            hold_capacity_per_hour=capacity,
                            accounts=[dict(account_id=a, customer_id=c, balance=balance)
                                      for a, c in (("A-1", "C-1"), ("A-2", "C-2"))],
                            rules=dict(version="1", default=dict(decision=default[0], reason=default[1]),
                                       rules=[dict(id=f"r{i}", priority=1, enabled=True, text=t)
                                              for i, t in enumerate(rules)])))


def pay(sid, seq, amount, **extra):
    return dict(session_id=sid, seq=seq, type="TRANSFER", ts=TS.format(seq), received_at=TS.format(seq),
                customer=CUSTOMER, account_id="A-1", amount=amount, rail="INTERNAL", device_id="D",
                geo="Dhaka", counterparty=dict(account_id="A-2", bank="b", name="n", first_seen=None), **extra)


class Service(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")

    async def asyncTearDown(self):
        await self.client.aclose()

    async def send(self, event):
        r = await self.client.post("/decide", json=event)
        return r.status_code, r.json()

    async def test_night0(self):
        self.assertEqual(await replay.replay(self.client), [])

    async def test_validation_does_not_take_seq(self):
        self.assertEqual((await self.send(pay("none", 2, 5)))[1], {"error": "UNKNOWN_SESSION"})
        await self.send(start("v"))
        for bad in (True, 0, "100", 1.5):
            self.assertEqual((await self.send(pay("v", 2, bad)))[1], {"error": "INVALID_FIELD"})
        stranger = pay("v", 2, 5)
        stranger["counterparty"] = dict(stranger["counterparty"], account_id="X-999")
        self.assertEqual((await self.send(stranger))[1], {"error": "UNKNOWN_ACCOUNT"})
        r = await self.client.post("/decide", content=b"[1]")
        self.assertEqual(r.json(), {"error": "MALFORMED_JSON"})
        self.assertEqual((await self.send(pay("v", 2, 5)))[1]["balance_after"], 9995)

    async def test_rush_never_overspends(self):
        await self.send(start("c", rules=(), balance=1000))
        results = await asyncio.gather(*(self.send(pay("c", s, 100)) for s in range(2, 32)))
        self.assertEqual(sum(r[1]["decision"] == "APPROVE" for r in results), 10)
        self.assertEqual(min(r[1]["balance_after"] for r in results), 0)

    async def test_gap_stale_and_duplicates(self):
        await self.send(start("g"))
        first = await self.send(pay("g", 4, 10))          # 2 and 3 never come
        self.assertEqual(first[1]["balance_after"], 9990)
        self.assertEqual((await self.send(pay("g", 3, 10)))[1], {"error": "STALE_SEQ"})
        self.assertEqual(await self.send(pay("g", 4, 10)), first)
        self.assertEqual((await self.send(pay("g", 4, 11)))[1], {"error": "PAYLOAD_MISMATCH"})

    async def test_hold_capacity_and_verdicts(self):
        await self.send(start("h", capacity=1))
        self.assertEqual((await self.send(pay("h", 2, 2000)))[1]["decision"], "HOLD")
        over = (await self.send(pay("h", 3, 2000)))[1]
        self.assertEqual((over["decision"], over["reason_codes"], over["matched_rules"]),
                         ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["r0"]))
        await self.send(dict(session_id="h", seq=4, type="ANALYST_VERDICT", ts=TS.format(4),
                             received_at=TS.format(4), ref_seq=2, verdict="FRAUD"))
        self.assertEqual((await self.send(pay("h", 5, 1)))[1]["balance_after"], 7999)

    async def test_default_reason_is_used(self):
        await self.send(start("d", rules=(), default=("HOLD", "CARD_TESTING")))
        body = (await self.send(pay("d", 2, 5)))[1]
        self.assertEqual((body["decision"], body["reason_codes"], body["facts"]),
                         ("HOLD", ["CARD_TESTING"], {}))

    async def test_slow_compile_is_not_overtaken(self):
        await self.send(start("s", rules=(), gap=100))

        async def slow(messages, timeout):
            await asyncio.sleep(0.5)
            return await fake_llm(messages, timeout)

        compiler.llm_call, text = slow, HOLD_BIG + " "
        CANNED[text] = CANNED[HOLD_BIG]
        update = dict(session_id="s", seq=2, type="RULES_UPDATE", ts=TS.format(2), received_at=TS.format(2),
                      rules=start("s", rules=(text,))["config"]["rules"])
        try:
            first, second = await asyncio.gather(self.send(update), self.send(pay("s", 3, 2000)))
        finally:
            compiler.llm_call = fake_llm
        self.assertEqual(first[0], 200)
        self.assertEqual(second[1]["decision"], "HOLD")


class Operators(unittest.TestCase):
    def test_traps(self):
        self.assertFalse(evaluator.leaf(None, "neq", 1))
        self.assertFalse(evaluator.leaf(None, "not_in", []))
        self.assertTrue(evaluator.leaf("a", "not_in", []))
        self.assertFalse(evaluator.leaf(True, "eq", 1))
        self.assertFalse(evaluator.leaf(1, "neq", "1"))
        self.assertTrue(evaluator.leaf("", "contains_any", [""]))
        self.assertTrue(evaluator.leaf("Send CASH now", "contains_any", ["cash"]))
        self.assertTrue(evaluator.evaluate({"not": leaf("x", "eq", 1)}, lambda n: None))


if __name__ == "__main__":
    unittest.main()
