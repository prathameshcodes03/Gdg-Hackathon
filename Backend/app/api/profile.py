"""Authenticated profile and avatar management."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.exceptions import DatabaseError, ValidationError
from app.models.user import User
from app.schemas.profile import (
    AvatarSaveRequest,
    AvatarUploadAuthOut,
    AvatarUploadAuthRequest,
    ProfileOut,
    ProfileUpdate,
)
from app.services.imagekit_service import best_effort_delete, create_upload_auth, remove_avatar, save_avatar

router = APIRouter(prefix="/api/profile", tags=["Profile"])


def _full_name(user: User) -> str | None:
    if user.patient:
        return user.patient.full_name
    if user.dentist:
        return user.dentist.full_name
    return None


def _profile(user: User) -> ProfileOut:
    return ProfileOut(
        id=user.id,
        full_name=_full_name(user),
        email=user.email,
        role=user.role,
        patient_id=user.patient_id,
        dentist_id=user.dentist_id,
        is_active=user.is_active,
        created_at=user.created_at.isoformat(),
        avatar_url=user.avatar_url,
    )


@router.get("", response_model=ProfileOut)
def get_profile(user: User = Depends(get_current_user)):
    return _profile(user)


@router.patch("", response_model=ProfileOut)
def update_profile(data: ProfileUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    target = user.patient if user.role == "PATIENT" else user.dentist if user.role == "DOCTOR" else None
    if target is None:
        raise ValidationError("This account does not have an editable full name.")
    target.full_name = data.full_name
    try:
        db.commit()
        db.refresh(user)
    except Exception as exc:
        db.rollback()
        raise DatabaseError("Could not update the profile.") from exc
    return _profile(user)


@router.post("/avatar/upload-auth", response_model=AvatarUploadAuthOut)
def avatar_upload_auth(data: AvatarUploadAuthRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return create_upload_auth(db, user, data.content_type)


@router.put("/avatar", response_model=ProfileOut)
def update_avatar(data: AvatarSaveRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    previous_file_id = save_avatar(db, user, data.file_id, data.upload_token)
    best_effort_delete(previous_file_id)
    return _profile(user)


@router.delete("/avatar", response_model=ProfileOut)
def delete_avatar(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    previous_file_id = remove_avatar(db, user)
    best_effort_delete(previous_file_id)
    return _profile(user)
