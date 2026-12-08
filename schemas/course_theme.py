from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from helpers.course_theme.course_theme_helper import contrast_ratio


class CoursePalette(BaseModel):
    model_config = ConfigDict(extra="forbid")
    primary: str = Field(default="#1D4ED8", pattern=r"^#[0-9a-fA-F]{6}$")
    background: str = Field(default="#FFFFFF", pattern=r"^#[0-9a-fA-F]{6}$")
    accent: str = Field(default="#7E22CE", pattern=r"^#[0-9a-fA-F]{6}$")

    @field_validator("primary", "background", "accent")
    @classmethod
    def normalize(cls, value):
        return value.upper()

    @model_validator(mode="after")
    def validate_contrast(self):
        for name in ("primary", "accent"):
            if contrast_ratio(getattr(self, name), self.background) < 4.5:
                raise ValueError(f"{name}/background contrast must be at least 4.5:1")
        return self


class CourseThemeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    palette: CoursePalette
    logo_file_id: int | None = Field(default=None, gt=0)

    @field_validator("schema_version", mode="before")
    @classmethod
    def require_integer_version(cls, value):
        if type(value) is not int:
            raise ValueError("schema_version must be an integer")
        return value


class CourseThemeResponse(BaseModel):
    course_id: int
    schema_version: Literal[1] = 1
    palette: CoursePalette
    # Text on each of the three palette surfaces, selected for best contrast.
    text_colors: dict[str, str]
    logo_file_id: int | None = None
    logo_url: str | None = None
    updated_by: int | None = None
    updated_at: datetime | None = None
    is_default: bool
