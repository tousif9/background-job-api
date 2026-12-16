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
