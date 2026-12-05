"""The front desk must see booked slots, including AI-booked ones.

The voice agent commits through the same appointment service as the browser, so
a staff listing of `appointments` covers both. These tests pin the visibility
rules: ADMIN sees the clinic, DOCTOR sees only their own profile, and a patient
token cannot list other people's bookings.
"""

from tests._helpers import (
    dentist_id,
    future_date,
    make_admin,
    make_patient,
    make_patient_with_user,
    make_user,
    svc_id,
)


def _login(client, email, password):
    response = client.post("/api/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _admin_headers(client, db):
    make_admin(db, email="admin-list@example.invalid", password="AdminPass123")
    return _login(client, "admin-list@example.invalid", "AdminPass123")


def _book(client, *, patient_id, token, service_id, day, start, key, dentist):
    response = client.post(
        "/api/appointments",
        headers={"X-Patient-Token": token},
        json={
            "patient_id": patient_id,
            "service_id": service_id,
            "dentist_id": dentist,
            "appointment_date": day,
            "start_time": start,
            "idempotency_key": key,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["appointment"]


def test_admin_sees_a_booked_slot_with_patient_and_service(client, db):
    service = svc_id(db, "Dental consultation")
    dentist = dentist_id(db, "Dr. A")
    day = future_date(2)
    patient_id, token = make_patient(db, phone="+919876543240")
    booked = _book(
        client,
        patient_id=patient_id,
        token=token,
        service_id=service,
        day=day,
        start="09:00",
        key="staff-list-1",
        dentist=dentist,
    )

    headers = _admin_headers(client, db)
    response = client.get("/api/appointments", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 1
    row = body["appointments"][0]
    assert row["booking_reference"] == booked["booking_reference"]
    assert row["status"] == "CONFIRMED"
    assert row["appointment_date"] == day
    assert row["start_time"] == "09:00"
    assert row["patient"]["id"] == patient_id
    assert row["patient"]["full_name"]
    assert row["patient"]["contact_number"].endswith("3240")
    assert row["service"]["id"] == service
    assert row["service"]["name"] == "Dental consultation"
    assert row["dentist"]["id"] == dentist


def test_the_listing_can_be_filtered_by_date_and_status(client, db):
    service = svc_id(db, "Dental consultation")
    dentist = dentist_id(db, "Dr. A")
    patient_id, token = make_patient(db, phone="+919876543241")
    soon = _book(
        client,
        patient_id=patient_id,
        token=token,
        service_id=service,
        day=future_date(2),
        start="09:00",
        key="staff-list-filter-1",
        dentist=dentist,
    )
    _book(
        client,
        patient_id=patient_id,
        token=token,
        service_id=service,
        day=future_date(10),
        start="10:00",
        key="staff-list-filter-2",
        dentist=dentist,
    )

    headers = _admin_headers(client, db)
    response = client.get(
        "/api/appointments",
        headers=headers,
        params={"date_from": soon["appointment_date"], "date_to": soon["appointment_date"]},
    )
    assert response.status_code == 200
    assert response.json()["count"] == 1

    cancelled = client.delete(
        f"/api/appointments/{soon['appointment_id']}",
        headers={"X-Patient-Token": token},
    )
    assert cancelled.status_code == 200, cancelled.text
    only_cancelled = client.get(
        "/api/appointments",
        headers=headers,
        params={"status": "CANCELLED"},
    )
    assert only_cancelled.status_code == 200
    assert only_cancelled.json()["count"] == 1


def test_a_doctor_sees_only_their_own_appointments(client, db):
    service = svc_id(db, "Dental consultation")
    dr_a = dentist_id(db, "Dr. A")
    dr_b = dentist_id(db, "Dr. B")
    day = future_date(2)
    patient_id, token = make_patient(db, phone="+919876543242")
    _book(
        client,
        patient_id=patient_id,
        token=token,
        service_id=service,
        day=day,
        start="09:00",
        key="staff-list-doctor-a",
        dentist=dr_a,
    )
    _book(
        client,
        patient_id=patient_id,
        token=token,
        service_id=service,
        day=day,
        start="11:00",
        key="staff-list-doctor-b",
        dentist=dr_b,
    )
    make_user(
        db,
        role="DOCTOR",
        email="dr.list@example.invalid",
        password="DoctorPass123",
        dentist_id=dr_a,
    )
    headers = _login(client, "dr.list@example.invalid", "DoctorPass123")

    response = client.get("/api/appointments", headers=headers)
    assert response.status_code == 200, response.text
    rows = response.json()["appointments"]
    assert len(rows) == 1
    assert rows[0]["dentist"]["id"] == dr_a


def test_a_patient_cannot_list_clinic_appointments(client, db):
    _, _ = make_patient_with_user(
        db, email="pt.list@example.invalid", password="PatientPass123"
    )
    headers = _login(client, "pt.list@example.invalid", "PatientPass123")
    response = client.get("/api/appointments", headers=headers)
    assert response.status_code == 403
