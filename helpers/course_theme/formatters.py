from models import CourseTheme
from schemas.courses.course_theme import CoursePalette, CourseThemeResponse
from .course_theme_helper import text_color


def theme_response(course_id: int, theme: CourseTheme | None) -> CourseThemeResponse:
    palette = CoursePalette.model_validate(theme.palette) if theme else CoursePalette()
    logo_id = theme.logo_file_id if theme else None
    return CourseThemeResponse(
        course_id=course_id, palette=palette,
        schema_version=theme.schema_version if theme else 1,
        text_colors={name: text_color(color) for name, color in palette.model_dump().items()},
        logo_file_id=logo_id,
        logo_url=f"/api/courses/{course_id}/theme/logo" if logo_id is not None else None,
        updated_by=theme.updated_by if theme else None,
        updated_at=theme.updated_at if theme else None,
        is_default=theme is None,
    )
