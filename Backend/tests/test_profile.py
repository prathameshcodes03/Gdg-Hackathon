import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.exceptions import ImageStorageError
from app.models.user import User
from tests._helpers import make_patient_with_user


def _token(client, email):
    response = client.post("/api/auth/login", json={"email": email, "password": "StrongPassword123"})
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def _configure_imagekit(monkeypatch):
    monkeypatch.setenv("IMAGEKIT_PUBLIC_KEY", "public_test")
    monkeypatch.setenv("IMAGEKIT_PRIVATE_KEY", "private_test")
    monkeypatch.setenv("IMAGEKIT_URL_ENDPOINT", "https://ik.imagekit.io/test_account")
    get_settings.cache_clear()


def _image_metadata(file_id, file_name, *, mime="image/png", size=2048):
    return {
        "fileId": file_id,
        "name": file_name,
        "fileType": "image",
        "mime": mime,
        "size": size,
        "url": f"https://ik.imagekit.io/test_account/dentora/avatars/{file_name}",
        "filePath": f"/dentora/avatars/{file_name}",
    }


@pytest.fixture(autouse=True)
def clear_settings_cache():
    yield
    get_settings.cache_clear()


def test_profile_requires_authentication(client):
    assert client.get("/api/profile").status_code == 401
    assert client.post("/api/profile/avatar/upload-auth", json={"content_type": "image/png"}).status_code == 401
    assert client.put("/api/profile/avatar", json={"file_id": "x", "upload_token": "x" * 24}).status_code == 401
    assert client.delete("/api/profile/avatar").status_code == 401


def test_profile_retrieval_name_edit_and_me_sync(client, db):
    make_patient_with_user(db, name="Profile Person", email="profile@example.invalid", password="StrongPassword123")
    token = _token(client, "profile@example.invalid")
    headers = _headers(token)
    profile = client.get("/api/profile", headers=headers)
    assert profile.status_code == 200
    assert profile.json()["full_name"] == "Profile Person"
    assert profile.json()["avatar_url"] is None
    updated = client.patch("/api/profile", headers=headers, json={"full_name": "Updated Person"})
    assert updated.status_code == 200
    assert updated.json()["full_name"] == "Updated Person"
    assert client.get("/api/auth/me", headers=headers).json()["full_name"] == "Updated Person"


def test_avatar_upload_auth_and_valid_upload_persist(client, db, monkeypatch):
    from app.services import imagekit_service

    make_patient_with_user(db, email="avatar@example.invalid", password="StrongPassword123")
    headers = _headers(_token(client, "avatar@example.invalid"))
    _configure_imagekit(monkeypatch)
    auth = client.post("/api/profile/avatar/upload-auth", headers=headers, json={"content_type": "image/png"})
    assert auth.status_code == 200, auth.text
    upload = auth.json()
    assert upload["public_key"] == "public_test"
    assert upload["signature"] and upload["token"]
    assert "private_test" not in auth.text
    monkeypatch.setattr(imagekit_service, "_api_request", lambda method, path: _image_metadata("file-1", upload["file_name"]) if method == "GET" else None)
    saved = client.put("/api/profile/avatar", headers=headers, json={"file_id": "file-1", "upload_token": upload["token"]})
    assert saved.status_code == 200, saved.text
    assert saved.json()["avatar_url"].endswith(upload["file_name"])
    # Same persisted profile is returned after a new request/page refresh.
    assert client.get("/api/profile", headers=headers).json()["avatar_url"] == saved.json()["avatar_url"]
    db.expire_all()
    user = db.scalars(select(User).where(User.email == "avatar@example.invalid")).one()
    assert user.avatar_file_id == "file-1"


def test_invalid_type_and_oversized_metadata_are_rejected(client, db, monkeypatch):
    from app.services import imagekit_service

    make_patient_with_user(db, email="invalidavatar@example.invalid", password="StrongPassword123")
    headers = _headers(_token(client, "invalidavatar@example.invalid"))
    _configure_imagekit(monkeypatch)
    invalid = client.post("/api/profile/avatar/upload-auth", headers=headers, json={"content_type": "image/gif"})
    assert invalid.status_code == 422

    auth = client.post("/api/profile/avatar/upload-auth", headers=headers, json={"content_type": "image/png"}).json()
    monkeypatch.setattr(imagekit_service, "_api_request", lambda _method, _path: _image_metadata("large", auth["file_name"], size=5 * 1024 * 1024 + 1))
    response = client.put("/api/profile/avatar", headers=headers, json={"file_id": "large", "upload_token": auth["token"]})
    assert response.status_code == 400
    assert "5 MB" in response.json()["error"]["message"]

    auth = client.post("/api/profile/avatar/upload-auth", headers=headers, json={"content_type": "image/png"}).json()
    monkeypatch.setattr(imagekit_service, "_api_request", lambda _method, _path: _image_metadata("wrong-type", auth["file_name"], mime="image/gif"))
    wrong_type = client.put("/api/profile/avatar", headers=headers, json={"file_id": "wrong-type", "upload_token": auth["token"]})
    assert wrong_type.status_code == 400
    assert "JPEG, PNG, and WebP" in wrong_type.json()["error"]["message"]


def test_failed_imagekit_lookup_and_wrong_user_upload_rejected(client, db, monkeypatch):
    from app.services import imagekit_service

    make_patient_with_user(db, email="owner@example.invalid", password="StrongPassword123")
    make_patient_with_user(db, email="other@example.invalid", password="StrongPassword123")
    owner_headers = _headers(_token(client, "owner@example.invalid"))
    other_headers = _headers(_token(client, "other@example.invalid"))
    _configure_imagekit(monkeypatch)
    auth = client.post("/api/profile/avatar/upload-auth", headers=owner_headers, json={"content_type": "image/jpeg"}).json()
    cross_user = client.put("/api/profile/avatar", headers=other_headers, json={"file_id": "owner-file", "upload_token": auth["token"]})
    assert cross_user.status_code == 400

    auth = client.post("/api/profile/avatar/upload-auth", headers=owner_headers, json={"content_type": "image/jpeg"}).json()
    def fail_imagekit(*_args):
        raise ImageStorageError("ImageKit is temporarily unavailable.")
    monkeypatch.setattr(imagekit_service, "_api_request", fail_imagekit)
    failed = client.put("/api/profile/avatar", headers=owner_headers, json={"file_id": "failed-file", "upload_token": auth["token"]})
    assert failed.status_code == 503
    assert "ImageKit" in failed.json()["error"]["message"]


def test_replacement_and_removal_clean_up_previous_image(client, db, monkeypatch):
    from app.services import imagekit_service

    make_patient_with_user(db, email="replace@example.invalid", password="StrongPassword123")
    headers = _headers(_token(client, "replace@example.invalid"))
    user = db.scalars(select(User).where(User.email == "replace@example.invalid")).one()
    user.avatar_file_id = "previous-file"
    user.avatar_url = "https://ik.imagekit.io/test_account/previous.png"
    db.commit()
    _configure_imagekit(monkeypatch)
    auth = client.post("/api/profile/avatar/upload-auth", headers=headers, json={"content_type": "image/webp"}).json()
    deleted = []
    def mocked_api(method, path):
        if method == "GET":
            return _image_metadata("replacement-file", auth["file_name"], mime="image/webp")
        deleted.append(path)
        return None
    monkeypatch.setattr(imagekit_service, "_api_request", mocked_api)
    replaced = client.put("/api/profile/avatar", headers=headers, json={"file_id": "replacement-file", "upload_token": auth["token"]})
    assert replaced.status_code == 200, replaced.text
    assert deleted == ["/files/previous-file"]
    removed = client.delete("/api/profile/avatar", headers=headers)
    assert removed.status_code == 200
    assert removed.json()["avatar_url"] is None
    assert deleted[-1] == "/files/replacement-file"
