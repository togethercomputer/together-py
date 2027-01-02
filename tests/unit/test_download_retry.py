from __future__ import annotations

from typing import List, Iterator, Optional, AsyncIterator
from pathlib import Path

import httpx
import pytest

from together import Together, AsyncTogether
from together.lib.resources import files
from together.lib.resources.files import DownloadManager, AsyncDownloadManager

BODY = b"x" * 1000


class _DroppedStream(httpx.SyncByteStream, httpx.AsyncByteStream):
    """Sends part of the body, then loses the connection."""

    def __iter__(self) -> Iterator[bytes]:
        yield BODY[:100]
        raise httpx.ReadError("connection reset")

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield BODY[:100]
        raise httpx.ReadError("connection reset")


def _drop_once(ranges: List[Optional[str]]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        ranges.append(request.headers.get("range"))
        headers = {"content-length": str(len(BODY))}
        if len(ranges) == 1:
            return httpx.Response(200, headers=headers, stream=_DroppedStream())
        return httpx.Response(200, headers=headers, content=BODY)

    return httpx.MockTransport(handler)


def test_retries_when_download_drops_before_first_chunk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(files, "DOWNLOAD_INITIAL_RETRY_DELAY", 0)
    ranges: List[Optional[str]] = []
    client = Together(api_key="test", base_url="http://test", http_client=httpx.Client(transport=_drop_once(ranges)))
    output = tmp_path / "file.jsonl"

    DownloadManager(client).download("files/file-1/content", output=output)

    assert output.read_bytes() == BODY
    assert ranges == [None, None]


async def test_retries_when_async_download_drops_before_first_chunk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(files, "DOWNLOAD_INITIAL_RETRY_DELAY", 0)
    ranges: List[Optional[str]] = []
    client = AsyncTogether(
        api_key="test", base_url="http://test", http_client=httpx.AsyncClient(transport=_drop_once(ranges))
    )
    output = tmp_path / "file.jsonl"

    await AsyncDownloadManager(client).download("files/file-1/content", output=output)

    assert output.read_bytes() == BODY
    assert ranges == [None, None]


def test_resumes_with_range_when_download_drops_after_a_chunk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(files, "DOWNLOAD_INITIAL_RETRY_DELAY", 0)
    monkeypatch.setattr(files, "DOWNLOAD_BLOCK_SIZE", 100)
    ranges: List[Optional[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        ranges.append(request.headers.get("range"))
        if len(ranges) == 1:
            return httpx.Response(200, headers={"content-length": str(len(BODY))}, stream=_DroppedStream())
        return httpx.Response(206, content=BODY[100:])

    client = Together(
        api_key="test", base_url="http://test", http_client=httpx.Client(transport=httpx.MockTransport(handler))
    )
    output = tmp_path / "file.jsonl"

    DownloadManager(client).download("files/file-1/content", output=output)

    assert output.read_bytes() == BODY
    assert ranges == [None, "bytes=100-"]
