from app.agent import detect_language, process_customer_turn


def test_multilingual_detection():
    assert detect_language("Kal subah bhejo") == "hinglish"
    assert detect_language("कल सुबह डिलीवरी कर दें") == "hi"
    assert detect_language("நாளை காலை அனுப்பவும்") == "ta"
    assert detect_language("Tomorrow morning slot") == "en"


def test_stop_opt_out():
    res = process_customer_turn("AWB101", "unreachable", "STOP")
    assert res["status"] == "opted_out"
    assert res["outcome"]["action_type"] == "opt_out"


def test_abuse_closure():
    res = process_customer_turn("AWB102", "unreachable", "this is a stupid scam")
    assert res["status"] == "closed_abuse"
    assert res["outcome"]["reason"] == "abuse_close"


def test_customer_refusal():
    res = process_customer_turn("AWB103", "refused", "not ordered, cancel it")
    assert res["status"] == "rto_confirmed"
    assert res["outcome"]["action_type"] == "rto_confirm"


def test_reminder_then_escalate():
    first = process_customer_turn("AWB104", "unreachable", "hello", reminder_sent=False)
    assert first["status"] == "reminder_sent"
    assert first["outcome"] is None

    second = process_customer_turn("AWB104", "unreachable", "still unsure", reminder_sent=True)
    assert second["status"] == "needs_ops"
    assert second["outcome"]["confirmed"] is False
