from django.test import TestCase
from rest_framework.test import APIClient
from ledger.models import Account, Entry, IdempotencyKey, Transaction
import pytest
from ledger.utils import *
import threading
from django.db import connection
import hmac, hashlib, time, json
from django.conf import settings
import os


@pytest.mark.django_db
def test_create_account():
    client = APIClient()
    payload = {
        "name":"Company Bank",
        "type":"asset",
        "currency":"INR"
    }
    response = client.post("/ledger/accounts/", data=payload, format="json")
    assert response.status_code == 201
    assert Account.objects.count() == 1
    assert response.data["name"] == "Company Bank"
    
    
@pytest.mark.django_db
def test_list_accounts():
    Account.objects.create(name="Test", type="asset", currency="INR")
    client = APIClient()
    response = client.get("/ledger/accounts/")
    assert response.status_code == 200
    assert len(response.data) == 1
    

@pytest.mark.django_db
def test_wallet_topup_creates_balanced_transaction():
    # arrange — create the accounts the builder needs
    Account.objects.create(name="PSP Receivable", type="asset", currency="INR")
    Account.objects.create(name=None, type="liability", purpose="wallet",
                           user_id=42, currency="INR")

    # act
    client = APIClient()
    response = client.post(
        "/ledger/transactions/",
        data={"user_id": 42, "amount": 100},
        format="json",
        headers={"Idempotency-Key": "test-key-1"}
    )

    # assert
    assert response.status_code == 201
    transaction_id = response.data["transaction_id"]
    entries = Entry.objects.filter(transaction_id=transaction_id)
    assert entries.count() == 2
    assert sum(e.amount for e in entries) == 0
    
    
@pytest.mark.django_db
def test_unbalanced_transaction_rejected():
    acc = Account.objects.create(name="Test", type="asset", currency="INR")
    with pytest.raises(ValueError):
        create_transaction(
            kind="wallet_topup",
            entries=[
                {"account_id": acc.id, "amount": 100},
                {"account_id": acc.id, "amount": -50},
            ],
        )
        

@pytest.mark.django_db(transaction=True)
def test_entries_are_immutable():
    acc = Account.objects.create(name="Test", type="asset", currency="INR")
    txn = create_transaction(
        kind="wallet_topup",
        entries=[
            {"account_id": acc.id, "amount": 100},
            {"account_id": acc.id, "amount": -100},
        ],
    )
    from django.db.utils import InternalError, ProgrammingError
    with pytest.raises((InternalError, ProgrammingError)):
        Entry.objects.filter(transaction=txn).update(amount=0)
        
        
@pytest.mark.django_db
def test_account_balance():
    # arrange: two accounts, move 100 between them
    a = Account.objects.create(name="A", type="asset", currency="INR")
    b = Account.objects.create(name="B", type="asset", currency="INR")
    create_transaction(kind="wallet_topup", entries=[
        {"account_id": a.id, "amount": 100},
        {"account_id": b.id, "amount": -100},
    ])
    # act
    client = APIClient()
    response = client.get(f"/ledger/accounts/{a.id}/balance/")
    # assert
    assert response.status_code == 200
    assert response.data["balance"] == 100
    
    
@pytest.mark.django_db
def test_empty_account_balance():
    acc = Account.objects.create(name="Empty", type="asset", currency="INR")
    client = APIClient()
    response = client.get(f"/ledger/accounts/{acc.id}/balance/")
    assert response.status_code == 200
    assert response.data["balance"] == 0
    
    
@pytest.mark.django_db
def test_first_request_create():
    Account.objects.create(name="PSP Receivable", type="asset", currency="INR")
    Account.objects.create(name=None, type="liability", purpose="wallet",
                           user_id=42, currency="INR")
    client = APIClient()
    response = client.post("/ledger/transactions/", data={"user_id": 42, "amount": 100},format="json",
            headers={"Idempotency-Key": "abc123"})
    assert response.status_code == 201
    assert Transaction.objects.count() == 1
    
    
@pytest.mark.django_db
def test_retry_request():
    Account.objects.create(name="PSP Receivable", type="asset", currency="INR")
    Account.objects.create(name=None, type="liability", purpose="wallet",
                           user_id=42, currency="INR")
    client = APIClient()
    response1 = client.post("/ledger/transactions/", data={"user_id": 42, "amount": 100},format="json",
            headers={"Idempotency-Key": "abc123"})
    assert response1.status_code == 201
    response2 = client.post("/ledger/transactions/",data={"user_id": 42, "amount": 100},format="json",
        headers={"Idempotency-Key": "abc123"},)

    assert response2.status_code == 200
    assert Transaction.objects.count() == 1
    

@pytest.mark.django_db
def test_conflict_request():
    Account.objects.create(name="PSP Receivable", type="asset", currency="INR")
    Account.objects.create(name=None, type="liability", purpose="wallet",
                           user_id=42, currency="INR")
    client = APIClient()
    response1 = client.post("/ledger/transactions/", data={"user_id": 42, "amount": 100},format="json",
                headers={"Idempotency-Key": "abc123"})
    assert response1.status_code == 201
    
    response2 = client.post("/ledger/transactions/", data={"user_id": 42, "amount": 200},format="json",
            headers={"Idempotency-Key": "abc123"})
    assert response2.status_code == 409
    assert Transaction.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_no_double_spend_under_concurrency():
    # arrange — wallet with exactly 100 (stored as -100 in our convention)
    Account.objects.create(name="PSP Receivable", type="asset", currency="INR")
    Account.objects.create(name="Merchant Payable", type="liability", currency="INR")
    wallet = Account.objects.create(name=None, type="liability", purpose="wallet",
                                    user_id=42, currency="INR")
    wallet_topup(user_id=42, amount=100)   # wallet now holds -100 (₹100 available)

    results = []
    def attempt_payment():
        try:
            wallet_payment(user_id=42, amount=100)
            results.append("success")
        except ValueError:
            results.append("insufficient")
        finally:
            connection.close()   # each thread needs its own DB connection; close it after

    # act — fire N threads simultaneously
    threads = [threading.Thread(target=attempt_payment) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # assert — exactly ONE succeeded, the rest failed
    assert results.count("success") == 1
    assert results.count("insufficient") == 4


def sign(body, timestamp, secret=None):
    secret = secret or os.environ["WEBHOOK_SECRET"]
    signed = f"{timestamp}.{body}"
    return hmac.new(secret.encode(), signed.encode(), hashlib.sha256).hexdigest()


@pytest.mark.django_db
def test_valid_webhook_accepted():
    Account.objects.create(name="PSP Receivable", type="asset", currency="INR")
    Account.objects.create(name=None, type="liability", purpose="wallet",
                           user_id=42, currency="INR")
    body = json.dumps({"user_id": 42, "amount": 100})
    timestamp = str(time.time())
    signature = sign(body, timestamp)

    client = APIClient()
    response = client.post(
        "/ledger/webhooks/payment/",
        data=body,
        content_type="application/json",
        headers={"X-Signature": signature, "X-Timestamp": timestamp, "X-Nonce": "nonce-1"},
    )
    assert response.status_code == 200
    assert Transaction.objects.count() == 1
    

@pytest.mark.django_db
def test_bad_signature_rejected():
    Account.objects.create(name="PSP Receivable", type="asset", currency="INR")
    Account.objects.create(name=None, type="liability", purpose="wallet",
                           user_id=42, currency="INR")
    body = json.dumps({"user_id": 42, "amount": 100})
    timestamp = str(time.time())
    signature = "deadbeef"

    client = APIClient()
    response = client.post(
        "/ledger/webhooks/payment/",
        data=body,
        content_type="application/json",
        headers={"X-Signature": signature, "X-Timestamp": timestamp, "X-Nonce": "nonce-1"},
    )
    assert response.status_code == 400
    assert Transaction.objects.count() == 0
    
    
@pytest.mark.django_db
def test_stale_timestamp_rejected():
    Account.objects.create(name="PSP Receivable", type="asset", currency="INR")
    Account.objects.create(name=None, type="liability", purpose="wallet",
                           user_id=42, currency="INR")
    body = json.dumps({"user_id": 42, "amount": 100})
    old_timestamp = str(time.time() - 600)
    signature = sign(body, old_timestamp)

    client = APIClient()
    response = client.post(
        "/ledger/webhooks/payment/",
        data=body,
        content_type="application/json",
        headers={"X-Signature": signature, "X-Timestamp": old_timestamp, "X-Nonce": "nonce-1"},
    )
    assert response.status_code == 400
    assert Transaction.objects.count() == 0

    
@pytest.mark.django_db
def test_replay_rejected():
    Account.objects.create(name="PSP Receivable", type="asset", currency="INR")
    Account.objects.create(name=None, type="liability", purpose="wallet",
                           user_id=42, currency="INR")
    body = json.dumps({"user_id": 42, "amount": 100})
    client = APIClient()

    # first request — valid
    timestamp1 = str(time.time())
    signature1 = sign(body, timestamp1)
    response1 = client.post(
        "/ledger/webhooks/payment/",
        data=body, content_type="application/json",
        headers={"X-Signature": signature1, "X-Timestamp": timestamp1, "X-Nonce": "nonce-1"},
    )
    assert response1.status_code == 200

    # second request — REPLAY: fresh timestamp + valid signature, but SAME nonce
    timestamp2 = str(time.time())
    signature2 = sign(body, timestamp2)
    response2 = client.post(
        "/ledger/webhooks/payment/",
        data=body, content_type="application/json",
        headers={"X-Signature": signature2, "X-Timestamp": timestamp2, "X-Nonce": "nonce-1"},  # ← same nonce
    )
    assert response2.status_code == 400
    assert Transaction.objects.count() == 1   # only the first processed
    
    
@pytest.mark.django_db
def test_reconciliation_finds_all_mismatches():
    from ledger.models import ProviderRecord, ReconciliationMismatch
    from ledger.tasks import reconcile

    # accounts for topups
    Account.objects.create(name="PSP Receivable", type="asset", currency="INR")
    Account.objects.create(name=None, type="liability", purpose="wallet", user_id=42, currency="INR")

    # --- Case A: provider record with NO transaction (missing_in_ledger) ---
    ProviderRecord.objects.create(provider_ref="ref-A", amount=100, status="settled")

    # --- Case B: matched transaction but amount DIFFERS (amount_mismatch) ---
    txn_b = wallet_topup(user_id=42, amount=100)   # ledger says 100
    ProviderRecord.objects.create(provider_ref="ref-B", amount=200, status="settled", transaction=txn_b)  # provider says 200

    # --- Case C: transaction with NO provider record (missing_in_provider) ---
    wallet_topup(user_id=42, amount=50)   # a topup the provider doesn't know about

    # run reconciliation
    count = reconcile()

    # assert all three caught
    assert count == 3
    assert ReconciliationMismatch.objects.filter(mismatch_type="missing_in_ledger").count() == 1
    assert ReconciliationMismatch.objects.filter(mismatch_type="amount_mismatch").count() == 1
    assert ReconciliationMismatch.objects.filter(mismatch_type="missing_in_provider").count() == 1

@pytest.mark.django_db
def test_seed_creates_guardrail_accounts():
    from django.core.management import call_command
    call_command("seed")
    call_command("seed")  # running it twice must not duplicate anything
    assert Account.objects.filter(name="Agent Expense", type="expense").count() == 1
    assert Account.objects.filter(name="Vendor Payable", type="liability").count() == 1
    assert Account.objects.filter(name="Company Bank").count() == 1
