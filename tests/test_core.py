from fastapi.testclient import TestClient
from app.main import app
from app.safety import is_stop_opt_out, mask_pii, sanitize_agent_reply
from app.tms_client import build_idempotency_key

client = TestClient(app)


def test_safety_guards():
    assert "[PHONE]" in mask_pii("Reach me at 9876543210")
    assert is_stop_opt_out("STOP")
    assert "cannot offer refunds" in sanitize_agent_reply("We can give a refund")


def test_idempotency_key_deterministic():
    k1 = build_idempotency_key("AWB500", "reschedule_slot", {"slot": "tomorrow_am"})
    k2 = build_idempotency_key("AWB500", "reschedule_slot", {"slot": "tomorrow_am"})
    assert k1 == k2


def test_eval_conversation_flow():
    res = client.post("/api/eval/conversations", json={"awb": "AWB999", "tms_api_key": "test_key"})
    assert res.status_code == 200
    data = res.json()
    conv_id = data["conversation_id"]
    assert conv_id.startswith("conv_")

    msg_res = client.post(f"/api/eval/conversations/{conv_id}/messages", json={"text": "New pincode 560001 near MG Road"})
    assert msg_res.status_code == 200
    assert len(msg_res.json()["messages"]) >= 1
