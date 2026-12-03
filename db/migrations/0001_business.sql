-- Business schema — owned by the FastAPI backend.
-- Drafted here so the agent team can unblock against a stable contract.
-- Safe to re-run on a fresh Neon branch.

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS patients (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name        text NOT NULL,
    dob         date NOT NULL,
    phone       text NOT NULL UNIQUE,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS services (
    id            text PRIMARY KEY,
    name          text NOT NULL,
    duration_min  int NOT NULL CHECK (duration_min > 0),
    price_inr     numeric(10, 2) NOT NULL CHECK (price_inr >= 0)
);

CREATE TABLE IF NOT EXISTS business_hours (
    weekday    int PRIMARY KEY CHECK (weekday BETWEEN 0 AND 6), -- 0 = Sunday
    opens_at   time,
    closes_at  time,
    closed     boolean NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS appointments (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    patient_id       uuid NOT NULL REFERENCES patients(id),
    service_id       text NOT NULL REFERENCES services(id),
    starts_at        timestamptz NOT NULL,
    status           text NOT NULL DEFAULT 'booked'
                     CHECK (status IN ('booked', 'cancelled', 'completed')),
    idempotency_key  text UNIQUE,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now()
);

-- One active appointment per service per slot.
CREATE UNIQUE INDEX IF NOT EXISTS appointments_active_slot
    ON appointments (service_id, starts_at)
    WHERE status = 'booked';

CREATE INDEX IF NOT EXISTS appointments_patient
    ON appointments (patient_id, starts_at DESC);

CREATE TABLE IF NOT EXISTS handoff_tickets (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    call_id     text NOT NULL,
    reason      text NOT NULL,
    summary     text NOT NULL,
    status      text NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'claimed', 'closed')),
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- ── Seed ────────────────────────────────────────────────────────
INSERT INTO patients (id, name, dob, phone) VALUES
    ('11111111-1111-4111-8111-111111111111', 'Asha Rao',   '1987-04-12', '919876543210'),
    ('22222222-2222-4222-8222-222222222222', 'Rohan Mehta', '1992-11-03', '919812345678')
ON CONFLICT DO NOTHING;

INSERT INTO services (id, name, duration_min, price_inr) VALUES
    ('svc_checkup',    'Dental check-up',  20,  500),
    ('svc_cleaning',   'Dental cleaning',  30, 1200),
    ('svc_root_canal', 'Root canal',       60, 8000),
    ('svc_whitening',  'Teeth whitening',  45, 6000)
ON CONFLICT DO NOTHING;

INSERT INTO business_hours (weekday, opens_at, closes_at, closed) VALUES
    (0, NULL, NULL, true),
    (1, '09:00', '18:00', false),
    (2, '09:00', '18:00', false),
    (3, '09:00', '18:00', false),
    (4, '09:00', '18:00', false),
    (5, '09:00', '18:00', false),
    (6, '09:00', '14:00', false)
ON CONFLICT (weekday) DO NOTHING;
