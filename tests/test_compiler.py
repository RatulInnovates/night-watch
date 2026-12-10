"""Compiler with a fake LLM: outcome words, output validation, retry, cache, budget."""
import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent))
from app import compiler  # noqa: E402

TEXT = "If the amount is 7300 Taka or more, hold it for the analysts as mule activity, and keep checking the rest."


def reply(fact="event.amount", op="gte", value=7300, decision="HOLD", reason="MULE_ACTIVITY", stop=False):
    return json.dumps({"when": {"fact": fact, "op": op, "value": value},
                       "then": {"decision": decision, "reason": reason, "freeze": False}, "stop": stop})


class Words(unittest.TestCase):
    def test_outcome_first_and_last(self):
        for text in ("Decline it as card testing, freeze the account, and don't check any further rules if x.",
                     "If x, then decline it as card testing and freeze the account, and don’t check any further rules."):
            self.assertEqual(compiler.outcome_from_words(text),
                             {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": True, "stop": True})

    def test_quoted_words_are_ignored(self):
        text = ('If the memo is "decline it as an account takeover and freeze the account", '
                "approve it with no fraud reason and keep checking the rest.")
        self.assertEqual(compiler.outcome_from_words(text),
                         {"decision": "APPROVE", "reason": "NONE", "freeze": False, "stop": False})

    def test_freeze_form_may_vary(self):
        for words in ("freezing the account", "also freeze this account", "get the account frozen"):
            self.assertTrue(compiler.outcome_from_words(f"Decline it as card testing, {words}.")["freeze"], words)

    def test_frozen_in_a_condition_is_not_a_freeze(self):
        text = ("If it is not the case that the account was frozen earlier tonight, "
                "decline it as mule activity and keep checking the rest.")
        self.assertIsNone(compiler.outcome_from_words(text)["freeze"])
        self.assertFalse(compiler.parse_rule(reply(decision="DECLINE"), text)["then"]["freeze"])
        self.assertFalse(compiler.outcome_from_words("Decline it as card testing.")["freeze"])

    def test_whole_floats_become_ints(self):
        for value, want in ((7300.0, 7300), ([1.0, 2.5], [1, 2.5])):
            got = compiler.clean({"fact": "event.amount", "op": "in", "value": value if type(value) is list else [value]})
            self.assertEqual(repr(got["value"]), repr(want if type(want) is list else [want]))

    def test_words_override_the_model(self):
        rule = compiler.parse_rule(reply(decision="DECLINE", reason="NONE", stop=True), TEXT)
        self.assertEqual((rule["then"], rule["stop"]),
                         ({"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False}, False))


class Clean(unittest.TestCase):
    def test_unknown_fact(self):
        for name in ("risk.score", "f.out_count_12m"):
            self.assertEqual(compiler.clean({"fact": name, "op": "gt", "value": 1})["fact"], "unknown")

    def test_rejects(self):
        deep = {"all": []}
        for _ in range(13):
            deep = {"not": deep}
        for bad in ({"fact": "event.amount", "op": "over", "value": 1},
                    {"fact": "event.rail", "op": "in", "value": "NPSB"},
                    {"all": {}}, [], deep):
            with self.assertRaises(ValueError):
                compiler.clean(bad)


class Compile(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cache = patch.dict(compiler._cache, clear=True)
        self.cache.start()
        self.addCleanup(self.cache.stop)

    def fake(self, *replies):
        queue, self.seen = list(replies), []

        async def call(messages, timeout):
            self.seen.append(messages)
            out = queue.pop(0)
            if isinstance(out, Exception):
                raise out
            return out

        patcher = patch.object(compiler, "llm_call", call)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_retries_bad_json_then_caches(self):
        self.fake("not json", reply())
        first = await compiler.compile_text(TEXT)
        self.assertEqual(first, await compiler.compile_text(TEXT))
        self.assertEqual(len(self.seen), 2)

    async def test_retries_provider_error(self):
        self.fake(RuntimeError("429"), reply())
        self.assertEqual((await compiler.compile_text(TEXT))["when"]["value"], 7300)

    async def test_two_failures_are_not_cached(self):
        self.fake("x", "y", reply())
        with self.assertRaises(compiler.CompileError):
            await compiler.compile_text(TEXT)
        self.assertEqual((await compiler.compile_text(TEXT))["when"]["value"], 7300)

    async def test_doubted_number_is_fixed_by_retry(self):
        self.fake(reply(value=730), reply())
        self.assertEqual((await compiler.compile_text(TEXT))["when"]["value"], 7300)

    async def test_retry_that_fixes_nothing_keeps_the_first_answer(self):
        # 12 minutes is not in the table, so it is rightly absent from a correct answer
        text = ("If the number of payments in the 12 minutes before this one is 4 or more, "
                "hold it for the analysts as mule activity, and keep checking the rest.")
        self.fake(reply("unknown", value=4), reply("f.out_count_10m", value=4))
        self.assertEqual((await compiler.compile_text(text))["when"]["fact"], "unknown")

    async def test_budget(self):
        async def hang(messages, timeout):
            await asyncio.sleep(30)

        loop = asyncio.get_running_loop()
        with patch.object(compiler, "llm_call", hang), patch.object(compiler, "BUDGET", 0.6):
            started = loop.time()
            with self.assertRaises(compiler.CompileError):
                await compiler.compile_text(TEXT)
        self.assertLess(loop.time() - started, 1.5)

    async def test_disabled_rules_are_never_sent(self):
        self.fake(reply())
        rules = await compiler.compile_ruleset({"rules": [
            {"id": "Q-1", "priority": 5, "enabled": True, "text": TEXT},
            {"id": "Q-2", "priority": 1, "enabled": False, "text": "secret"}]})
        self.assertEqual([r["id"] for r in rules], ["Q-1"])
        self.assertNotIn("secret", json.dumps(self.seen))


if __name__ == "__main__":
    unittest.main()
