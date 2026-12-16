# Background job API

A small FastAPI service whose slow work runs in a background job with Inngest.

## Run it

```bash
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --port 8000
```

`curl -i http://localhost:8000/health` returns `200` and `{"status":"ok"}`.
