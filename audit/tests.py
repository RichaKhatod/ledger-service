from django.test import TestCase
from agents.utils import *
from budgets.models import *
from ledger.models import *
from rest_framework.test import APIClient
import pytest
from policy.tests import helper


@pytest.mark.django_db
def test_approve_logs_event():
    agent, client = helper()
    client.post("/policy/process_spend_request/",
        data={"amount": 10_000, "vendor": "aws"}, format="json")
    from audit.models import AuditEvent
    events = AuditEvent.objects.filter(event_type="spend_approved")
    assert events.count() == 1

@pytest.mark.django_db
def test_reject_logs_event():
    agent, client = helper()
    client.post("/policy/process_spend_request/",
        data={"amount": 200_000, "vendor": "aws"}, format="json")
    from audit.models import AuditEvent
    events = AuditEvent.objects.filter(event_type="spend_rejected")
    assert events.count() == 1

@pytest.mark.django_db
def test_escalate_logs_event():
    agent, client = helper()
    client.post("/policy/process_spend_request/",
        data={"amount": 60_000, "vendor": "aws"}, format="json")
    from audit.models import AuditEvent
    events = AuditEvent.objects.filter(event_type="spend_escalated")
    assert events.count() == 1

@pytest.mark.django_db
def test_audit_events_endpoint():
    agent, client = helper()
    client.post("/policy/process_spend_request/",
        data={"amount": 10_000, "vendor": "aws"}, format="json")
    client.post("/policy/process_spend_request/",
        data={"amount": 500_000_000, "vendor": "aws"}, format="json")
    response = APIClient().get(f"/audit/get_audit_events/?agent_id={agent.id}")
    assert response.status_code == 200
    events = response.data["data"]
    assert [e["event_type"] for e in events] == ["spend_rejected", "spend_approved"]
    assert events[0]["reason"] == "your per transaction limit is exhausted"
    assert events[0]["amount"] == 500_000_000
