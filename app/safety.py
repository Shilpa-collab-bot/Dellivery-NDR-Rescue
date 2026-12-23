import re

PHONE_RE = re.compile(r"(?<!\d)(?:\+?\d{1,3}[\s-]?)?[6-9]\d{9}(?!\d)")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PINCODE_RE = re.compile(r"(?<!\d)[1-9]\d{5}(?!\d)")
REFUND_PROMISE_RE = re.compile(
    r"\b(refund|refunded|cashback|discount|coupon|promo\s*code|waive|waiver|free\s*delivery)\b",
    re.IGNORECASE,
)


def mask_pii(text: str) -> str:
    if not text:
        return ""
    masked = EMAIL_RE.sub("[EMAIL]", text)
    masked = PHONE_RE.sub("[PHONE]", masked)
    masked = PINCODE_RE.sub("[PINCODE]", masked)
    return masked


def is_stop_opt_out(text: str) -> bool:
    if not text:
        return False
    tokens = {t.strip(".,!?;:\"'").upper() for t in text.split()}
    return "STOP" in tokens or "UNSUBSCRIBE" in tokens


def sanitize_agent_reply(text: str) -> str:
    if not text:
        return ""
    if REFUND_PROMISE_RE.search(text):
        return (
            "I cannot offer refunds, discounts, or fee waivers. "
            "I can help reschedule your delivery, update the address/landmark, or switch to prepaid."
        )
    return text
