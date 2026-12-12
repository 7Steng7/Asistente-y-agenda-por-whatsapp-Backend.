from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.core.errors import NotFound, register_error_handlers


class Body(BaseModel):
    password: str
    age: int


app = FastAPI()
register_error_handlers(app)


@app.get("/missing")
async def missing():
    raise NotFound("No conversation with that id.")


@app.post("/body")
async def body(data: Body):
    return data


@app.get("/boom")
async def boom():
    raise RuntimeError("secret internals")


client = TestClient(app, raise_server_exceptions=False)


def test_domain_errors_use_problem_details():
    response = client.get("/missing")
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == {
        "type": "about:blank",
        "title": "Not Found",
        "status": 404,
        "detail": "No conversation with that id.",
        "instance": "/missing",
    }


def test_validation_errors_never_echo_the_input():
    response = client.post("/body", json={"password": "my secret value", "age": "x"})
    assert response.status_code == 422
    assert "my secret value" not in response.text
    assert response.json()["errors"] == [
        {
            "field": "body.age",
            "message": "Input should be a valid integer, unable to parse string as an integer",
        }
    ]


def test_unexpected_errors_hide_internals():
    response = client.get("/boom")
    assert response.status_code == 500
    assert "secret internals" not in response.text
    assert response.json()["title"] == "Internal Server Error"


def test_unknown_routes_use_problem_details():
    response = client.get("/nope")
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
