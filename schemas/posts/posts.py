from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, Field, model_validator
from models.common import PostAudience
from schemas.common.base import ORMModel, PaginationMeta


class PostCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=255, pattern=r"\S")
    body: str = Field(..., min_length=1, max_length=20000, pattern=r"\S")
    audience: PostAudience
    course_id: Optional[int] = None

    @model_validator(mode="after")
    def validate_audience_target(self):
        if self.audience == PostAudience.course and self.course_id is None:
            raise ValueError("course_id is required for course posts")
        if self.audience == PostAudience.global_ and self.course_id is not None:
            raise ValueError("course_id must not be set for global posts")
        return self


class PostUpdateRequest(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=255, pattern=r"\S")
    body: Optional[str] = Field(None, min_length=1, max_length=20000, pattern=r"\S")

    @model_validator(mode="after")
    def validate_not_empty(self):
        if self.title is None and self.body is None:
            raise ValueError("At least one of title or body must be provided")
        return self


class PostResponse(ORMModel):
    id: int
    title: str
    body: str
    audience: PostAudience
    course_id: Optional[int] = None
    author_id: Optional[int] = None
    author_name: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    published_at: datetime


class PaginatedPostsResponse(PaginationMeta):
    posts: List[PostResponse]
