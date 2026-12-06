from typing import Annotated
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from core.database import get_db
from core.security import decode_token
from models import User, Role
from models.Enums import RoleType

security = HTTPBearer()


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: AsyncSession = Depends(get_db),
) -> User:
    token = credentials.credentials
    payload = decode_token(token)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if payload.get("type") != "access":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token type",
        )

    user_id: int = payload.get("sub")
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials",
        )
    try:
        user_id: int = int(user_id)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials",
        )

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
        )

    return user


async def _ensure_user_has_role(
    current_user: User,
    allowed_roles: list[RoleType],
    db: AsyncSession,
    error_detail: str,
):
    result = await db.execute(select(Role).where(Role.id == current_user.role_id))
    role = result.scalar_one_or_none()

    if not role or role.name not in allowed_roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=error_detail,
        )


async def get_current_teacher(
    current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> User:
    await _ensure_user_has_role(
        current_user=current_user,
        allowed_roles=[RoleType.teacher, RoleType.admin],
        db=db,
        error_detail="Access denied. Teacher or admin role required.",
    )

    return current_user


async def get_current_admin(
    current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> User:
    await _ensure_user_has_role(
        current_user=current_user,
        allowed_roles=[RoleType.admin],
        db=db,
        error_detail="Access denied. Admin role required.",
    )

    return current_user


async def get_current_student(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    await _ensure_user_has_role(
        current_user, [RoleType.student], db, "Требуется роль ученика"
    )
    return current_user
