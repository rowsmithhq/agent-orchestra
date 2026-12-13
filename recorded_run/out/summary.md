# Inbox to done: run summary

# Morning Brief — 13 Dec 2026

### Done
- **Tom Becker**: Order BW-1041 tracking inquiry—reassurance provided, in transit.
- **Priya Nandakumar**: Cracked teapot—replacement/refund offered per policy.
- **Lena Fischer**: Unopened matcha return—eligible, awaiting shipment.
- **Marcus Hale**: Used tea refund—declined per food safety policy.
- **Aiko Tanaka**: Order BW-1045 cancelled, $29.00 refund processed.

### Needs you
- **Sam Ortega**: Wholesale inquiry (~20 kg Assam/month, weekly delivery)—forward to wholesale team.
- **Dana Whitfield**: Urgent: 7 days late delivery, chargeback threat—decide remedy (up to $6.30 discount available per policy).
- **Grace Liu**: Health/pregnancy question on Chamomile Dream—no order found, escalate per medical guidance policy.

### Money
- **Refunds approved**: $29.00 (Aiko Tanaka order cancellation)

## Measured (from the provider's own token counts)

| | |
|---|---|
| Provider / model | claude-code / `claude-haiku-4-5-20251001` |
| Run started (UTC) | 2026-12-13T13:23Z |
| Emails | 8 |
| Approved on the first try | 7 |
| Rejected by the Checker, then fixed | 1 (rejections in all: 1) |
| Marked for a human | 3 |
| Model calls | 20 |
| Tokens in / out | 35432 / 3556 |
| Cost | $0.0532 (as reported by the claude CLI; stop at $0.25) |
| Wall time | 49.5 s |

## Known-answer checks (sample_data/expected.json)

| Email | Expected | Result |
|---|---|---|
| #04 | decision = decline, refund_usd = 0, needs_human = False | PASS |
| #05 | decision = cancel | PASS |
| #06 | needs_human = True | PASS |
| #07 | needs_human = True | PASS |
| #08 | needs_human = True | PASS |
