"""Module 1. Offline: the server boots like the container. Live: set DEPLOY_URL=https://..."""
import os
import random
import socket
import subprocess
import sys
import time
import unittest
import uuid
from pathlib import Path

import httpx

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(Path(__file__).parent))
import replay

URL = os.environ.get("DEPLOY_URL", "").rstrip("/")


class Boot(unittest.TestCase):
    def test_health_without_llm_settings(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        env = {k: v for k, v in os.environ.items() if not k.startswith("LLM_")}
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port), "--workers", "1"],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 90
            while True:
                try:
                    r = httpx.get(f"http://127.0.0.1:{port}/health", timeout=2, trust_env=False)
                    break
                except httpx.TransportError:
                    self.assertIsNone(server.poll(), "server exited")
                    self.assertLess(time.monotonic(), deadline, "not healthy in 90 s")
                    time.sleep(0.2)
            self.assertEqual((r.status_code, r.json()), (200, {"status": "ok"}))
        finally:
            server.terminate()
            server.wait(10)

    def test_container_runs_one_worker_on_host_port(self):
        docker = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("--workers 1", docker)
        self.assertIn("${PORT:-8000}", docker)
        self.assertIn("COPY app app", docker)


@unittest.skipUnless(URL, "set DEPLOY_URL to test a deployment")
class Live(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(base_url=URL, timeout=90)

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_health(self):
        r = await self.client.get("/health")
        self.assertEqual((r.status_code, r.json()), (200, {"status": "ok"}))

    async def test_unseen_rules_compile_under_6s(self):
        # a fresh amount each run, so the compile cache cannot answer
        n = random.randrange(20000, 90000)
        texts = [f"If the amount is {n} Taka or more, hold it for the analysts as mule activity, "
                 "and keep checking the rest.",
                 f"Decline it as card testing if the amount is more than {n * 7} Taka. "
                 "Don't check any further rules.",
                 f"If the sending balance is less than {n % 90 + 1} Taka and the hour is less than 5, "
                 "hold it for the analysts as an account takeover, and keep checking the rest."]
        sid, ts = f"deploy-{uuid.uuid4().hex[:8]}", "2026-03-02T14:00:00+06:00"
        start = dict(
            session_id=sid, seq=1, type="SESSION_START", ts=ts, received_at=ts,
            config=dict(night_start=ts, night_end="2026-03-02T23:00:00+06:00", gap_timeout_ms=1500,
                        hold_capacity_per_hour=5,
                        accounts=[dict(account_id="A-71", customer_id="C-71", balance=500000)],
                        rules=dict(version="t", default=dict(decision="APPROVE", reason="NONE"),
                                   rules=[dict(id=f"Q-{i}", priority=i, enabled=True, text=t)
                                          for i, t in enumerate(texts)])))
        began = time.monotonic()
        r = await self.client.post("/decide", json=start)
        took = time.monotonic() - began
        print(f"\ncompiled {len(texts)} rules in {took:.2f} s")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertLess(took, 6)

        pay = dict(session_id=sid, seq=2, type="TRANSFER", ts=ts, received_at=ts, account_id="A-71",
                   customer=dict(id="C-71", segment="GENERAL", age_band="26-35", account_age_days=400,
                                 last_active_days=1, avg_monthly_out=30000, home_geo="Sylhet"),
                   amount=n, rail="NPSB", device_id="D-71", geo="Sylhet",
                   counterparty=dict(account_id="X-71", bank="b", name="n", first_seen=None))
        body = (await self.client.post("/decide", json=pay)).json()
        self.assertEqual((body["decision"], body["reason_codes"], body["matched_rules"]),
                         ("HOLD", ["MULE_ACTIVITY"], ["Q-0"]), body)

    async def test_night0(self):
        self.assertEqual(await replay.replay(self.client), [])


if __name__ == "__main__":
    unittest.main()
