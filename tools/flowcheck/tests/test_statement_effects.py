"""SQL effects follow the executed statement, including shared query parts."""

import pytest
from flowcheck.project import Project
from flowcheck.system import System
from support import build_module, write_sources

HEADER = """from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.orm.query_models import Project, User
"""


def query_project(root, source):
    build_module(root, "app/features/surveys/query_examples.py", (source, "from app.models.orm.base import CoreBase"))
    write_sources(
        root,
        {
            "app/features/surveys/query_examples.py": source,
            "app/features/surveys/columns.py": (
                "from sqlalchemy import delete\nfrom app.models.orm.query_models import User\n"
                "COLUMNS = (User.id,)\nWRITE = delete(User)\ndef build():\n    return COLUMNS\n"
                "def build_write():\n    return WRITE\n"
            ),
            "app/models/orm/query_models.py": """from sqlalchemy.orm import Mapped, mapped_column
from app.models.orm.base import CoreBase
class Project(CoreBase):
    __tablename__ = 'projects'
    id: Mapped[int] = mapped_column(primary_key=True)
class User(CoreBase):
    __tablename__ = 'users'
    id: Mapped[int] = mapped_column(primary_key=True)
""",
        },
    )
    return Project(root)


@pytest.mark.parametrize(
    "definition, expression",
    [
        ("COLUMNS = (User.id,)", "COLUMNS"),
        ("COLUMNS: tuple = (User.id,)", "COLUMNS"),
        ("from app.features.surveys.columns import COLUMNS as shared", "shared"),
        ("from app.features.surveys import columns", "columns.COLUMNS"),
        ("from app.features.surveys.columns import build", "build()"),
        ("from app.features.surveys import columns", "columns.build()"),
    ],
)
def test_shared_columns_keep_the_same_read_effects(tmp_path, definition, expression):
    source = HEADER + definition + f"\nasync def load(session: AsyncSession):\n    return await session.execute(select(Project.id, *{expression}))\n"
    project = query_project(tmp_path, source)
    try:
        operation = next(item for item in project.facts.operations.of("app.features.surveys.query_examples.load") if item.resource == "database")
        reads, writes = System(project).statement_tables(operation)
        assert operation.kind == "read"
        assert {table.name for table in reads} == {"projects", "users"}
        assert not writes
    finally:
        project.close()


def test_an_unused_write_in_a_builder_is_not_part_of_the_executed_select(tmp_path):
    source = (
        HEADER
        + """
def build():
    unused = delete(User)
    def unused_builder():
        return delete(User)
    return select(Project.id)

async def load(session: AsyncSession):
    return await session.execute(build())
"""
    )
    project = query_project(tmp_path, source)
    try:
        operation = next(item for item in project.facts.operations.of("app.features.surveys.query_examples.load") if item.resource == "database")
        reads, writes = System(project).statement_tables(operation)
        assert operation.kind == "read"
        assert {table.name for table in reads} == {"projects"}
        assert not writes
    finally:
        project.close()


@pytest.mark.parametrize(
    "definition, expression",
    [
        ("STATEMENT: object = delete(User)", "STATEMENT"),
        ("from app.features.surveys.columns import WRITE", "WRITE"),
        ("from app.features.surveys import columns", "columns.build_write()"),
    ],
)
def test_shared_write_statements_keep_their_write_effects(tmp_path, definition, expression):
    source = HEADER + definition + f"\nasync def load(session: AsyncSession):\n    return await session.execute({expression})\n"
    project = query_project(tmp_path, source)
    try:
        operation = next(item for item in project.facts.operations.of("app.features.surveys.query_examples.load") if item.resource == "database")
        reads, writes = System(project).statement_tables(operation)
        assert operation.kind == "write"
        assert not reads
        assert {table.name for table in writes} == {"users"}
    finally:
        project.close()


@pytest.mark.parametrize(
    "statement, expected_reads, expected_writes",
    [
        ("SELECT p.id FROM projects p JOIN users u ON p.id = u.id", {"projects", "users"}, set()),
        ("WITH src AS (SELECT id FROM users) INSERT INTO projects (id) SELECT id FROM src RETURNING id", {"users"}, {"projects"}),
        ("UPDATE projects SET name = $1 FROM users WHERE projects.id = users.id RETURNING projects.id", {"users"}, {"projects"}),
        ("DELETE FROM projects WHERE id = $1", set(), {"projects"}),
        ("SELECT 1", set(), set()),
    ],
)
def test_native_query_effects(tmp_path, statement, expected_reads, expected_writes):
    source = """from asyncpg import Connection
SQL = {statement!r}
async def load(conn: Connection):
    return await conn.fetch(SQL, "SELECT id FROM ignored_parameter")
"""
    project = query_project(tmp_path, source.format(statement=statement))
    try:
        operation = next(item for item in project.facts.operations.of("app.features.surveys.query_examples.load") if item.resource == "database")
        reads, writes = System(project).statement_tables(operation)
        assert operation.kind == ("write" if expected_writes else "read")
        assert {table.name for table in reads} == expected_reads
        assert {table.name for table in writes} == expected_writes
    finally:
        project.close()
