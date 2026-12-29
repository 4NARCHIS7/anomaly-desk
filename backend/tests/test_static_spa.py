"""Tests for optional STATIC_DIR SPA serving and OpenAPI schema invariance."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from backend.app.config import Settings
from backend.app.main import create_app


@pytest.mark.asyncio
async def test_static_spa_serving_preserves_openapi_and_blocks_traversal(tmp_path: Path) -> None:
    static_root = tmp_path / "dist"
    (static_root / "assets").mkdir(parents=True)
    (static_root / "fonts").mkdir(parents=True)
    (static_root / "index.html").write_text("<!doctype html><html><body>SPA</body></html>")
    (static_root / "favicon.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    (static_root / "assets" / "app.js").write_text("console.log('ok');")
    (static_root / "fonts" / "test.woff2").write_bytes(b"wOF2")
    (tmp_path / "secret.txt").write_text("TOP_SECRET")

    app_plain = create_app(
        settings=Settings(app_env="test", static_dir=""),
        enable_sse_listener=False,
    )
    app_static = create_app(
        settings=Settings(app_env="test", static_dir=str(static_root)),
        enable_sse_listener=False,
    )

    # SPA fallback uses include_in_schema=False -> OpenAPI paths remain 100% identical
    assert sorted(app_static.openapi()["paths"].keys()) == sorted(
        app_plain.openapi()["paths"].keys()
    )

    transport = httpx.ASGITransport(app=app_static)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        root_resp = await client.get("/")
        assert root_resp.status_code == 200
        assert "SPA" in root_resp.text

        nested_resp = await client.get("/sandbox")
        assert nested_resp.status_code == 200
        assert "SPA" in nested_resp.text

        fav_resp = await client.get("/favicon.svg")
        assert fav_resp.status_code == 200
        assert "<svg" in fav_resp.text

        asset_resp = await client.get("/assets/app.js")
        assert asset_resp.status_code == 200
        assert "console.log" in asset_resp.text

        font_resp = await client.get("/fonts/test.woff2")
        assert font_resp.status_code == 200
        assert font_resp.content == b"wOF2"

        # Unknown /api/* returns JSON 404 rather than HTML
        api_404 = await client.get("/api/v1/does-not-exist")
        assert api_404.status_code == 404
        assert api_404.json()["detail"] == "Not Found"

        # Path traversal cannot escape static_root
        trav = await client.get("/..%2Fsecret.txt")
        assert "TOP_SECRET" not in trav.text
