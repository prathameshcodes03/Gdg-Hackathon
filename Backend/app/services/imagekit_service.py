"""ImageKit upload signing, asset validation, and best-effort cleanup."""
import base64
import hashlib
import hmac
import json
import secrets
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import DatabaseError, ImageStorageError, ValidationError
from app.models.avatar_upload_challenge import AvatarUploadChallenge
from app.models.user import User

MAX_AVATAR_BYTES = 5 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
CHALLENGE_TTL_SECONDS = 8 * 60


def _settings():
    settings = get_settings()
    if not settings.imagekit_public_key or not settings.imagekit_private_key or not settings.imagekit_url_endpoint:
        raise ImageStorageError(
            "ImageKit is not configured. Set IMAGEKIT_PUBLIC_KEY, IMAGEKIT_PRIVATE_KEY, and IMAGEKIT_URL_ENDPOINT in Backend/.env."
        )
    return settings


def _api_request(method: str, path: str) -> dict | None:
    settings = _settings()
    credentials = base64.b64encode(f"{settings.imagekit_private_key}:".encode()).decode("ascii")
    request = Request(
        f"https://api.imagekit.io/v1{path}",
        headers={"Authorization": f"Basic {credentials}", "Accept": "application/json"},
        method=method,
    )
    try:
        with urlopen(request, timeout=12) as response:
            if method == "DELETE" or response.status == 204:
                return None
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise ImageStorageError("ImageKit could not process this profile image.") from exc
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        raise ImageStorageError("ImageKit is temporarily unavailable. Please try again.") from exc


def create_upload_auth(db: Session, user: User, content_type: str) -> dict:
    if content_type not in ALLOWED_IMAGE_TYPES:
        raise ValidationError("Choose a JPEG, PNG, or WebP image.")
    settings = _settings()
    token = secrets.token_urlsafe(32)
    expire = int(time.time()) + CHALLENGE_TTL_SECONDS
    signature = hmac.new(
        settings.imagekit_private_key.encode("utf-8"),
        f"{token}{expire}".encode("utf-8"),
        hashlib.sha1,
    ).hexdigest()
    extension = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}[content_type]
    file_name = f"avatar_{secrets.token_hex(16)}.{extension}"
    challenge = AvatarUploadChallenge(
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        user_id=user.id,
        expected_file_name=file_name,
        expires_at=datetime.fromtimestamp(expire, tz=timezone.utc),
    )
    try:
        db.execute(delete(AvatarUploadChallenge).where(
            AvatarUploadChallenge.expires_at <= datetime.now(timezone.utc),
        ))
        db.add(challenge)
        db.commit()
    except Exception as exc:
        db.rollback()
        raise DatabaseError("Could not prepare the profile image upload.") from exc
    return {
        "public_key": settings.imagekit_public_key,
        "url_endpoint": settings.imagekit_url_endpoint.rstrip("/"),
        "token": token,
        "expire": expire,
        "signature": signature,
        "file_name": file_name,
    }


def validate_uploaded_avatar(db: Session, user: User, file_id: str, upload_token: str) -> dict:
    token_hash = hashlib.sha256(upload_token.encode()).hexdigest()
    challenge = db.get(AvatarUploadChallenge, token_hash)
    now = datetime.now(timezone.utc)
    if not challenge or challenge.user_id != user.id or challenge.expires_at <= now:
        raise ValidationError("This upload authorization expired. Please select the image again.")

    metadata = _api_request("GET", f"/files/{quote(file_id, safe='')}/details")
    if not isinstance(metadata, dict) or metadata.get("fileId") != file_id:
        raise ImageStorageError("ImageKit did not return valid file metadata.")
    if metadata.get("name") != challenge.expected_file_name:
        raise ValidationError("This image was not uploaded with your current upload authorization.")
    if metadata.get("fileType") != "image" or metadata.get("mime") not in ALLOWED_IMAGE_TYPES:
        raise ValidationError("Only JPEG, PNG, and WebP image files can be used as profile pictures.")
    size = metadata.get("size")
    if not isinstance(size, int) or size <= 0 or size > MAX_AVATAR_BYTES:
        raise ValidationError("Profile images must be 5 MB or smaller.")
    endpoint = urlsplit(get_settings().imagekit_url_endpoint or "")
    asset_url = urlsplit(metadata.get("url", ""))
    if (
        endpoint.scheme != "https"
        or asset_url.scheme != "https"
        or asset_url.hostname != endpoint.hostname
        or not asset_url.path.startswith(endpoint.path.rstrip("/") + "/")
        or metadata.get("filePath") != f"/dentora/avatars/{challenge.expected_file_name}"
    ):
        raise ValidationError("The uploaded image is outside the Dentora avatar library.")
    return {"challenge": challenge, "url": metadata["url"], "file_id": file_id}


def delete_imagekit_asset(file_id: str | None) -> None:
    if not file_id:
        return
    _api_request("DELETE", f"/files/{quote(file_id, safe='')}")


def save_avatar(db: Session, user: User, file_id: str, upload_token: str) -> str | None:
    verified = validate_uploaded_avatar(db, user, file_id, upload_token)
    old_file_id = user.avatar_file_id
    user.avatar_file_id = file_id
    user.avatar_url = verified["url"]
    db.delete(verified["challenge"])
    try:
        db.commit()
        db.refresh(user)
    except Exception as exc:
        db.rollback()
        raise DatabaseError("Could not save the profile image.") from exc
    return old_file_id if old_file_id != file_id else None


def remove_avatar(db: Session, user: User) -> str | None:
    old_file_id = user.avatar_file_id
    user.avatar_file_id = None
    user.avatar_url = None
    try:
        db.commit()
        db.refresh(user)
    except Exception as exc:
        db.rollback()
        raise DatabaseError("Could not remove the profile image.") from exc
    return old_file_id


def best_effort_delete(file_id: str | None) -> None:
    try:
        delete_imagekit_asset(file_id)
    except ImageStorageError:
        # Database state is already correct; an orphan in ImageKit is preferable
        # to retaining an inaccessible avatar in the user's profile.
        return
