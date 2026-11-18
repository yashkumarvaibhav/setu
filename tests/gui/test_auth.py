"""Public landing and the single-operator gate (`SETU-0051`, `D-040`)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from gui.app import create_app
from gui.auth import (
    COOKIE_NAME,
    OperatorAuth,
    hash_password,
    safe_next,
    secrets_match,
)


def _password() -> str:
    return "A" * 20 + "!9"


@pytest.fixture
def operator_auth() -> OperatorAuth:
    return OperatorAuth(
        username="course-operator",
        password_hash=hash_password(_password()),
        secret="S" * 48,
        require_login=True,
    )


@pytest.fixture
def client(operator_auth: OperatorAuth) -> TestClient:
    return TestClient(
        create_app(operator_auth=operator_auth),
        follow_redirects=False,
    )


def test_landing_is_public_and_is_not_search(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    html = response.text
    assert "Is this vehicle insured right now?" in html
    assert 'id="search-form"' not in html
    assert "Yash Kumar Vaibhav" in html
    assert "Harsha Verma" in html
    assert "Priyanshu" in html
    assert "Pinaksh Kumar Jha" in html
    assert 'href="#question"' in html
    assert 'href="#how"' in html
    assert 'href="#registries"' in html
    assert 'href="#verdicts"' in html
    assert 'href="#evidence"' in html
    assert 'href="#team"' in html
    assert "sign up" not in html.lower()
    assert "create account" not in html.lower()


def test_favicon_and_logo_are_the_s_mark(client: TestClient) -> None:
    html = client.get("/").text
    assert 'rel="icon"' in html
    assert "favicon.svg" in html
    favicon = client.get("/static/favicon.svg")
    logo = client.get("/static/logo.svg")
    assert favicon.status_code == 200
    assert logo.status_code == 200
    assert favicon.headers["content-type"].startswith("image/svg+xml")
    assert "M8 8h48v13" not in favicon.text
    assert "#3fada8" in favicon.text
    assert "M50 16H28" in favicon.text
    assert "logo.svg" in html


def test_health_and_static_stay_public(client: TestClient) -> None:
    assert client.get("/health").status_code == 200
    assert client.get("/static/tokens.css").status_code == 200


def test_operator_routes_redirect_to_login(client: TestClient) -> None:
    for path in (
        "/search",
        "/dashboard",
        "/trace",
        "/review",
        "/shell",
        "/demo",
        "/vehicle/ZZ0AAA0001",
    ):
        response = client.get(path)
        assert response.status_code == 303, path
        assert response.headers["location"].startswith("/login"), path


def test_demo_reset_cannot_run_without_an_operator_cookie(client: TestClient) -> None:
    response = client.post("/demo/reset", data={"acknowledge": "yes"})
    assert response.status_code == 303
    assert response.headers["location"].startswith("/login")


def test_api_search_is_unauthorized_without_a_cookie(client: TestClient) -> None:
    response = client.get("/api/search", params={"q": "ZZ0AAA0001"})
    assert response.status_code == 401
    assert response.json()["detail"] == "Sign in is required."


def test_login_page_has_no_signup(client: TestClient) -> None:
    html = client.get("/login").text
    assert client.get("/login").status_code == 200
    assert "Log in to Setu" in html
    assert "There is no sign-up" in html
    assert "sign up" not in html.lower().replace("sign-up", "")
    assert "create account" not in html.lower()
    assert "register" not in html.lower()
    assert 'name="username"' in html
    assert 'name="password"' in html


def test_wrong_password_does_not_issue_a_cookie(
    client: TestClient, operator_auth: OperatorAuth
) -> None:
    response = client.post(
        "/login",
        data={"username": operator_auth.username, "password": "wrong", "next": "/search"},
    )
    assert response.status_code == 401
    assert COOKIE_NAME not in response.cookies
    assert "not recognised" in response.text
    assert "Sign-in failed" in response.text


def test_operator_login_opens_search(
    client: TestClient, operator_auth: OperatorAuth
) -> None:
    response = client.post(
        "/login",
        data={
            "username": operator_auth.username,
            "password": _password(),
            "next": "/search",
        },
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/search"
    assert COOKIE_NAME in response.cookies
    cookie = response.cookies[COOKIE_NAME]
    assert cookie
    opened = client.get("/search")
    assert opened.status_code == 200
    assert 'id="search-form"' in opened.text
    assert "Log out" in opened.text


def test_next_cannot_leave_the_site(
    client: TestClient, operator_auth: OperatorAuth
) -> None:
    response = client.post(
        "/login",
        data={
            "username": operator_auth.username,
            "password": _password(),
            "next": "https://example.com/phish",
        },
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/home"


def test_logout_clears_the_cookie(
    client: TestClient, operator_auth: OperatorAuth
) -> None:
    client.post(
        "/login",
        data={"username": operator_auth.username, "password": _password()},
    )
    response = client.post("/logout")
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    blocked = client.get("/search")
    assert blocked.status_code == 303


def test_safe_next_rejects_open_redirects() -> None:
    assert safe_next("/dashboard") == "/dashboard"
    assert safe_next("/search?q=ZZ0AAA0001") == "/search?q=ZZ0AAA0001"
    assert safe_next("https://evil.example/") == "/home"
    assert safe_next("//evil.example") == "/home"
    assert safe_next("\\evil") == "/home"
    assert safe_next("") == "/home"


def test_secrets_match_is_length_independent() -> None:
    assert secrets_match("abc", "abc")
    assert not secrets_match("ab", "abc")
    assert not secrets_match("admin-setu@iiaproject", "other")


def test_tampered_cookie_is_rejected(operator_auth: OperatorAuth) -> None:
    token = operator_auth.issue(operator_auth.username)
    tampered = token[:-2] + ("ff" if token[-2:] != "ff" else "00")
    assert operator_auth.read(tampered) is None
    assert operator_auth.read(token) == operator_auth.username


def test_sign_in_without_a_destination_lands_on_the_overview(
    client: TestClient, operator_auth: OperatorAuth
) -> None:
    response = client.post(
        "/login",
        data={"username": operator_auth.username, "password": _password()},
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/home"


def test_signed_in_landing_opens_the_overview(
    client: TestClient, operator_auth: OperatorAuth
) -> None:
    client.cookies.set(COOKIE_NAME, operator_auth.issue(operator_auth.username))
    html = client.get("/").text
    assert 'href="/home">Open Setu</a>' in html
    assert 'href="/search">Open Setu</a>' not in html
