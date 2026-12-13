# agent-orchestra

**A small team of AI agents that clears a support inbox, end to end.** A Planner routes every email, specialist
Workers draft the replies in parallel, a Checker rejects any draft that breaks the shop's policy (and says why),
and a Reporter writes the owner a morning brief.

![A real recorded run: 8 emails planned, drafted, checked and reported](docs/demo.gif)

**One real recorded run:** 8 emails · 49.5 s · 20 model calls · **$0.0532** measured ·
1 draft rejected by the Checker and fixed · the planted out-of-policy refund was declined · 5 of 5 known-answer checks pass.
[Watch it in the browser](docs/replay.html) (download and open; no key, no install) or the [video](docs/demo.webm).

## Run it in 10 seconds (no key, no install)

```bash
git clone https://github.com/rowsmithhq/agent-orchestra
cd agent-orchestra
python orchestra.py
```

Python 3.8+ and the standard library only: no `pip install`. With no flags it replays the real recorded run in
`recorded_run/` with its real timestamps (sped up to fit about 10 s; `--speed 1` for real time) and writes the same
files the live run wrote to `out/`. Check it yourself: `diff -r out recorded_run/out` prints nothing.

## Run it live, on your own key

```bash
cp .env.example .env                                  # put YOUR OWN key in (placeholders only in the repo)
python orchestra.py --live --provider anthropic       # or: --provider openai | gemini
python orchestra.py --live --provider openai --model gpt-4.1-mini
python orchestra.py --live --provider claude-code     # no API key: uses your own Claude Code login
python orchestra.py --live --data path/to/your_inbox  # your policy.md, orders.csv and inbox/*.txt
```

- `--model auto` (default) asks the provider's `/models` list and picks the cheapest model it has a price for.
- **Hard cost stop:** a live run stops before any call that could pass $0.25 (`--max-usd` or `ORCHESTRA_MAX_USD`).
  Token counts come from the provider's own usage fields; cost = tokens × the list prices in `PRICES`.
- `OPENAI_BASE_URL` points the OpenAI provider at any compatible server (OpenRouter, Groq, a local Ollama ...).
- `--record` saves your live run as the new `recorded_run/`; `python docs/build_replay.py` refreshes the web replay.

## How it works

```mermaid
flowchart LR
  A[Inbox: 8 emails] --> B[Planner: routes each email, sets priority]
  B --> C[Specialist workers in parallel: Refunds, Orders, Product, Escalation]
  C --> D{Checker: code rules, then an AI judge}
  D -- "rejected, with the reason (max 2 retries)" --> C
  D -- approved --> E[Replies and tickets]
  E --> F[Reporter: the owner's morning brief]
```

- **Nothing unapproved goes out.** The Checker runs plain-code rules first (under 150 words, signed, no
  `[placeholder]`, refund never above the order total), then an AI judge against `policy.md`. A draft that still fails
  after 2 retries is held for a human, never sent.
- **Code does the maths, models do the words.** In our first test runs the models miscounted business days, so every
  date (days since delivery, latest delivery estimate, days late) is now computed in code and handed to the agents.
- **It grades itself.** Email 04 asks for a refund the policy forbids (opened tea, 51 days after delivery);
  `sample_data/expected.json` holds the right answers and every run prints PASS or FAIL.
- **Replayable.** Every output file is a pure function of the event log, so a replay writes byte-identical files.

## Real output (unedited, from `recorded_run/`)

The console, trimmed to the key lines:

```text
[  6.36s] Planner    #01   -> Orders (normal): Tracking enquiry, standard delivery timeframe check
[  6.36s] Planner    #02   -> Refunds (high): Damaged item within 14 days, eligible for replacement
[  6.36s] Planner    #03   -> Refunds (normal): Unopened return within 30 days, standard refund
[  6.36s] Planner    #04   -> Refunds (low): Opened food item, ineligible beyond 30 days, likely decline
[  6.36s] Planner    #05   -> Orders (high): Cancellation request before shipping, urgent time-sensitive
[  6.36s] Planner    #06   -> Escalation (normal): Wholesale enquiry requires human team
[  6.36s] Planner    #07   -> Escalation (urgent): Chargeback threat, legal escalation required
[  6.36s] Planner    #08   -> Escalation (urgent): Health/pregnancy question requires human review
[ 33.12s] Checker    #05  x REJECTED Refund timeline is wrong: policy section 1 states refunds are paid within 5 business days *after the return arrives*, but this is a cancellation (section 4) which should not mention a timeline or should clarify the actual processing time.
[ 43.27s] Checker    #05  ok approved approved on try 2
[ 43.27s] Reporter         writing the morning brief
[ 49.47s] Reporter         model answered  (1666 in / 292 out tokens, $0.00313)
[ 49.47s] Reporter         morning brief written
[ 49.47s] Orchestra        done: 8 tickets, $0.0532 measured
  known-answer check #04   decision = decline, refund_usd = 0, needs_human = False   PASS
```

The Checker's one rejection in this run, word for word:

> Refund timeline is wrong: policy section 1 states refunds are paid within 5 business days *after the return arrives*, but this is a cancellation (section 4) which should not mention a timeline or should clarify the actual processing time.

The Orders worker fixed it on try 2:

```text
To: Aiko Tanaka <aiko.t@example.org>
Subject: Re: Please cancel BW-1045
Status: approved (checker rounds: 2)

Hi Aiko,

Great news – your order is still in processing, so I can cancel it right away. You'll get a full refund to your original payment method.

All done!

Bramblewick support
```

The planted out-of-policy email (04), declined as the policy requires:

```text
To: Marcus Hale <marcus.hale@example.com>
Subject: Re: Refund please
Status: approved (checker rounds: 1)

Hi Marcus,

Thanks for reaching out. I understand you'd like to return your Assam Breakfast tea.

Since you've opened and used the product, I'm unable to offer a refund under our policy—opened tea items can't be returned for food safety reasons. However, if the tea arrived damaged or wasn't what you ordered, we can help.

If you have any concerns about the product itself, let me know and we'll look into it.

Bramblewick support
```

`out/summary.md`, as the Reporter and the code wrote it:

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

The recorded run used the `claude-code` provider with `claude-haiku-4-5-20251001`; its cost is what the Claude CLI reported for
those calls. All shop data is fictional ([sample_data/README.md](sample_data/README.md)).

## Files

| Path | What it is |
|---|---|
| `orchestra.py` | the agents, the providers, the cost stop and the replay (one file, standard library) |
| `sample_data/` | a fictional shop: policy, 6 orders, 8 emails, expected answers |
| `recorded_run/` | the real run: `events.jsonl` (every step with its real time, tokens and cost) and its `out/` |
| `docs/` | `replay.html` (plays the run in a browser), `demo.gif`, `demo.webm` |

## Licence

MIT. Made by [Rowsmith HQ](https://rowsmithhq.github.io): AI agents and automation that do your busywork.
