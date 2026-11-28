"""Happy-path tests for the task API."""

import pytest

from web.app import create_app


@pytest.fixture()
def client():
    app = create_app()
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def test_index(client):
    resp = client.get("/")
    assert resp.status_code == 200


def test_list_empty(client):
    resp = client.get("/tasks")
    assert resp.json == []


def test_get_missing(client):
    resp = client.get("/tasks/999")
    assert resp.status_code == 404
