"""Storage backends, key validation and the signed ``/files`` endpoint."""

from __future__ import annotations

import threading
from urllib.parse import parse_qs, quote, urlsplit

import pytest

from app.core.errors import NotFound, ProviderUnavailable
from app.core.security import build_signed_url, sign_file
from app.core.timeutil import unix_now
from app.storage import InvalidStorageKey, LocalStorage, get_storage, is_valid_key, join_key, reset_storage, validate_key
from app.storage.base import guess_content_type
from app.storage.s3 import S3Storage

KEY = "orgs/org1/venues/v1/photos/p1/original.jpg"


def test_local_round_trip(tmp_path):
    storage = LocalStorage(tmp_path / "store")
    assert not storage.exists(KEY)
    assert storage.local_path(KEY) is None
    storage.put(KEY, b"hello", "image/jpeg")
    assert storage.exists(KEY)
    assert storage.get(KEY) == b"hello"
    path = storage.local_path(KEY)
    assert path is not None and path.read_bytes() == b"hello"
    storage.put(KEY, b"replaced", "image/jpeg")  # atomic overwrite
    assert storage.get(KEY) == b"replaced"
    assert storage.size(KEY) == len(b"replaced")
    assert not [p for p in path.parent.iterdir() if p.name.startswith(".tmp-")]  # no temp files left
    storage.delete(KEY)
    storage.delete(KEY)  # idempotent
    assert not storage.exists(KEY)
    with pytest.raises(NotFound) as excinfo:
        storage.get(KEY)
    assert excinfo.value.code == "files.not_found" and excinfo.value.status == 404


def test_local_prefix_operations(tmp_path):
    storage = LocalStorage(tmp_path / "store")
    for name in ("a.png", "b.png", "zones/z1.png"):
        storage.put(f"orgs/o/venues/v/photos/p/{name}", b"x", "image/png")
    storage.put("orgs/o/other.txt", b"keep", "text/plain")
    assert storage.list_keys("orgs/o/venues") == [
        "orgs/o/venues/v/photos/p/a.png",
        "orgs/o/venues/v/photos/p/b.png",
        "orgs/o/venues/v/photos/p/zones/z1.png",
    ]
    assert storage.delete_prefix("orgs/o/venues/v") == 3
    assert storage.list_keys() == ["orgs/o/other.txt"]
    assert storage.delete_prefix("orgs/o/missing") == 0


def test_get_on_directory_is_not_found(tmp_path):
    storage = LocalStorage(tmp_path / "store")
    storage.put("orgs/o/x/file.bin", b"1", "application/octet-stream")
    with pytest.raises(NotFound):
        storage.get("orgs/o/x")


@pytest.mark.parametrize(
    "key",
    [
        "",
        "/abs/path.png",
        "../escape.png",
        "orgs/../../etc/passwd",
        "orgs//double.png",
        "orgs/trailing/",
        "orgs\\windows.png",
        "orgs/with space.png",
        "orgs/.hidden",
        "orgs/./x.png",
        "orgs/name.",
        "orgs/CON.png",
        "orgs/nul",
        "C:/windows/system32",
        "orgs/" + "a" * 600,
        "orgs/ümlaut.png",
        "-leading-dash",
        ".leading-dot",
    ],
)
def test_invalid_keys_are_rejected(tmp_path, key):
    assert not is_valid_key(key)
    with pytest.raises(InvalidStorageKey):
        validate_key(key)
    storage = LocalStorage(tmp_path / "store")
    with pytest.raises(InvalidStorageKey):
        storage.put(key, b"x", "text/plain")


def test_valid_keys_and_join():
    for key in (KEY, "a", "orgs/o/previews/i/clean_v2.webp", "A-b_c.d/e"):
        assert validate_key(key) == key
    assert join_key("orgs", "o1", "/assets/", "a1", "cutout.png") == "orgs/o1/assets/a1/cutout.png"
    with pytest.raises(InvalidStorageKey):
        join_key("orgs", "..", "x")


def test_content_type_guessing():
    assert guess_content_type("x/model.glb") == "model/gltf-binary"
    assert guess_content_type("x/model.usdz") == "model/vnd.usdz+zip"
    assert guess_content_type("x/photo.webp") == "image/webp"
    assert guess_content_type("x/mask") == "application/octet-stream"
    assert guess_content_type("x/mask", b"\x89PNG\r\n\x1a\n....") == "image/png"
    assert guess_content_type("x/blob", b"\xff\xd8\xff\xe0") == "image/jpeg"


def test_concurrent_writes_never_produce_partial_files(tmp_path):
    storage = LocalStorage(tmp_path / "store")
    payloads = [bytes([i]) * 200_000 for i in range(8)]
    errors: list[BaseException] = []

    def write(data: bytes) -> None:
        try:
            for _ in range(5):
                storage.put(KEY, data, "application/octet-stream")
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=write, args=(p,)) for p in payloads]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert storage.get(KEY) in payloads


def test_get_storage_follows_settings(tmp_path, monkeypatch):
    from app.core.config import reset_settings

    first = get_storage()
    assert get_storage() is first
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "elsewhere"))
    reset_settings()
    second = get_storage()
    assert second is not first
    assert second.root == (tmp_path / "elsewhere").resolve()
    reset_storage()


def test_s3_backend_reports_missing_boto3(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "boto3" or name.startswith("botocore"):
            raise ImportError("No module named 'boto3'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(ProviderUnavailable) as excinfo:
        S3Storage("bucket")
    assert excinfo.value.code == "storage.unavailable" and excinfo.value.status == 503
    with pytest.raises(ProviderUnavailable):
        S3Storage(None)


class _FakeS3:
    """Minimal in-memory stand-in for a boto3 S3 client."""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}

    class _Missing(Exception):
        def __init__(self) -> None:
            super().__init__("missing")
            self.response = {"Error": {"Code": "NoSuchKey"}, "ResponseMetadata": {"HTTPStatusCode": 404}}

    def put_object(self, Bucket, Key, Body, ContentType):  # noqa: N803 - boto3 signature
        self.objects[Key] = (Body, ContentType)

    def get_object(self, Bucket, Key):  # noqa: N803
        if Key not in self.objects:
            raise self._Missing()
        import io

        return {"Body": io.BytesIO(self.objects[Key][0])}

    def head_object(self, Bucket, Key):  # noqa: N803
        if Key not in self.objects:
            raise self._Missing()
        data, ctype = self.objects[Key]
        return {"ContentType": ctype, "ContentLength": len(data)}

    def delete_object(self, Bucket, Key):  # noqa: N803
        self.objects.pop(Key, None)


def test_s3_backend_with_fake_client():
    storage = S3Storage("bucket", client=_FakeS3())
    storage.put(KEY, b"abc", "image/jpeg")
    assert storage.exists(KEY) and storage.get(KEY) == b"abc"
    assert storage.content_type(KEY) == "image/jpeg" and storage.size(KEY) == 3
    assert storage.local_path(KEY) is None
    storage.delete(KEY)
    storage.delete(KEY)
    assert not storage.exists(KEY)
    with pytest.raises(NotFound):
        storage.get(KEY)
    assert storage.url(KEY).startswith(f"/files/{KEY}?")


# ---------------------------------------------------------------------------------------------
# signed URLs served by /files
# ---------------------------------------------------------------------------------------------
def _split(url: str) -> tuple[str, dict[str, str]]:
    parts = urlsplit(url)
    return parts.path, {k: v[0] for k, v in parse_qs(parts.query).items()}


def test_signed_url_round_trip(client):
    storage = get_storage()
    storage.put(KEY, b"\xff\xd8\xffjpeg-bytes", "image/jpeg")
    url = storage.url(KEY)
    path, query = _split(url)
    assert path == f"/files/{KEY}" and set(query) == {"exp", "sig"}
    response = client.get(url)
    assert response.status_code == 200
    assert response.content == b"\xff\xd8\xffjpeg-bytes"
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["x-content-type-options"] == "nosniff"
    cache = response.headers["cache-control"]
    assert cache.startswith("private, max-age=")
    assert 3500 <= int(cache.split("=")[1]) <= 3600
    assert "content-disposition" not in response.headers
    head = client.head(url)
    assert head.status_code == 200 and head.content == b""


def test_signed_url_expired(client):
    storage = get_storage()
    storage.put(KEY, b"x", "image/jpeg")
    exp = unix_now() - 5
    url = f"/files/{KEY}?exp={exp}&sig={sign_file(KEY, exp)}"
    response = client.get(url)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "files.expired"


@pytest.mark.parametrize("mutation", ["sig", "key", "exp", "missing_sig", "missing_exp", "bad_exp"])
def test_signed_url_tampering(client, mutation):
    storage = get_storage()
    storage.put(KEY, b"x", "image/jpeg")
    storage.put("orgs/org1/other.jpg", b"secret", "image/jpeg")
    path, query = _split(storage.url(KEY))
    if mutation == "sig":
        query["sig"] = ("A" if query["sig"][0] != "A" else "B") + query["sig"][1:]
    elif mutation == "key":
        path = "/files/orgs/org1/other.jpg"
    elif mutation == "exp":
        query["exp"] = str(int(query["exp"]) + 1000)
    elif mutation == "missing_sig":
        query.pop("sig")
    elif mutation == "missing_exp":
        query.pop("exp")
    elif mutation == "bad_exp":
        query["exp"] = "tomorrow"
    response = client.get(path, params=query)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "files.bad_signature"


def test_signed_url_download_name(client):
    storage = get_storage()
    storage.put("orgs/org1/quotes/q1/proposal.pdf", b"%PDF-1.7", "application/pdf")
    url = storage.url("orgs/org1/quotes/q1/proposal.pdf", download_name="Proposal Ayu & Budi – Merah.pdf")
    path, query = _split(url)
    assert query["dl"] == "Proposal Ayu & Budi – Merah.pdf"
    response = client.get(url)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    disposition = response.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="Proposal Ayu & Budi')
    assert "filename*=UTF-8''Proposal%20Ayu%20%26%20Budi%20%E2%80%93%20Merah.pdf" in disposition
    # changing or dropping the download name breaks the signature
    query["dl"] = "other.pdf"
    assert client.get(path, params=query).status_code == 403
    query.pop("dl")
    assert client.get(path, params=query).status_code == 403


def test_signed_url_missing_file_is_404(client):
    url = build_signed_url("orgs/org1/missing.png")
    response = client.get(url)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "files.not_found"


def test_traversal_is_rejected(client):
    exp = unix_now() + 60
    for raw in ("../secret.key", "orgs/../../x", "orgs/%2e%2e/x"):
        sig = sign_file(raw, exp)
        response = client.get(f"/files/{quote(raw, safe='/%')}?exp={exp}&sig={sig}")
        assert response.status_code in (400, 404), raw
        if response.status_code == 400:
            assert response.json()["error"]["code"] == "files.invalid_key"
    encoded = client.get(f"/files/orgs/%2E%2E/%2E%2E/secret.key?exp={exp}&sig=x")
    assert encoded.status_code == 400
    assert encoded.json()["error"]["code"] == "files.invalid_key"


def test_absolute_url_uses_public_base(client):
    storage = get_storage()
    url = storage.absolute_url(KEY, ttl=30)
    assert url.startswith("http://localhost:8100/files/")
    assert int(_split(url)[1]["exp"]) <= unix_now() + 30
