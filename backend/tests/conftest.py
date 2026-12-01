import sys
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

import db
import main


@pytest.fixture
def client(tmp_path, monkeypatch):
    # A test client with its own empty database and uploads folder. tmp_path is a temp folder pytest makes for each test; temporarily redirect paths
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(db, "UPLOADS_DIR", tmp_path)
    monkeypatch.setattr(main, "UPLOADS_DIR", tmp_path)
    monkeypatch.setattr(main.limiter, "enabled", False)

    # run the app's startup (create the table) and shutdown
    with TestClient(main.app) as client:
        token = client.post("/setup", data={"username": "admin", "password": "password"}).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        yield client
