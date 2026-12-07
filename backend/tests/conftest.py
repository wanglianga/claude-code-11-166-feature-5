import os
import tempfile

# Point the app at an isolated test DB before importing anything.
_tmp = tempfile.mkdtemp(prefix="audit-test-")
os.environ["APP_DB_PATH"] = os.path.join(_tmp, "test.db")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.seed import init_db  # noqa: E402


@pytest.fixture(scope="session")
def client():
    init_db()
    with TestClient(app) as c:
        yield c


def login(client, username: str, password: str = "123456") -> dict:
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    return {"Authorization": f"Bearer {data['token']}"}


@pytest.fixture(scope="session")
def auth(client):
    return {
        "linxiao": login(client, "linxiao"),
        "wangmian": login(client, "wangmian"),
        "counselor": login(client, "sudao"),
        "college": login(client, "chenadmin"),
        "found_reviewer": login(client, "zhoufj"),
        "elec_reviewer": login(client, "wuxx"),
        "sub_reviewer": login(client, "sunqt"),
        "registrar": login(client, "zhengjw"),
        # feature 5 registration simulation accounts
        "heyao": login(client, "heyao"),
        "chenmo": login(client, "chenmo"),
        "gaofei": login(client, "gaofei"),
        "sulin": login(client, "sulin"),
        "tuiyu": login(client, "tuiyu"),
        "luyao": login(client, "luyao"),
        "anqing": login(client, "anqing"),
    }


@pytest.fixture(scope="session")
def ids(client) -> dict:
    users = client.get("/api/users", headers=login(client, "sudao")).json()
    out = {u["username"]: u["id"] for u in users}
    return out
