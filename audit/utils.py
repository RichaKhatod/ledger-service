from audit.models import AnomalyAlert, AuditEvent


def get_anomaly_alerts_util(agent_id=None):
    anomaly_alerts = AnomalyAlert.objects.all()
    if agent_id:
        anomaly_alerts = anomaly_alerts.filter(agent_id=agent_id)
        
    data = list(anomaly_alerts.values("id", "agent_id", "alert_type", "details", "resolved", "created_at")[:50])
    
    return ("anomalies fetched successfully", data, 200)


def get_audit_events_util(agent_id=None):
    events = AuditEvent.objects.select_related("spend_request").order_by("-created_at")
    if agent_id:
        events = events.filter(agent_id=agent_id)

    data = []
    for event in events[:50]:
        spend = event.spend_request
        data.append({
            "id": event.id,
            "event_type": event.event_type,
            "agent_id": event.agent_id,
            "spend_request_id": event.spend_request_id,
            "amount": spend.amount if spend else None,
            "vendor": spend.vendor if spend else None,
            "reason": spend.policy_decision_reason if spend else None,
            "payload": event.payload,
            "created_at": event.created_at,
        })

    return ("audit events fetched successfully", data, 200)
