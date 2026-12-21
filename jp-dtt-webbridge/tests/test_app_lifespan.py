from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app


def test_production_app_lifespan_starts_and_shuts_down_cleanly():
    """Exercise the real application lifespan, including shutdown cleanup."""
    with TestClient(app) as client:
        response = client.get("/api/v1/system/capabilities")
        assert response.status_code == 200
        assert response.json()["version"] == "0.2.0-alpha24"
