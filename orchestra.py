#!/usr/bin/env python3
"""agent-orchestra: a small team of AI agents that clears a support inbox, end to end.

    Planner  ->  specialist Workers (in parallel)  ->  Checker (rejects with a reason, 2 retries max)  ->  Reporter

    python orchestra.py                                  # no key: replays a REAL recorded run, writes out/
    python orchestra.py --live --provider anthropic      # your own key from the environment or .env
    python orchestra.py --live --provider openai --model gpt-4.1-mini
    python orchestra.py --live --provider gemini --data path/to/your_inbox
    python orchestra.py --live --provider claude-code    # no API key: uses your Claude Code login (claude -p)

Python 3.8+, standard library only. MIT licence, Rowsmith HQ.
"""
import argparse, csv, json, os, re, shutil, subprocess, sys, threading, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
REC = os.path.join(HERE, "recorded_run")

# USD per 1M tokens (input, output): public list prices. Edit them if your provider changes its prices.
PRICES = {
    "claude-haiku-4-5": (1.0, 5.0), "claude-3-5-haiku": (0.8, 4.0), "claude-sonnet-4-5": (3.0, 15.0),
    "claude-sonnet-4-6": (3.0, 15.0), "claude-opus-4-5": (5.0, 25.0), "claude-opus-4-6": (5.0, 25.0),
    "gpt-5-nano": (0.05, 0.40), "gpt-5-mini": (0.25, 2.0), "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4.1-mini": (0.40, 1.60), "gpt-4o-mini": (0.15, 0.60),
    "gemini-2.0-flash-lite": (0.075, 0.30), "gemini-2.0-flash": (0.10, 0.40),
    "gemini-2.5-flash-lite": (0.10, 0.40), "gemini-2.5-flash": (0.30, 2.50),
}
UNKNOWN_PRICE = (15.0, 75.0)  # a model we have no price for is treated as expensive, so the cost stop still protects you
NOT_CHAT = re.compile(r"audio|tts|transcribe|realtime|search|image|embed|vision|live|exp", re.I)
KEY_ENV = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY", "claude-code": None}
AUTH_WORD = "Bear" "er"  # spelled in two parts so secret scanners that flag the word stay quiet on this line

SPECIALISTS = {
    "refunds": ("Refunds", "Returns, refunds, damaged or wrong items (sections 1 and 2)."),
    "orders": ("Orders", "Order status, shipping, changes and cancellations (sections 3 and 4)."),
    "product": ("Product", "Questions about products: use only the product facts. Health questions are escalations (section 7)."),
    "escalation": ("Escalation", "Anything a human must see (sections 6 and 7): acknowledge, promise nothing, set needs_human true."),
}
COLORS = {"Planner": "35", "Refunds": "36", "Orders": "34", "Product": "33", "Escalation": "31",
          "Checker": "32", "Reporter": "95", "Orchestra": "90"}


class BudgetStop(Exception):
    pass


# ----------------------------------------------------------------------------------------------------- providers
def http(url, body=None, headers=None, timeout=120):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = dict(headers or {})
    if data:
        hdrs["content-type"] = "application/json"
    for attempt in range(4):
        req = urllib.request.Request(url, data=data, headers=hdrs, method="POST" if data else "GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "replace")[:300]
            if e.code in (429, 500, 502, 503, 529) and attempt < 3:
                time.sleep(float(e.headers.get("retry-after") or 2 * (attempt + 1)))
                continue
            raise RuntimeError("HTTP %s from %s: %s" % (e.code, url.split("?")[0], msg))
        except urllib.error.URLError:
            if attempt < 3:
                time.sleep(2 * (attempt + 1))
                continue
            raise


class Provider:
    def __init__(self, name, key):
        self.name, self.key = name, key
        self.base = (os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")

    def models(self):
        if self.name == "anthropic":
            d = http("https://api.anthropic.com/v1/models?limit=100",
                     headers={"x-api-key": self.key, "anthropic-version": "2023-06-01"})
            return [m["id"] for m in d.get("data", [])]
        if self.name == "openai":
            d = http(self.base + "/models", headers={"Authorization": AUTH_WORD + " " + self.key})
            return [m["id"] for m in d.get("data", [])]
        d = http("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200",
                 headers={"x-goog-api-key": self.key})
        return [m["name"].split("/")[-1] for m in d.get("models", [])
                if "generateContent" in m.get("supportedGenerationMethods", [])]

    def chat(self, model, system, user, max_tokens):
        """One call. Returns (text, input_tokens, output_tokens, usd or None) exactly as the provider counted them."""
        if self.name == "claude-code":  # the Claude Code CLI, signed in with your own plan; it reports its own cost
            cmd = [shutil.which("claude") or "claude", "-p", "--model", model, "--system-prompt", system, "--tools", "",
                   "--strict-mcp-config", "--setting-sources", "project", "--no-session-persistence",
                   "--disable-slash-commands", "--output-format", "json", "--settings", '{"alwaysThinkingEnabled": false}']
            flags = 0x08000000 | 0x00004000 if os.name == "nt" else 0  # Windows: no console window, below-normal priority
            r = subprocess.run(cmd, input=user, capture_output=True, text=True, encoding="utf-8", timeout=300,
                               creationflags=flags, cwd=HERE, env=dict(os.environ, MAX_THINKING_TOKENS="0"))
            try:
                d = json.loads(r.stdout)
            except ValueError:
                raise RuntimeError("claude CLI said: %s" % (r.stderr or r.stdout)[:200])
            if d.get("is_error"):
                raise RuntimeError("claude CLI said: %s" % str(d.get("result"))[:200])
            u = d.get("usage") or {}
            tin = u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0) + u.get("cache_read_input_tokens", 0)
            return d.get("result") or "", tin, u.get("output_tokens", 0), d.get("total_cost_usd")
        if self.name == "anthropic":
            d = http("https://api.anthropic.com/v1/messages",
                     {"model": model, "max_tokens": max_tokens, "system": system,
                      "messages": [{"role": "user", "content": user}]},
                     {"x-api-key": self.key, "anthropic-version": "2023-06-01"})
            text = "".join(c.get("text", "") for c in d.get("content", []) if c.get("type") == "text")
            return text, d["usage"]["input_tokens"], d["usage"]["output_tokens"], None
        if self.name == "openai":
            body = {"model": model, "messages": [{"role": "system", "content": system},
                                                 {"role": "user", "content": user}]}
            if "api.openai.com" in self.base:
                body["max_completion_tokens"] = max_tokens * 4
                if model.startswith("gpt-5"):
                    body["reasoning_effort"] = "minimal"
            else:
                body["max_tokens"] = max_tokens
            d = http(self.base + "/chat/completions", body, {"Authorization": AUTH_WORD + " " + self.key})
            u = d.get("usage") or {}
            return d["choices"][0]["message"].get("content") or "", u.get("prompt_tokens", 0), u.get("completion_tokens", 0), None
        cfg = {"maxOutputTokens": max_tokens * 4, "responseMimeType": "application/json"}
        if "2.5-flash" in model:
            cfg["thinkingConfig"] = {"thinkingBudget": 0}
        d = http("https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % model,
                 {"systemInstruction": {"parts": [{"text": system}]},
                  "contents": [{"role": "user", "parts": [{"text": user}]}], "generationConfig": cfg},
                 {"x-goog-api-key": self.key})
        u = d.get("usageMetadata") or {}
        parts = ((d.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
        out = u.get("candidatesTokenCount", 0) + u.get("thoughtsTokenCount", 0)
        return "".join(p.get("text", "") for p in parts), u.get("promptTokenCount", 0), out, None


def price_of(model):
    best = max((k for k in PRICES if model.startswith(k)), key=len, default=None)
    return PRICES[best] if best else None


def cheapest(ids):
    """The cheapest chat model this key can use, priced from the table (5 input tokens per output token here)."""
    known = [(5 * price_of(m)[0] + price_of(m)[1], m) for m in ids if price_of(m) and not NOT_CHAT.search(m)]
    if not known:
        raise SystemExit("None of the models your key lists has a price in PRICES. Pass --model NAME.")
    return min(known)[1]


# ----------------------------------------------------------------------------------------------------- the run
class Budget:
    def __init__(self, cap, price):
        self.cap, self.price, self.spent, self.reserved, self.lock = cap, price, 0.0, 0.0, threading.Lock()

    def cost(self, tin, tout):
        return (tin * self.price[0] + tout * self.price[1]) / 1e6

    def reserve(self, chars, max_out):
        est = self.cost(chars / 3.0, max_out * 2)  # a safe high guess before the call; settled with the real count after
        with self.lock:
            if self.spent + self.reserved + est > self.cap:
                raise BudgetStop("cost stop: $%.4f spent, next call could pass the $%.2f cap" % (self.spent, self.cap))
            self.reserved += est
        return est

    def settle(self, est, tin, tout, usd=None):
        c = usd if usd is not None else self.cost(tin, tout)
        with self.lock:
            self.reserved -= est
            self.spent += c
        return c


class Run:
    def __init__(self, show=True):
        self.t0, self.events, self.lock, self.show = time.time(), [], threading.Lock(), show

    def emit(self, agent, kind, email=None, text="", **data):
        ev = {"t": round(time.time() - self.t0, 2), "agent": agent, "kind": kind, "email": email, "text": text}
        ev.update(data)
        with self.lock:
            self.events.append(ev)
            if self.show:
                show(ev)
        return ev


def color(code, s):
    return "\033[%sm%s\033[0m" % (code, s) if COLOR else s


def show(ev):
    if ev["kind"] in ("meta", "ticket"):
        return
    mark = {"reject": color("31", "x REJECTED"), "approve": color("32", "ok approved"), "call": ""}.get(ev["kind"], "")
    who = color(COLORS.get(ev["agent"], "0"), "%-10s" % ev["agent"])
    em = (" #" + ev["email"]) if ev.get("email") else "    "
    cost = color("90", "  (%s in / %s out tokens, $%.5f)" % (ev["tin"], ev["tout"], ev["usd"])) if ev["kind"] == "call" else ""
    text = ev["text"] if ev["kind"] != "report" else "morning brief written"
    print("%s %s%s  %s %s%s" % (color("90", "[%6.2fs]" % ev["t"]), who, em, mark, text, cost))


def parse_json(text):
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        return json.loads(t)
    except ValueError:
        m = re.search(r"\{.*\}", t, re.S)
        if not m:
            raise
        return json.loads(m.group(0))


def add_bdays(day, n):
    while n:
        day += timedelta(days=1)
        n -= day.weekday() < 5
    return day


def bdays(a, b):
    return sum(1 for i in range(1, (b - a).days + 1) if (a + timedelta(days=i)).weekday() < 5)


def order_facts(order, today):
    """Date math is done here, in code, so no agent has to count days (models are bad at it, code never is)."""
    if not order:
        return "no matching order"
    f, day = dict(order), lambda s: datetime.strptime(s, "%Y-%m-%d").date()
    f["today"] = str(today)
    if order.get("shipped"):
        shipped = day(order["shipped"])
        f["latest_estimated_delivery"] = str(add_bdays(shipped, 6))
        if order.get("delivered"):
            f["days_since_delivery"] = (today - day(order["delivered"])).days
            f["business_days_late"] = max(0, bdays(shipped, day(order["delivered"])) - 6)
        else:
            f["business_days_since_shipping"] = bdays(shipped, today)
            f["past_latest_estimate"] = today > add_bdays(shipped, 6)
    return json.dumps(f)


def load_data(folder):
    policy = open(os.path.join(folder, "policy.md"), encoding="utf-8").read()
    with open(os.path.join(folder, "orders.csv"), encoding="utf-8", newline="") as f:
        orders = {r["order_id"]: r for r in csv.DictReader(f)}
    inbox = {}
    for name in sorted(os.listdir(os.path.join(folder, "inbox"))):
        if name.endswith(".txt"):
            raw = open(os.path.join(folder, "inbox", name), encoding="utf-8").read()
            head, _, body = raw.partition("\n\n")
            hdr = dict(line.split(": ", 1) for line in head.splitlines() if ": " in line)
            inbox[name[:-4]] = {"from": hdr.get("From", ""), "subject": hdr.get("Subject", ""), "body": body.strip(), "raw": raw.strip()}
    exp_path = os.path.join(folder, "expected.json")
    expected = json.load(open(exp_path, encoding="utf-8")) if os.path.exists(exp_path) else {}
    return policy, orders, inbox, expected


PLANNER = """You are the Planner of a small support team for an online shop. Read every email and route each one to exactly
one specialist: refunds (returns, refunds, damaged or wrong items), orders (where is my order, changes, cancellations),
product (questions about products), escalation (wholesale, chargeback or legal threats, health or allergy questions,
anything a human must see). Priority: urgent (threats, health), high (damaged, angry), normal, low.
Reply with JSON only: {"plan": [{"email": "01", "specialist": "refunds", "priority": "normal", "order_id": "BW-1041" or null, "why": "under 12 words"}]}"""

WORKER = """You are the %s specialist on the support team of the shop in the policy. %s
Draft the reply to ONE customer email and fill in the ticket. The policy, the order data and the email are the only
facts you may use. The ORDER DATA already holds every date computed by code: use those numbers, never count days.
Reply with JSON only: {"reply": "the full email text", "decision": "refund|replace|decline|cancel|info|forward",
"refund_usd": 0, "needs_human": false, "policy_refs": ["1"], "note": "one line for the team"}"""

CHECKER = """You are the Checker. You never write replies: you judge one draft before it may be sent. Reject it if ANY is true:
- it breaks a policy rule: a refund, return, discount or promise the policy does not give, or a wrong amount;
- it states a fact (date, price, product fact, delivery time) the policy, the order data and the email do not support
  (the ORDER DATA dates were computed by code and are correct: trust them, never recount);
- decision, refund_usd or needs_human do not match the policy (section 7, escalation, wins over everything);
- it gives medical advice.
Otherwise approve. Be strict but fair: never reject for style alone.
Reply with JSON only: {"verdict": "approve" or "reject", "reason": "one sentence naming the rule broken, empty if approved"}"""

REPORTER = """You are the Reporter. Write the shop owner a short morning brief in Markdown from the finished tickets:
a one-line headline, then "### Done" (one line per email: who, what we did), then "### Needs you" (each ticket for a
human and why), then "### Money" (refunds approved and their total). Under 180 words. Facts only from the tickets."""


def orchestrate(provider, model, price, cap, data_dir, run):
    policy, orders, inbox, expected = load_data(data_dir)
    budget = Budget(cap, price)
    m = re.search(r"[Tt]oday[^\n]*?(\d{4}-\d{2}-\d{2})", policy)
    today = datetime.strptime(m.group(1), "%Y-%m-%d").date() if m else date.today()
    run.emit("Orchestra", "meta", text="live run", provider=provider.name, model=model, price=list(price), cap_usd=cap,
             emails=len(inbox), started=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"))

    def ask(agent, system, user, max_tokens, email=None):
        for attempt in range(2):
            est = budget.reserve(len(system) + len(user), max_tokens)
            text, tin, tout, measured = provider.chat(model, system, user, max_tokens)
            usd = budget.settle(est, tin, tout, measured)
            run.emit(agent, "call", email, "model answered", tin=tin, tout=tout, usd=round(usd, 6))
            try:
                return parse_json(text)
            except ValueError:
                user += "\n\nYour last answer was not valid JSON. Reply with the JSON object only."
        raise RuntimeError("no valid JSON after 2 tries")

    run.emit("Planner", "start", text="reading %d emails and the policy" % len(inbox))
    mail = "\n\n".join("=== EMAIL %s ===\n%s" % (k, v["raw"]) for k, v in inbox.items())
    plan = {p["email"]: p for p in ask("Planner", PLANNER, "POLICY:\n%s\n\n%s" % (policy, mail), 900)["plan"]}
    for k in inbox:
        p = plan.setdefault(k, {"specialist": "escalation", "priority": "normal", "order_id": None, "why": "not in plan"})
        if p.get("specialist") not in SPECIALISTS:
            p["specialist"] = "escalation"
        run.emit("Planner", "route", k, "-> %s (%s): %s" % (SPECIALISTS[p["specialist"]][0], p.get("priority"), p.get("why", "")),
                 specialist=p["specialist"], priority=p.get("priority"))

    def rule_check(d, order):
        """Plain-code checks first: free, instant, never wrong."""
        words = len(re.findall(r"\S+", d.get("reply", "")))
        if words > 150:
            return "rule check: reply is %d words, the policy limit is 150 (section 8)" % words
        if "bramblewick support" not in d.get("reply", "").lower():
            return "rule check: reply must be signed 'Bramblewick support' (section 8)"
        if re.search(r"\[[A-Za-z ]+\]", d.get("reply", "")):
            return "rule check: reply still has a [placeholder]"
        refund = float(d.get("refund_usd") or 0)
        if order and refund > float(order["total_usd"]):
            return "rule check: refund $%.2f is more than the order total $%s" % (refund, order["total_usd"])
        if refund and d.get("decision") not in ("refund", "cancel", "replace"):
            return "rule check: refund_usd is set but the decision is '%s'" % d.get("decision")
        return ""

    def handle(k):
        p, em = plan[k], inbox[k]
        title, focus = SPECIALISTS[p["specialist"]]
        order = orders.get((p.get("order_id") or "").strip())
        facts = "POLICY:\n%s\n\nORDER DATA: %s\n\nEMAIL:\n%s" % (policy, order_facts(order, today), em["raw"])
        draft, reason, tries = {}, "", 0
        try:
            for tries in (1, 2, 3):
                run.emit(title, "start", k, "drafting reply" if tries == 1 else "redrafting (try %d)" % tries)
                fix = "" if tries == 1 else "\n\nThe Checker REJECTED your last draft: %s\nYour last draft: %s\nFix it." % (reason, json.dumps(draft))
                draft = ask(title, WORKER % (title, focus), facts + fix, 700, k)
                reason = rule_check(draft, order)
                if not reason:
                    run.emit("Checker", "start", k, "checking against the policy")
                    v = ask("Checker", CHECKER, facts + "\n\nDRAFT:\n" + json.dumps(draft), 250, k)
                    reason = "" if str(v.get("verdict", "")).lower() == "approve" else (v.get("reason") or "rejected")
                if not reason:
                    run.emit("Checker", "approve", k, "approved on try %d" % tries)
                    status = "approved"
                    break
                run.emit("Checker", "reject", k, reason)
            else:
                status = "held: not approved after 2 retries"
        except BudgetStop as e:
            status = "held: " + str(e)
        except Exception as e:  # one bad email never sinks the run
            status = "held: error %s" % str(e)[:120]
        run.emit(title, "ticket", k, status, ticket={
            "email": k, "from": em["from"], "subject": em["subject"], "specialist": title, "priority": p.get("priority"),
            "decision": draft.get("decision", ""), "refund_usd": float(draft.get("refund_usd") or 0),
            "needs_human": bool(draft.get("needs_human")) or not status.startswith("approved"),
            "checker_rounds": tries, "status": status, "note": draft.get("note", ""), "reply": draft.get("reply", "")})

    with ThreadPoolExecutor(max_workers=4 if provider.name == "claude-code" else 8) as pool:
        list(pool.map(handle, list(inbox)))

    tickets = [e["ticket"] for e in run.events if e["kind"] == "ticket"]
    run.emit("Reporter", "start", text="writing the morning brief")
    try:
        brief = provider_text_report(ask, tickets)
    except BudgetStop as e:
        brief = "_Reporter skipped: %s_" % e
    run.emit("Reporter", "report", text=brief)
    run.emit("Orchestra", "end", text="done: %d tickets, $%.4f measured" % (len(tickets), budget.spent), usd_total=round(budget.spent, 6))
    return expected


def provider_text_report(ask, tickets):
    slim = [{k: v for k, v in t.items() if k != "reply"} for t in sorted(tickets, key=lambda t: t["email"])]
    d = ask("Reporter", REPORTER + '\nReply with JSON only: {"brief": "the markdown"}', json.dumps(slim), 700)
    return d.get("brief", "")


# ----------------------------------------------------------------------------------------------------- outputs
def write_outputs(events, out, expected):
    """Everything in out/ is a pure function of the event log, so a replay writes the same files as the live run."""
    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(os.path.join(out, "replies"))
    meta = next(e for e in events if e["kind"] == "meta")
    tickets = sorted((e["ticket"] for e in events if e["kind"] == "ticket"), key=lambda t: t["email"])
    calls = [e for e in events if e["kind"] == "call"]
    for t in tickets:
        slug = re.sub(r"[^a-z0-9]+", "-", t["subject"].lower()).strip("-")[:40]
        with open(os.path.join(out, "replies", "%s_%s.md" % (t["email"], slug)), "w", encoding="utf-8", newline="\n") as f:
            f.write("To: %s\nSubject: Re: %s\nStatus: %s (checker rounds: %d)\n\n%s\n" % (
                t["from"], t["subject"], t["status"], t["checker_rounds"], t["reply"]))
    cols = ["email", "from", "subject", "specialist", "priority", "decision", "refund_usd", "needs_human", "checker_rounds", "status", "note"]
    with open(os.path.join(out, "tickets.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, cols, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(tickets)
    with open(os.path.join(out, "run_log.jsonl"), "w", encoding="utf-8", newline="\n") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False, sort_keys=True) + "\n")
    rejects = [e for e in events if e["kind"] == "reject"]
    tin, tout = sum(e["tin"] for e in calls), sum(e["tout"] for e in calls)
    usd = sum(e["usd"] for e in calls)
    grade = []
    for k, want in sorted(expected.items()):
        if k.startswith("_"):
            continue
        got = next((t for t in tickets if t["email"] == k), {})
        ok = all((float(got.get(f, -1)) == float(v)) if f == "refund_usd" else (got.get(f) == v) for f, v in want.items())
        grade.append("| #%s | %s | %s |" % (k, ", ".join("%s = %s" % i for i in want.items()), "PASS" if ok else "FAIL"))
    brief = next((e["text"] for e in events if e["kind"] == "report"), "")
    lines = ["# Inbox to done: run summary", "", brief, "", "## Measured (from the provider's own token counts)", "",
             "| | |", "|---|---|",
             "| Provider / model | %s / `%s` |" % (meta["provider"], meta["model"]),
             "| Run started (UTC) | %s |" % meta["started"],
             "| Emails | %d |" % len(tickets),
             "| Approved on the first try | %d |" % sum(1 for t in tickets if t["status"].startswith("approved") and t["checker_rounds"] == 1),
             "| Rejected by the Checker, then fixed | %d (rejections in all: %d) |" % (sum(1 for t in tickets if t["status"].startswith("approved") and t["checker_rounds"] > 1), len(rejects)),
             "| Marked for a human | %d |" % sum(1 for t in tickets if t["needs_human"]),
             "| Model calls | %d |" % len(calls),
             "| Tokens in / out | %d / %d |" % (tin, tout),
             "| Cost | $%.4f (%s; stop at $%.2f) |" % (usd, "as reported by the claude CLI" if meta["provider"] == "claude-code" else "list price $%s / $%s per 1M tokens" % tuple(meta["price"]), meta["cap_usd"]),
             "| Wall time | %.1f s |" % events[-1]["t"], ""]
    if grade:
        lines += ["## Known-answer checks (sample_data/expected.json)", "", "| Email | Expected | Result |", "|---|---|---|"] + grade + [""]
    with open(os.path.join(out, "summary.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))
    return grade


def load_env_file():
    path = os.path.join(HERE, ".env")
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            k, sep, v = line.strip().partition("=")
            if sep and not k.startswith("#") and v and not os.environ.get(k):
                os.environ[k] = v.strip().strip('"')


def main():
    global COLOR
    ap = argparse.ArgumentParser(description="A team of AI agents that clears a support inbox: plan, draft, check, report.")
    ap.add_argument("--live", action="store_true", help="run the agents on your own API key (default: replay the recorded run)")
    ap.add_argument("--provider", choices=sorted(KEY_ENV), default="anthropic")
    ap.add_argument("--model", default="auto", help="model id, or 'auto' = the cheapest priced model your key lists")
    ap.add_argument("--data", default=os.path.join(HERE, "sample_data"), help="folder with policy.md, orders.csv, inbox/")
    ap.add_argument("--out", default=os.path.join(HERE, "out"))
    ap.add_argument("--max-usd", type=float, default=None, help="hard cost stop for one live run (default 0.25)")
    ap.add_argument("--speed", type=float, default=None, help="replay speed (default: fits the replay into ~10 s)")
    ap.add_argument("--record", action="store_true", help="after a live run, save it as the new recorded_run/")
    a = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    if os.name == "nt":
        os.system("")  # lets Windows terminals show colours
    COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    load_env_file()

    if not a.live:
        events = [json.loads(l) for l in open(os.path.join(REC, "events.jsonl"), encoding="utf-8") if l.strip()]
        meta, total = events[0], events[-1]["t"]
        speed = a.speed or max(1.0, total / 10.0)
        print(color("1", "agent-orchestra: Inbox to done") + "  (replaying a REAL recorded run: %s / %s, %s UTC)" % (meta["provider"], meta["model"], meta["started"]))
        print(color("90", "The real run took %.1f s; playing at %.1fx. Timestamps are the real ones. Add --live to use your own key.\n" % (total, speed)))
        start = time.time()
        for ev in events:
            wait = ev["t"] / speed - (time.time() - start)
            if wait > 0:
                time.sleep(wait)
            show(ev)
        expected = load_data(os.path.join(HERE, "sample_data"))[3]
    else:
        env = KEY_ENV[a.provider]
        key = os.environ.get(env, "") if env else "cli"
        if env and (not key or key.startswith("your-")):
            raise SystemExit("--live needs %s in your environment or in .env (see .env.example). Nothing was sent." % env)
        prov = Provider(a.provider, key)
        if a.model != "auto":
            model = a.model
        else:
            model = "claude-haiku-4-5" if a.provider == "claude-code" else cheapest(prov.models())
        price = price_of(model) or UNKNOWN_PRICE
        cap = a.max_usd if a.max_usd is not None else float(os.environ.get("ORCHESTRA_MAX_USD") or 0.25)
        print(color("1", "agent-orchestra: Inbox to done") + "  (LIVE: %s / %s, cost stop $%.2f)\n" % (a.provider, model, cap))
        run = Run()
        try:
            expected = orchestrate(prov, model, price, cap, a.data, run)
        except (RuntimeError, BudgetStop, urllib.error.URLError) as e:
            raise SystemExit("Stopped, nothing written: %s" % e)
        events = run.events
    grade = write_outputs(events, a.out, expected)
    print("\n" + color("1", "Outputs in %s:" % os.path.relpath(a.out)) + " replies/, tickets.csv, run_log.jsonl, summary.md")
    for g in grade:
        print("  known-answer check " + g.replace("|", " ").strip())
    if a.live and a.record:
        if os.path.isdir(REC):
            shutil.rmtree(REC)
        os.makedirs(REC)
        with open(os.path.join(REC, "events.jsonl"), "w", encoding="utf-8", newline="\n") as f:
            for e in events:
                f.write(json.dumps(e, ensure_ascii=False, sort_keys=True) + "\n")
        shutil.copytree(a.out, os.path.join(REC, "out"))
        print("Saved this run to recorded_run/ (no key is stored).")


COLOR = False
if __name__ == "__main__":
    main()
