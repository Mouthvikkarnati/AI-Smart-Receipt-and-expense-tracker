from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db, init_db
from app.extractor import ReceiptExtractor
from app.main import app, get_extractor
from tests.helpers import FakeClient


@pytest.fixture
def fake_client() -> FakeClient:
    return FakeClient()


@pytest.fixture
def engine() -> Iterator[Engine]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    init_db(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def client(engine: Engine, fake_client: FakeClient) -> Iterator[TestClient]:
    session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def override_db() -> Iterator[Session]:
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    extractor = ReceiptExtractor(fake_client, model="test-model", max_attempts=3)  # type: ignore[arg-type]
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_extractor] = lambda: extractor
    try:
        # No `with` block: the lifespan (which would touch the real database) is skipped.
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
