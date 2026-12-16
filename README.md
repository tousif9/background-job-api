# Background job API

A small FastAPI service that moves slow work out of the request. `POST /reports` answers in about 10 ms with `202 Accepted`, an Inngest background function spends 8 seconds making the report, and `GET /reports/{id}` tells the client when it's ready. A cron function counts the reports every minute with no request at all.

| How the work starts | Here |
| --- | --- |
| A client asks and waits | `GET /health`, `GET /reports/{id}` |
| A client asks, the work happens later | `POST /reports` → event `report/requested` → `make-report` |
| Nobody asks, the clock starts it | `heartbeat`, cron `* * * * *` |

![Inngest dashboard: the app's functions and their triggers](docs/functions.png)

## Run it

Needs Python 3.10+ and Node.js (only for `npx`, to start the Dev Server). No Inngest account or keys: everything runs on your machine.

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

Then make a report and poll it:

```bash
curl -X POST http://localhost:8000/reports -H "Content-Type: application/json" -d '{"topic":"cats"}'
curl http://localhost:8000/reports/<id>        # pending, then done about 8 seconds later
```

On Windows PowerShell, use `curl.exe` and escape the quotes: `-d '{\"topic\":\"cats\"}'`, or open http://localhost:8000/docs and press "Try it out".

## Endpoints

| Method | Path | What it does |
| --- | --- | --- |
| `GET` | `/health` | `200 {"status":"ok"}` |
| `POST` | `/reports` | Body `{"topic": "cats"}`. Saves the report as `pending`, sends `report/requested`, returns `202 {"id", "status": "pending"}` at once. Missing or blank topic → `400`, and no event is sent. If the event can't be sent (Dev Server not running) → `503`, and no stuck `pending` report is left behind. |
| `GET` | `/reports` | Every report and its status, oldest first: the job system's control panel. |
| `GET` | `/reports/{id}` | The report: `pending`, then `done` + `result`, or `failed` + `error`. Unknown id → `404`. |
| | `/api/inngest` | Where the Dev Server talks to the app (registers functions, runs steps). Not for clients. |

## Functions

| Function | Trigger | Steps | What it does |
| --- | --- | --- | --- |
| `say-hello` | event `test/hello` | `wait-a-moment` (sleep 5 s) | Returns "Hello from the background!" (Stage 1 warm-up) |
| `make-report` | event `report/requested` | `do-the-slow-work` (sleep 8 s), `build-report` | Builds the report and marks it `done`. `retries=2`; after the last failure, its `on_failure` handler marks the report `failed`. |
| `heartbeat` | cron `* * * * *` | `count-reports` | Logs "Reports: X pending, Y done, Z failed" every minute |

Reports live in a Python dict, so they are gone when the API restarts. That's deliberate for this exercise; a real service would use a database.

## Stage 1: the first background function

`say-hello` runs when the event `test/hello` arrives. It sleeps 5 seconds as a step, then returns "Hello from the background!".

![say-hello run in the Inngest dashboard: Completed, with the 5-second wait-a-moment step](docs/1-say-hello.png)

## Stage 2: accept now, work later

`POST /reports` saves the order as `pending`, sends the event `report/requested` and answers **at once** with `202 Accepted`. It does no slow work itself. The `make-report` function picks up the event and does the work in two steps: `do-the-slow-work` (an 8-second sleep standing in for an AI call or a big export) and `build-report` (builds the result and marks the report `done`). The client finds out by polling `GET /reports/{id}`.

Proof, recorded on 16 December 2026:

```text
$ time curl -i -X POST http://localhost:8000/reports -H "Content-Type: application/json" -d '{"topic":"cats"}'
HTTP/1.1 202 Accepted
{"id":"d24dd3b2","status":"pending"}
real    0m0.010s

$ curl http://localhost:8000/reports/d24dd3b2            # straight away
{"id":"d24dd3b2","topic":"cats","status":"pending"}

$ curl http://localhost:8000/reports/d24dd3b2            # 10 seconds later
{"id":"d24dd3b2","topic":"cats","status":"done","result":{"title":"Report on cats","summary":"A short report about cats, built in the background.","finished_at":"2026-12-16T13:53:48"}}

$ curl http://localhost:8000/reports/nope1234
{"detail":"Report nope1234 not found"}                   # 404
```

The POST answered in **10 ms** even though the work takes 8 seconds. Between "accepted" and "done" the report is *eventually consistent*: the answer exists soon, not now.

![make-report run: Completed, do-the-slow-work 8.000 s then build-report 4 ms](docs/2-make-report.png)

## Stage 3: jobs fail, so watch the retry

`make-report` has `retries=2`: one attempt plus two retries. A report with the topic `fail` raises "The report oven is broken!" inside `build-report`, so every attempt fails. Inngest waits a little longer before each retry (backoff), and after the third failure the run ends **Failed**. Then the `on_failure` handler runs once and marks the report `failed`, so the client isn't left polling `pending` forever:

```text
$ curl -X POST http://localhost:8000/reports -H "Content-Type: application/json" -d '{"topic":"fail"}'
{"id":"08c31bc1","status":"pending"}                     # 202

$ curl http://localhost:8000/reports/08c31bc1            # about 80 seconds later
{"id":"08c31bc1","topic":"fail","status":"failed","error":"The report oven is broken!"}
```

![make-report run: Failed, build-report with "2 retries" and Attempt 0, 1 and 2 spread out over 80 seconds](docs/3-retries.png)

Bad input never gets that far. No body, `{}` or a blank topic returns `400` and sends no event, so no job is created:

```text
$ curl -X POST http://localhost:8000/reports -H "Content-Type: application/json" -d '{}'
{"detail":"\"topic\" is required, e.g. {\"topic\": \"cats\"}"}   # 400
```

**Retry or reject?** A missing topic will be just as missing on the third try, so it is rejected at the door with a 400; a retry only helps when the input is fine but the moment is bad, like a network drop or a service that is briefly down.

## Stage 4: the clock knocks

`heartbeat` has a cron trigger instead of an event: `* * * * *`, every minute. Every minute is only for testing; a real one would run daily. No endpoint and no event start it; the clock is the only trigger. Each run counts the reports in a step called `count-reports` and logs one summary line. Two runs a minute apart, from the API's log while 2 reports finished and 1 failed:

```text
INFO:     Reports: 1 pending, 2 done, 0 failed
INFO:     Reports: 0 pending, 2 done, 1 failed
```

![Runs list: heartbeat runs one minute apart, completed and failed make-report runs, and the failure handler](docs/4-all-runs.png)

**Daily at 08:00:** `0 8 * * *` runs it every day at 08:00 (minute 0, hour 8, any day, any month, any weekday).
**Sundays at 22:00:** `0 22 * * 0` runs it every Sunday at 22:00 (day-of-week 0 is Sunday).

Cron runs in UTC unless told otherwise. 08:00 UTC is 16:00 in Kuching, so for local time I'd write `TZ=Asia/Kuching 0 8 * * *`, which Inngest supports.

## Extras and stretch goals

### Ask twice, build once (idempotency)

Before building, `build-report` checks the saved status. If the report is already `done`, it returns the saved result instead of building it again. To test it, I made a report and then sent the **same** `report/requested` event (same report id) a second time through the Dev Server. Two `make-report` runs ran, and the second one logged:

```text
INFO:     Report db3e5878 is already done, not building it again
```

The report was built once, with one `finished_at`. **Why it matters:** job systems deliver "at least once", so a retry after a timeout or a duplicate event *will* run the same job twice someday, and a job that isn't idempotent would then email the customer twice or charge them twice.

### The restart experiment (durable)

I started a report, stopped the API 3 seconds into the 8-second sleep, waited, and started it again:

```text
14:08:49 POST -> {"id":"dfd0920d","status":"pending"}
14:08:52 API stopped (Ctrl-C) during the sleep
14:08:57 API started again
14:08:57 GET -> {"detail":"Report dfd0920d not found"} (HTTP 404)
14:09:07 GET -> {"id":"dfd0920d","topic":"restart","status":"done",...,"finished_at":"2026-12-16T14:08:57"}} (HTTP 200)
```

The job survived because the sleep lives in the Inngest Dev Server, not in my API: once the API came back, Inngest called `build-report` and the run finished as **Completed** in 8.2 seconds, as if nothing had happened. My in-memory dict did *not* survive, which is why the first poll said 404. `build-report` rebuilds the record from the event's data (`reports.setdefault(...)`), so the finished report reappeared. A database would remove even that short 404.

![make-report run that survived the restart: Completed, 2:08:49 to 2:08:57](docs/5-restart.png)

### Tests

```bash
pytest -q
```

Nine endpoint tests: `202` plus exactly one `report/requested` event with the right data, `400` with **no** event for each kind of bad input (no body, `{}`, empty and blank topic), `503` with no stuck report when the queue is down, `404` for an unknown id, and the list endpoint. The Inngest client is swapped for a recorder, so the tests need no Dev Server and run in under a second.

### Not done

The concurrency-limit stretch and the bonus AI rematch. The rematch asks for my own prompt written from memory, so it's mine to do separately if I choose to.
