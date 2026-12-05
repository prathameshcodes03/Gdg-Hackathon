from datetime import timedelta

from sqlalchemy import select

from app.models.email_verification import EmailVerification
from app.models.user import User
from app.services.auth_service import register_patient
from app.utils.datetime_utils import now_utc
from tests._helpers import _TEST_OTPS


def _request(client, email="otp@example.invalid"):
    return client.post("/api/auth/register/request-otp", json={"email": email})


def test_valid_code_registers_and_can_login(client, db):
    email = "otp@example.invalid"
    assert _request(client, email).status_code == 200
    code = _TEST_OTPS[email]
    verified = client.post("/api/auth/register/verify-otp", json={"email": email, "code": code})
    assert verified.status_code == 200
    token = verified.json()["verification_token"]
    created = client.post("/api/auth/register", json={
        "name": "OTP Patient", "email": email, "phone": "+919876543210",
        "password": "StrongPassword123", "verification_token": token,
    })
    assert created.status_code == 201, created.text
    login = client.post("/api/auth/login", json={"email": email, "password": "StrongPassword123"})
    assert login.status_code == 200
    assert db.scalars(select(User).where(User.email == email)).one()
    assert db.get(EmailVerification, email) is None


def test_incorrect_code_and_attempt_limit(client, db):
    email = "wrong@example.invalid"
    assert _request(client, email).status_code == 200
    wrong_code = "000000" if _TEST_OTPS[email] != "000000" else "000001"
    for _ in range(5):
        result = client.post("/api/auth/register/verify-otp", json={"email": email, "code": wrong_code})
        assert result.status_code == 400
    locked = client.post("/api/auth/register/verify-otp", json={"email": email, "code": _TEST_OTPS[email]})
    assert locked.status_code == 400
    assert db.get(EmailVerification, email).attempts == 5


def test_expired_code(client, db):
    email = "expired@example.invalid"
    assert _request(client, email).status_code == 200
    row = db.get(EmailVerification, email)
    row.expires_at = now_utc() - timedelta(seconds=1)
    db.commit()
    response = client.post("/api/auth/register/verify-otp", json={"email": email, "code": _TEST_OTPS[email]})
    assert response.status_code == 400
    assert "expired" in response.json()["error"]["message"].lower()


def test_verified_code_cannot_be_reused(client):
    email = "reuse@example.invalid"
    assert _request(client, email).status_code == 200
    payload = {"email": email, "code": _TEST_OTPS[email]}
    assert client.post("/api/auth/register/verify-otp", json=payload).status_code == 200
    assert client.post("/api/auth/register/verify-otp", json=payload).status_code == 400


def test_resend_cooldown_and_replaces_code(client, db):
    email = "resend@example.invalid"
    assert _request(client, email).status_code == 200
    old_code = _TEST_OTPS[email]
    limited = _request(client, email)
    assert limited.status_code == 429
    db.get(EmailVerification, email).resend_after = now_utc() - timedelta(seconds=1)
    db.commit()
    assert _request(client, email).status_code == 200
    assert _TEST_OTPS[email] != old_code
    assert client.post("/api/auth/register/verify-otp", json={"email": email, "code": old_code}).status_code == 400


def test_registration_without_verification_and_duplicate_email(client, db):
    payload = {"name": "No Verify", "email": "noverify@example.invalid", "phone": "+919876543213", "password": "StrongPassword123", "verification_token": "a" * 40}
    assert client.post("/api/auth/register", json=payload).status_code == 400
    _request(client, payload["email"])
    from tests._helpers import register_verified
    payload.pop("verification_token")
    assert register_verified(client, payload).status_code == 201
    assert _request(client, payload["email"]).status_code == 409
