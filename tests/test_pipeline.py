"""Phase 1: money pipeline and ledger. Expected values are worked out from Problem Statement section 10."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).parent.parent))
from app import compiler
from app.main import app


def rule(fact, op, value, decision, reason, freeze=False):
    return {"when": {"fact": fact, "op": op, "value": value},
            "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": False}


HOLD_7K = "Pipeline test: if the amount is 7000 Taka or more, hold it as mule activity, and keep checking the rest."
FREEZE_90K = ("Pipeline test: if the amount is 90000 Taka or more, decline it as an account takeover, "
              "freeze the account, and keep checking the rest.")
KNOWN_BAD = ("Pipeline test: if the payee is confirmed fraud, decline it as mule activity, "
             "and keep checking the rest.")
BROKEN = "Pipeline test: this text never compiles."
CANNED = {
    HOLD_7K: rule("event.amount", "gte", 7000, "HOLD", "MULE_ACTIVITY"),
    FREEZE_90K: rule("event.amount", "gte", 90000, "DECLINE", "ACCOUNT_TAKEOVER", True),
    KNOWN_BAD: rule("counterparty.confirmed_fraud", "eq", True, "DECLINE", "MULE_ACTIVITY"),
}


async def fake_llm(messages, timeout):
    return json.dumps(CANNED[messages[0]["content"]])  # BROKEN raises, like a dead provider


OWNERS = {"A-61": "C-61", "A-62": "C-62"}
ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def ruleset(*texts):
    return dict(version="1", default=dict(decision="APPROVE", reason="NONE"),
                rules=[dict(id=f"p{i}", priority=i, enabled=True, text=t) for i, t in enumerate(texts)])


class Night:
    """One session; seq and ts advance by themselves. Event n happens n minutes after 20:00."""
    def __init__(self, test, client):
        self.test, self.client, self.sid, self.seq = test, client, test.id(), 0
        self.probes = dict.fromkeys(OWNERS, 0)  # 1 Taka credits made to read a balance

    async def send(self, etype, hour=20, **fields):
        self.seq += 1
        ts = f"2026-05-09T{hour:02d}:{self.seq:02d}:00+06:00"
        r = await self.client.post("/decide", json=dict(
            session_id=self.sid, seq=self.seq, type=etype, ts=ts, received_at=ts, **fields))
        return r.status_code, r.json()

    async def start(self, *texts, capacity=5, balance=100000):
        stamp = "2026-05-09T20:00:00+06:00"
        return await self.send("SESSION_START", config=dict(
            night_start=stamp, night_end=stamp, gap_timeout_ms=100, hold_capacity_per_hour=capacity,
            accounts=[dict(account_id=a, customer_id=c, balance=balance) for a, c in OWNERS.items()],
            rules=ruleset(*texts)))

    async def money(self, etype, amount, account="A-61", **fields):
        customer = dict(id=OWNERS[account], segment="BUSINESS", age_band="36-45", account_age_days=900,
                        last_active_days=2, avg_monthly_out=50000, home_geo="Barishal")
        status, body = await self.send(etype, customer=customer, account_id=account, amount=amount, **fields)
        self.test.assertEqual(status, 200, body)
        self.test.assertTrue(body["explanation"])
        return body

    async def transfer(self, amount, to="X-5", account="A-61", **kw):
        return await self.money(
            "TRANSFER", amount, account, rail="INTERNAL" if to in OWNERS else "RTGS", device_id="D", geo="Barishal",
            counterparty=dict(account_id=to, bank="b", name="n", first_seen=None), **kw)

    async def salary(self, amount, account="A-61"):
        return await self.money("SALARY_CREDIT", amount, account, source="s")

    async def balance(self, account="A-61"):
        self.probes[account] += 1
        return (await self.salary(1, account))["balance_after"] - self.probes[account]

    async def verdict(self, ref_seq, verdict):
        status, body = await self.send("ANALYST_VERDICT", ref_seq=ref_seq, verdict=verdict)
        self.test.assertEqual((status, body), (200, ACK))


def short(body):
    return body["decision"], body["reason_codes"], body["matched_rules"], body["actions"], body["balance_after"]


class Pipeline(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        patcher = patch.object(compiler, "llm_call", fake_llm)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
        self.night = Night(self, self.client)

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_empty_ruleset_moves_money(self):
        n = self.night
        self.assertEqual(await n.start(balance=1000), (200, ACK))
        body = await n.money("BILL_PAY", 300, biller_category="GAS")
        self.assertEqual(short(body), ("APPROVE", ["NONE"], [], [], 700))
        self.assertEqual(body["facts"], {})
        over = await n.money("MFS_CASHOUT", 701, agent_id="G", geo="Barishal")
        self.assertEqual(short(over), ("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], 700))
        self.assertNotIn("facts", over)
        exact = await n.money("CARD_TXN", 700, card_id="K", entry_mode="ONLINE",
                              merchant=dict(id="M", category="FUEL", country="BD"))
        self.assertEqual(short(exact), ("APPROVE", ["NONE"], [], [], 0))
        credit = await n.money("REMITTANCE_IN", 40, source_country="IT")
        self.assertEqual(short(credit), ("APPROVE", ["NONE"], [], [], 40))
        self.assertEqual(short(await n.transfer(15, to="A-62")), ("APPROVE", ["NONE"], [], [], 25))
        self.assertEqual(await n.balance("A-62"), 1015)

    async def test_non_money_events_only_ack(self):
        n = self.night
        await n.start(balance=10)
        customer = dict(id="C-61", segment="GENERAL", age_band="18-25", account_age_days=1,
                        last_active_days=1, avg_monthly_out=1, home_geo="x")
        for etype, extra in (("LOGIN", dict(device_id="D", geo="x", success=True)), ("SIM_SWAP", {}),
                             ("DEVICE_CHANGE", dict(old_device_id="D", new_device_id="E")),
                             ("PASSWORD_RESET", dict(device_id="D", method="m")),
                             ("BENEFICIARY_ADD", dict(beneficiary=dict(account_id="X-1", bank="b", name="n")))):
            self.assertEqual(await n.send(etype, customer=customer, **extra), (200, ACK), etype)
        self.assertEqual(await n.send("SESSION_END"), (200, ACK))

    async def test_internal_hold_then_legit_credits_receiver(self):
        n = self.night
        await n.start(HOLD_7K)
        held = await n.transfer(8000, to="A-62")
        held_seq = n.seq
        self.assertEqual(short(held), ("HOLD", ["MULE_ACTIVITY"], ["p0"], [], 92000))
        self.assertEqual(await n.balance("A-62"), 100000)
        await n.verdict(held_seq, "LEGIT")
        self.assertEqual(await n.balance("A-62"), 108000)
        await n.verdict(held_seq, "FRAUD")  # already resolved: no money moves back
        await n.verdict(held_seq, "LEGIT")
        self.assertEqual((await n.balance(), await n.balance("A-62")), (92000, 108000))

    async def test_internal_hold_then_fraud_returns_money(self):
        n = self.night
        await n.start(HOLD_7K)
        await n.transfer(8000, to="A-62")
        await n.verdict(n.seq, "FRAUD")
        self.assertEqual((await n.balance(), await n.balance("A-62")), (100000, 100000))

    async def test_verdict_on_nothing_has_no_effect(self):
        n = self.night
        await n.start(HOLD_7K)
        await n.verdict(1, "FRAUD")    # not a money event
        await n.verdict(50, "FRAUD")   # still in the future
        await n.transfer(10)
        await n.verdict(n.seq, "FRAUD")  # approved, not held
        self.assertEqual(await n.balance(), 99990)

    async def test_hold_capacity_per_dhaka_hour(self):
        n = self.night
        await n.start(HOLD_7K, capacity=1)
        first = await n.transfer(7000)
        first_seq = n.seq
        self.assertEqual(first["decision"], "HOLD")
        await n.verdict(first_seq, "FRAUD")  # releases money, not capacity
        over = await n.transfer(7000, to="A-62")
        self.assertEqual(short(over), ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["p0"], [], 93000))
        await n.verdict(n.seq, "FRAUD")  # it was approved: nothing to release
        self.assertEqual((await n.balance(), await n.balance("A-62")), (93000, 107000))
        next_hour = await n.transfer(7000, hour=21)
        self.assertEqual(next_hour["decision"], "HOLD")

    async def test_zero_capacity_never_holds(self):
        n = self.night
        await n.start(HOLD_7K, capacity=0)
        body = await n.transfer(7000, to="A-62")
        self.assertEqual(short(body), ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["p0"], [], 93000))
        self.assertEqual(await n.balance("A-62"), 107000)

    async def test_freeze(self):
        n = self.night
        await n.start(FREEZE_90K, balance=100000)
        body = await n.transfer(90000)
        self.assertEqual(short(body), ("DECLINE", ["ACCOUNT_TAKEOVER"], ["p0"],
                                       [{"type": "FREEZE", "account_id": "A-61"}], 100000))
        again = await n.transfer(90000)  # step 2 comes before the rules: no second FREEZE
        self.assertEqual(short(again), ("DECLINE", ["ACCOUNT_FROZEN"], [], [], 100000))
        self.assertNotIn("facts", again)
        self.assertEqual((await n.transfer(999999))["reason_codes"], ["ACCOUNT_FROZEN"])  # before funds
        self.assertEqual((await n.salary(5))["balance_after"], 100005)
        # paying into a frozen account still works
        self.assertEqual((await n.transfer(30, to="A-61", account="A-62"))["decision"], "APPROVE")
        self.assertEqual(await n.balance(), 100035)

    async def test_hold_placed_before_a_freeze_can_still_be_released(self):
        n = self.night
        await n.start(HOLD_7K, FREEZE_90K, balance=100000)
        await n.transfer(7000)
        held_seq = n.seq
        self.assertEqual((await n.transfer(90000))["decision"], "DECLINE")
        await n.verdict(held_seq, "FRAUD")
        self.assertEqual(await n.balance(), 100000)

    async def test_fraud_verdict_on_a_declined_transfer_marks_the_payee_for_everyone(self):
        n = self.night
        await n.start(KNOWN_BAD, balance=50)
        declined = await n.transfer(500, to="X-77")
        self.assertEqual(declined["reason_codes"], ["INSUFFICIENT_FUNDS"])
        seq = n.seq
        before = await n.transfer(10, to="X-77", account="A-62")
        self.assertEqual((before["decision"], before["facts"]),
                         ("APPROVE", {"counterparty.confirmed_fraud": False}))
        await n.verdict(seq, "FRAUD")
        await n.verdict(seq, "LEGIT")  # never clears it
        after = await n.transfer(10, to="X-77", account="A-62")
        self.assertEqual((after["decision"], after["facts"]),
                         ("DECLINE", {"counterparty.confirmed_fraud": True}))

    async def test_failed_session_start_keeps_the_session(self):
        n = self.night
        self.assertEqual(await n.start(BROKEN, balance=100), (422, {"error": "COMPILATION_FAILED"}))
        self.assertEqual(short(await n.transfer(40)), ("APPROVE", ["NONE"], [], [], 60))

    async def test_failed_update_keeps_the_old_rules(self):
        n = self.night
        await n.start(HOLD_7K)
        self.assertEqual(await n.send("RULES_UPDATE", rules=ruleset(BROKEN)),
                         (422, {"error": "COMPILATION_FAILED"}))
        self.assertEqual((await n.transfer(7000))["decision"], "HOLD")
        self.assertEqual(await n.send("RULES_UPDATE", rules=ruleset()), (200, ACK))
        self.assertEqual((await n.transfer(7000))["decision"], "APPROVE")


if __name__ == "__main__":
    unittest.main()
