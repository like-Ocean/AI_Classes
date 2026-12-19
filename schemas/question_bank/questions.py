from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from schemas.tests.rules import AttemptRules

Category = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Difficulty = Literal['easy', 'medium', 'hard']
Body = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10000)]


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Choice(Strict):
    content: Body
    is_correct: bool


class Classification(Strict):
    category: Category
    difficulty: Difficulty = 'medium'


class BankInput(Classification):
    text: Body
    type: Literal['single', 'multiple']
    hint_text: str | None = Field(None, max_length=4000)
    options: list[Choice] = Field(min_length=2, max_length=100)

    @model_validator(mode='after')
    def valid_options(self):
        correct = sum(o.is_correct for o in self.options)
        if (self.type == 'single' and correct != 1) or (self.type == 'multiple' and correct < 2):
            raise ValueError('Неверное число правильных ответов')
        if len({o.content.casefold() for o in self.options}) != len(self.options):
            raise ValueError('Варианты должны быть уникальны')
        return self


class BankItem(BankInput):
    id: int
    generated_by_nn: bool


class Source(Strict):
    module_position: int = Field(ge=1)
    material_position: int = Field(ge=1)
    expected_revision: int = Field(ge=1)


class GenerateBank(Source, Classification):
    num_questions: int = Field(5, ge=3, le=20)
    question_types: list[Literal['single', 'multiple']] = Field(
        default_factory=lambda: ['single', 'multiple'], min_length=1, max_length=2)


class BuildTest(Source):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    question_ids: list[Annotated[int, Field(gt=0)]] = Field(min_length=1, max_length=500)
    pass_threshold: int = Field(70, ge=0, le=100)
    time_limit_seconds: int | None = Field(None, ge=60, le=604800)
    rules: AttemptRules = Field(default_factory=AttemptRules)

    @model_validator(mode='after')
    def valid_pool(self):
        if len(set(self.question_ids)) != len(self.question_ids):
            raise ValueError('Повторяющиеся вопросы')
        if (self.rules.sample_size or 0) > len(self.question_ids):
            raise ValueError('Недостаточно вопросов в наборе')
        return self


class QuestionStats(BaseModel):
    question_id: int
    text: str
    shown: int
    correct: int
    success_percent: float


class TestStats(BaseModel):
    completed: int
    average_score: float | None
    pass_percent: float | None
    hardest_questions: list[QuestionStats]
