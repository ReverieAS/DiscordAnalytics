from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)

def test_health():
    response = client.get('/health')
    assert response.status_code == 200
    assert response.json()['status'] == 'ok'

def test_homepage():
    response = client.get('/')
    assert response.status_code == 200
    assert 'DiscordAnalytics' in response.text

def test_oauth_unconfigured_redirect():
    response = client.get('/auth/discord', follow_redirects=False)
    assert response.status_code == 303
