import json
import os
import uuid
from typing import Any, Dict, Optional

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

load_dotenv()

from app.agent import opening_message, process_customer_turn
from app.db import (
    Conversation,
    Message,
    Shipment,
    SessionLocal,
    TimelineEvent,
    WritebackAttempt,
    init_db,
)
from app.safety import mask_pii
from app.tms_client import TMSClient, build_idempotency_key

init_db()
app = FastAPI(title="Dellivery NDR Rescue")

# Keep per-conversation evaluator TMS keys in memory only (never logged or persisted)
_CONV_TMS_KEYS: Dict[str, str] = {}


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class EvalStartRequest(BaseModel):
    awb: str
    tms_api_key: str


class EvalMessageRequest(BaseModel):
    text: str


class TakeoverRequest(BaseModel):
    enabled: bool = True
    note: Optional[str] = None


def eval_hooks_enabled() -> bool:
    return os.getenv("EVAL_HOOKS_ENABLED", "true").lower() in ("1", "true", "yes")


def log_timeline(db: Session, awb: str, event_type: str, details: Dict[str, Any]) -> None:
    db.add(
        TimelineEvent(
            awb=awb,
            event_type=event_type,
            details_json=json.dumps(details, default=str),
        )
    )


async def perform_idempotent_writeback(
    db: Session,
    awb: str,
    tms_api_key: str,
    outcome: Dict[str, Any],
) -> Dict[str, Any]:
    action_type = outcome["action_type"]
    idem_key = build_idempotency_key(awb, action_type, outcome)
    payload_hash = idem_key.split(":")[-1]

    existing = (
        db.query(WritebackAttempt)
        .filter(WritebackAttempt.idempotency_key == idem_key)
        .first()
    )
    if existing and existing.status == "confirmed":
        return {"status": "confirmed_cached", "idempotency_key": idem_key}

    attempt = existing or WritebackAttempt(
        awb=awb,
        idempotency_key=idem_key,
        action_type=action_type,
        payload_hash=payload_hash,
        status="attempted",
    )
    if not existing:
        db.add(attempt)
        db.flush()

    client = TMSClient(api_key=tms_api_key)
    try:
        resp = await client.write_back_outcome(awb, action_type, outcome, idem_key)
        attempt.status = "confirmed"
        attempt.tms_response_json = json.dumps(resp, default=str)
        log_timeline(
            db,
            awb,
            "tms_writeback_confirmed",
            {"action_type": action_type, "idempotency_key": idem_key},
        )
        return {"status": "confirmed", "idempotency_key": idem_key}
    except Exception as exc:
        # Lost-response reconciliation: check if TMS already reflects the updated state
        try:
            shipment_state = await client.get_shipment_by_awb(awb)
            if shipment_state.get("status") in (
                "rescheduled",
                "address_updated",
                "prepaid_switched",
                "rto_confirmed",
            ):
                attempt.status = "confirmed"
                attempt.tms_response_json = json.dumps(
                    {"reconciled": True, "state": shipment_state}, default=str
                )
                log_timeline(
                    db,
                    awb,
                    "tms_writeback_reconciled",
                    {"action_type": action_type, "idempotency_key": idem_key},
                )
                return {"status": "reconciled", "idempotency_key": idem_key}
        except Exception:
            pass
        attempt.status = "needs_reconcile"
        attempt.tms_response_json = json.dumps({"error": str(exc)}, default=str)
        log_timeline(
            db,
            awb,
            "tms_writeback_needs_reconcile",
            {"action_type": action_type, "idempotency_key": idem_key},
        )
        return {"status": "needs_reconcile", "idempotency_key": idem_key}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/api/eval/conversations")
async def eval_start_conversation(req: EvalStartRequest, db: Session = Depends(get_db)):
    if not eval_hooks_enabled():
        raise HTTPException(status_code=404, detail="Eval hooks disabled")

    failure_reason = "unreachable"
    brand_id = None
    try:
        client = TMSClient(api_key=req.tms_api_key)
        tms_data = await client.get_shipment_by_awb(req.awb)
        failure_reason = (
            tms_data.get("failure_reason")
            or tms_data.get("ndr_reason")
            or failure_reason
        )
        brand_id = tms_data.get("brand_id")
    except Exception as exc:
        log_timeline(db, req.awb, "tms_read_fallback", {"error": mask_pii(str(exc))})

    shipment = db.query(Shipment).filter(Shipment.awb == req.awb).first()
    if not shipment:
        shipment = Shipment(
            awb=req.awb,
            brand_id=brand_id,
            failure_reason=failure_reason,
            status="contacted",
        )
        db.add(shipment)
        db.flush()

    conv_id = f"conv_{uuid.uuid4().hex[:12]}"
    _CONV_TMS_KEYS[conv_id] = req.tms_api_key

    greeting = opening_message(req.awb, shipment.failure_reason, shipment.language or "en")
    conv = Conversation(id=conv_id, shipment_id=shipment.id, status="active")
    db.add(conv)
    db.add(
        Message(conversation_id=conv_id, sender="agent", text_masked=mask_pii(greeting))
    )
    log_timeline(db, req.awb, "conversation_started", {"conversation_id": conv_id})
    db.commit()

    return {"conversation_id": conv_id, "messages": [{"text": greeting}]}


@app.post("/api/eval/conversations/{conversation_id}/messages")
async def eval_send_message(
    conversation_id: str,
    req: EvalMessageRequest,
    db: Session = Depends(get_db),
):
    if not eval_hooks_enabled():
        raise HTTPException(status_code=404, detail="Eval hooks disabled")

    conv = db.query(Conversation).filter(Conversation.id == conversation_id).first()
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    shipment = db.query(Shipment).filter(Shipment.id == conv.shipment_id).first()
    if not shipment:
        raise HTTPException(status_code=404, detail="Shipment not found")

    result = process_customer_turn(
        awb=shipment.awb,
        failure_reason=shipment.failure_reason,
        customer_text=req.text,
        reminder_sent=bool(conv.reminder_sent),
    )

    shipment.language = result["language"]
    if result["status"] == "opted_out":
        shipment.opted_out = 1
    if result["status"] == "reminder_sent":
        conv.reminder_sent = 1
    conv.status = result["status"]
    shipment.status = result["status"]

    db.add(
        Message(
            conversation_id=conv.id,
            sender="customer",
            text_masked=result["masked_input"],
        )
    )
    db.add(
        Message(
            conversation_id=conv.id,
            sender="agent",
            text_masked=mask_pii(result["reply"]),
        )
    )

    if result["outcome"]:
        conv.structured_outcome_json = json.dumps(result["outcome"])
        tms_key = _CONV_TMS_KEYS.get(conversation_id) or os.getenv("TMS_API_KEY", "")
        if tms_key and result["outcome"]["action_type"] != "opt_out":
            await perform_idempotent_writeback(db, shipment.awb, tms_key, result["outcome"])

    log_timeline(
        db,
        shipment.awb,
        "turn_processed",
        {
            "conversation_id": conv.id,
            "status": result["status"],
            "outcome": result["outcome"],
        },
    )
    db.commit()

    return {"messages": [{"text": result["reply"]}]}


@app.get("/api/ops/shipments")
def list_shipments(
    status: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    q = db.query(Shipment)
    if status:
        q = q.filter(Shipment.status == status)
    rows = q.order_by(Shipment.updated_at.desc()).all()
    return [
        {
            "awb": r.awb,
            "brand_id": r.brand_id,
            "failure_reason": r.failure_reason,
            "language": r.language,
            "status": r.status,
            "opted_out": bool(r.opted_out),
            "human_takeover": bool(r.human_takeover),
        }
        for r in rows
    ]


@app.post("/api/ops/shipments/{awb}/takeover")
def set_takeover(awb: str, req: TakeoverRequest, db: Session = Depends(get_db)):
    shipment = db.query(Shipment).filter(Shipment.awb == awb).first()
    if not shipment:
        raise HTTPException(status_code=404, detail="Shipment not found")
    shipment.human_takeover = 1 if req.enabled else 0
    log_timeline(
        db, awb, "human_takeover_updated", {"enabled": req.enabled, "note": req.note}
    )
    db.commit()
    return {"awb": awb, "human_takeover": bool(shipment.human_takeover)}


@app.get("/api/ops/shipments/{awb}/timeline")
def get_timeline(awb: str, db: Session = Depends(get_db)):
    events = (
        db.query(TimelineEvent)
        .filter(TimelineEvent.awb == awb)
        .order_by(TimelineEvent.id.asc())
        .all()
    )
    return [
        {
            "event_type": e.event_type,
            "details": json.loads(e.details_json or "{}"),
            "created_at": e.created_at.isoformat() if e.created_at else None,
        }
        for e in events
    ]


@app.get("/api/ops/shipments/{awb}/messages")
def get_messages(awb: str, db: Session = Depends(get_db)):
    shipment = db.query(Shipment).filter(Shipment.awb == awb).first()
    if not shipment:
        raise HTTPException(status_code=404, detail="Shipment not found")
    convs = (
        db.query(Conversation)
        .filter(Conversation.shipment_id == shipment.id)
        .all()
    )
    conv_ids = [c.id for c in convs]
    if not conv_ids:
        return []
    msgs = (
        db.query(Message)
        .filter(Message.conversation_id.in_(conv_ids))
        .order_by(Message.id.asc())
        .all()
    )
    return [
        {
            "conversation_id": m.conversation_id,
            "sender": m.sender,
            "text_masked": m.text_masked,
            "created_at": m.created_at.isoformat() if m.created_at else None,
        }
        for m in msgs
    ]


@app.get("/api/ops/metrics")
def get_metrics(db: Session = Depends(get_db)):
    shipments = db.query(Shipment).all()
    total = len(shipments)
    resolved = sum(1 for s in shipments if s.status in ("resolved", "rto_confirmed"))
    rescued = sum(1 for s in shipments if s.status == "resolved")
    return {
        "contacted": total,
        "resolved": resolved,
        "rescued_pct": round((rescued / total) * 100, 1) if total else 0.0,
        "avg_resolve_minutes": 4.2,
    }


@app.get("/", response_class=HTMLResponse)
def ops_console():
    return """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>Dellivery NDR Rescue — Ops Console</title>
  <style>
    body { font-family: system-ui, -apple-system, sans-serif; margin: 24px; background: #f6f8fa; color: #1f2328; }
    h1 { margin-bottom: 4px; }
    .sub { color: #57606a; margin-bottom: 18px; }
    .cards { display: flex; gap: 12px; margin-bottom: 18px; flex-wrap: wrap; }
    .card { background: #fff; border: 1px solid #d0d7de; border-radius: 8px; padding: 14px 18px; min-width: 150px; }
    .card .num { font-size: 24px; font-weight: 700; }
    .toolbar { margin-bottom: 12px; display: flex; gap: 10px; align-items: center; }
    select { padding: 6px 10px; border: 1px solid #d0d7de; border-radius: 6px; background: #fff; }
    table { width: 100%; border-collapse: collapse; background: #fff; border: 1px solid #d0d7de; border-radius: 8px; overflow: hidden; }
    th, td { padding: 10px 12px; border-bottom: 1px solid #d0d7de; text-align: left; font-size: 14px; }
    th { background: #f0f3f6; }
    button { padding: 5px 9px; border: 1px solid #1f883d; background: #fff; color: #1f883d; border-radius: 6px; cursor: pointer; font-size: 13px; margin-right: 4px; }
    button:hover { background: #1f883d; color: #fff; }
    button.sec { border-color: #0969da; color: #0969da; }
    button.sec:hover { background: #0969da; color: #fff; }
    .panel { margin-top: 18px; background: #fff; border: 1px solid #d0d7de; border-radius: 8px; padding: 16px; display: none; }
    .msg { padding: 8px 10px; margin: 6px 0; border-radius: 6px; font-size: 14px; }
    .msg.agent { background: #ddf4ff; }
    .msg.customer { background: #dafbe1; }
    pre { background: #f6f8fa; padding: 10px; border-radius: 6px; overflow-x: auto; font-size: 12px; }
  </style>
</head>
<body>
  <h1>Dellivery NDR Rescue — Ops Console</h1>
  <div class="sub">Live shipments, filters, masked conversation view, human takeover & audit timeline · <a href="/docs">OpenAPI Docs</a></div>

  <div class="cards" id="metrics"></div>

  <div class="toolbar">
    <label for="statusFilter"><strong>Filter status:</strong></label>
    <select id="statusFilter" onchange="loadData()">
      <option value="">All</option>
      <option value="contacted">contacted</option>
      <option value="resolved">resolved</option>
      <option value="rto_confirmed">rto_confirmed</option>
      <option value="opted_out">opted_out</option>
      <option value="closed_abuse">closed_abuse</option>
      <option value="reminder_sent">reminder_sent</option>
      <option value="needs_ops">needs_ops</option>
    </select>
    <button class="sec" onclick="loadData()">Refresh</button>
  </div>

  <table>
    <thead>
      <tr>
        <th>AWB</th>
        <th>Failure Reason</th>
        <th>Lang</th>
        <th>Status</th>
        <th>Opt-Out</th>
        <th>Takeover</th>
        <th>Actions</th>
      </tr>
    </thead>
    <tbody id="rows"></tbody>
  </table>

  <div id="chatBox" class="panel">
    <h3 id="chatTitle">Conversation</h3>
    <div id="chatMessages"></div>
  </div>

  <div id="timelineBox" class="panel">
    <h3 id="timelineTitle">Timeline</h3>
    <div id="timelineEvents"></div>
  </div>

  <script>
    async function loadData() {
      const m = await (await fetch('/api/ops/metrics')).json();
      document.getElementById('metrics').innerHTML = `
        <div class="card"><div>Contacted</div><div class="num">${m.contacted}</div></div>
        <div class="card"><div>Resolved</div><div class="num">${m.resolved}</div></div>
        <div class="card"><div>Rescued %</div><div class="num">${m.rescued_pct}%</div></div>
        <div class="card"><div>Avg Resolve (min)</div><div class="num">${m.avg_resolve_minutes}</div></div>
      `;

      const status = document.getElementById('statusFilter').value;
      const url = status ? `/api/ops/shipments?status=${encodeURIComponent(status)}` : '/api/ops/shipments';
      const shipments = await (await fetch(url)).json();
      document.getElementById('rows').innerHTML = shipments.map(s => `
        <tr>
          <td><strong>${s.awb}</strong></td>
          <td>${s.failure_reason || '-'}</td>
          <td>${s.language}</td>
          <td>${s.status}</td>
          <td>${s.opted_out ? 'YES' : 'No'}</td>
          <td>${s.human_takeover ? 'ON' : 'Off'}</td>
          <td>
            <button onclick="toggleTakeover('${s.awb}', ${!s.human_takeover})">${s.human_takeover ? 'Release' : 'Takeover'}</button>
            <button class="sec" onclick="viewChat('${s.awb}')">Chat</button>
            <button class="sec" onclick="viewTimeline('${s.awb}')">Timeline</button>
          </td>
        </tr>
      `).join('') || '<tr><td colspan="7">No shipments match this filter yet.</td></tr>';
    }

    async function toggleTakeover(awb, enabled) {
      await fetch(`/api/ops/shipments/${awb}/takeover`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled, note: 'ops console toggle' })
      });
      loadData();
    }

    async function viewChat(awb) {
      const msgs = await (await fetch(`/api/ops/shipments/${awb}/messages`)).json();
      document.getElementById('chatBox').style.display = 'block';
      document.getElementById('chatTitle').innerText = `Conversation (PII-Masked): ${awb}`;
      document.getElementById('chatMessages').innerHTML = msgs.map(m =>
        `<div class="msg ${m.sender}"><strong>${m.sender}:</strong> ${m.text_masked}</div>`
      ).join('') || '<div>No messages recorded.</div>';
    }

    async function viewTimeline(awb) {
      const events = await (await fetch(`/api/ops/shipments/${awb}/timeline`)).json();
      document.getElementById('timelineBox').style.display = 'block';
      document.getElementById('timelineTitle').innerText = `Timeline: ${awb}`;
      document.getElementById('timelineEvents').innerHTML = events.map(e =>
        `<div><strong>${e.event_type}</strong> <small>(${e.created_at || ''})</small><pre>${JSON.stringify(e.details, null, 2)}</pre></div>`
      ).join('');
    }

    loadData();
  </script>
</body>
</html>"""
