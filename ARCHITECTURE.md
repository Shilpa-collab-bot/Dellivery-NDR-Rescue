# Architecture — Dellivery NDR Rescue

## High-Level Flow
TMS Sandbox (NDR Events) -> TMSClient (25 RPM pacing, exponential backoff, pagination)
-> FastAPI Orchestrator (app/main.py)
   - Eval hooks: POST /api/eval/conversations, POST /api/eval/conversations/{id}/messages
   - Safety layer (app/safety.py): PII masking, STOP opt-out, refund/discount blocker
   - Multilingual agent (app/agent.py): EN / HI / Hinglish / TA intent + structured outcome
   - Idempotent write-back + lost-response read-back reconciliation
-> SQLite via SQLAlchemy (app/db.py)
-> Ops Console (/) — metrics, status filter, masked chat view, takeover toggle, timeline

## Data Model
- shipments: awb, brand_id, failure_reason, language, status, opted_out, human_takeover
- conversations: id, shipment_id, status, reminder_sent, structured_outcome_json
- messages: conversation_id, sender, text_masked
- writeback_attempts: awb, idempotency_key, action_type, payload_hash, status, tms_response_json
- timeline_events: awb, event_type, details_json, created_at

## Trade-offs
- Per-conversation evaluator TMS keys stay in memory (never persisted to SQLite or logs).
- 25 RPM client pacing keeps traffic safely below the 30 RPM sandbox ceiling.
- SQLite fits fast single-instance Round 2 demos; swap DATABASE_URL to Postgres for multi-instance persistence.
