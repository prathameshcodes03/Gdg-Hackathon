"""Regressions for anonymous patient creation vs. voice identity enrollment.

The public ``POST /api/patients`` endpoint is intentionally backward compatible:
re-posting an existing name + phone returns the same record without a new token.
It must **never** assign or overwrite ``date_of_birth`` on that existing record,
because the agent gateway treats name + DOB + phone as the identity proof. Once
the anonymous hole is closed, a legacy NULL-DOB record stays fail-closed for the
voice agent and can only be onboarded by authenticated clinic staff.
"""
from datetime import date

from sqlalchemy import select

from app.models.audit_log import AuditLog
from app.models.patient import Patient
from tests._helpers import make_admin, make_patient_with_user


def _verify(client, *, name: str, phone: str, dob: str) -> dict:
    response = client.post(
        "/api/agent/identity/verify",
        json={"name": name, "phone": phone, "dob": dob},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _create(client, *, name: str, phone: str, dob: str | None = None) -> dict:
    body = {"full_name": name, "contact_number": phone}
    if dob is not None:
        body["date_of_birth"] = dob
    response = client.post("/api/patients", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _admin_token(client, db) -> str:
    make_admin(db, email="admin@example.invalid", password="AdminPass123")
    response = client.post(
        "/api/auth/login",
        json={"email": "admin@example.invalid", "password": "AdminPass123"},
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _stored_dob(db, patient_id: int) -> date | None:
    db.expire_all()
    patient = db.get(Patient, patient_id)
    assert patient is not None
    return patient.date_of_birth


# ── Anonymous creation must not enroll/overwrite an existing identity ──
def test_anonymous_create_cannot_fill_dob_on_existing_null_record(client, db):
    created = _create(client, name="Legacy Patient", phone="+919876545001")
    assert created["created"] is True
    patient_id = created["id"]

    again = _create(
        client, name="Legacy Patient", phone="+919876545001", dob="1987-04-12"
    )
    assert again["id"] == patient_id
    assert again["created"] is False
    assert again["patient_access_token"] is None
    # The supplied DOB was ignored: the record still has no identity proof.
    assert _stored_dob(db, patient_id) is None

    blocked = _verify(client, name="Legacy Patient", phone="+919876545001", dob="1987-04-12")
    assert blocked["verified"] is False
    assert blocked.get("handoff_required") is True
    assert "token" not in blocked


def test_anonymous_create_cannot_overwrite_existing_dob(client, db):
    created = _create(
        client, name="Known Patient", phone="+919876545002", dob="1987-04-12"
    )
    patient_id = created["id"]
    assert _stored_dob(db, patient_id) == date(1987, 4, 12)

    again = _create(
        client, name="Known Patient", phone="+919876545002", dob="1990-01-01"
    )
    assert again["id"] == patient_id
    assert again["created"] is False
    assert _stored_dob(db, patient_id) == date(1987, 4, 12)

    # The original DOB still verifies; the attempted replacement does not.
    verified = _verify(client, name="Known Patient", phone="+919876545002", dob="1987-04-12")
    assert verified["verified"] is True
    assert verified["customer_id"] == str(patient_id)

    rejected = _verify(client, name="Known Patient", phone="+919876545002", dob="1990-01-01")
    assert rejected["verified"] is False
    assert "token" not in rejected


def test_new_patient_with_dob_is_verifiable(client, db):
    created = _create(
        client, name="New Patient", phone="+919876545003", dob="1995-09-09"
    )
    assert created["created"] is True
    assert created["patient_access_token"]
    assert _stored_dob(db, created["id"]) == date(1995, 9, 9)

    verified = _verify(client, name="New Patient", phone="+919876545003", dob="1995-09-09")
    assert verified["verified"] is True
    assert verified["customer_id"] == str(created["id"])
    assert verified["token"]


def test_anonymous_identity_dedupe_uses_the_voice_normalization(client, db):
    """Formatting differences must not create a second, DOB-bearing identity."""
    patient = Patient(
        full_name="Formatting Case",
        contact_number="+91 98765 45004",
        access_token_hash="0" * 64,
        phone_normalized=None,
        name_normalized=None,
    )
    db.add(patient)
    db.commit()
    patient_id = patient.id

    again = _create(
        client, name="  formatting   case ", phone="9876545004", dob="1980-02-02"
    )
    assert again["id"] == patient_id
    assert again["created"] is False
    assert _stored_dob(db, patient_id) is None

    # The same formatting-insensitive keys drive the voice lookup.
    blocked = _verify(client, name="Formatting Case", phone="+919876545004", dob="1980-02-02")
    assert blocked["verified"] is False
    assert blocked.get("handoff_required") is True


def test_ambiguous_same_identity_duplicates_never_receive_a_new_dob(client, db):
    """A duplicate NULL-DOB record cannot be converted into a verified identity."""
    phone = "+919876545005"
    digits = "9876545005"
    for dob in (None, date(1987, 4, 12)):
        db.add(
            Patient(
                full_name="Twin Identity",
                contact_number=phone,
                access_token_hash="0" * 64,
                date_of_birth=dob,
                phone_normalized=digits,
                name_normalized="twin identity",
            )
        )
    db.commit()

    again = _create(client, name="Twin Identity", phone=phone, dob="2000-12-12")
    assert again["created"] is False
    db.expire_all()
    dobs = sorted(
        (p.date_of_birth for p in db.scalars(select(Patient)).all() if p.full_name == "Twin Identity"),
        key=lambda value: (value is None, value or date.min),
    )
    assert dobs == [date(1987, 4, 12), None]

    # The DOB-bearing duplicate verifies; the anonymous third DOB does not.
    assert _verify(client, name="Twin Identity", phone=phone, dob="1987-04-12")["verified"] is True
    assert _verify(client, name="Twin Identity", phone=phone, dob="2000-12-12")["verified"] is False


# ── Staff enrollment replaces the closed anonymous onboarding path ──
def test_admin_fills_a_legacy_null_dob(client, db):
    created = _create(client, name="Staff Enroll", phone="+919876545006")
    patient_id = created["id"]
    assert _stored_dob(db, patient_id) is None
    token = _admin_token(client, db)

    response = client.patch(
        f"/api/admin/patients/{patient_id}/date-of-birth",
        headers={"Authorization": f"Bearer {token}"},
        json={"date_of_birth": "1987-04-12"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["patient_id"] == patient_id
    assert body["enrolled"] is True
    assert _stored_dob(db, patient_id) == date(1987, 4, 12)

    verified = _verify(client, name="Staff Enroll", phone="+919876545006", dob="1987-04-12")
    assert verified["verified"] is True
    assert verified["customer_id"] == str(patient_id)

    audit = db.scalars(
        select(AuditLog).where(AuditLog.action == "PATIENT_DOB_ENROLLED_BY_ADMIN")
    ).first()
    assert audit is not None
    assert "1987-04-12" not in (audit.details or "")


def test_admin_enrollment_is_fill_only_and_idempotent(client, db):
    created = _create(
        client, name="Fill Only", phone="+919876545007", dob="1987-04-12"
    )
    patient_id = created["id"]
    token = _admin_token(client, db)

    same = client.patch(
        f"/api/admin/patients/{patient_id}/date-of-birth",
        headers={"Authorization": f"Bearer {token}"},
        json={"date_of_birth": "1987-04-12"},
    )
    assert same.status_code == 200, same.text
    assert same.json()["enrolled"] is False

    changed = client.patch(
        f"/api/admin/patients/{patient_id}/date-of-birth",
        headers={"Authorization": f"Bearer {token}"},
        json={"date_of_birth": "1990-01-01"},
    )
    assert changed.status_code == 409, changed.text
    assert _stored_dob(db, patient_id) == date(1987, 4, 12)


def test_admin_enrollment_requires_admin_role(client, db):
    created = _create(client, name="Role Check", phone="+919876545008")
    patient_id = created["id"]

    assert client.patch(
        f"/api/admin/patients/{patient_id}/date-of-birth",
        json={"date_of_birth": "1987-04-12"},
    ).status_code == 401

    make_patient_with_user(
        db, name="Role Patient", phone="+919876545009", email="role@example.invalid",
        password="StrongPass123",
    )
    login = client.post(
        "/api/auth/login",
        json={"email": "role@example.invalid", "password": "StrongPass123"},
    )
    assert login.status_code == 200, login.text
    patient_token = login.json()["access_token"]
    assert client.patch(
        f"/api/admin/patients/{patient_id}/date-of-birth",
        headers={"Authorization": f"Bearer {patient_token}"},
        json={"date_of_birth": "1987-04-12"},
    ).status_code == 403
    assert _stored_dob(db, patient_id) is None


def test_admin_enrollment_unknown_patient_is_404(client, db):
    token = _admin_token(client, db)
    response = client.patch(
        "/api/admin/patients/999999/date-of-birth",
        headers={"Authorization": f"Bearer {token}"},
        json={"date_of_birth": "1987-04-12"},
    )
    assert response.status_code == 404
