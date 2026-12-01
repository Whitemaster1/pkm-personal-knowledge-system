"""M0 基础连通性与 OpenAPI 文档测试。"""

import pytest
from rest_framework.test import APIClient


@pytest.mark.django_db
def test_health_endpoint_returns_ok():
    """健康检查接口应支持匿名访问并返回基础运行状态。"""
    client = APIClient()
    response = client.get("/api/health/")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["version"] == "0.1.0"
    assert "database" in payload
    assert isinstance(payload["ai_configured"], bool)
    assert isinstance(payload["ocr_available"], bool)


@pytest.mark.django_db
def test_openapi_schema_and_swagger_docs():
    """OpenAPI schema 与 Swagger 文档页面应可正常访问。"""
    client = APIClient()

    schema_resp = client.get("/api/schema/")
    assert schema_resp.status_code == 200

    docs_resp = client.get("/api/docs/")
    assert docs_resp.status_code == 200
