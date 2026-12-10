# Night Watch

Real-time fraud rule engine for the RUET CSE Fest 2K27 AI Hackathon.
`GET /health`, `POST /decide`.

An LLM turns each spoken rule into a condition tree when a ruleset arrives. Plain Python
evaluates it, so no decision ever depends on a live model call.

## Tech stack

- Python 3.12 (the Docker image)
- FastAPI and Uvicorn for the HTTP service
- httpx for LLM calls
- `unittest` for tests
- Docker for deployment
- No database: night state is kept in memory

## Setup

    git clone https://github.com/RatulInnovates/night-watch.git
    cd night-watch
    python -m venv .venv
    source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
    pip install -r requirements.txt

Set the LLM variables (the app reads the environment; it does not load `.env` files):

| Variable | Value |
|---|---|
| `LLM_PROVIDER` | `openai` (default, any OpenAI-compatible API) or `anthropic` (any Anthropic-compatible API) |
| `LLM_API_KEY` | required |
| `LLM_MODEL` | required |
| `LLM_BASE_URL` | optional, for another provider |
| `COMPILE_BUDGET_S` | optional, seconds allowed per rule, default `5.0` |

For the model we use:

    export LLM_PROVIDER=anthropic LLM_BASE_URL=https://api-cli.puku.sh LLM_MODEL=puku-ai-2.8 LLM_API_KEY=...

In PowerShell, set each one as `$env:LLM_MODEL="puku-ai-2.8"`.

Run:

    uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1

Or with Docker, with the variables set in your shell:

    docker build -t night-watch .
    docker run -p 8000:8000 -e LLM_PROVIDER -e LLM_BASE_URL -e LLM_MODEL -e LLM_API_KEY night-watch

Always one worker and one instance: night state is held in memory.

## AI models and coding assistants

- **In the service:** Puku `puku-ai-2.8` turns rule text into condition trees. It never makes a decision on a transaction.
- **Coding assistants:** Claude (Anthropic), including Claude Code, helped write the code, tests and documentation.
- **Planning:** ChatGPT (OpenAI) was used to plan the architecture.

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
