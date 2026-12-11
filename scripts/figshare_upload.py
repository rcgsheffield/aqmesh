# /// script
# requires-python = ">=3.12"
# dependencies = ["httpx>=0.27"]
# ///
"""Upload every file in a directory to an existing Figshare (ORDA) article.

Replaces the unmaintained ``figshare/github-upload-action`` in
``.github/workflows/release-to-orda.yml``. Implements Figshare's documented
multi-part upload flow (https://docs.figshare.com/#upload_files). Like that
action, it only uploads the files; it does not publish the article.

Usage::

    FIGSHARE_TOKEN=... FIGSHARE_ARTICLE_ID=... uv run scripts/figshare_upload.py DIR

Environment:
    FIGSHARE_TOKEN       personal access token (required)
    FIGSHARE_ARTICLE_ID  ID of an existing article to attach files to (required)
    FIGSHARE_ENDPOINT    API base URL (default: https://api.figshare.com/v2)

Any non-2xx response aborts the run with a non-zero exit code.
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

import httpx

DEFAULT_ENDPOINT = "https://api.figshare.com/v2"
# Upload of a single part can be slow for large archives; generous but bounded.
TIMEOUT_SECONDS = 300
HASH_CHUNK_BYTES = 1 << 20


def md5_of(path: Path) -> str:
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(HASH_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def upload_file(client: httpx.Client, endpoint: str, article_id: str, path: Path) -> int:
    """Upload one file to the article and return its Figshare file ID."""
    files_url = f"{endpoint}/account/articles/{article_id}/files"

    # 1. Register the file; Figshare replies with the new file's location.
    resp = client.post(
        files_url, json={"name": path.name, "size": path.stat().st_size, "md5": md5_of(path)}
    )
    resp.raise_for_status()
    location = resp.json()["location"]

    # 2. Fetch the file record to learn its upload URL.
    resp = client.get(location)
    resp.raise_for_status()
    file_info = resp.json()
    file_id, upload_url = file_info["id"], file_info["upload_url"]

    # 3. Ask the upload service how to split the file into parts.
    resp = client.get(upload_url)
    resp.raise_for_status()
    parts = resp.json()["parts"]

    # 4. Upload each part (offsets are inclusive).
    with path.open("rb") as fh:
        for part in parts:
            fh.seek(part["startOffset"])
            data = fh.read(part["endOffset"] - part["startOffset"] + 1)
            client.put(f"{upload_url}/{part['partNo']}", content=data).raise_for_status()

    # 5. Mark the upload complete.
    client.post(f"{files_url}/{file_id}").raise_for_status()
    return file_id


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: figshare_upload.py DIR", file=sys.stderr)
        return 2
    data_dir = Path(argv[0])

    token = os.environ.get("FIGSHARE_TOKEN")
    article_id = os.environ.get("FIGSHARE_ARTICLE_ID")
    required = {"FIGSHARE_TOKEN": token, "FIGSHARE_ARTICLE_ID": article_id}
    missing = [name for name, value in required.items() if not value]
    if missing:
        print(f"error: missing environment variable(s): {', '.join(missing)}", file=sys.stderr)
        return 2
    endpoint = os.environ.get("FIGSHARE_ENDPOINT", DEFAULT_ENDPOINT).rstrip("/")

    if not data_dir.is_dir():
        print(f"error: not a directory: {data_dir}", file=sys.stderr)
        return 2
    files = sorted(p for p in data_dir.iterdir() if p.is_file())
    if not files:
        print(f"error: no files to upload in {data_dir}", file=sys.stderr)
        return 1

    headers = {"Authorization": f"token {token}"}
    with httpx.Client(headers=headers, timeout=TIMEOUT_SECONDS) as client:
        for path in files:
            file_id = upload_file(client, endpoint, article_id, path)
            print(f"uploaded {path.name} -> https://ndownloader.figshare.com/files/{file_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
