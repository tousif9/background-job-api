# Background job API

A small FastAPI service whose slow work runs in a background job with Inngest.

## Run it

```bash
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

Two terminals, one command each:

```bash
# Terminal 1: the API
uvicorn main:app --port 8000

# Terminal 2: the Inngest Dev Server (the worker's engine + dashboard, needs Node.js, no account)
npx inngest-cli@latest dev -u http://localhost:8000/api/inngest
```

`curl -i http://localhost:8000/health` returns `200` and `{"status":"ok"}`. The dashboard is at http://localhost:8288.

## Stage 1: the first background function

`say-hello` runs when the event `test/hello` arrives. It sleeps 5 seconds as a step, then returns "Hello from the background!".

![say-hello run in the Inngest dashboard: Completed, with the 5-second wait-a-moment step](docs/1-say-hello.png)
