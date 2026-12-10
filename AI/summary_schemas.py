from typing import Annotated
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

SummaryTitle = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=160)]
SummaryText = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=1200)]
SummaryPoint = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=200)]


class SummarySection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: SummaryTitle
    summary: SummaryText
    key_points: list[SummaryPoint] = Field(min_length=1, max_length=6)

    @field_validator('title', 'summary', 'key_points')
    @classmethod
    def valid_text(cls, value):
        values = value if isinstance(value, list) else [value]
        if any('\x00' in text for text in values) or len(set(values)) != len(values):
            raise ValueError('Invalid or duplicate summary text')
        return value
