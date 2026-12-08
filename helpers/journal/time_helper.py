from datetime import datetime, timezone
from zoneinfo import ZoneInfo


def normalize_session_time(starts_at: datetime, zone: str):
    try:
        local = starts_at.astimezone(ZoneInfo(zone))
        utc = starts_at.astimezone(timezone.utc)
    except (OverflowError, ValueError):
        raise ValueError("Session time is outside the supported datetime range") from None
    # UTC is accepted as an absolute instant. Other offsets must match the
    # named zone, rejecting nonexistent local times around DST transitions.
    if starts_at.utcoffset().total_seconds() != 0 and starts_at.utcoffset() != local.utcoffset():
        raise ValueError("starts_at offset does not match the timezone at that instant")
    return utc
