import json

from fastapi import FastAPI, Request, Response

from .sequencer import handle

app = FastAPI(title="Night Watch")


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/decide")
async def decide(request: Request):
    status, body = await handle(await request.body())
    return Response(json.dumps(body), status_code=status, media_type="application/json")
