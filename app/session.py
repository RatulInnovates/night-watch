"""State of one night. Nothing is shared between sessions."""
import asyncio


class Session:
    def __init__(self, config):
        self.balances = {a["account_id"]: a["balance"] for a in config["accounts"]}
        self.capacity = config["hold_capacity_per_hour"]
        self.gap = min(config["gap_timeout_ms"], 60_000) / 1000  # huge ints overflow
        self.default = config["rules"]["default"]
        self.rules = []          # compiled, enabled rules of the live ruleset
        self.frozen = set()
        self.holds = {}          # seq -> (account, amount, internal receiver or None)
        self.holds_used = {}     # "YYYY-MM-DDTHH" -> count
        self.history = []        # (epoch, event) in seq order
        self.transfers = {}      # seq -> payee account
        self.fraud_payees = set()
        self.next_seq = 1
        self.pending = {}        # seq -> Pending (waiting or being processed)
        self.done = {}           # seq -> (payload, status, body)
        self.wake = asyncio.Event()
        self.worker = None
