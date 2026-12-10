from pydantic import BaseModel


class StorageQuotaResponse(BaseModel):
    limit_bytes: int
    used_bytes: int
    reserved_bytes: int
    available_bytes: int
    over_quota: bool
