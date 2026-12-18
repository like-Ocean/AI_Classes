from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from schemas.courses.course import MaterialCreateRequest, ModuleCreateRequest
from schemas.courses.course_theme import CourseThemeUpdate
from schemas.tests.tests import TestCreateRequest, QuestionCreateRequest, AnswerOptionCreate, GenerateTestRequest
from schemas.homework.homework import HomeworkCreateRequest


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', from_attributes=True)


class OptionDraft(AnswerOptionCreate, StrictModel):
    id: int | None = Field(default=None, gt=0)


class QuestionDraft(QuestionCreateRequest, StrictModel):
    id: int | None = Field(default=None, gt=0)
    options: list[OptionDraft] = Field(default_factory=list, max_length=100)


class TestSettings(TestCreateRequest, StrictModel):
    id: int | None = Field(default=None, gt=0)
    generated_by_nn: bool = False
    status: Literal['draft', 'published'] = 'draft'
    questions: list[QuestionDraft] = Field(default_factory=list, max_length=500)


class HomeworkDraft(HomeworkCreateRequest, StrictModel):
    id: int | None = Field(default=None, gt=0)


class MaterialDraft(MaterialCreateRequest, StrictModel):
    title: str = Field(min_length=1, max_length=255)
    id: int | None = Field(default=None, gt=0)
    file_ids: list[int] = Field(default_factory=list, max_length=100)
    homework: list[HomeworkDraft] = Field(default_factory=list, max_length=100)
    tests: list[TestSettings] = Field(default_factory=list, max_length=100)


class ModuleDraft(ModuleCreateRequest, StrictModel):
    title: str = Field(min_length=1, max_length=255)
    id: int | None = Field(default=None, gt=0)
    materials: list[MaterialDraft] = Field(default_factory=list, max_length=500)


class CourseSnapshot(StrictModel):
    schema_version: Literal[1] = 1
    title: str = Field(min_length=1, max_length=255)
    description: str | None = None
    img_url: str | None = Field(default=None, max_length=500)
    modules: list[ModuleDraft] = Field(default_factory=list, max_length=100)
    theme: CourseThemeUpdate | None = None

    @model_validator(mode='after')
    def unique_items(self):
        for items in [self.modules, *[module.materials for module in self.modules]]:
            ids = [item.id for item in items if item.id is not None]
            positions = [item.position for item in items]
            if len(set(ids)) != len(ids) or len(set(positions)) != len(positions):
                raise ValueError('IDs and positions must be unique within their parent')
        for module in self.modules:
            for material in module.materials:
                for items in (material.tests, material.homework):
                    ids = [item.id for item in items if item.id]
                    if len(set(ids)) != len(ids):
                        raise ValueError('Assessment IDs must be unique within a material')
        ids = [material.id for module in self.modules for material in module.materials if material.id]
        if len(set(ids)) != len(ids):
            raise ValueError('Material IDs must be unique across the course')
        return self


class DraftSave(StrictModel):
    expected_revision: int = Field(ge=1)
    content: CourseSnapshot


class VersionAction(StrictModel):
    expected_revision: int = Field(ge=1)
    message: str = Field(default='', max_length=500)


class DraftResponse(StrictModel):
    course_id: int
    revision: int
    content: CourseSnapshot


class VersionResponse(StrictModel):
    id: int
    course_id: int
    number: int
    message: str
    restored_from: int | None
    published_by: int | None
    created_at: datetime



class DraftGenerate(GenerateTestRequest):
    expected_revision: int = Field(ge=1)
    module_position: int = Field(ge=1)
    material_position: int = Field(ge=1)


class RevisionRequest(StrictModel):
    expected_revision: int = Field(ge=1, strict=True)
