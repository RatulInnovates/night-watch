"""Ordering, duplicates and the gap timeout. One worker task per session."""
import asyncio
import json
import logging

from . import pipeline, validate
from .session import Session

log = logging.getLogger("nightwatch")
sessions = {}


class Pending:
    def __init__(self, payload, event):
        loop = asyncio.get_running_loop()
        self.payload, self.event = payload, event
        self.arrival = loop.time()
        self.result = loop.create_future()


async def _work(session):
    """Process events in seq order. Events are applied one at a time, so a slow
    compile can never be overtaken or skipped."""
    loop = asyncio.get_running_loop()
    while session.pending:
        item = session.pending.get(session.next_seq)
        if item:
            try:
                status, body = await pipeline.apply(session, item.event)
            except Exception:
                log.exception("failed on seq %s", session.next_seq)
                status, body = 500, {"error": "INTERNAL_ERROR"}
            session.done[session.next_seq] = (item.payload, status, body)
            del session.pending[session.next_seq]
            session.next_seq += 1
            item.result.set_result((status, body))
            continue
        # Next seq has not arrived: wait, measured from the oldest waiting event.
        remaining = min(p.arrival for p in session.pending.values()) + session.gap - loop.time()
        if remaining <= 0:
            session.next_seq = min(session.pending)
            continue
        session.wake.clear()
        try:
            await asyncio.wait_for(session.wake.wait(), remaining)
        except asyncio.TimeoutError:
            pass


async def handle(raw):
    try:
        data = validate.parse(raw)
        event = validate.check(data, sessions)
        # a duplicate may differ only in received_at (organizer clarification)
        payload = json.dumps({k: v for k, v in data.items() if k != "received_at"}, sort_keys=True)
    except validate.Invalid as e:
        return 400, {"error": e.code}
    except RecursionError:
        return 400, {"error": "INVALID_FIELD"}

    sid, seq = event["session_id"], event["seq"]
    session = sessions.get(sid)
    if session is None:
        session = sessions[sid] = Session(event["config"])

    stored = session.done.get(seq)
    waiting = session.pending.get(seq)
    if stored:
        if stored[0] != payload:
            return 409, {"error": "PAYLOAD_MISMATCH"}
        return stored[1], stored[2]
    if waiting:
        if waiting.payload != payload:
            return 409, {"error": "PAYLOAD_MISMATCH"}
    elif seq < session.next_seq:
        return 409, {"error": "STALE_SEQ"}
    else:
        waiting = session.pending[seq] = Pending(payload, event)
        session.wake.set()
        if session.worker is None or session.worker.done():
            session.worker = asyncio.create_task(_work(session))
    return await asyncio.shield(waiting.result)
