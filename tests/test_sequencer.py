"""Module 5: ordering, duplicates, gap timeout and session isolation."""
import asyncio
import json
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent))
from app import compiler, sequencer

TS = "2026-04-09T09:00:{:02d}+06:00"
GAP = 0.2


def ruleset(*texts):
    return dict(version="s", default=dict(decision="APPROVE", reason="NONE"),
                rules=[dict(id=f"S-{i}", priority=i, enabled=True, text=t) for i, t in enumerate(texts)])


def env(sid, seq, etype, **fields):
    return dict(session_id=sid, seq=seq, type=etype, ts=TS.format(seq % 60), received_at=TS.format(seq % 60),
                **fields)


def start(sid, *texts, balance=900):
    return env(sid, 1, "SESSION_START", config=dict(
        night_start=TS.format(0), night_end=TS.format(59), gap_timeout_ms=int(GAP * 1000),
        hold_capacity_per_hour=3, rules=ruleset(*texts),
        accounts=[dict(account_id="A-31", customer_id="C-31", balance=balance)]))


def pay(sid, seq, amount, **extra):
    return env(sid, seq, "TRANSFER", account_id="A-31", amount=amount, rail="NPSB", device_id="D-3", geo="Khulna",
               customer=dict(id="C-31", segment="GENERAL", age_band="36-45", account_age_days=90,
                             last_active_days=2, avg_monthly_out=700, home_geo="Khulna"),
               counterparty=dict(account_id="X-8", bank="b", name="n", first_seen=None), **extra)


async def send(event):
    return await sequencer.handle(json.dumps(event).encode())


def later(event):
    return asyncio.create_task(send(event))


class Sequencing(unittest.IsolatedAsyncioTestCase):
    async def night(self, *texts, **kw):
        sid = uuid.uuid4().hex
        self.assertEqual((await send(start(sid, *texts, **kw)))[0], 200)
        return sid

    async def test_reversed_wave_is_applied_in_seq_order(self):
        sid = await self.night()
        tasks = []
        for seq, amount in ((4, 500), (3, 500), (2, 300)):
            tasks.append(later(pay(sid, seq, amount)))
            await asyncio.sleep(0.01)
        four, three, two = [body for _, body in await asyncio.gather(*tasks)]
        self.assertEqual((two["balance_after"], three["balance_after"]), (600, 100))
        self.assertEqual(four["reason_codes"], ["INSUFFICIENT_FUNDS"])

    async def test_one_gap_covers_two_missing_seqs_and_is_not_reset(self):
        sid, loop = await self.night(), asyncio.get_running_loop()
        began = loop.time()
        first = later(pay(sid, 4, 10))
        await asyncio.sleep(GAP * 0.7)
        second = later(pay(sid, 5, 10))        # a new arrival must not restart the clock
        await asyncio.gather(first, second)
        self.assertLess(loop.time() - began, GAP * 1.5)

    async def test_late_seq_is_stale_and_leaves_no_trace(self):
        sid = await self.night()
        await send(pay(sid, 3, 10))
        self.assertEqual(await send(pay(sid, 2, 10)), (409, {"error": "STALE_SEQ"}))
        self.assertEqual([e["seq"] for _, e in sequencer.sessions[sid].history], [1, 3])
        self.assertEqual((await send(pay(sid, 4, 10)))[1]["balance_after"], 880)

    async def test_duplicate_while_buffered(self):
        sid = await self.night()
        first = later(pay(sid, 3, 10))
        await asyncio.sleep(0.01)
        same, changed = later(pay(sid, 3, 10)), later(pay(sid, 3, 11))
        self.assertEqual(await changed, (409, {"error": "PAYLOAD_MISMATCH"}))
        self.assertEqual(await first, await same)
        self.assertEqual(sequencer.sessions[sid].balances["A-31"], 890)

    async def test_compiling_update_is_waited_for_and_duplicated(self):
        sid, text = await self.night(), f"Decline above 40 Taka as card testing. {uuid.uuid4().hex}"
        gate = asyncio.Event()

        async def slow(messages, timeout):
            await gate.wait()
            return json.dumps({"when": {"fact": "event.amount", "op": "gt", "value": 40},
                               "then": {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": False},
                               "stop": False})

        before = await send(pay(sid, 2, 50))
        with patch.object(compiler, "llm_call", slow):
            update = env(sid, 3, "RULES_UPDATE", rules=ruleset(text))
            first, same, after = later(update), later(update), later(pay(sid, 4, 50))
            await asyncio.sleep(GAP * 2)       # longer than the gap: nothing may overtake seq 3
            self.assertFalse(after.done())
            self.assertEqual(await send({**update, "extra": 1}), (409, {"error": "PAYLOAD_MISMATCH"}))
            gate.set()
            self.assertEqual(await first, await same)
        self.assertEqual((await after)[1]["decision"], "DECLINE")
        self.assertEqual(await send(pay(sid, 2, 50)), before)  # old decision survives the update

    async def test_duplicate_may_differ_in_received_at(self):
        sid = await self.night()
        first = await send(pay(sid, 2, 100))
        self.assertEqual(await send({**pay(sid, 2, 100), "received_at": TS.format(50)}), first)
        waiting = later(pay(sid, 4, 100))                       # seq 3 is missing
        await asyncio.sleep(0.02)
        copy = await send({**pay(sid, 4, 100), "received_at": TS.format(51)})
        self.assertEqual(copy, await waiting)
        self.assertEqual(copy[0], 200)

    async def test_one_is_not_true(self):
        sid = await self.night()
        await send(pay(sid, 2, 10, extra=1))
        for other in (True, 1.0, "1"):
            self.assertEqual(await send(pay(sid, 2, 10, extra=other)), (409, {"error": "PAYLOAD_MISMATCH"}))

    async def test_duplicate_start_does_not_reset(self):
        sid = await self.night()
        await send(pay(sid, 2, 100))
        self.assertEqual((await send(start(sid)))[0], 200)
        self.assertEqual(await send(start(sid, balance=5)), (409, {"error": "PAYLOAD_MISMATCH"}))
        self.assertEqual((await send(pay(sid, 3, 100)))[1]["balance_after"], 700)

    async def test_sessions_do_not_affect_each_other(self):
        a, b = await self.night(), await self.night(balance=50)
        waiting = later(pay(a, 3, 100))        # a is stuck behind a gap
        await asyncio.sleep(0.01)
        self.assertEqual((await asyncio.wait_for(send(pay(b, 2, 20)), GAP / 2))[1]["balance_after"], 30)
        self.assertEqual((await waiting)[1]["balance_after"], 800)

    async def test_state_survives_session_end(self):
        sid = await self.night()
        paid = await send(pay(sid, 3, 10))
        await send(env(sid, 4, "SESSION_END"))
        self.assertEqual(await send(pay(sid, 3, 10)), paid)
        self.assertEqual(await send(pay(sid, 2, 10)), (409, {"error": "STALE_SEQ"}))

    async def test_cancelled_request_does_not_lose_the_event(self):
        sid = await self.night()
        gone = later(pay(sid, 3, 10))
        await asyncio.sleep(0.01)
        gone.cancel()
        self.assertEqual((await send(pay(sid, 4, 10)))[1]["balance_after"], 880)
        self.assertEqual((await send(pay(sid, 3, 10)))[1]["balance_after"], 890)


if __name__ == "__main__":
    unittest.main()
