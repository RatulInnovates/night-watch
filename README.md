# Night Watch

Real-time fraud rule engine for the RUET CSE Fest 2K27 AI Hackathon.
`GET /health`, `POST /decide`.

An LLM turns each spoken rule into a condition tree when a ruleset arrives. Plain Python
evaluates it, so no decision ever depends on a live model call.

## Run

    pip install -r requirements.txt
    export LLM_PROVIDER=openai LLM_API_KEY=... LLM_MODEL=...
    uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1

Always one worker and one instance: night state is held in memory.

## Test

    python -m unittest discover tests          # offline, fake LLM
    python tests/compile_check.py              # real LLM, Night 0 rules
    python tests/replay.py https://your-url    # Night 0 against a deployment

## Layout

| File | Job |
|---|---|
| `app/validate.py` | Request checks and 400 codes |
| `app/sequencer.py` | Ordering, duplicates, gap timeout |
| `app/pipeline.py` | Seven-step decision pipeline and ledger |
| `app/features.py` | Built-in facts and history features |
| `app/evaluator.py` | Condition logic and rule ordering |
| `app/compiler.py` | LLM compiler, validation, cache |
| `app/keywords.py` | Declarative keyword tables |

## Assumptions

Not stated in the problem documents:
- When several rules match, `DECLINE > HOLD > APPROVE`; reasons are the unique non-`NONE` ones in order.
- `SESSION_START` with `seq` other than 1 is `400 INVALID_FIELD`.
