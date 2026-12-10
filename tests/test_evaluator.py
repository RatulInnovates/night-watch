"""Phase 2: operators and rule ordering, from Rule Language sections 1.2 to 1.5."""
import sys
import unicodedata
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from app.evaluator import evaluate, leaf, run
from app.keywords import OPERATORS

BIG = 2 ** 40
NFC = unicodedata.normalize("NFC", "টাকা পাঠান য়")
NFD = unicodedata.normalize("NFD", NFC)


def cond(fact, op, value=None):
    return {"fact": fact, "op": op, "value": value}


def rule(rid, priority, when, decision="HOLD", reason="MULE_ACTIVITY", freeze=False, stop=False):
    return {"id": rid, "priority": priority, "when": when, "stop": stop,
            "then": {"decision": decision, "reason": reason, "freeze": freeze}}


YES, NO = {"all": []}, {"any": []}
DEFAULT = {"decision": "HOLD", "reason": "CARD_TESTING"}


class Operators(unittest.TestCase):
    def check(self, rows):
        for value, op, target, expected in rows:
            with self.subTest(value=value, op=op, target=target):
                self.assertIs(leaf(value, op, target), expected)

    def test_all_ten_are_known(self):
        self.assertEqual(len(OPERATORS), 10)

    def test_equality_is_type_strict(self):
        self.check([("a", "eq", "a", True), ("a", "eq", "A", False), ("a ", "eq", "a", False),
                    ("a", "neq", "A", True), (1, "eq", 1, True), (True, "eq", 1, False), (1, "eq", True, False),
                    (True, "neq", 1, False), ("7000", "eq", 7000, False), ("7000", "neq", 7000, False),
                    (False, "eq", False, True), ("", "eq", "", True)])

    def test_numbers(self):
        self.check([(5, "gt", 5, False), (5, "gte", 5, True), (5, "lt", 5, False), (5, "lte", 5, True),
                    (-5, "lt", -4, True), (BIG + 1, "gt", BIG, True), (BIG, "gt", BIG, False),
                    (True, "gte", 0, False), (5, "gte", True, False), ("5", "gte", 1, False)])

    def test_lists(self):
        self.check([("a", "in", ["a"], True), ("a", "in", [], False), ("a", "not_in", [], True),
                    (True, "in", [1], False), (True, "not_in", [1], True), (1, "in", [True, 1], True),
                    ("a", "not_in", ["a"], False)])

    def test_missing(self):
        for op in OPERATORS:
            with self.subTest(op=op):
                self.assertIs(leaf(None, op, [] if op in ("in", "not_in", "contains_any") else 1),
                              op == "is_missing")
        self.check([(0, "is_missing", None, False), ("", "is_missing", "ignored", False),
                    (False, "is_missing", None, False)])

    def test_contains_any(self):
        self.check([("Send CASH now", "contains_any", ["cash"], True), ("cash", "contains_any", ["CaSh"], True),
                    (NFD, "contains_any", [NFC], True), (NFC, "contains_any", [NFD], True),
                    ("x", "contains_any", [], False), ("", "contains_any", [""], True),
                    ("x", "contains_any", [""], True), (7, "contains_any", ["7"], False),
                    ("7", "contains_any", [7], False), (True, "contains_any", ["true"], False)])

    def test_groups(self):
        self.assertTrue(evaluate(YES, None))
        self.assertFalse(evaluate(NO, None))
        deep = {"not": {"any": [{"all": [YES, {"not": cond("gone", "neq", 1)}]}, NO]}}
        self.assertFalse(evaluate(deep, lambda _: None))
        self.assertTrue(evaluate({"not": cond("gone", "eq", 1)}, lambda _: None))


class Run(unittest.TestCase):
    def go(self, rules, event=None, compute=lambda name: None):
        return run(rules, DEFAULT, event or {}, compute)

    def test_priority_then_id_in_code_point_order(self):
        rules = [rule("b", 2, YES), rule("a", 2, YES), rule("Z", 2, YES), rule("zz", -1, YES)]
        self.assertEqual(self.go(rules)[2], ["zz", "Z", "a", "b"])

    def test_stop_only_when_it_matches(self):
        rules = [rule("1", 1, NO, stop=True), rule("2", 2, YES, stop=True), rule("3", 3, YES)]
        self.assertEqual(self.go(rules)[2], ["2"])

    def test_default(self):
        self.assertEqual(self.go([rule("1", 1, NO)])[:4], ("HOLD", ["CARD_TESTING"], [], False))
        self.assertEqual(self.go([])[4], {})

    def test_strictest_wins_and_reasons_come_from_its_rules(self):
        rules = [rule("1", 1, YES, "APPROVE", "NONE"), rule("2", 2, YES, "DECLINE", "ACCOUNT_TAKEOVER", True),
                 rule("3", 3, YES, "HOLD", "MULE_ACTIVITY"), rule("4", 4, YES, "HOLD", "ACCOUNT_TAKEOVER")]
        self.assertEqual(self.go(rules)[:4],
                         ("DECLINE", ["ACCOUNT_TAKEOVER"], ["1", "2", "3", "4"], True))
        self.assertEqual(self.go(rules[2:])[:2], ("HOLD", ["MULE_ACTIVITY", "ACCOUNT_TAKEOVER"]))
        self.assertEqual(self.go([rules[0]])[:2], ("APPROVE", ["NONE"]))

    def test_facts_cover_every_live_rule_and_no_event_fields(self):
        values = {"account.balance": 5, "f.bills_20m": 0}
        rules = [rule("1", 1, cond("event.amount", "eq", 9), stop=True),
                 rule("2", 2, {"not": {"any": [cond("account.balance", "gt", 1), cond("f.last_memo", "eq", "x")]}}),
                 rule("3", 3, {"all": [cond("f.bills_20m", "eq", 0), cond("unknown", "eq", 1)]})]
        result = self.go(rules, {"amount": 9}, values.get)
        self.assertEqual(result[2], ["1"])
        self.assertEqual(result[4], {"account.balance": 5, "f.last_memo": None, "f.bills_20m": 0})


if __name__ == "__main__":
    unittest.main()
