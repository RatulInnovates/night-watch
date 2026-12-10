# Night Watch

A real-time fraud rule engine for the RUET CSE Fest 2K27 AI Hackathon. The bank's rules arrive as
spoken English; the service turns them into condition trees and answers every event of a night, even
when events come late, twice, out of order or not at all.

**Live:** https://night-watch-c8sr.onrender.com (`GET /health`, `POST /decide`)

**The key idea:** an LLM only *translates* rules, once, when a ruleset arrives. Plain Python makes
every decision, so no decision is ever made by a model call. Payments that follow new rules wait for
them to compile.

## How it works

```mermaid
flowchart LR
    E[Event] --> V[Validate] --> S[Sequencer<br>seq order, duplicates, gaps] --> P[Pipeline<br>balances, holds, freezes] --> R[Response]
    P -- SESSION_START, RULES_UPDATE --> C[Compiler<br>LLM + checks + cache]
    C -- condition trees --> P
    P -- money-out event --> X[Evaluator<br>facts + history features]
    X -- decision --> P
```

### Compiling rules

- All enabled rules of a ruleset compile in parallel, within 5 seconds per rule, with one retry.
- The outcome words (decision, reason, freeze, stop) are fixed by the rule language, so code reads
  them from the text and overrides the model where they are unambiguous.
- The model's output is validated: unknown operators are rejected, and unknown facts can never invent data.
- If a number or quoted value from the text is missing from the result, the model is asked again.
- Successful results are cached by rule text. If a ruleset cannot be compiled, the answer is
  `422 COMPILATION_FAILED` and the previous rules stay live.

### Deciding on money events

1. Money coming in is credited and approved.
2. A frozen account is declined.
3. Insufficient funds are declined.
4. The rules run in priority order.
5. A hold beyond the hour's analyst capacity becomes an approval.
6. A declining rule can freeze the account.
7. The balance is updated and the response is stored.

### Messy delivery

- Each night (`session_id`) has its own state and processes its events one at a time in `seq` order,
  so simultaneous payments cannot overspend an account.
- A missing `seq` is given up after `gap_timeout_ms`; if it turns up later it gets `409 STALE_SEQ`.
- A duplicate gets the original response, even after the rules change. The same `seq` with a
  different payload gets `409 PAYLOAD_MISMATCH`.

## Try it

Start a night with an account and no rules (so no model call is needed), then send a payment.
On Windows, run this in Git Bash.

```bash
URL=https://night-watch-c8sr.onrender.com

curl -s $URL/decide -d '{"session_id":"demo","seq":1,"type":"SESSION_START",
 "ts":"2026-12-10T23:00:00+06:00","received_at":"2026-12-10T23:00:00+06:00",
 "config":{"night_start":"2026-12-10T23:00:00+06:00","night_end":"2026-12-11T05:00:00+06:00",
 "gap_timeout_ms":1500,"hold_capacity_per_hour":5,
 "accounts":[{"account_id":"A-1","customer_id":"C-1","balance":80000}],
 "rules":{"version":"1","default":{"decision":"APPROVE","reason":"NONE"},"rules":[]}}}'

curl -s $URL/decide -d '{"session_id":"demo","seq":2,"type":"TRANSFER",
 "ts":"2026-12-10T23:05:00+06:00","received_at":"2026-12-10T23:05:01+06:00",
 "customer":{"id":"C-1","segment":"SALARIED","age_band":"26-35","account_age_days":900,
 "last_active_days":1,"avg_monthly_out":30000,"home_geo":"Dhaka"},
 "account_id":"A-1","amount":15000,"rail":"NPSB","device_id":"D-1","geo":"Dhaka",
 "counterparty":{"account_id":"X-9","bank":"Bank","name":"Rahim","first_seen":null}}'
```

The second call answers:

```json
{"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [], "actions": [],
 "balance_after": 65000, "facts": {}, "explanation": "APPROVE: No rule matched; default applied."}
```

Use a new `session_id` to run it again with different values.

## Run it yourself

Needs Python 3.11 or newer.

```bash
git clone https://github.com/RatulInnovates/night-watch.git
cd night-watch
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Set these environment variables (see `.env.example`; the app does not load `.env` files):

| Variable | Value |
|---|---|
| `LLM_PROVIDER` | `openai` (default, any OpenAI-compatible API) or `anthropic` (any Anthropic-compatible API) |
| `LLM_API_KEY` | required |
| `LLM_MODEL` | required |
| `LLM_BASE_URL` | optional, for another provider |
| `COMPILE_BUDGET_S` | optional, seconds allowed per rule, default `5.0` |

The deployed service uses:

```bash
export LLM_PROVIDER=anthropic LLM_BASE_URL=https://api-cli.puku.sh LLM_MODEL=puku-ai-2.8 LLM_API_KEY=...
```

In PowerShell, set each one like `$env:LLM_MODEL="puku-ai-2.8"`.

Then start it:

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

Or with Docker, with the variables set in your shell:

```bash
docker build -t night-watch .
docker run -p 8000:8000 -e LLM_PROVIDER -e LLM_BASE_URL -e LLM_MODEL -e LLM_API_KEY night-watch
```

**Always one worker and one instance:** night state is held in memory, and a restart erases it.

## Tests

```bash
python -m unittest discover tests            # offline, with a fake LLM
python tests/compile_check.py                # real LLM: Night 0 rules and unseen wordings
python tests/replay.py https://your-url      # replay the Night 0 practice night
DEPLOY_URL=https://your-url python -m unittest tests.test_deploy -v   # live checks
# PowerShell: run $env:DEPLOY_URL="https://your-url" first, then the python command
```

The offline tests cover validation, the money pipeline, the history features, the evaluator, the
compiler, and ordering and duplicates. The live checks are skipped unless `DEPLOY_URL` is set.

## Project layout

| File | Job |
|---|---|
| `app/main.py` | The two HTTP endpoints |
| `app/validate.py` | Request checks and `400` codes |
| `app/sequencer.py` | Ordering, duplicates, gap timeout |
| `app/session.py` | The state of one night |
| `app/pipeline.py` | Decision pipeline and ledger |
| `app/features.py` | Built-in facts and history features |
| `app/evaluator.py` | Condition logic and rule ordering |
| `app/compiler.py` | LLM compiler, validation, cache |
| `app/rule_language.txt` | The instructions given to the LLM |
| `app/keywords.py` | Declarative keyword tables |

## Tech stack

Python 3.12, FastAPI, Uvicorn, httpx and `unittest`. Packaged with Docker and hosted on Render.
No database: night state is kept in memory.

## Assumptions

The problem documents do not state these:

- When several rules match, the strictest decision wins (`DECLINE > HOLD > APPROVE`), and the reasons
  are the unique non-`NONE` ones in order.
- `SESSION_START` with a `seq` other than 1 is `400 INVALID_FIELD`.

## AI models and coding assistants

- **In the service:** Puku `puku-ai-2.8` turns rule text into condition trees. It never makes a decision on a transaction.
- **Coding assistants:** Claude (Anthropic), including Claude Code, helped write the code, tests and documentation.
- **Planning:** ChatGPT (OpenAI) was used to plan the architecture.
