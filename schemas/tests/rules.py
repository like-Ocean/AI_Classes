from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class AttemptRules(BaseModel):
    model_config = ConfigDict(extra='forbid')
    sample_size: int | None = Field(None, ge=1, le=500)
    shuffle_questions: bool = False
    shuffle_options: bool = False
    max_attempts: int | None = Field(None, ge=1, le=1000)
    opens_at: AwareDatetime | None = None
    closes_at: AwareDatetime | None = None
    correct_answers: Literal['feedback_only', 'never', 'after_finish', 'after_close'] = 'feedback_only'
    mistakes: Literal['immediate', 'after_finish', 'after_close', 'never'] = 'immediate'
    hints: Literal['immediate', 'after_finish', 'after_close', 'never'] = 'immediate'

    @model_validator(mode='after')
    def validate_window(self):
        if self.opens_at and self.closes_at and self.opens_at >= self.closes_at:
            raise ValueError('Дата начала должна быть раньше окончания')
        if not self.closes_at and 'after_close' in (self.correct_answers, self.mistakes, self.hints):
            raise ValueError('Для отложенного показа укажите дату окончания')
        return self
