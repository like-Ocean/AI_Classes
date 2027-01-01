from math import ceil
from typing import Optional
from fastapi import HTTPException, status
from sqlalchemy import select, func, or_, asc, desc
from sqlalchemy.ext.asyncio import AsyncSession
from core.time_utils import utcnow
from helpers.notifications.posts import enqueue_post
from helpers.posts.posts_helper import (
    get_role_name, is_course_staff, accessible_post_filter,
    escape_like, to_response, get_author, load_post_for_manage,
)
from models import User, Course, Post
from models.common import PostAudience, RoleType
from schemas.posts.posts import (
    PostCreateRequest, PostUpdateRequest,
    PostResponse, PaginatedPostsResponse,
)


SORT_COLUMNS = {
    "created_at": Post.created_at,
    "updated_at": Post.updated_at,
    "published_at": Post.published_at,
    "title": Post.title,
}


async def create_post(user: User, data: PostCreateRequest, db: AsyncSession) -> PostResponse:
    role = await get_role_name(user, db)
    if role not in (RoleType.admin, RoleType.teacher):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only teachers or admins can create posts",
        )

    if data.audience == PostAudience.course:
        course = await db.get(Course, data.course_id)
        if course is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found")
        if role == RoleType.teacher and not await is_course_staff(user, course.id, db):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not allowed to post in this course",
            )
    elif role != RoleType.admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only admins can create global posts",
        )

    post = Post(
        title=data.title.strip(),
        body=data.body.strip(),
        audience_type=data.audience,
        course_id=data.course_id,
        author_id=user.id,
    )
    db.add(post)
    await db.flush()
    await enqueue_post(db, post)
    await db.commit()
    await db.refresh(post)

    return to_response(post, user)


async def list_posts(
    user: User, db: AsyncSession,
    audience: Optional[PostAudience] = None,
    course_id: Optional[int] = None,
    page: int = 1, page_size: int = 20,
    q: Optional[str] = None,
    sort_by: str = "created_at",
    order: str = "desc",
) -> PaginatedPostsResponse:
    sort_column = SORT_COLUMNS.get(sort_by)
    if sort_column is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"sort_by must be one of: {', '.join(SORT_COLUMNS)}",
        )
    if order not in ("asc", "desc"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="order must be one of: asc, desc",
        )
    direction = asc if order == "asc" else desc

    conditions = []
    access_filter = await accessible_post_filter(user, db)
    if access_filter is not None:
        conditions.append(access_filter)
    if audience is not None:
        conditions.append(Post.audience_type == audience)
    if course_id is not None:
        conditions.append(Post.course_id == course_id)
    if q is not None and q.strip():
        pattern = f"%{escape_like(q.strip())}%"
        conditions.append(
            or_(
                Post.title.ilike(pattern, escape="\\"),
                Post.body.ilike(pattern, escape="\\"),
            )
        )

    total_result = await db.execute(select(func.count(Post.id)).where(*conditions))
    total = total_result.scalar() or 0
    total_pages = ceil(total / page_size) if total > 0 else 0
    offset = (page - 1) * page_size

    rows_result = await db.execute(
        select(Post, User)
        .outerjoin(User, User.id == Post.author_id)
        .where(*conditions)
        .order_by(direction(sort_column), Post.id.desc())
        .offset(offset)
        .limit(page_size)
    )

    return PaginatedPostsResponse(
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
        posts=[to_response(post, author) for post, author in rows_result.all()],
    )


async def get_post(user: User, post_id: int, db: AsyncSession) -> PostResponse:
    conditions = [Post.id == post_id]
    access_filter = await accessible_post_filter(user, db)
    if access_filter is not None:
        conditions.append(access_filter)

    result = await db.execute(
        select(Post, User)
        .outerjoin(User, User.id == Post.author_id)
        .where(*conditions)
    )
    row = result.first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")

    return to_response(row[0], row[1])


async def update_post(
    user: User, post_id: int, data: PostUpdateRequest, db: AsyncSession
) -> PostResponse:
    post = await load_post_for_manage(user, post_id, db)

    if data.title is not None:
        stripped = data.title.strip()
        if not stripped:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Title cannot be empty after stripping whitespace")
        post.title = stripped
    if data.body is not None:
        stripped = data.body.strip()
        if not stripped:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Body cannot be empty after stripping whitespace")
        post.body = stripped
    post.updated_at = utcnow()

    await db.commit()
    await db.refresh(post)

    return to_response(post, await get_author(post, db))


async def delete_post(user: User, post_id: int, db: AsyncSession) -> dict:
    post = await load_post_for_manage(user, post_id, db)

    await db.delete(post)
    await db.commit()

    return {"message": "Post deleted successfully"}
