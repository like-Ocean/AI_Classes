from typing import Optional
from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from core.database import get_db
from core.dependencies import get_current_user
from models import User
from models.common import PostAudience
from schemas.users.auth import MessageResponse
from schemas.posts.posts import (
    PostCreateRequest, PostUpdateRequest,
    PostResponse, PaginatedPostsResponse,
)
from service import posts_service


posts_router = APIRouter(prefix="/posts", tags=["Posts"])


@posts_router.get("/", response_model=PaginatedPostsResponse, summary="List posts feed")
async def list_posts(
    page: int = Query(1, ge=1, description="Номер страницы"),
    page_size: int = Query(20, ge=1, le=100, description="Размер страницы"),
    audience: Optional[PostAudience] = Query(None, description="Фильтр по аудитории"),
    course_id: Optional[int] = Query(None, description="Фильтр по курсу"),
    q: Optional[str] = Query(None, description="Поиск по заголовку и тексту"),
    sort_by: str = Query("created_at", description="created_at | updated_at | published_at | title"),
    order: str = Query("desc", description="asc | desc"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await posts_service.list_posts(
        current_user, db,
        audience=audience, course_id=course_id,
        page=page, page_size=page_size,
        q=q, sort_by=sort_by, order=order,
    )


@posts_router.post(
    "/", response_model=PostResponse,
    status_code=status.HTTP_201_CREATED, summary="Create post"
)
async def create_post(
    data: PostCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await posts_service.create_post(current_user, data, db)


@posts_router.get("/{post_id}", response_model=PostResponse, summary="Get post")
async def get_post(
    post_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await posts_service.get_post(current_user, post_id, db)


@posts_router.patch("/{post_id}", response_model=PostResponse, summary="Update post")
async def update_post(
    post_id: int,
    data: PostUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await posts_service.update_post(current_user, post_id, data, db)


@posts_router.delete("/{post_id}", response_model=MessageResponse, summary="Delete post")
async def delete_post(
    post_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await posts_service.delete_post(current_user, post_id, db)
