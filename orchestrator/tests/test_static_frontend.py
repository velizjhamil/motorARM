from fastapi.testclient import TestClient

from arm_orchestrator.api import create_app


def client():
    def boom():
        raise RuntimeError("must not be built")

    return TestClient(create_app(boom))


def test_index_links_the_static_assets():
    response = client().get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "/static/styles.css" in response.text
    assert "/static/app.js" in response.text


def test_static_assets_are_served():
    c = client()
    css = c.get("/static/styles.css")
    js = c.get("/static/app.js")
    assert css.status_code == 200 and "text/css" in css.headers["content-type"]
    assert js.status_code == 200 and "/v1/chat" in js.text


def test_serving_does_not_depend_on_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    c = client()
    assert c.get("/").status_code == 200
    assert c.get("/static/app.js").status_code == 200
    assert c.get("/static/styles.css").status_code == 200
