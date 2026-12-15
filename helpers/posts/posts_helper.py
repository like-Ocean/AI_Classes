from typing import Optional
from fastapi import HTTPException, status
from sqlalchemy import select, or_
from sqlalchemy.ext.asyncio import AsyncSession
from models import User, Role, Course, CourseEditor, CourseEnrollment, Post
from models.common import PostAudience, RoleType
from schemas.posts.posts import PostResponse


async def get_role_name(user: User, db: AsyncSession) -> Optional[RoleType]:
    result = await db.execute(select(Role.name).where(Role.id == user.active_role_id))
    return result.scalar_one_or_none()


async def is_course_staff(user: User, course_id: Optional[int], db: AsyncSession) -> bool:
    if course_id is None:
        return False

    is_creator = await db.scalar(
        select(Course.id).where(Course.id == course_id, Course.creator_id == user.id)
    )
    if is_creator is not None:
        return True

    is_editor = await db.scalar(
        select(CourseEditor.id)
        .where(CourseEditor.course_id == course_id, CourseEditor.user_id == user.id)
        .limit(1)
    )
    return is_editor is not None


async def accessible_post_filter(user: User, db: AsyncSession):
    role = await get_role_name(user, db)
    if role == RoleType.admin:
        return None

    if role == RoleType.teacher:
        created_courses = select(Course.id).where(Course.creator_id == user.id)
        edited_courses = select(CourseEditor.course_id).where(CourseEditor.user_id == user.id)
        staff_courses = created_courses.union(edited_courses).subquery()

        return or_(
            Post.audience_type == PostAudience.global_,
            Post.course_id.in_(select(staff_courses)),
        )

    enrolled_courses = select(CourseEnrollment.course_id).where(CourseEnrollment.user_id == user.id)
    return or_(
        Post.audience_type == PostAudience.global_,
        Post.course_id.in_(enrolled_courses),
    )


def author_name(author: Optional[User]) -> Optional[str]:
    if author is None:
        return None
    full_name = " ".join(p for p in (author.first_name, author.last_name) if p)
    return full_name or author.email


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def to_response(post: Post, author: Optional[User]) -> PostResponse:
    return PostResponse(
        id=post.id,
        title=post.title,
        body=post.body,
        audience=post.audience_type,
        course_id=post.course_id,
        author_id=post.author_id,
        author_name=author_name(author),
        created_at=post.created_at,
        updated_at=post.updated_at,
        published_at=post.published_at,
    )


async def get_author(post: Post, db: AsyncSession) -> Optional[User]:
    if post.author_id is None:
        return None
    return await db.get(User, post.author_id)


async def load_post_for_manage(user: User, post_id: int, db: AsyncSession) -> Post:
    result = await db.execute(select(Post).where(Post.id == post_id))
    post = result.scalar_one_or_none()
    if post is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")

    role = await get_role_name(user, db)
    if role == RoleType.admin:
        return post
    if (
        role == RoleType.teacher
        and post.audience_type == PostAudience.course
        and await is_course_staff(user, post.course_id, db)
    ):
        return post

    access_filter = await accessible_post_filter(user, db)
    if access_filter is not None:
        visible = await db.execute(select(Post.id).where(Post.id == post_id, access_filter))
        if visible.scalar_one_or_none() is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Not enough permissions to manage this post",
    )
