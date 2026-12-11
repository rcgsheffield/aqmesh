"""Tests for scripts/figshare_upload.py (the ORDA release uploader), API mocked."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import httpx
import pytest
import respx

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "figshare_upload.py"
_spec = importlib.util.spec_from_file_location("figshare_upload", _SCRIPT)
figshare_upload = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(figshare_upload)

API = "https://api.example.test/v2"
UPLOAD = "https://uploads.example.test/upload/abc"
ARTICLE = "123"


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("FIGSHARE_TOKEN", "secret")
    monkeypatch.setenv("FIGSHARE_ARTICLE_ID", ARTICLE)
    monkeypatch.setenv("FIGSHARE_ENDPOINT", API + "/")


def _mock_api(parts: list[tuple[int, int]]):
    files_url = f"{API}/account/articles/{ARTICLE}/files"
    register = respx.post(files_url).mock(
        return_value=httpx.Response(201, json={"location": f"{files_url}/99"})
    )
    respx.get(f"{files_url}/99").mock(
        return_value=httpx.Response(200, json={"id": 99, "upload_url": UPLOAD})
    )
    respx.get(UPLOAD).mock(
        return_value=httpx.Response(
            200,
            json={
                "parts": [
                    {"partNo": i + 1, "startOffset": s, "endOffset": e}
                    for i, (s, e) in enumerate(parts)
                ]
            },
        )
    )
    puts = [
        respx.put(f"{UPLOAD}/{i + 1}").mock(return_value=httpx.Response(200))
        for i in range(len(parts))
    ]
    complete = respx.post(f"{files_url}/99").mock(return_value=httpx.Response(202))
    return register, puts, complete


@respx.mock
def test_uploads_file_in_parts(tmp_path, env, capsys):
    content = b"0123456789"
    (tmp_path / "release.zip").write_bytes(content)
    register, puts, complete = _mock_api([(0, 3), (4, 9)])

    assert figshare_upload.main([str(tmp_path)]) == 0

    sent = json.loads(register.calls.last.request.content)
    assert sent == {
        "name": "release.zip",
        "size": 10,
        "md5": hashlib.md5(content, usedforsecurity=False).hexdigest(),
    }
    assert register.calls.last.request.headers["Authorization"] == "token secret"
    assert [p.calls.last.request.content for p in puts] == [b"0123", b"456789"]
    assert complete.called
    assert "files/99" in capsys.readouterr().out


@respx.mock
def test_http_error_aborts(tmp_path, env):
    (tmp_path / "release.zip").write_bytes(b"x")
    respx.post(f"{API}/account/articles/{ARTICLE}/files").mock(
        return_value=httpx.Response(403, json={"message": "forbidden"})
    )
    with pytest.raises(httpx.HTTPStatusError):
        figshare_upload.main([str(tmp_path)])


def test_missing_env(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("FIGSHARE_TOKEN", raising=False)
    monkeypatch.delenv("FIGSHARE_ARTICLE_ID", raising=False)
    assert figshare_upload.main([str(tmp_path)]) == 2
    assert "FIGSHARE_TOKEN, FIGSHARE_ARTICLE_ID" in capsys.readouterr().err


def test_bad_args(tmp_path, env):
    assert figshare_upload.main([]) == 2
    assert figshare_upload.main([str(tmp_path / "nope")]) == 2
    assert figshare_upload.main([str(tmp_path)]) == 1  # empty dir
