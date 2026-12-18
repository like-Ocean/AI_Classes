from sqlalchemy import event, or_, select
from sqlalchemy.orm import Session, with_loader_criteria
from models import Course, CourseEditor, Material, Module, HomeworkAssignment
from models import Test as DBTest


@event.listens_for(Session, 'do_orm_execute')
def published_content(state):
    if 'tenant_id' not in state.session.info or not state.is_select or state.session.info.get('release_read_all'):
        return
    actor = state.session.info.get('actor_id', 0)
    if state.session.info.get('platform_admin'):
        visible = True
    elif state.session.info.get('course_staff'):
        visible = or_(~Course.versioned, Course.published_number.is_not(None), Course.creator_id == actor,
                    Course.id.in_(select(CourseEditor.course_id).where(CourseEditor.user_id == actor)))
    else:
        visible = or_(~Course.versioned, Course.published_number.is_not(None))
    state.statement = state.statement.options(with_loader_criteria(Course, visible, include_aliases=True))
    if not state.session.info.get('academic_history'):
        state.statement = state.statement.options(
            with_loader_criteria(Module, Module.active.is_(True), include_aliases=True),
            with_loader_criteria(Material, Material.active.is_(True), include_aliases=True),
        )
        if not state.is_relationship_load and not state.is_column_load:
            entities = [item.get('entity') for item in getattr(state.statement, 'column_descriptions', [])]
            for model in (DBTest, HomeworkAssignment):
                if model in entities:
                    state.statement = state.statement.where(model.active.is_(True))



async def require_editable(course_id, db):
    from fastapi import HTTPException
    course = await db.get(Course, course_id)
    if course is not None and course.versioned:
        raise HTTPException(409, 'Edit the course draft and request publication')
