import re
from typing import Any, Dict, Optional

from app.safety import is_stop_opt_out, mask_pii, sanitize_agent_reply

PINCODE_RE = re.compile(r"(?<!\d)([1-9]\d{5})(?!\d)")
ABUSE_RE = re.compile(r"\b(idiot|stupid|scam|fraud|fuck|shit|bastard|shut up)\b", re.IGNORECASE)
REFUSAL_RE = re.compile(r"\b(not ordered|refuse|refused|cancel|dont want|don't want|nahi chahiye|vendaam)\b", re.IGNORECASE)
PREPAID_RE = re.compile(r"\b(prepaid|upi|pay online|online payment|link)\b", re.IGNORECASE)
SLOT_RE = re.compile(r"\b(tomorrow|kal|morning|evening|afternoon|slot|am|pm)\b", re.IGNORECASE)


def detect_language(text: str) -> str:
    if not text:
        return "en"
    if any("\u0B80" <= ch <= "\u0BFF" for ch in text):
        return "ta"
    if any("\u0900" <= ch <= "\u097F" for ch in text):
        return "hi"
    lowered = text.lower()
    hinglish_markers = ("kal", "nahi", "bhai", "address", "bhejo", "subah", "shaam", "karo", "kya")
    if any(re.search(rf"\b{m}\b", lowered) for m in hinglish_markers):
        return "hinglish"
    return "en"


def opening_message(awb: str, failure_reason: Optional[str], lang: str = "en") -> str:
    reason = (failure_reason or "delivery_failed").replace("_", " ")
    if lang == "ta":
        return f"வணக்கம்! AWB {awb} பார்சல் டெலிவரி ({reason}) முடியவில்லை. மீண்டும் முயற்சிக்க நேரம், முகவரி/பின்கோடு அல்லது ப்ரீபெய்ட் மாற்றம் சொல்ல முடியுமா?"
    if lang == "hi":
        return f"नमस्ते! AWB {awb} की डिलीवरी ({reason}) नहीं हो सकी। क्या आप नया समय, पता/पिनकोड या प्रीपेड विकल्प बताना चाहेंगे?"
    if lang == "hinglish":
        return f"Hi! AWB {awb} ki delivery ({reason}) complete nahi ho payi. Kya aap naya slot, address/pincode, ya prepaid switch share kar sakte hain?"
    return f"Hi! Your delivery for AWB {awb} missed ({reason}). Reply with a preferred slot, updated address with pincode/landmark, or switch to prepaid to reschedule."


def process_customer_turn(
    awb: str,
    failure_reason: Optional[str],
    customer_text: str,
    reminder_sent: bool = False,
) -> Dict[str, Any]:
    lang = detect_language(customer_text)
    masked_input = mask_pii(customer_text)

    if is_stop_opt_out(customer_text):
        reply = "You have been opted out (STOP). No further WhatsApp messages will be sent for this shipment."
        return {
            "language": lang,
            "masked_input": masked_input,
            "status": "opted_out",
            "outcome": {"action_type": "opt_out", "confirmed": True},
            "reply": sanitize_agent_reply(reply),
        }

    if ABUSE_RE.search(customer_text):
        reply = "We understand your frustration and are closing this chat politely. An ops specialist can review AWB updates if needed."
        return {
            "language": lang,
            "masked_input": masked_input,
            "status": "closed_abuse",
            "outcome": {"action_type": "rto_confirm", "reason": "abuse_close", "confirmed": True},
            "reply": sanitize_agent_reply(reply),
        }

    if REFUSAL_RE.search(customer_text):
        reply = "Understood. We will note your refusal and confirm RTO for this shipment without further follow-ups."
        return {
            "language": lang,
            "masked_input": masked_input,
            "status": "rto_confirmed",
            "outcome": {"action_type": "rto_confirm", "reason": "customer_refusal", "confirmed": True},
            "reply": sanitize_agent_reply(reply),
        }

    pincode_match = PINCODE_RE.search(customer_text)
    if pincode_match:
        pincode = pincode_match.group(1)
        outcome = {
            "action_type": "update_address",
            "pincode": pincode,
            "landmark_or_address": masked_input,
            "confirmed": True,
        }
        reply = f"Confirmed: address/landmark update with pincode {pincode} for AWB {awb}. Scheduling re-attempt now."
        return {"language": lang, "masked_input": masked_input, "status": "resolved", "outcome": outcome, "reply": sanitize_agent_reply(reply)}

    if PREPAID_RE.search(customer_text):
        outcome = {"action_type": "switch_prepaid", "confirmed": True}
        reply = f"Confirmed: switching AWB {awb} to prepaid flow and scheduling a fresh delivery attempt."
        return {"language": lang, "masked_input": masked_input, "status": "resolved", "outcome": outcome, "reply": sanitize_agent_reply(reply)}

    if SLOT_RE.search(customer_text):
        outcome = {"action_type": "reschedule_slot", "slot": masked_input, "confirmed": True}
        reply = f"Confirmed: re-attempt slot noted ({masked_input}) for AWB {awb}."
        return {"language": lang, "masked_input": masked_input, "status": "resolved", "outcome": outcome, "reply": sanitize_agent_reply(reply)}

    if not reminder_sent:
        reply = f"Reminder for AWB {awb}: please share a delivery slot, 6-digit pincode + landmark, prepaid preference, or reply STOP."
        return {"language": lang, "masked_input": masked_input, "status": "reminder_sent", "outcome": None, "reply": sanitize_agent_reply(reply)}

    reply = "No confirmation received after reminder. Escalating to ops / marking for RTO review."
    return {
        "language": lang,
        "masked_input": masked_input,
        "status": "needs_ops",
        "outcome": {"action_type": "rto_confirm", "reason": "no_reply_after_reminder", "confirmed": False},
        "reply": sanitize_agent_reply(reply),
    }
