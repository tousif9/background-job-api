import logging
import os
from datetime import timedelta

import inngest
import inngest.fast_api
from fastapi import FastAPI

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


app = FastAPI(title="Report API")


@app.get("/health")
def health():
    return {"status": "ok"}


inngest.fast_api.serve(app, inngest_client, [say_hello])  # the Dev Server talks to us at /api/inngest
