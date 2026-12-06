from datetime import datetime
from typing import Annotated, Generic, Literal, TypeVar

from pydantic import BaseModel, Field, StringConstraints, model_validator

Item = TypeVar("Item")


class DocumentPage(BaseModel, Generic[Item]):
    items: list[Item]
    total: int


class PublishDetails(BaseModel):
    title: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)
    ]
    description: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
    ]
    audience: Literal["all", "groups"]
    groups: list[
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
        ]
    ] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def validate_audience(self):
        if (self.audience == "groups") != bool(self.groups):
            raise ValueError("Выберите всех пользователей или хотя бы одну группу")
        return self


class RequestSummary(BaseModel):
    id: int
    title: str
    description: str


class AssignedRequest(RequestSummary):
    submitted_at: datetime | None


class Recipient(BaseModel):
    student_id: int
    first_name: str
    last_name: str
    group_name: str | None
    submitted_at: datetime | None
