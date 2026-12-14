BEAT_SCHEDULE = {
    "scheduled-announcements": {"task": "app.tasks.dispatch_announcements", "schedule": 60.0},
    "operations-daily": {"task": "app.tasks.operations_daily", "schedule": 86400.0},
    "refresh-ledger-daily": {"task": "app.tasks.refresh_ledger", "schedule": 86400.0},
    "expire-admission-offers": {"task": "app.tasks.expire_offers", "schedule": 60.0},
    "deliver-outbox-every-minute": {
        "task": "app.tasks.deliver_outbox",
        "schedule": 60.0,
    },
}
