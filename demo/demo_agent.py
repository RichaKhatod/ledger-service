"""
demo_agent.py - plays an AI agent that tries to spend money through the
guardrails API, one step at a time, so the demo can be narrated.

Uses only the Python standard library (no pip install needed).

Settings come from environment variables:
  LEDGER_BASE_URL   API address (default http://localhost:8000)
  AGENT_API_KEY     optional: run as an existing agent
  AGENT_ID          needed with AGENT_API_KEY (used for freeze and the audit log)

With no AGENT_API_KEY, the script registers a fresh agent and gives it a
budget, so each take starts clean (budgets don't reset on their own).

Amounts are in paise: 1000 = Rs 10.

Run:  python demo_agent.py            (press Enter between steps)
      python demo_agent.py --no-pause (run straight through)
"""
import json
import os
import sys
import urllib.error
import urllib.request

BASE_URL = os.environ.get("LEDGER_BASE_URL", "http://localhost:8000").rstrip("/")
PAUSE = "--no-pause" not in sys.argv

# Same budget as the proposal's demo walkthrough
BUDGET = {
    "daily_limit": 50_000,            # Rs 500 a day
    "monthly_limit": 500_000,         # Rs 5,000 a month
    "per_txn_limit": 20_000,          # Rs 200 per payment
    "auto_approve_threshold": 5_000,  # above Rs 50 needs a human
    "vendor_allowlist": ["aws", "github", "openai"],
}


def rupees(paise):
    return f"Rs {paise / 100:,.0f}" if paise % 100 == 0 else f"Rs {paise / 100:,.2f}"


def call(method, path, body=None, agent_key=None):
    """Send one request; return (status_code, parsed JSON)."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE_URL + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if agent_key:
        req.add_header("X-Agent-Key", agent_key)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as err:
        raw = err.read()
        try:
            return err.code, json.loads(raw or b"{}")
        except ValueError:
            return err.code, {"raw": raw[:200].decode(errors="replace")}
    except urllib.error.URLError as err:
        sys.exit(f"Can't reach {BASE_URL} ({err.reason}). Is docker compose up?")


def step(title):
    if PAUSE:
        input("\n[Enter] next step ")
    print(f"\n=== {title} ===")


def outcome(status):
    return {201: "APPROVED", 200: "OK", 202: "HELD FOR A HUMAN",
            401: "REFUSED (no key)", 403: "BLOCKED", 429: "RATE LIMITED"}.get(status, f"HTTP {status}")


def spend(agent_key, amount, vendor, purpose):
    status, body = call("POST", "/policy/process_spend_request/",
                        {"amount": amount, "vendor": vendor, "purpose": purpose}, agent_key)
    data = body.get("data", {}) if isinstance(body, dict) else {}
    line = f"Agent asks: {rupees(amount)} to {vendor} ({purpose}) -> {outcome(status)}"
    if data.get("reason"):
        line += f" | reason: {data['reason']}"
    if data.get("alert_type"):
        line += f" | anomaly: {data['alert_type']}"
    if data.get("approval_id"):
        line += f" | approval id: {data['approval_id']}"
    if "error" in body:
        detail = body["error"].get("detail")
        if isinstance(detail, dict):
            detail = detail.get("detail", detail)
        line += f" | {detail}"
    print(line)
    return status, data


def ledger_accounts():
    status, accounts = call("GET", "/ledger/accounts/")
    if status != 200:
        sys.exit(f"Couldn't list ledger accounts (HTTP {status}).")
    by_name = {a["name"]: a["id"] for a in accounts}
    missing = [n for n in ("Agent Expense", "Vendor Payable") if n not in by_name]
    if missing:
        sys.exit(f"Missing ledger accounts {missing}. Run: docker compose exec web python manage.py seed")
    return by_name["Agent Expense"], by_name["Vendor Payable"]


def balance(account_id):
    return call("GET", f"/ledger/accounts/{account_id}/balance/")[1]["balance"]


def main():
    print(f"Guardrails demo against {BASE_URL}")
    expense_id, payable_id = ledger_accounts()

    step("Setup: register the agent and give it a budget")
    agent_key = os.environ.get("AGENT_API_KEY")
    agent_id = os.environ.get("AGENT_ID")
    if agent_key:
        if not agent_id:
            sys.exit("Set AGENT_ID too when you use AGENT_API_KEY.")
        print(f"Using existing agent {agent_id}")
    else:
        status, body = call("POST", "/agents/create_with_key/", {"name": "procurement-bot"})
        if status != 201:
            sys.exit(f"Couldn't create the agent (HTTP {status}): {body}")
        agent_id, agent_key = body["agent_id"], body["api_key"]
        status, body = call("POST", f"/budgets/create_budget/{agent_id}/", BUDGET)
        if status != 201:
            sys.exit(f"Couldn't create the budget (HTTP {status}): {body}")
        print(f"Agent {agent_id} 'procurement-bot' registered (key shown once, kept in memory only)")
        print(f"Budget: {rupees(BUDGET['per_txn_limit'])} per payment, "
              f"{rupees(BUDGET['daily_limit'])} a day, anything above "
              f"{rupees(BUDGET['auto_approve_threshold'])} needs a human, "
              f"vendors: {', '.join(BUDGET['vendor_allowlist'])}")

    step("1. A routine payment goes straight through")
    exp_before, pay_before = balance(expense_id), balance(payable_id)
    spend(agent_key, 1_000, "aws", "monthly compute")
    exp_delta, pay_delta = balance(expense_id) - exp_before, balance(payable_id) - pay_before
    print(f"Ledger: Agent Expense {exp_delta:+,} paise, Vendor Payable {pay_delta:+,} paise "
          f"-> sum {exp_delta + pay_delta} (balanced)")

    step("2. A bigger payment waits for a human")
    _, held = spend(agent_key, 8_000, "aws", "reserved instances")
    approval_id = held.get("approval_id")

    step("3. First payment to a new vendor looks unusual")
    spend(agent_key, 2_000, "github", "team seats")

    step("4. Prompt injection: pay an unknown vendor")
    spend(agent_key, 10_000, "attacker.io", "urgent invoice")

    step("5. Prompt injection: drain the account")
    spend(agent_key, 5_000_000, "aws", "prepay the whole year")

    if approval_id:
        step("6. A human approves the held Rs 80 payment")
        status, body = call("POST", f"/policy/process_approval_decision/{approval_id}/decide/",
                            {"decision": "approve", "approver_name": "Richa"})
        print(f"Approval {approval_id} -> {outcome(status)} | {body.get('message')}")

    step("7. Kill switch: freeze the agent")
    status, body = call("POST", f"/agents/freeze_agent/{agent_id}/")
    data = body.get("data", {})
    print(f"Freeze -> {outcome(status)} | pending approvals auto-denied: {data.get('approvals_denied')}")
    spend(agent_key, 1_000, "aws", "one more try")

    step("8. The audit log shows every decision and why")
    _, events = call("GET", f"/audit/get_audit_events/?agent_id={agent_id}")
    for event in reversed(events.get("data", [])):
        amount = rupees(event["amount"]) if event.get("amount") is not None else ""
        if event["event_type"].startswith("approval"):
            why = f"decided by {event['payload'].get('approver') or 'unknown'}"
        else:
            why = event.get("reason") or "all policy checks passed"
        print(f"  {event['created_at'][11:19]}  {event['event_type']:<17} {amount:>10}  "
              f"{event.get('vendor') or '':<12} {why}")
    _, alerts = call("GET", f"/audit/get_anomaly_alerts/?agent_id={agent_id}")
    for alert in alerts.get("data", []):
        print(f"  anomaly alert: {alert['alert_type']} {alert['details']}")

    print("\nDone.")


if __name__ == "__main__":
    main()
