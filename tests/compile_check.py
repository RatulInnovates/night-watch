"""Try the real LLM on Night 0's rules and print the result: python tests/compile_check.py"""
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from app.compiler import compile_text  # noqa: E402


async def main():
    night = json.loads(Path(__file__).with_name("Night_Watch_Night_0.json").read_text(encoding="utf-8"))
    rulesets = [e["event"].get("rules") or e["event"].get("config", {}).get("rules") for e in night["deliveries"]]
    for ruleset in filter(None, rulesets):
        for rule in ruleset["rules"]:
            started = time.monotonic()
            result = await compile_text(rule["text"])
            print(rule["id"], f"{time.monotonic() - started:.1f}s", json.dumps(result))


asyncio.run(main())
