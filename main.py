import logging
import os
import uuid
from datetime import datetime, timedelta

import inngest
import inngest.fast_api
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

logger = logging.getLogger("uvicorn.error")

# The worker. Dev mode talks to the local Dev Server on :8288, which needs no account and no keys.
# Set APP_ENV=production only when deploying with real Inngest keys.
inngest_client = inngest.Inngest(
    app_id="report-api",
    logger=logger,
    is_production=os.getenv("APP_ENV") == "production",
)


@inngest_client.create_function(fn_id="say-hello", trigger=inngest.TriggerEvent(event="test/hello"))
async def say_hello(ctx: inngest.Context) -> str:
    await ctx.step.sleep("wait-a-moment", timedelta(seconds=5))
    return "Hello from the background!"


# In-memory store: report id -> {"id", "topic", "status", ...}. It forgets everything on restart (on purpose, for now).
reports: dict[str, dict] = {}


async def mark_failed(ctx: inngest.Context) -> None:
    """Runs once, after the last retry has failed: someone must find out, so the report says so."""
    original = ctx.event.data["event"]["data"]
    error = ctx.event.data.get("error", {}).get("message", "unknown error")
    if original["id"] in reports:
        reports[original["id"]] |= {"status": "failed", "error": error}
    logger.error("Report %s failed after all retries: %s", original["id"], error)


@inngest_client.create_function(
    fn_id="make-report",
    trigger=inngest.TriggerEvent(event="report/requested"),
    retries=2,  # 1 attempt + 2 retries = 3 attempts, then on_failure
    on_failure=mark_failed,
)
async def make_report(ctx: inngest.Context) -> dict:
    report_id, topic = ctx.event.data["id"], ctx.event.data["topic"]

    # Step 1: the slow part. A stand-in for an AI call or a big export.
    await ctx.step.sleep("do-the-slow-work", timedelta(seconds=8))

    # Step 2: build the result and save it where GET /reports/{id} can see it.
    async def build_report() -> dict:
        # The event carries everything needed, so a restarted API (empty dict) can still finish the job.
        report = reports.setdefault(report_id, {"id": report_id, "topic": topic, "status": "pending"})
        if report["status"] == "done":  # idempotency: the same event delivered twice builds the report once
            logger.info("Report %s is already done, not building it again", report_id)
            return report["result"]
        if topic == "fail":
            raise RuntimeError("The report oven is broken!")  # a pretend outage, to watch the retries
        result = {
            "title": f"Report on {topic}",
            "summary": f"A short report about {topic}, built in the background.",
            "finished_at": datetime.now().isoformat(timespec="seconds"),
        }
        report |= {"status": "done", "result": result}
        return result

    return await ctx.step.run("build-report", build_report)


@inngest_client.create_function(fn_id="heartbeat", trigger=inngest.TriggerCron(cron="* * * * *"))
async def heartbeat(ctx: inngest.Context) -> str:
    """No request, no event: the clock is the only trigger. Every minute is for testing; real life would be daily."""

    async def count_reports() -> str:
        counts = {status: 0 for status in ("pending", "done", "failed")}
        for report in reports.values():
            counts[report["status"]] += 1
        return f"Reports: {counts['pending']} pending, {counts['done']} done, {counts['failed']} failed"

    line = await ctx.step.run("count-reports", count_reports)  # a step, so the line shows in the dashboard
    ctx.logger.info(line)
    return line


app = FastAPI(title="Report API")


class ReportRequest(BaseModel):
    topic: str | None = None


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/reports", status_code=202)
async def request_report(body: ReportRequest | None = None):
    """The fast door: save the order, hand it to the worker, answer at once. No slow work happens here."""
    topic = (body.topic or "").strip() if body else ""
    if not topic:  # bad input is rejected at the door: no report, no event, no retries
        raise HTTPException(status_code=400, detail='"topic" is required, e.g. {"topic": "cats"}')
    report_id = uuid.uuid4().hex[:8]
    reports[report_id] = {"id": report_id, "topic": topic, "status": "pending"}
    try:
        await inngest_client.send(inngest.Event(name="report/requested", data={"id": report_id, "topic": topic}))
    except Exception:
        # No worker got the order, so don't leave a report that will stay "pending" forever.
        del reports[report_id]
        logger.exception("Could not send report/requested")
        raise HTTPException(status_code=503, detail="The job queue is unavailable. Is the Inngest Dev Server running?")
    return {"id": report_id, "status": "pending"}


@app.get("/reports")
def list_reports():
    """The control panel: every report and its status, newest last."""
    return list(reports.values())


@app.get("/reports/{report_id}")
def read_report(report_id: str):
    """The status endpoint: pending first, done + result later."""
    if report_id not in reports:
        raise HTTPException(status_code=404, detail=f"Report {report_id} not found")
    return reports[report_id]


inngest.fast_api.serve(app, inngest_client, [say_hello, make_report, heartbeat])  # the Dev Server talks to us at /api/inngest
