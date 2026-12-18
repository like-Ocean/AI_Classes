from typing import Literal
from pydantic import BaseModel, Field, field_validator
from helpers.tenants.domain_helper import hostname


class DomainInput(BaseModel):
    hostname: str
    normalize = field_validator('hostname')(hostname)


class TenantInput(DomainInput):
    name: str = Field(min_length=1, max_length=160, pattern=r"\S")


class PlanInput(BaseModel):
    plan: Literal['Default', 'Plus', 'Pro']


class MemberInput(BaseModel):
    role: Literal['student', 'teacher']


class TenantResponse(PlanInput):
    id: int
    name: str


class TenantFeatures(BaseModel):
    lecture_summaries: bool
    theme_versions: bool = False


class OrganizationResponse(TenantResponse):
    features: TenantFeatures


class MembershipResponse(MemberInput):
    tenant_id: int
    user_id: int
