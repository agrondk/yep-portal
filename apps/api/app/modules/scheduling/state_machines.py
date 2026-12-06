from app.core.errors import AppError

TRANSITIONS = {
    "planned": {"start": "running", "cancel": "cancelled"},
    "running": {"finish": "finished", "cancel": "cancelled"},
    "finished": {},
    "cancelled": {},
}


def transition(current: str, action: str) -> str:
    target = TRANSITIONS[current].get(action)
    if target is None:
        raise AppError("INVALID_COHORT_TRANSITION", "Invalid cohort transition.", 409)
    return target
