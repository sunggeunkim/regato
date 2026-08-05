"""How wide the database connection pool is, and why the width is the answer.

A connection this app does not keep is one it opens again, and opening one is a
PostgreSQL handshake - 30.7 ms measured against the dev database, where the
access check the request came to make is 0.75 ms. The pool's default width is
five, and a job page asks for twenty things at once, so fifteen of those twenty
requests used to open a connection, use it once and close it, on every page view.

These tests build engines rather than connect to anything: ``create_async_engine``
does not open a connection until one is asked for, so the pool's declared width
is checkable without a database, which is what lets this run in CI.
"""

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import settings
from app.database import PAGE_FANOUT, engine, pool_options

POSTGRES_URL = "postgresql+asyncpg://u:p@localhost:5432/regato"
SQLITE_URL = "sqlite+aiosqlite:///:memory:"


def test_the_pool_is_at_least_as_wide_as_a_page_asks_for():
    """The size is chosen from the fan-out, so it has to cover the fan-out.

    Anything narrower and the requests past it are opening connections of their
    own again, which is the whole cost being removed.
    """
    assert settings.db_pool_size >= PAGE_FANOUT


def test_overflow_is_headroom_above_the_page_rather_than_the_thing_working():
    assert settings.db_max_overflow > 0


def test_a_postgres_engine_is_built_with_the_configured_width():
    built = create_async_engine(POSTGRES_URL, **pool_options(POSTGRES_URL))
    try:
        assert built.pool.size() == settings.db_pool_size
        assert built.pool._max_overflow == settings.db_max_overflow
    finally:
        built.sync_engine.dispose()


def test_without_the_options_a_postgres_pool_is_the_five_this_replaces():
    """The not-vacuous half: the default really is narrower than a page."""
    built = create_async_engine(POSTGRES_URL)
    try:
        assert built.pool.size() == 5
        assert built.pool.size() < PAGE_FANOUT
    finally:
        built.sync_engine.dispose()


def test_sqlite_is_left_alone():
    """A SQLite pool takes neither option and raises if handed one.

    The suite's own database is SQLite, so getting this wrong would not be a
    slow app - it would be an app that will not import.
    """
    assert pool_options(SQLITE_URL) == {}

    with pytest.raises(TypeError):
        create_async_engine(SQLITE_URL, pool_size=settings.db_pool_size)


def test_the_apps_own_engine_takes_whichever_applies():
    """Whatever database this process was pointed at, the engine came out of the
    same rule - so the suite is exercising the code production runs."""
    expected = pool_options(settings.database_url)
    if expected:
        assert engine.pool.size() == expected["pool_size"]
    else:
        assert settings.database_url.startswith("sqlite")
