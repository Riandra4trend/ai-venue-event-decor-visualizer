"""S3-compatible storage backend (Cloudflare R2, DigitalOcean Spaces, AWS S3, MinIO).

``boto3`` is imported lazily when the backend is constructed; a missing bucket setting or a missing
``boto3`` raises ``ProviderUnavailable("storage.unavailable")`` (503). The client only sees the generic
message, the cause is logged. Objects are served through the same signed ``/files/{key}`` proxy as local
storage, so URLs and authorisation are identical for both backends.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from app.core.errors import NotFound, ProviderUnavailable
from app.core.security import build_signed_url
from app.storage.base import guess_content_type, validate_key

log = logging.getLogger(__name__)


class S3Storage:
    """Objects in an S3 bucket (AWS S3, MinIO, Cloudflare R2, …)."""

    backend = "s3"

    def __init__(
        self,
        bucket: str | None,
        *,
        region: str | None = None,
        endpoint_url: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
        client: Any = None,
    ) -> None:
        if not bucket:
            log.error("S3 storage is not configured: S3_BUCKET is empty")
            raise ProviderUnavailable("storage.unavailable")
        self.bucket = bucket
        if client is not None:
            self._client = client
            self._client_errors: tuple[type[BaseException], ...] = (Exception,)
            return
        try:
            import boto3
            from botocore.exceptions import ClientError
        except ImportError as exc:
            log.error("S3 storage needs boto3, which is not installed (%s)", type(exc).__name__)
            raise ProviderUnavailable("storage.unavailable") from exc
        self._client = boto3.client(
            "s3",
            region_name=region or None,
            endpoint_url=endpoint_url or None,
            aws_access_key_id=access_key or None,
            aws_secret_access_key=secret_key or None,
        )
        self._client_errors = (ClientError,)

    @staticmethod
    def _is_missing(exc: BaseException) -> bool:
        response = getattr(exc, "response", None) or {}
        code = str((response.get("Error") or {}).get("Code", ""))
        status = (response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
        return code in {"404", "NoSuchKey", "NotFound"} or status == 404

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        validate_key(key)
        self._client.put_object(Bucket=self.bucket, Key=key, Body=bytes(data), ContentType=content_type)

    def get(self, key: str) -> bytes:
        validate_key(key)
        try:
            response = self._client.get_object(Bucket=self.bucket, Key=key)
        except self._client_errors as exc:
            if self._is_missing(exc):
                raise NotFound("files.not_found") from None
            raise
        return response["Body"].read()

    def exists(self, key: str) -> bool:
        validate_key(key)
        try:
            self._client.head_object(Bucket=self.bucket, Key=key)
        except self._client_errors as exc:
            if self._is_missing(exc):
                return False
            raise
        return True

    def delete(self, key: str) -> None:
        validate_key(key)
        try:
            self._client.delete_object(Bucket=self.bucket, Key=key)
        except self._client_errors as exc:
            if not self._is_missing(exc):
                raise

    def local_path(self, key: str) -> Path | None:
        validate_key(key)
        return None

    def url(self, key: str, ttl: int | None = None, download_name: str | None = None) -> str:
        validate_key(key)
        return build_signed_url(key, ttl, download_name)

    def absolute_url(self, key: str, ttl: int | None = None, download_name: str | None = None) -> str:
        validate_key(key)
        return build_signed_url(key, ttl, download_name, absolute=True)

    def content_type(self, key: str) -> str:
        validate_key(key)
        try:
            head = self._client.head_object(Bucket=self.bucket, Key=key)
            stored = head.get("ContentType")
            if stored and stored != "binary/octet-stream":
                return str(stored)
        except self._client_errors as exc:
            if not self._is_missing(exc):
                raise
        return guess_content_type(key)

    def size(self, key: str) -> int | None:
        validate_key(key)
        try:
            return int(self._client.head_object(Bucket=self.bucket, Key=key)["ContentLength"])
        except self._client_errors as exc:
            if self._is_missing(exc):
                return None
            raise

    def delete_prefix(self, prefix: str) -> int:
        """Delete every object under *prefix*; returns the number of deleted objects."""
        validate_key(prefix.rstrip("/"))
        count = 0
        paginator = self._client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix.rstrip("/") + "/"):
            objects = [{"Key": obj["Key"]} for obj in page.get("Contents", [])]
            for start in range(0, len(objects), 1000):
                chunk = objects[start : start + 1000]
                self._client.delete_objects(Bucket=self.bucket, Delete={"Objects": chunk, "Quiet": True})
                count += len(chunk)
        return count


__all__ = ["S3Storage"]
