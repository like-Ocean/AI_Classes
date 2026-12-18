import atexit
import hashlib
import os
import shutil
import tempfile
from pathlib import Path
from typing import AsyncIterator, Awaitable, Callable, Optional

_UPLOAD_ROOT = tempfile.mkdtemp(prefix="ai_classes_uploads_")
atexit.register(shutil.rmtree, _UPLOAD_ROOT, ignore_errors=True)
os.environ["UPLOAD_DIR"] = _UPLOAD_ROOT
os.environ["TIMEWEB_API_KEY"] = ""

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from core.config import settings
from core.database import Base, get_db
from core.init_db import init_roles
from core.security import get_password_hash
from main import app
from models import Course, File, Role, User
from models import Test as DBTest
from models.common import RoleType
from tests.helpers import DEFAULT_PASSWORD, CourseSetup, UserInfo


def _default_test_database_url() -> URL:
    return URL.create(
        "postgresql+asyncpg",
        username=settings.DB_USER,
        password=settings.DB_PASSWORD,
        host=settings.DB_HOST,
        port=settings.DB_PORT,
        database=f"{settings.DB_NAME}_test",
    )


def _resolve_test_database_url() -> URL:
    raw = os.environ.get("TEST_DATABASE_URL")
    if not raw:
        return _default_test_database_url()
    if raw.startswith("postgresql://"):
        raw = raw.replace("postgresql://", "postgresql+asyncpg://", 1)
    return make_url(raw)


TEST_DATABASE_URL = _resolve_test_database_url()


@pytest_asyncio.fixture(scope="session")
async def engine() -> AsyncIterator[AsyncEngine]:
    database = TEST_DATABASE_URL.database or ""
    if not database.endswith("_test"):
        pytest.exit(
            f"Refusing to run tests against database '{database}': its name must end with '_test' "
            "because every table is truncated before each test.",
            returncode=2,
        )

    test_engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    async with test_engine.connect() as conn:
        users_table = await conn.scalar(text("SELECT to_regclass('public.users')"))
    if users_table is None:
        await test_engine.dispose()
        pytest.exit(
            f"Schema is missing in test database '{database}'. Apply migrations first: "
            f"DB_NAME={database} alembic upgrade head",
            returncode=2,
        )

    yield test_engine
    await test_engine.dispose()


@pytest.fixture(scope="session")
def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        autocommit=False,
    )


@pytest_asyncio.fixture(autouse=True)
async def clean_database(engine: AsyncEngine, session_factory: async_sessionmaker[AsyncSession]) -> None:
    preparer = engine.sync_engine.dialect.identifier_preparer
    tables = ", ".join(preparer.quote(table.name) for table in Base.metadata.sorted_tables)
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE"))
        await conn.execute(text("INSERT INTO plans(name,lecture_summaries,theme_versions,storage_limit_bytes) VALUES             ('Default',false,false,5368709120),('Plus',true,true,21474836480),('Pro',true,true,53687091200)"))
        await conn.execute(text("INSERT INTO tenants(name,plan) VALUES ('Лотос','Pro')"))
        await conn.execute(text("INSERT INTO domains VALUES ('testserver',1),('localhost',1),('127.0.0.1',1)"))
    async with session_factory() as session:
        await init_roles(session)


@pytest.fixture(autouse=True)
def upload_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "uploads"
    directory.mkdir()
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(directory))
    monkeypatch.setattr(settings, "PROCESSED_DIR", str(tmp_path / "processed"))
    monkeypatch.setattr(settings, "UPLOAD_STAGING_DIR", str(tmp_path / "upload-staging"))
    monkeypatch.setattr(settings, "UPLOAD_MIN_FREE_BYTES", 0)
    monkeypatch.setattr(settings, "TRANSCRIPTION_MODEL_DIR", str(tmp_path / "models"))
    monkeypatch.setattr(settings, "PRESENTATION_WORK_DIR", str(tmp_path / "work"))
    monkeypatch.setattr(settings, "TRANSCRIPTION_WORK_DIR", str(tmp_path / "work"))
    monkeypatch.setattr(settings, "PRESENTATION_MIN_FREE_BYTES", 0)
    return directory


@pytest_asyncio.fixture
async def db_session(session_factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session


@pytest_asyncio.fixture
async def client(session_factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncClient]:
    async def override_get_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    http_client = AsyncClient(transport=transport, base_url="http://testserver")
    try:
        yield http_client
    finally:
        await http_client.aclose()
        app.dependency_overrides.pop(get_db, None)


CreateUser = Callable[..., Awaitable[UserInfo]]


@pytest.fixture
def create_user(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> CreateUser:
    counter = {"n": 0}

    async def _create_user(
        role: str = "student",
        *,
        email: Optional[str] = None,
        password: str = DEFAULT_PASSWORD,
        first_name: str = "Test",
        last_name: Optional[str] = None,
    ) -> UserInfo:
        counter["n"] += 1
        email = email or f"{role}{counter['n']}@example.com"
        async with session_factory() as session:
            role_id = await session.scalar(select(Role.id).where(Role.name == RoleType(role)))
            user = User(
                email=email,
                password_hash=get_password_hash(password),
                first_name=first_name,
                last_name=last_name or role.capitalize(),
                role_id=role_id,
            )
            session.add(user)
            await session.commit()
            user_id = user.id

        response = await client.post(
            "/api/auth/login", json={"email": email, "password": password}
        )
        assert response.status_code == 200, response.text
        tokens = response.json()
        return UserInfo(
            id=user_id,
            email=email,
            password=password,
            role=role,
            access_token=tokens["access_token"],
            refresh_token=tokens["refresh_token"],
        )

    return _create_user


_DEFAULT_TEXT = "Python is a high-level programming language. Variables store values."

CreateCourse = Callable[..., Awaitable[CourseSetup]]


@pytest.fixture
def create_course_with_material(client: AsyncClient, session_factory) -> CreateCourse:
    async def _create(
        teacher: UserInfo,
        *,
        title: str = "Python course",
        material_type: str = "text",
        material_title: str = "Lesson 1",
        text_content: Optional[str] = _DEFAULT_TEXT,
        transcript: Optional[str] = None,
    ) -> CourseSetup:
        # Seed the legacy unversioned state for existing CRUD tests. The version
        # workflow tests exercise both public creation endpoints independently.
        async with session_factory() as db:
            course = Course(title=title, description="Test course", creator_id=teacher.id)
            db.add(course)
            await db.commit()
            course_id = course.id

        module = await client.post(
            f"/api/teacher/courses/{course_id}/modules",
            json={"title": "Module 1", "position": 1},
            headers=teacher.headers,
        )
        assert module.status_code == 201, module.text
        module_id = module.json()["id"]

        material = await client.post(
            f"/api/teacher/courses/{course_id}/modules/{module_id}/materials",
            json={
                "type": material_type,
                "title": material_title,
                "text_content": text_content,
                "transcript": transcript,
                "position": 1,
            },
            headers=teacher.headers,
        )
        assert material.status_code == 201, material.text

        return CourseSetup(
            teacher=teacher,
            course_id=course_id,
            module_id=module_id,
            material_id=material.json()["id"],
        )

    return _create


EnrollStudent = Callable[..., Awaitable[int]]


@pytest.fixture
def enroll_student(client: AsyncClient) -> EnrollStudent:
    async def _enroll(student: UserInfo, teacher: UserInfo, course_id: int) -> int:
        applied = await client.post(
            f"/api/students/courses/{course_id}/apply", headers=student.headers
        )
        assert applied.status_code == 201, applied.text
        application_id = applied.json()["id"]

        approved = await client.post(
            f"/api/teacher/applications/{application_id}/approve",
            headers=teacher.headers,
        )
        assert approved.status_code == 200, approved.text
        return application_id

    return _enroll


CreateTestRecord = Callable[..., Awaitable[int]]


@pytest.fixture
def create_test_record(session_factory: async_sessionmaker[AsyncSession]) -> CreateTestRecord:
    async def _create(course: CourseSetup, *, title: str = "Test") -> int:
        async with session_factory() as session:
            test = DBTest(
                title=title,
                num_questions=3,
                pass_threshold=70,
                status="published",
                created_by=course.teacher.id,
                module_id=course.module_id,
                material_id=course.material_id,
            )
            session.add(test)
            await session.commit()
            return test.id

    return _create


MakeFile = Callable[..., Awaitable[File]]


@pytest.fixture
def make_file(
    db_session: AsyncSession, upload_dir: Path
) -> MakeFile:
    counter = {"n": 0}

    async def _make(content: bytes = b"file-content", *, write_on_disk: bool = True) -> File:
        counter["n"] += 1
        filename = f"stored_{counter['n']}.txt"
        path = upload_dir / filename
        if write_on_disk:
            path.write_bytes(content)
        record = File(
            filename=filename,
            original_filename=f"original_{counter['n']}.txt",
            file_path=str(path),
            file_url=f"/uploads/{filename}",
            file_size=len(content),
            mime_type="text/plain",
            file_hash=hashlib.sha256(content).hexdigest(),
        )
        db_session.add(record)
        await db_session.commit()
        return record

    return _make
