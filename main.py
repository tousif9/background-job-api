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


@inngest_client.create_function(fn_id="make-report", trigger=inngest.TriggerEvent(event="report/requested"))
async def make_report(ctx: inngest.Context) -> dict:
    report_id, topic = ctx.event.data["id"], ctx.event.data["topic"]

    # Step 1: the slow part. A stand-in for an AI call or a big export.
    await ctx.step.sleep("do-the-slow-work", timedelta(seconds=8))

    # Step 2: build the result and save it where GET /reports/{id} can see it.
    async def build_report() -> dict:
        result = {
            "title": f"Report on {topic}",
            "summary": f"A short report about {topic}, built in the background.",
            "finished_at": datetime.now().isoformat(timespec="seconds"),
        }
        reports[report_id] |= {"status": "done", "result": result}
        return result

    return await ctx.step.run("build-report", build_report)


app = FastAPI(title="Report API")


class ReportRequest(BaseModel):
    topic: str


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/reports", status_code=202)
async def request_report(body: ReportRequest):
    """The fast door: save the order, hand it to the worker, answer at once. No slow work happens here."""
    report_id = uuid.uuid4().hex[:8]
    reports[report_id] = {"id": report_id, "topic": body.topic, "status": "pending"}
    await inngest_client.send(inngest.Event(name="report/requested", data={"id": report_id, "topic": body.topic}))
    return {"id": report_id, "status": "pending"}


@app.get("/reports/{report_id}")
def read_report(report_id: str):
    """The status endpoint: pending first, done + result later."""
    if report_id not in reports:
        raise HTTPException(status_code=404, detail=f"Report {report_id} not found")
    return reports[report_id]


inngest.fast_api.serve(app, inngest_client, [say_hello, make_report])  # the Dev Server talks to us at /api/inngest
