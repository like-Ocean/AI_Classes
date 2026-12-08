from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class AIOption(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    content: str = Field(min_length=1, pattern=r"\S")
    is_correct: bool


class AIQuestion(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    text: str = Field(min_length=1, pattern=r"\S")
    type: Literal["single", "multiple"]
    hint_text: str | None = None
    options: list[AIOption] = Field(min_length=4, max_length=4)

    @model_validator(mode="after")
    def correct_answers(self):
        count = sum(option.is_correct for option in self.options)
        if (self.type == "single" and count != 1) or (self.type == "multiple" and count < 2):
            raise ValueError("Invalid number of correct answers")
        if len({option.content.strip().casefold() for option in self.options}) != len(self.options):
            raise ValueError("Duplicate answer options")
        return self


class AITest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    title: str = Field(min_length=1, max_length=255, pattern=r"\S")
    questions: list[AIQuestion] = Field(min_length=1)


def validate_test(data, expected_questions, question_types):
    result = AITest.model_validate(data)
    if len(result.questions) != expected_questions:
        raise ValueError("Unexpected question count")
    if any(q.type not in question_types for q in result.questions):
        raise ValueError("Unexpected question type")
    return result.model_dump()
