from datetime import datetime
from typing import Literal
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from schemas.files.storage import StorageQuotaResponse


class SubscriptionUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: int = Field(ge=1, strict=True)
    plan: Literal['Default', 'Plus', 'Pro']
    status: Literal['active', 'suspended'] = 'active'
    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None

    @model_validator(mode='after')
    def check_period(self):
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValueError('ends_at must be later than starts_at')
        return self


class FeaturesResponse(BaseModel):
    lecture_summaries: bool
    theme_versions: bool


class SubscriptionResponse(BaseModel):
    tenant_id: int
    revision: int
    plan: str
    effective_plan: str
    status: Literal['active', 'suspended', 'scheduled', 'expired']
    starts_at: datetime
    ends_at: datetime | None
    updated_at: datetime
    updated_by: int | None
    features: FeaturesResponse
    storage: StorageQuotaResponse
