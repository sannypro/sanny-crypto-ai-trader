from fastapi.testclient import TestClient

from sanny_crypto.main import app


def test_news_articles_api_returns_empty_list_before_ingestion():
    with TestClient(app) as client:
        response = client.get("/api/v1/news/articles")
    assert response.status_code == 200
    assert response.json() == []


def test_news_articles_api_validates_limit():
    with TestClient(app) as client:
        response = client.get("/api/v1/news/articles?limit=500")
    assert response.status_code == 422
