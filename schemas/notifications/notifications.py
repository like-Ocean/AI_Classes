from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, StrictBool


class Kind(StrEnum):
    new_post = 'new_post'
    enrolled = 'enrolled'
    rejected = 'rejected'
    material = 'material'
    test = 'test'
    result = 'result'
    test_deadline = 'test_deadline'
    homework = 'homework'
    homework_deadline = 'homework_deadline'
    review = 'review'
    grade = 'grade'
    reply = 'reply'
    reaction = 'reaction'
    session = 'session'
    rescheduled = 'rescheduled'
    cancelled = 'cancelled'
    session_reminder = 'session_reminder'


class Channels(BaseModel):
    model_config = ConfigDict(extra='forbid')
    in_app: StrictBool
    email: StrictBool


class Notice(BaseModel):
    id: int
    kind: Kind
    message: str
    course_id: int | None
    course_title: str | None
    link: str | None = None
    entity_id: int
    created_at: datetime
    read_at: datetime | None
    due_at: datetime | None


class Inbox(BaseModel):
    items: list[Notice]
    unread: int
    next_before_id: int | None


class Unread(BaseModel):
    unread: int
