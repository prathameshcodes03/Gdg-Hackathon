from sqlalchemy import text

from app.api.calls import analytics_summary


def test_call_cost_only_uses_completed_provider_usage(db):
    db.execute(text("""
        CREATE TEMP TABLE calls (
            id text, room_name text, started_at timestamptz DEFAULT now(),
            ended_at timestamptz, outcome text, resolved boolean,
            transferred boolean DEFAULT false, cost_inr numeric, summary text,
            stt_audio_ms int
        ) ON COMMIT DROP
    """))
    db.execute(text("""
        CREATE TEMP TABLE turns (
            stt_final_ms int, llm_ttft_ms int, llm_total_ms int, tts_ttfb_ms int,
            e2e_latency_ms int
        ) ON COMMIT DROP
    """))
    db.execute(text("""
        INSERT INTO calls (id, ended_at, outcome, resolved, cost_inr, stt_audio_ms)
        VALUES ('resolved-measured', now(), 'resolved', true, 3.50, 2000),
               ('resolved-legacy', now(), 'resolved', true, 0, NULL),
               ('abandoned-measured', now(), 'abandoned', false, 0.50, 500),
               ('active-partial', NULL, 'in_progress', false, 1, 1500)
    """))
    db.execute(text("INSERT INTO turns (e2e_latency_ms) VALUES (1000), (2000)"))

    report = analytics_summary(db=db, _staff=None)

    assert report["available"]
    assert report["total_calls"] == 4
    assert report["ended_calls"] == 3
    assert report["measured_calls"] == 2
    assert report["measured_cost_inr"] == 4
    assert report["avg_cost_per_measured_call_inr"] == 2
    assert report["cost_per_resolved_call_inr"] == 4
    assert report["latency"]["p95_response_ms"] == 1950
