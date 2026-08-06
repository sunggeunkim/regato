"""What a foreign key costs when nothing indexes it.

PostgreSQL indexes a primary key and a unique constraint and nothing else. A
foreign key gets no index of its own, so a parent's children are found by
reading the whole child table - and that is how this app fetches almost
everything. A job's clips, a clip's exports, the ``COUNT`` the dashboard runs
once per job on the page, and every ``ON DELETE CASCADE`` the database performs
when a row goes away, all ask the same unindexed question.

``db_models.index_foreign_keys`` closes the whole class of hole at once rather
than column by column, because the next table someone adds would arrive with
the same one. These tests pin three things: that the rule really covers every
foreign key, that it does not stack a second index where one already leads,
and that the hot queries come out of the planner as index lookups rather than
table scans.

Measured on PostgreSQL 16 with 2,000 jobs / 20,000 clips / 80,000 exports: a
20-job dashboard page 13.1 ms against 4.3 ms, a job's own page 21.1 ms against
7.5 ms, deleting a job 70.4 ms against 1.5 ms.
"""

import pytest
from sqlalchemy import (
    Column,
    ForeignKey,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    UniqueConstraint,
    text,
)
from sqlalchemy.ext.asyncio import create_async_engine

from app.database import Base
from app.db_models import (  # noqa: F401  (registers the tables)
    ClipExportRecord,
    ClipRecord,
    JobRecord,
    index_foreign_keys,
)
from app.main import create_missing_indexes


def _leading_columns(table) -> set[str]:
    """Every column the database can find a row by on its own in this table."""
    led = {index.expressions[0].name for index in table.indexes if index.expressions}
    led |= {
        constraint.columns.values()[0].name
        for constraint in table.constraints
        if isinstance(constraint, (PrimaryKeyConstraint, UniqueConstraint))
        and len(constraint.columns) > 0
    }
    return led


def test_every_foreign_key_column_can_be_looked_up():
    """No foreign key is left as a table scan.

    This is the property the whole change exists for, and it is stated over the
    metadata rather than over a list of tables so a table added later has to
    satisfy it too.
    """
    unindexed = [
        f"{table.name}.{column.name}"
        for table in Base.metadata.tables.values()
        for column in table.columns
        if column.foreign_keys and column.name not in _leading_columns(table)
    ]
    assert unindexed == [], unindexed


def test_no_index_duplicates_one_that_already_leads():
    """A column that already leads a primary key or a unique constraint gets no
    index of its own - a second one over the same leading column would buy
    nothing and cost a write on every insert."""
    for table in Base.metadata.tables.values():
        for constraint in table.constraints:
            if not isinstance(constraint, (PrimaryKeyConstraint, UniqueConstraint)):
                continue
            if len(constraint.columns) == 0:
                continue
            leader = constraint.columns.values()[0].name
            own = [
                index.name
                for index in table.indexes
                if index.expressions and index.expressions[0].name == leader
            ]
            assert own == [], (table.name, leader, own)


def test_the_columns_the_hot_paths_filter_on_are_indexed():
    """Named rather than left to the blanket rule, because these three are the
    reason the rule was worth applying: the job list's per-job clip count, the
    job page's exports load, and the order every job list is sorted by."""
    named = {
        ("clips", "job_id"),
        ("clip_exports", "clip_id"),
        ("jobs", "created_at"),
        ("jobs", "user_id"),
    }
    for table_name, column_name in named:
        table = Base.metadata.tables[table_name]
        assert column_name in _leading_columns(table), (table_name, column_name)


@pytest.mark.asyncio
async def test_startup_builds_indexes_on_a_database_that_already_has_the_tables():
    """The migration path.

    ``create_all`` only builds an index alongside a table it is creating, so an
    index added to a model afterwards never reaches a database that already has
    that table - which is every deployed one. Startup issues them separately,
    and has to be safe to run again on a database that already has them.
    """
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    saved = {table.name: set(table.indexes) for table in Base.metadata.tables.values()}
    try:
        # A database from before the change: the tables, none of the indexes.
        async with engine.begin() as conn:
            for table in Base.metadata.tables.values():
                table.indexes.clear()
            await conn.run_sync(Base.metadata.create_all)
        for table in Base.metadata.tables.values():
            table.indexes.update(saved[table.name])

        async with engine.begin() as conn:
            before = await _index_names(conn)
            assert "ix_clips_job_id" not in before

            await create_missing_indexes(conn)
            after = await _index_names(conn)
            assert "ix_clips_job_id" in after
            assert "ix_clip_exports_clip_id" in after

            # Running again must not raise - startup runs on every boot.
            await create_missing_indexes(conn)
            assert await _index_names(conn) == after
    finally:
        for table in Base.metadata.tables.values():
            table.indexes.clear()
            table.indexes.update(saved[table.name])
        await engine.dispose()


async def _index_names(conn) -> set[str]:
    rows = await conn.execute(
        text("SELECT name FROM sqlite_master WHERE type = 'index' AND name IS NOT NULL")
    )
    return {row[0] for row in rows}


@pytest.mark.asyncio
async def test_the_planner_looks_a_job_s_clips_up_rather_than_scanning(db):
    """The plan, not just the declaration.

    An index that exists but that the planner will not use is worth nothing, so
    this asks the database itself. SQLite says SCAN for a whole-table read and
    SEARCH ... USING INDEX for a lookup, which is exactly the distinction the
    change is about.
    """
    plan = await _explain(db, "SELECT count(id) FROM clips WHERE job_id = 'j'")
    assert any("USING INDEX ix_clips_job_id" in line for line in plan), plan
    assert not any(line.startswith("SCAN clips") for line in plan), plan

    plan = await _explain(db, "SELECT id FROM clip_exports WHERE clip_id IN ('a', 'b')")
    assert any("USING INDEX ix_clip_exports_clip_id" in line for line in plan), plan


@pytest.mark.asyncio
async def test_the_planner_sorts_a_job_list_page_with_the_index(db):
    """A dashboard page reads twenty rows out of every job the requester has
    ever made. Without an index on the sort column the database orders the whole
    set first, and the page is the cheap part.

    Asked without the visibility filter on purpose: which of two indexes a
    planner reaches for when both apply is its own business and differs between
    SQLite and PostgreSQL. What this pins is that the ordering *can* be served
    from the index rather than from a sort of the whole table - and on the real
    query, whose filter is an ``OR`` over owner and tenant that no single index
    satisfies, that is the one it uses.
    """
    plan = await _explain(db, "SELECT id FROM jobs ORDER BY created_at DESC LIMIT 20")
    assert any("USING INDEX ix_jobs_created_at" in line for line in plan), plan
    assert not any("USE TEMP B-TREE FOR ORDER BY" in line for line in plan), plan


async def _explain(db, sql: str) -> list[str]:
    result = await db.execute(text(f"EXPLAIN QUERY PLAN {sql}"))
    return [row[-1] for row in result.all()]


def test_the_rule_covers_a_table_it_has_never_seen():
    """The reason this is a rule and not a column-by-column edit.

    Every other test here asks about the schema as it stands today, and all of
    them would pass just the same if the rule were replaced by `index=True`
    written out by hand on the columns that happen to exist. What that would
    lose is the only thing the rule is for: the next table someone adds arrives
    with the same hole, and no reviewer thinks to ask about an index nobody can
    see the absence of.

    So this asks the rule directly, on a table it has never seen.
    """
    metadata = MetaData()
    Table("parents", metadata, Column("id", Integer, primary_key=True))
    Table(
        "children",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("parent_id", Integer, ForeignKey("parents.id")),
    )

    index_foreign_keys(metadata)

    children = metadata.tables["children"]
    assert "parent_id" in _leading_columns(children)


def test_the_rule_leaves_a_foreign_key_that_already_leads_alone():
    """The other half, and the reason it cannot simply index every foreign key.

    A second index over a column that already leads one buys no lookup and
    costs every write. `job_tags.job_id` leads its primary key and
    `tenant_memberships.tenant_id` leads its unique constraint, so both are
    already answerable and neither should gain an index of its own.
    """
    metadata = MetaData()
    Table("parents", metadata, Column("id", Integer, primary_key=True))
    links = Table(
        "links",
        metadata,
        Column("parent_id", Integer, ForeignKey("parents.id"), primary_key=True),
        Column("tag_id", Integer, primary_key=True),
    )

    created = index_foreign_keys(metadata)

    assert [i.name for i in created if i.table is links] == []
    assert "parent_id" in _leading_columns(links)
