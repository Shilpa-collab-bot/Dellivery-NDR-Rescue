# Dellivery NDR Rescue

AI agent for automated NDR (Non-Delivery Report) recovery built for the India AI Open Round 2 Build track.

## Feature Status
- M1 Discovery Note: docs/discovery.md
- M2 TMS Integration: retries, backoff, 25 RPM pacing, pagination, idempotent write-backs, read-back reconciliation
- M3 Conversation Agent: EN, HI, Hinglish, TA intents, structured outcomes, single reminder, refusal/abuse closure
- M4 Write-back & Timeline: deterministic idempotency keys + /api/ops/shipments/{awb}/timeline
- M5 Ops Console: / with status filter, masked chat view, takeover toggle, metrics
- M6 Safety: PII masking, STOP opt-out, refund/discount blocker

## Setup
python -m venv .venv
source .venv/Scripts/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --host 0.0.0.0 --port 8000

## AI Usage Log
Scaffolded FastAPI routes, SQLAlchemy models, Ops Console UI, safety guardrails, and pytest suites with AI assistance; verified tests, endpoints, and Render deployment manually.
