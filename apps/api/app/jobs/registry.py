BEAT_SCHEDULE = {
    "expire-admission-offers": {"task": "app.tasks.expire_offers", "schedule": 60.0},
    "deliver-outbox-every-minute": {
        "task": "app.tasks.deliver_outbox",
        "schedule": 60.0,
    },
}
