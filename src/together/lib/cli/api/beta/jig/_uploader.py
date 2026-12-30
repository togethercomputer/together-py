"""Volume management CLI commands for jig."""

from __future__ import annotations

import os
import sys
import time
import asyncio
import itertools
import threading
from typing import Any, Mapping, Callable, Awaitable
from pathlib import Path

import httpx
import xxhash
from rich import print as rich_print

from together import Together
from together.lib.utils import log_debug
from together.lib.cli.utils._debug import is_enabled

# check for --debug flag
DEBUG = is_enabled()

UPLOAD_CONCURRENCY_LIMIT = int(os.getenv("TOGETHER_UPLOAD_CONCURRENCY", "15"))
MULTIPART_CHUNK_SIZE_MB = int(os.getenv("TOGETHER_MULTIPART_CHUNK_SIZE_MB", "20"))
MULTIPART_THRESHOLD_MB = int(os.getenv("TOGETHER_MULTIPART_THRESHOLD_MB", "100"))
MAX_UPLOAD_RETRIES = 3
# How many part-sized chunks to read ahead beyond the in-flight uploads
READ_AHEAD_CHUNKS = int(os.getenv("TOGETHER_UPLOAD_READ_AHEAD", "10"))
MAX_IN_MEMORY_CHUNKS = UPLOAD_CONCURRENCY_LIMIT + READ_AHEAD_CHUNKS
# How many files are hashed at once. A disk is read far faster than a network is written to, so
# more would add load without the uploads starting any sooner
HASH_CONCURRENCY_LIMIT = 2


# --- File upload ---


def format_filename(filename: str, max_len: int = 100) -> str:
    if len(filename) <= max_len:
        return filename
    return "..." + filename[-(max_len - 3) :]


def local_files(source_path: Path) -> dict[str, Path]:
    """The files that an upload of source_path sends, by their POSIX path relative to it."""
    return {path.relative_to(source_path).as_posix(): path for path in source_path.rglob("*") if path.is_file()}


class SourceChangedError(Exception):
    """The directory that is being uploaded is not as it was when the upload started."""


def file_states(source_path: Path) -> dict[Path, tuple[int, int]]:
    """The size and the modification time of each file that an upload of source_path sends.

    A file that is written to has another one of them afterwards, which is how an upload tells that its
    source changed under it.
    """
    states: dict[Path, tuple[int, int]] = {}
    for path in local_files(source_path).values():
        stat = path.stat()
        states[path] = (stat.st_size, stat.st_mtime_ns)
    return states


def content_hash(path: Path, stop: threading.Event | None = None) -> str:
    """The hash that a file is uploaded with, by which a later upload can tell that storage already has its content.

    Hashing a large file takes minutes, and the thread it runs in cannot be cancelled: it ends with an error
    once stop is set.
    """
    digest, buffer = xxhash.xxh3_128(), memoryview(bytearray(1024 * 1024))
    with open(path, "rb", buffering=0) as f:
        while size := f.readinto(buffer):
            if stop is not None and stop.is_set():
                raise RuntimeError(f"Stopped hashing {path}")
            digest.update(buffer[:size])
    return f"xxh3-128:{digest.hexdigest()}"


def read_with_hash(path: Path) -> tuple[bytes, str]:
    """The content of a file that is small enough to hold in memory, with what content_hash gives for the file."""
    data = path.read_bytes()
    return data, f"xxh3-128:{xxhash.xxh3_128(data).hexdigest()}"


class Uploader:
    """Helper to handle file upload"""

    chunk_size = MULTIPART_CHUNK_SIZE_MB * 1024 * 1024
    multipart_threshold = MULTIPART_THRESHOLD_MB * 1024 * 1024
    spinner_chars = "|/-\\"

    def __init__(
        self,
        client: Together,
        stored: Mapping[str, str] | None = None,
        copy: Callable[[str, str], Awaitable[None]] | None = None,
    ) -> None:
        self.client = client
        # where storage already has content, by content hash, and what has storage copy it from there to a
        # remote path: a file with such content is not uploaded
        if stored and copy is None:
            raise ValueError("content that storage already has is of no use without a way to copy it")
        self.stored = stored or {}
        self.copy = copy
        # progress
        self.start_time = time.time()
        self.completed_files = 0
        self.uploaded_bytes = 0
        self.current_file = ""
        self.total_bytes = 0
        self.total_files = 0
        # cycle through spinner chars forever
        self.spinner_running = True
        self.spinner_iter = itertools.cycle("|/-\\")
        # these will be set in upload_files when event loop is running
        self.semaphore: asyncio.Semaphore
        self.hash_semaphore: asyncio.Semaphore
        # caps how many part-sized chunks are held in memory at once, globally
        self.memory_semaphore: asyncio.Semaphore
        self.progress_lock: asyncio.Lock
        self.http_client: httpx.AsyncClient
        # set when the upload ends, for the threads that are hashing files
        self.stopped = threading.Event()
        # the source files as they were when the upload started
        self.source_states: dict[Path, tuple[int, int]] = {}

    def update_progress(self) -> None:
        spinner = next(self.spinner_iter)

        bytes_denominator = self.total_bytes or float("inf")
        percent = int(100 * self.uploaded_bytes / bytes_denominator)

        display_file = format_filename(self.current_file)

        uploaded_mb = self.uploaded_bytes / (1024 * 1024)
        total_mb = self.total_bytes / (1024 * 1024)
        size_str = f"({uploaded_mb:.1f}MB/{total_mb:.1f}MB)"

        elapsed = time.time() - self.start_time
        speed_str = ""
        if elapsed > 0.5 and self.uploaded_bytes > 0:
            speed_kbps = self.uploaded_bytes / elapsed / 1024
            speed_str = f"{speed_kbps:.1f} KB/s - "
            if speed_kbps > 1024:
                speed_str = f"{(speed_kbps / 1024):.1f} MB/s - "

        msg = f"{spinner} {percent}% - {speed_str}{display_file} {size_str} ({self.completed_files}/{self.total_files} files)"

        # \r moves cursor to start of line, \033[K clears from cursor to end of line.
        # Use the builtin print (rich's print strips the \r) so the line updates
        # in-place instead of appending each progress update.
        print(f"\r{msg}\033[K", end="", flush=True)  # noqa: T201

    async def increment_progress(self, bytes_count: int, filename: str = "", file_complete: bool = False) -> None:
        async with self.progress_lock:
            if bytes_count > 0:
                self.uploaded_bytes += bytes_count
            if DEBUG:
                log_debug(f"bytes_count={bytes_count}, total={self.uploaded_bytes}")
            if file_complete:
                self.completed_files += 1
            if filename:
                self.current_file = filename
            self.update_progress()

    async def spinner_updater(self) -> None:
        while self.spinner_running:
            async with self.progress_lock:
                self.update_progress()
            await asyncio.sleep(0.1)

    async def upload_files(self, source_path: Path, remote_prefix: str) -> None:
        """Upload all files from source directory with progress tracking"""
        # these require a running event loop
        self.semaphore = asyncio.Semaphore(UPLOAD_CONCURRENCY_LIMIT)
        self.hash_semaphore = asyncio.Semaphore(HASH_CONCURRENCY_LIMIT)
        self.memory_semaphore = asyncio.Semaphore(MAX_IN_MEMORY_CHUNKS)
        self.progress_lock = asyncio.Lock()
        self.source_states = file_states(source_path)
        files_to_upload: list[tuple[Path, str, int]] = [
            (file_path, f"{remote_prefix}/{file_path.relative_to(source_path).as_posix()}", size)
            for file_path, (size, _) in self.source_states.items()
        ]

        if not files_to_upload:
            raise ValueError(f"No files found in {source_path}")

        files_to_upload.sort(key=lambda x: x[2], reverse=True)

        self.total_bytes = sum(size for _, _, size in files_to_upload)
        self.total_files = len(files_to_upload)
        spinner_task = asyncio.create_task(self.spinner_updater())
        async with httpx.AsyncClient(timeout=300.0) as self.http_client:
            tasks = [asyncio.create_task(self.upload_file_with_retry(fp, rp, fs)) for fp, rp, fs in files_to_upload]
            try:
                await asyncio.gather(*tasks)
            finally:
                # When a file fails, or the upload is cancelled, the other files stop at once. The error is
                # not held back until the files that are being hashed are done, which can take minutes
                self.stopped.set()
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                self.spinner_running = False
                await spinner_task
                # The progress line is rewritten in place and has no line break of its own. What is printed
                # after it, the outcome or the error that ended the upload, starts on a line of its own
                print()  # noqa: T201

        # Each file was as it was at the start when it was read. If the directory is still what it was
        # then, what was uploaded is the directory as it is now, and not a mix of two states of it
        try:
            states = file_states(source_path)
        except OSError:  # a file was removed while they were listed
            states = {}
        if states != self.source_states:
            changed = sorted(
                path.relative_to(source_path).as_posix()
                for path in self.source_states.keys() | states.keys()
                if self.source_states.get(path) != states.get(path)
            )
            more = f" and {len(changed) - 3} more" if len(changed) > 3 else ""
            raise SourceChangedError(
                f"{source_path} changed while it was being uploaded ({', '.join(changed[:3])}{more})"
            )

        elapsed_time = time.time() - self.start_time
        rich_print(f"\N{CHECK MARK} Upload completed in {elapsed_time:.1f} seconds")

    def check_unchanged(self, file_path: Path) -> None:
        """Fail the upload if a file is not as it was when the upload started.

        A file is checked once it has been read: what was read is then what the file held all along, and
        the hash it is uploaded with is the hash of what is uploaded.
        """
        try:
            stat = file_path.stat()
        except OSError:
            state = None
        else:
            state = (stat.st_size, stat.st_mtime_ns)
        if state != self.source_states[file_path]:
            raise SourceChangedError(f"{file_path} changed while it was being uploaded")

    async def upload_file_with_retry(self, file_path: Path, remote_path: str, file_size: int) -> None:
        multipart = file_size >= self.multipart_threshold
        file_hash = ""
        if multipart:
            # A multipart upload is given the hash before its first part, so a large file is read twice: to
            # hash it, which happens while other files upload, and then to upload it. Only a file that
            # storage does not have is read the second time.
            async with self.hash_semaphore:
                await self.increment_progress(0, f"{remote_path} (hashing)")
                file_hash = await asyncio.to_thread(content_hash, file_path, self.stopped)
            self.check_unchanged(file_path)
            if file_hash in self.stored:
                await self._copy(self.stored[file_hash], remote_path, file_size)
                return

        stored_at: str | None = None
        for attempt in range(MAX_UPLOAD_RETRIES):
            # Snapshot progress before attempt
            async with self.progress_lock:
                snapshot_bytes = self.uploaded_bytes

            try:
                if multipart:
                    await self._upload_file_multipart(file_path, remote_path, file_size, file_hash)
                else:
                    stored_at = await self._upload_file_simple(file_path, remote_path, file_size)
                break
            except Exception as e:
                # another attempt cannot upload a file that is no longer what the upload started with
                self.check_unchanged(file_path)
                # Rollback to snapshot on failure
                async with self.progress_lock:
                    self.uploaded_bytes = snapshot_bytes
                if attempt == MAX_UPLOAD_RETRIES - 1:
                    raise RuntimeError(
                        f"Failed to upload {remote_path} after {MAX_UPLOAD_RETRIES} attempts: {e}"
                    ) from e
                await asyncio.sleep(1 * (attempt + 1))

        if stored_at is not None:
            await self._copy(stored_at, remote_path, file_size)

    async def _copy(self, stored_at: str, remote_path: str, file_size: int) -> None:
        """Have storage copy the content it has at stored_at to remote_path, in place of an upload of the file"""
        assert self.copy is not None
        await self.increment_progress(0, f"{remote_path} (copying in storage)")
        await self.copy(stored_at, remote_path)
        await self.increment_progress(file_size, remote_path, file_complete=True)

    async def _upload_file_simple(
        self,
        file_path: Path,
        remote_path: str,
        file_size: int,
    ) -> str | None:
        """Upload a single file using simple upload, unless storage already has its content: returns where"""
        async with self.semaphore:
            # read once, and hashed from memory
            file_data, file_hash = await asyncio.to_thread(read_with_hash, file_path)
            self.check_unchanged(file_path)
            if file_hash in self.stored:
                return self.stored[file_hash]

            response = self.client._client.post(
                "/v1/storage/upload-request",
                json={"filename": remote_path, "content_hash": file_hash},
                headers=self.client.auth_headers,
            )
            response.raise_for_status()
            upload_data = response.json()

            upload_url = upload_data["upload_url"]["url"]
            method = upload_data["upload_url"]["method"]
            headers = upload_data["upload_url"].get("headers", {})

            try:
                resp = await self.http_client.request(method, upload_url, content=file_data, headers=headers)
                resp.raise_for_status()
            except Exception as e:
                raise RuntimeError(f"Failed to upload {remote_path}: {e}") from e

            await self.increment_progress(max(file_size, 1), remote_path, file_complete=True)
            return None

    async def _upload_file_multipart(
        self,
        file_path: Path,
        remote_path: str,
        file_size: int,
        file_hash: str,
    ) -> None:
        """Upload a file using multipart upload"""
        parts_count = (file_size + self.chunk_size - 1) // self.chunk_size

        response = self.client._client.post(
            "/v1/storage/multipart/init",
            json={"filename": remote_path, "parts_count": parts_count, "content_hash": file_hash},
            headers=self.client.auth_headers,
        )
        response.raise_for_status()
        init_data = response.json()

        upload_id = init_data["upload_id"]
        part_urls = init_data["part_upload_urls"]

        try:
            completed_parts = await self._upload_parts(file_path, part_urls)
            # the parts are not made into a file if they are not what was hashed
            self.check_unchanged(file_path)

            self.client._client.post(
                "/v1/storage/multipart/complete",
                json={
                    "filename": remote_path,
                    "upload_id": upload_id,
                    "parts": completed_parts,
                },
                headers=self.client.auth_headers,
            )

            await self.increment_progress(0, remote_path, file_complete=True)
        except BaseException:  # a cancelled upload is aborted too
            try:
                self.client._client.post(
                    "/v1/storage/multipart/abort",
                    json={"filename": remote_path, "upload_id": upload_id},
                    headers=self.client.auth_headers,
                )
            except Exception as e:
                rich_print(f"[red]Failed to abort multipart upload request: {repr(e)}[/red]", file=sys.stderr)
            raise

    async def _upload_parts(
        self,
        file_path: Path,
        part_urls: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Upload file parts concurrently.

        Chunks are read sequentially and handed to upload tasks already in
        memory, so an upload never waits on disk. ``self.memory_semaphore``
        bounds how many part-sized chunks are resident at once (globally, across
        all files): a slot is reserved before a chunk is read and released once
        its upload finishes, so peak memory stays bounded by
        ``MAX_IN_MEMORY_CHUNKS * chunk_size`` instead of growing with file size.
        """

        async def upload_part(part_info: dict[str, Any], data: bytes) -> dict[str, Any]:
            err = None
            try:
                async with self.semaphore:
                    part_number = part_info["part_number"]
                    url = part_info["url"]
                    method = part_info["method"]
                    headers = part_info.get("headers", {})

                    part_size = len(data)

                    for attempt in range(MAX_UPLOAD_RETRIES):
                        try:
                            response = await self.http_client.request(method, url, content=data, headers=headers)
                            response.raise_for_status()
                            etag = response.headers.get("ETag", "").strip('"')
                            await self.increment_progress(
                                part_size,
                                f"{file_path.name} (part {part_number}/{len(part_urls)})",
                            )
                            return {"part_number": part_number, "etag": etag}
                        except Exception as e:
                            err = e
                            if attempt < MAX_UPLOAD_RETRIES - 1:
                                await asyncio.sleep(1 * (attempt + 1))
                    raise RuntimeError(f"Failed to upload part {part_number}: {err}")
            finally:
                self.memory_semaphore.release()

        tasks: list[asyncio.Task[dict[str, Any]]] = []
        with open(file_path, "rb") as f:
            for part_info in part_urls:
                # block until a slot frees, bounding chunks read ahead of uploads
                await self.memory_semaphore.acquire()
                try:
                    data = await asyncio.to_thread(f.read, self.chunk_size)
                except BaseException:
                    self.memory_semaphore.release()
                    raise
                tasks.append(asyncio.create_task(upload_part(part_info, data)))

        completed_parts = await asyncio.gather(*tasks)
        return sorted(completed_parts, key=lambda x: x["part_number"])
