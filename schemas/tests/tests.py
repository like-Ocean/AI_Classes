from pydantic import BaseModel, Field, model_validator
from typing import Optional, List
from models.common import QuestionType
from .rules import AttemptRules
from schemas.common.base import ORMModel, PaginationMeta


class GenerateTestRequest(BaseModel):
    num_questions: int = Field(5, ge=3, le=20, description="Количество вопросов (3-20)")
    question_types: List[str] = Field(
        default=["single", "multiple"],
        description="Типы вопросов"
    )
    pass_threshold: int = Field(70, ge=0, le=100, description="Проходной балл (%)")
    time_limit_minutes: int = Field(15, ge=5, le=180, description="Лимит времени (мин)")
    target_material_id: Optional[int] = Field(
        None,
        description="ID материала, к которому будет привязан тест. Если не указан — привязывается к source материалу."
    )


class TestCreateRequest(BaseModel):
    rules: AttemptRules = Field(default_factory=AttemptRules)
    title: str = Field(..., min_length=1, max_length=255)
    num_questions: int = Field(..., ge=1, description="Количество вопросов")
    time_limit_seconds: Optional[int] = Field(None, ge=60, description="Лимит времени в секундах")
    pass_threshold: int = Field(..., ge=0, le=100, description="Проходной балл в процентах")
    status: str = Field(default="draft", description="Статус теста: draft, published")

    @model_validator(mode='after')
    def validate_sample_size(self):
        if (self.rules.sample_size or 0) > self.num_questions:
            raise ValueError('Недостаточно вопросов в наборе')
        return self


class TestUpdateRequest(BaseModel):
    rules: AttemptRules | None = None
    title: Optional[str] = Field(None, min_length=1, max_length=255)
    num_questions: Optional[int] = Field(None, ge=1)
    time_limit_seconds: Optional[int] = Field(None, ge=60)
    pass_threshold: Optional[int] = Field(None, ge=0, le=100)
    status: Optional[str] = Field(None, description="draft или published")


class TestResponse(ORMModel):
    rules: AttemptRules = Field(default_factory=AttemptRules)
    id: int
    title: str
    num_questions: int
    time_limit_seconds: Optional[int]
    pass_threshold: int
    status: str
    generated_by_nn: bool
    created_by: Optional[int]
    module_id: Optional[int]
    material_id: Optional[int]


class AnswerOptionCreate(BaseModel):
    content: str = Field(..., min_length=1)
    is_correct: bool = Field(..., description="Правильный ли это ответ")


class AnswerOptionResponse(ORMModel):
    id: int
    question_id: int
    content: str
    is_correct: bool


class QuestionCreateRequest(BaseModel):
    text: str = Field(..., min_length=1)
    type: QuestionType
    position: int = Field(..., ge=1, description="Позиция вопроса в тесте")
    hint_text: Optional[str] = None
    options: List[AnswerOptionCreate] = Field(
        default=[],
        description="Варианты ответов (для single и multiple)"
    )


class ExistingAnswerOption(AnswerOptionCreate):
    id: int = Field(gt=0)


class QuestionUpdateRequest(BaseModel):
    option_updates: list[ExistingAnswerOption] | None = None
    text: Optional[str] = Field(None, min_length=1)
    type: Optional[QuestionType] = None
    position: Optional[int] = Field(None, ge=1)
    hint_text: Optional[str] = None


class QuestionResponse(ORMModel):
    id: int
    test_id: int
    text: str
    type: QuestionType
    position: int
    hint_text: Optional[str]
    options: List[AnswerOptionResponse] = []


class TestWithQuestionsResponse(TestResponse):
    questions: List[QuestionResponse] = []


class AnswerOptionUpdate(BaseModel):
    content: Optional[str] = Field(None, min_length=1)
    is_correct: Optional[bool] = None


class TestSummaryResponse(ORMModel):
    id: int
    title: str
    material_id: int
    module_id: int
    num_questions: int
    time_limit_seconds: Optional[int]
    pass_threshold: int
    status: str
    generated_by_nn: bool

class TestsListResponse(PaginationMeta):
    tests: List[TestSummaryResponse]
