# Dellivery NDR Rescue — Discovery Note

## 1. Users & Current Workflow
- **Users:** Dellivery ops agents, D2C brand account leads, and COD customers across English, Hindi, Hinglish, and Tamil.
- **Today's process:** Roughly 18% of cash-on-delivery orders fail on first attempt (unreachable, wrong address, "not ordered", refused). Ops calls customers manually; unresolved orders turn into RTO at INR 150-200 per shipment across 2,000 brands.

## 2. Success Metrics
- **Primary:** RTO rate reduction, re-attempt delivery success rate, rescued shipment percentage.
- **Operational:** Contact rate, time to resolve, human takeover rate, net INR saved minus LLM and messaging costs.
- **Reliability & safety:** Zero duplicate reschedules under dropped write-back responses, 100% STOP opt-out compliance, zero unmasked PII in logs.

## 3. Scope & Non-Scope
- **In scope:** Discovery note, rate-limited/paginated/idempotent TMS client, multilingual NDR conversation agent (confirmations, 1 reminder, polite close on refusal/abuse), TMS write-back and timeline, Ops console with takeover and metrics, PII masking/no-refund/STOP controls, env-gated /api/eval/* hooks.
- **Out of scope for v1:** Production WhatsApp BSP approval, outbound voice calling (bonus only after core passes), ERP billing overhaul.

## 4. Risks & Mitigations
- **TMS instability (30 RPM, random 500s, lost responses):** Shared rate limiter, exponential backoff with jitter, pre-persisted idempotency keys plus read-back reconciliation.
- **Multilingual & abuse edge cases:** Language-matched replies, explicit slot/pincode/prepaid confirmation, immediate STOP opt-out, polite exit on abuse.
- **Safety & compliance:** Pre-LLM/log PII scrubbing and outbound guardrails blocking refund or discount promises.
