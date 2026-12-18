"""FastAPI dependency injection providers."""

from __future__ import annotations

import threading
from collections.abc import Generator
from typing import Annotated

from fastapi import Depends
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory, get_session, init_db
from app.services.storage import LocalStorageBackend, StorageBackend

_ENGINE_LOCK = threading.Lock()
_ENGINES: dict[str, Engine] = {}


def _cached_engine(database_url: str) -> Engine:
    """Thread-safe lazy initialization of SQLAlchemy engine and tables."""
    with _ENGINE_LOCK:
        engine = _ENGINES.get(database_url)
        if engine is None:
            settings = Settings(database_url=database_url)
            engine = create_db_engine(settings)
            init_db(engine)
            _ENGINES[database_url] = engine
        return engine


def get_db_engine(settings: Annotated[Settings, Depends(get_settings)]) -> Engine:
    """Provide cached SQLAlchemy engine for configured database URL."""
    return _cached_engine(settings.database_url)


def get_session_factory(
    engine: Annotated[Engine, Depends(get_db_engine)],
) -> sessionmaker[Session]:
    """Provide session factory bound to the active engine."""
    return create_session_factory(engine)


def get_db(
    session_factory: Annotated[sessionmaker[Session], Depends(get_session_factory)],
) -> Generator[Session, None, None]:
    """Provide request-scoped database session."""
    yield from get_session(session_factory)


def get_storage(settings: Annotated[Settings, Depends(get_settings)]) -> StorageBackend:
    """Provide configured StorageBackend instance."""
    return LocalStorageBackend(settings.storage_local_dir)
