"""Replay Night 0 against a running service: python tests/replay.py https://your-url"""
import asyncio
import json
import sys
import uuid
from pathlib import Path

import httpx

NIGHT = json.loads(Path(__file__).with_name("Night_Watch_Night_0.json").read_text(encoding="utf-8"))
GRADED = ("decision", "reason_codes", "matched_rules", "actions", "balance_after", "facts", "error")


def groups():
    """Single deliveries, or a whole out-of-order wave in its listed order."""
    out, wave = [], []
    for d in NIGHT["deliveries"]:
        if d["wave"] == "ooo":
            wave.append(d)
            continue
        if wave:
            out.append(wave)
            wave = []
        out.append([d])
    if wave:
        out.append(wave)
    order = iter(w["order"] for w in NIGHT["waves"] if w["kind"] == "ooo")
    for i, g in enumerate(out):
        if g[0]["wave"] == "ooo":
            seqs = next(order)
            out[i] = sorted(g, key=lambda d: seqs.index(d["event"]["seq"]))
    return out


async def replay(client):
    session_id, failures = f"replay-{uuid.uuid4().hex[:8]}", []

    async def send(d, delay):
        await asyncio.sleep(delay)
        r = await client.post("/decide", json={**d["event"], "session_id": session_id}, timeout=8)
        return d, r

    for group in groups():
        for d, r in await asyncio.gather(*(send(d, i * 0.05) for i, d in enumerate(group))):
            got, want = r.json(), d["body"]
            wrong = {k: (got.get(k), want[k]) for k in GRADED if k in want and got.get(k) != want[k]}
            if r.status_code != d["status"] or wrong:
                failures.append((d["event"]["seq"], r.status_code, wrong))
    return failures


async def main():
    async with httpx.AsyncClient(base_url=sys.argv[1].rstrip("/")) as client:
        print((await client.get("/health", timeout=90)).json())
        failures = await replay(client)
    print("Night 0 PASS" if not failures else f"FAILED (seq, status, got/want): {failures}")
    sys.exit(bool(failures))


if __name__ == "__main__":
    asyncio.run(main())
