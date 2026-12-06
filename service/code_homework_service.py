import httpx
from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, select

from core.config import settings
from helpers.teacher.homework_helper import get_assignment_with_context_for_student
from models import CourseEnrollment, HomeworkAssignment, HomeworkSubmission, User
from models.Enums import HomeworkReviewResult, HomeworkSubmissionStatus
from schemas.code_homework import CaseResult, CodeHomework, Execution, Runtime


def runner_client() -> httpx.AsyncClient:
    if not settings.CODE_RUNNER_URL:
        raise HTTPException(503, "Среда выполнения не настроена.")
    return httpx.AsyncClient(
        base_url=settings.CODE_RUNNER_URL, trust_env=False, timeout=8
    )


async def request(client, method, path, schema, **kwargs):
    try:
        response = await client.request(method, path, **kwargs)
        if response.status_code == 429:
            raise HTTPException(429, "Среда выполнения занята. Попробуйте ещё раз.")
        if response.status_code == 422:
            raise HTTPException(422, "Выбранная версия или профиль недоступны.")
        response.raise_for_status()
        return TypeAdapter(schema).validate_json(response.content)
    except (httpx.HTTPError, ValidationError, ValueError) as exc:
        raise HTTPException(503, "Среда выполнения недоступна.") from exc


async def runtimes() -> list[Runtime]:
    async with runner_client() as client:
        return await request(client, "GET", "/runtimes", list[Runtime])


def normalized(stdout: str) -> str:
    return stdout.replace("\r\n", "\n").removesuffix("\n")


async def saved_results(
    db: AsyncSession, assignment_id: int, student_id: int, source: str
):
    row = (
        await db.execute(
            select(
                HomeworkSubmission.text_answer,
                HomeworkSubmission.code_results,
                HomeworkSubmission.review_result,
            ).where(
                HomeworkSubmission.assignment_id == assignment_id,
                HomeworkSubmission.student_id == student_id,
            )
        )
    ).one_or_none()
    if row is None or row.review_result == HomeworkReviewResult.no_credit.value:
        return None
    if row.text_answer == source and row.code_results:
        return TypeAdapter(list[CaseResult]).validate_python(row.code_results)
    raise HTTPException(409, "Другое решение уже отправлено.")


async def grade_examples(
    client: httpx.AsyncClient, config: CodeHomework, source: str, submit: bool
) -> list[CaseResult]:
    results = []
    for hidden, examples in [
        (False, config.public),
        (True, config.hidden if submit else []),
    ]:
        for example in examples:
            output = await request(
                client,
                "POST",
                "/execute",
                Execution,
                json={
                    **config.runtime.model_dump(),
                    "source": source,
                    "stdin": example.stdin,
                },
            )
            verdict = output.status
            if verdict == "ok":
                verdict = (
                    "passed"
                    if normalized(output.stdout) == normalized(example.stdout)
                    else "wrong_answer"
                )
            results.append(
                CaseResult(
                    hidden=hidden,
                    status=verdict,
                    stdout=None if hidden else output.stdout[:4096],
                    diagnostic=None if hidden else output.stderr[:4096],
                )
            )
    return results


async def save_solution(
    db: AsyncSession,
    course_id: int,
    module_id: int,
    material_id: int,
    assignment_id: int,
    student_id: int,
    source: str,
    results: list[CaseResult],
) -> list[CaseResult]:
    # Enrollment or the assignment may have been removed during execution.
    permission = await db.scalar(
        select(HomeworkAssignment.id)
        .join(
            CourseEnrollment, CourseEnrollment.course_id == HomeworkAssignment.course_id
        )
        .where(
            HomeworkAssignment.id == assignment_id,
            HomeworkAssignment.course_id == course_id,
            HomeworkAssignment.module_id == module_id,
            HomeworkAssignment.material_id == material_id,
            CourseEnrollment.user_id == student_id,
        )
        .with_for_update(read=True)
    )
    if permission is None:
        raise HTTPException(403, "Задание больше недоступно.")

    # Preserve the existing review workflow. A repeated/concurrent POST cannot
    # overwrite an attempt which is already waiting for review or accepted.
    pending = HomeworkSubmissionStatus.pending_review.value
    statement = insert(HomeworkSubmission).values(
        assignment_id=assignment_id,
        student_id=student_id,
        text_answer=source,
        status=pending,
        code_results=[r.model_dump(exclude_none=True) for r in results],
    )
    updated_id = await db.scalar(
        statement.on_conflict_do_update(
            index_elements=["assignment_id", "student_id"],
            where=HomeworkSubmission.review_result
            == HomeworkReviewResult.no_credit.value,
            set_={
                "text_answer": source,
                "code_results": statement.excluded.code_results,
                "status": pending,
                "review_result": None,
                "review_comment": None,
                "reviewed_by": None,
                "reviewed_at": None,
                "updated_at": func.now(),
                "submitted_at": func.now(),
            },
        ).returning(HomeworkSubmission.id)
    )
    if updated_id is None:
        previous = await saved_results(db, assignment_id, student_id, source)
        if previous is not None:
            return previous
        raise HTTPException(409, "Статус решения изменился. Повторите отправку.")
    await db.commit()
    return results


async def check_solution(
    course_id: int,
    module_id: int,
    material_id: int,
    assignment_id: int,
    source: str,
    submit: bool,
    user: User,
    db: AsyncSession,
) -> list[CaseResult]:
    assignment = await get_assignment_with_context_for_student(
        course_id, module_id, material_id, assignment_id, user, db
    )
    if not assignment.code_config:
        raise HTTPException(400, "Для этого задания не предусмотрена проверка кода.")
    config = CodeHomework.model_validate(assignment.code_config)
    # Release the database connection while the runner handles the examples.
    student_id = user.id
    async with runner_client() as client:
        if submit:
            previous = await saved_results(db, assignment_id, student_id, source)
            if previous is not None:
                return previous
        await db.commit()
        results = await grade_examples(client, config, source, submit)
    if submit:
        return await save_solution(
            db,
            course_id,
            module_id,
            material_id,
            assignment_id,
            student_id,
            source,
            results,
        )
    return results
