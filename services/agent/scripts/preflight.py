"""Pre-demo readiness check for the voice agent.

Default mode is offline and deterministic: it validates configuration, checks a
loopback backend/database, and never calls a hosted provider. Pass ``--live``
once credentials exist to run bounded, read-only probes against the configured
Sarvam/Gemini/Groq LLM, Sarvam TTS, LiveKit, and Google embeddings.

Usage (from services/agent, or from the repo root):
    python scripts/preflight.py
    python scripts/preflight.py --live
    python scripts/preflight.py --live --tts-model bulbul:v3 --tts-speaker simran
"""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import sys
from pathlib import Path
from urllib.parse import urlparse

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.config import (  # noqa: E402
    SUPPORTED_TTS_MODELS,
    Settings,
    get_settings,
)

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


def _is_local_host(host: str | None) -> bool:
    if not host:
        return True  # unix socket / malformed DSN: treat as local config
    host = host.strip().strip("[]").lower()
    if host in _LOCAL_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _host_of(url: str) -> str | None:
    try:
        return urlparse(url).hostname
    except ValueError:
        return None


def _join(base: str, prefix: str, path: str) -> str:
    return f"{base.rstrip('/')}{prefix.rstrip('/')}{path}"


def _tts_speaker_compatible(model: str, speaker: str) -> bool | None:
    """Check the installed plugin's model/speaker catalogue, without network.

    v4-flash and v3 share no public speaker names, so a model fallback also needs
    a speaker fallback. Returns None when the plugin does not expose the map.
    """
    try:
        from livekit.plugins.sarvam.models import MODEL_SPEAKER_COMPATIBILITY

        compatible = MODEL_SPEAKER_COMPATIBILITY.get(model, {}).get("all", [])
    except Exception:  # noqa: BLE001 - optional plugin internals
        return None
    if not compatible:
        return None
    return speaker.strip().lower() in compatible


class Report:
    def __init__(self) -> None:
        self.problems: list[str] = []
        self.warnings: list[str] = []

    def ok(self, message: str) -> None:
        print(f"ok   {message}")

    def info(self, message: str) -> None:
        print(f"info {message}")

    def warn(self, message: str) -> None:
        print(f"warn {message}")
        self.warnings.append(message)

    def fail(self, message: str) -> None:
        print(f"FAIL {message}")
        self.problems.append(message)

    def miss(self, message: str) -> None:
        print(f"MISS {message}")
        self.problems.append(message)

    def skipped(self, message: str) -> None:
        print(f"skip {message}")


def check_configuration(settings: Settings, report: Report) -> None:
    """Offline checks: provider selection, credentials, URLs, model names."""

    provider_error = settings.llm_provider_error
    if provider_error:
        report.fail(provider_error)
    elif settings.llm_provider_name == "sarvam":
        report.ok(f"LLM provider: sarvam ({settings.sarvam_llm_model})")
        if not settings.sarvam_llm_model.strip():
            report.fail("SARVAM_LLM_MODEL is empty")
        if settings.sarvam_api_key:
            report.ok("SARVAM_API_KEY present (STT/TTS and Sarvam LLM)")
        else:
            report.miss("SARVAM_API_KEY (selected LLM provider is sarvam)")
        if settings.sarvam_llm_base_url.startswith(("http://", "https://")):
            report.ok(f"Sarvam LLM base URL: {settings.sarvam_llm_base_url}")
        else:
            report.fail(
                "SARVAM_LLM_BASE_URL is not http(s): "
                f"{settings.sarvam_llm_base_url!r}"
            )
    elif settings.llm_provider_name == "google":
        report.ok(f"LLM provider: google ({settings.llm_model})")
        if not settings.llm_model.strip():
            report.fail("LLM_MODEL is empty")
        if settings.google_api_key:
            report.ok("GOOGLE_API_KEY present")
        else:
            report.miss("GOOGLE_API_KEY (selected LLM provider is google)")
    else:  # groq
        report.ok(f"LLM provider: groq ({settings.groq_model})")
        if not settings.groq_model.strip():
            report.fail("GROQ_MODEL is empty")
        if settings.groq_api_key:
            report.ok("GROQ_API_KEY present")
        else:
            report.miss("GROQ_API_KEY (selected LLM provider is groq)")
        if settings.groq_base_url.startswith(("http://", "https://")):
            report.ok(f"Groq base URL: {settings.groq_base_url}")
        else:
            report.fail(f"GROQ_BASE_URL is not http(s): {settings.groq_base_url!r}")

    if settings.sarvam_api_key:
        # The Sarvam LLM branch above already reports this key for the STT/TTS
        # and LLM stack; avoid a duplicate ok line in that case.
        if settings.llm_provider_name != "sarvam":
            report.ok("SARVAM_API_KEY present")
    else:
        report.miss("SARVAM_API_KEY (STT/TTS audio cannot start without it)")

    if not settings.sarvam_tts_language.strip():
        report.fail("SARVAM_TTS_LANGUAGE is empty")
    if not settings.sarvam_tts_speaker.strip():
        report.fail("SARVAM_TTS_SPEAKER is empty")
    if settings.sarvam_tts_model in SUPPORTED_TTS_MODELS:
        report.ok(
            "Sarvam TTS model: "
            f"{settings.sarvam_tts_model} -> {settings.sarvam_tts_language} "
            f"(speaker {settings.sarvam_tts_speaker})"
        )
        compatible = _tts_speaker_compatible(
            settings.sarvam_tts_model, settings.sarvam_tts_speaker
        )
        if compatible is False:
            report.fail(
                f"SARVAM_TTS_SPEAKER={settings.sarvam_tts_speaker!r} is not in the "
                f"{settings.sarvam_tts_model} speaker catalogue; v4-flash names "
                "(e.g. simran_en_customer) and v3 names (e.g. simran) differ"
            )
        if settings.sarvam_tts_model == "bulbul:v4-flash":
            report.info(
                "v4-flash is not enabled on every account; if the --live TTS probe "
                "fails, use the verified v3 pair: SARVAM_TTS_MODEL=bulbul:v3 and "
                "SARVAM_TTS_SPEAKER=simran"
            )
    else:
        report.warn(
            f"SARVAM_TTS_MODEL={settings.sarvam_tts_model!r} is not one of "
            f"{', '.join(SUPPORTED_TTS_MODELS)}; the installed plugin may reject it"
        )

    url = settings.livekit_url.strip()
    if not url:
        report.miss("LIVEKIT_URL")
    else:
        scheme = urlparse(url).scheme.lower()
        if scheme not in {"wss", "ws"}:
            report.fail(f"LIVEKIT_URL must start with wss:// (got {url!r})")
        elif scheme == "ws" and not _is_local_host(_host_of(url)):
            report.warn(
                "LIVEKIT_URL uses ws:// for a non-local host; LiveKit Cloud needs wss://"
            )
        else:
            report.ok(f"LIVEKIT_URL scheme: {scheme}://")
        if "your-project" in url.lower():
            report.warn("LIVEKIT_URL still contains the .env.example placeholder")

    for env_name, value in (
        ("LIVEKIT_API_KEY", settings.livekit_api_key),
        ("LIVEKIT_API_SECRET", settings.livekit_api_secret),
        ("LIVEKIT_AGENT_NAME", settings.livekit_agent_name),
    ):
        if value.strip():
            report.ok(f"{env_name} present")
        else:
            report.miss(env_name)

    if settings.livekit_deployment.strip():
        report.info(f"dispatch deployment override: {settings.livekit_deployment}")

    if settings.embedding_dim <= 0:
        report.fail(f"EMBEDDING_DIM must be positive (got {settings.embedding_dim})")
    else:
        report.ok(
            f"Embedding config: {settings.embedding_model} dim={settings.embedding_dim}"
        )
    if not settings.google_api_key:
        report.warn(
            "GOOGLE_API_KEY missing: RAG ingest/search and embeddings are disabled"
        )


async def check_backend(
    settings: Settings, report: Report, *, live: bool, timeout: float
) -> None:
    base = settings.api_base_url.strip()
    if not base:
        report.miss("API_BASE_URL")
        return
    if not _is_local_host(_host_of(base)) and not live:
        report.skipped(
            f"backend {base} is not loopback; pass --live to probe a hosted backend"
        )
        return

    gateway_health = _join(base, settings.api_prefix, "/health")
    try:
        # Loopback checks must not be routed through an ambient HTTP proxy.
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            response = await asyncio.wait_for(
                client.get(gateway_health), timeout=timeout + 1
            )
            if response.status_code == 200:
                report.ok(f"backend gateway {gateway_health}")
            else:
                report.fail(
                    f"backend gateway {gateway_health} -> HTTP {response.status_code}"
                )
                return

            # The gateway /health endpoint is liveness only. The public
            # /api/health endpoint is the one that actually checks the DB.
            if settings.api_prefix.strip():
                public_health = _join(base, "", "/api/health")
                response = await asyncio.wait_for(
                    client.get(public_health), timeout=timeout + 1
                )
                if response.status_code != 200:
                    report.fail(
                        f"backend database health {public_health} -> "
                        f"HTTP {response.status_code}"
                    )
                    return
                try:
                    database = response.json().get("database", {})
                except ValueError:
                    report.warn("backend /api/health did not return JSON")
                    return
                if database.get("connected") is True:
                    report.ok("backend database connectivity")
                elif database.get("connected") is False:
                    report.fail(
                        "backend database is not connected "
                        f"(detail={database.get('detail', 'unknown')})"
                    )
                else:
                    report.warn("backend /api/health has no database.connected field")
            else:
                report.skipped("API_PREFIX is empty (mock); no DB health endpoint")
    except (httpx.HTTPError, asyncio.TimeoutError) as exc:
        report.fail(f"backend {base} unreachable: {type(exc).__name__}: {exc}")


async def check_database(
    settings: Settings, report: Report, *, live: bool, timeout: float
) -> None:
    if not settings.database_url:
        report.warn("DATABASE_URL not configured; RAG and metrics are disabled")
        return
    if "user:pass@host" in settings.database_url:
        report.fail(
            "DATABASE_URL is still the .env.example placeholder; set your Neon URL"
        )
        return

    host = _host_of(settings.asyncpg_dsn)
    if not _is_local_host(host) and not live:
        report.skipped(
            f"database host {host} is remote; pass --live to probe it"
        )
        return

    try:
        import asyncpg
    except ImportError:
        report.fail("asyncpg is not installed; run `pip install -e services/agent`")
        return

    try:
        connection = await asyncio.wait_for(
            asyncpg.connect(
                settings.asyncpg_dsn,
                timeout=timeout,
                command_timeout=timeout,
            ),
            timeout=timeout + 1,
        )
    except (Exception, asyncio.TimeoutError) as exc:  # noqa: BLE001
        report.fail(f"database connect: {type(exc).__name__}: {exc}")
        return

    try:
        await connection.execute(
            f"SET statement_timeout = {max(1, int(timeout * 1000))}"
        )
        report.ok("database connection")

        extension = await connection.fetchval(
            "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
        )
        if extension:
            report.ok(f"pgvector extension {extension}")
        else:
            report.fail(
                "pgvector is not installed; run "
                "`python services/agent/scripts/apply_agent_schema.py`"
            )

        missing_business = [
            name
            for name in ("clinics", "services", "appointments")
            if await connection.fetchval(
                "SELECT to_regclass($1)::text", f"public.{name}"
            )
            is None
        ]
        if missing_business:
            report.fail(
                "business schema missing "
                f"({', '.join(missing_business)}); run "
                "`cd Backend && python -m alembic upgrade head`"
            )
        else:
            report.ok("business schema present (clinics, services, appointments)")
            clinic_count = await connection.fetchval("SELECT count(*) FROM clinics")
            if clinic_count:
                report.ok(f"clinic rows: {clinic_count}")
            else:
                report.warn(
                    "no clinic rows; run `cd Backend && python seed.py`"
                )

        table = await connection.fetchval("SELECT to_regclass('public.kb_chunks')")
        if table is None:
            report.fail(
                "kb_chunks table missing; run "
                "`python services/agent/scripts/apply_agent_schema.py`"
            )
            return

        embedding_type = await connection.fetchval(
            "SELECT format_type(a.atttypid, a.atttypmod) "
            "FROM pg_attribute a "
            "WHERE a.attrelid = to_regclass('public.kb_chunks') "
            "AND a.attname = 'embedding'"
        )
        if not embedding_type:
            report.fail("kb_chunks.embedding column missing")
        elif f"({settings.embedding_dim})" not in embedding_type:
            report.fail(
                f"kb_chunks.embedding is {embedding_type} but EMBEDDING_DIM="
                f"{settings.embedding_dim}; recreate the agent schema or fix the env"
            )
        else:
            report.ok(f"kb_chunks.embedding dimension matches {embedding_type}")

        chunk_count = await connection.fetchval("SELECT count(*) FROM kb_chunks")
        if chunk_count:
            report.ok(f"knowledge base rows: {chunk_count}")
        else:
            report.warn(
                "kb_chunks is empty; run `python scripts/ingest_kb.py` "
                "(requires GOOGLE_API_KEY)"
            )
    except (Exception, asyncio.TimeoutError) as exc:  # noqa: BLE001
        report.fail(f"database probe: {type(exc).__name__}: {exc}")
    finally:
        await connection.close()


async def probe_llm(
    settings: Settings, report: Report, *, timeout: float
) -> None:
    provider = settings.llm_provider_name
    if provider == "sarvam":
        if not settings.sarvam_api_key:
            report.skipped("Sarvam LLM probe (SARVAM_API_KEY missing)")
            return
        url = f"{settings.sarvam_llm_base_url.rstrip('/')}/chat/completions"
        headers = {"Authorization": f"Bearer {settings.sarvam_api_key}"}
        payload = {
            "model": settings.sarvam_llm_model,
            "messages": [{"role": "user", "content": "Reply with the word ok."}],
            "max_tokens": 5,
            "stream": False,
        }
        label = f"Sarvam {settings.sarvam_llm_model}"
    elif provider == "google":
        if not settings.google_api_key:
            report.skipped("Gemini probe (GOOGLE_API_KEY missing)")
            return
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{settings.llm_model}:generateContent"
        )
        headers = {"x-goog-api-key": settings.google_api_key}
        payload = {
            "contents": [{"parts": [{"text": "Reply with the word ok."}]}],
            "generationConfig": {"maxOutputTokens": 5},
        }
        label = f"Gemini {settings.llm_model}"
    elif provider == "groq":
        if not settings.groq_api_key:
            report.skipped("Groq probe (GROQ_API_KEY missing)")
            return
        url = f"{settings.groq_base_url.rstrip('/')}/chat/completions"
        headers = {"Authorization": f"Bearer {settings.groq_api_key}"}
        payload = {
            "model": settings.groq_model,
            "messages": [{"role": "user", "content": "Reply with the word ok."}],
            "max_tokens": 5,
        }
        label = f"Groq {settings.groq_model}"
    else:
        report.skipped(f"LLM probe (unsupported provider {settings.llm_provider!r})")
        return

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await asyncio.wait_for(
                client.post(url, headers=headers, json=payload), timeout=timeout + 1
            )
        if response.status_code == 200:
            report.ok(f"{label} responded")
        else:
            report.fail(f"{label} -> HTTP {response.status_code}: {response.text[:200]}")
    except (httpx.HTTPError, asyncio.TimeoutError) as exc:
        report.fail(f"{label} probe: {type(exc).__name__}: {exc}")


async def probe_embeddings(
    settings: Settings, report: Report, *, timeout: float
) -> None:
    if not settings.google_api_key:
        report.skipped("embedding probe (GOOGLE_API_KEY missing)")
        return
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"{settings.embedding_model}:embedContent"
    )
    payload = {
        "model": f"models/{settings.embedding_model}",
        "content": {"parts": [{"text": "readiness probe"}]},
        "outputDimensionality": settings.embedding_dim,
    }
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await asyncio.wait_for(
                client.post(
                    url,
                    headers={"x-goog-api-key": settings.google_api_key},
                    json=payload,
                ),
                timeout=timeout + 1,
            )
        if response.status_code != 200:
            report.fail(
                f"embedding {settings.embedding_model} -> HTTP "
                f"{response.status_code}: {response.text[:200]}"
            )
            return
        values = response.json().get("embedding", {}).get("values", [])
        if len(values) != settings.embedding_dim:
            report.fail(
                f"embedding returned {len(values)} dims, expected "
                f"{settings.embedding_dim}"
            )
        else:
            report.ok(
                f"embedding {settings.embedding_model} returned {len(values)} dims"
            )
    except (httpx.HTTPError, asyncio.TimeoutError, ValueError) as exc:
        report.fail(f"embedding probe: {type(exc).__name__}: {exc}")


async def _run_tts_probe(
    settings: Settings,
    report: Report,
    *,
    timeout: float,
    model: str,
    speaker: str,
) -> None:
    """Build, exercise, and close the Sarvam TTS plugin inside a bound HTTP ctx."""
    try:
        from agent.providers import build_tts

        tts = build_tts(settings)
    except Exception as exc:  # noqa: BLE001
        report.fail(f"Sarvam TTS construction ({model}): {type(exc).__name__}: {exc}")
        if model == "bulbul:v3":
            report.info(
                "v3 uses different speaker names than v4-flash: retry with "
                "--tts-model bulbul:v3 --tts-speaker simran (or set "
                "SARVAM_TTS_MODEL=bulbul:v3 and SARVAM_TTS_SPEAKER=simran)"
            )
        return

    audio_bytes = 0
    try:
        stream = tts.synthesize("Namaste, this is a readiness check.")

        async def _collect() -> None:
            nonlocal audio_bytes
            async for event in stream:
                audio_bytes += len(event.frame.data)

        await asyncio.wait_for(_collect(), timeout=timeout + 1)
        if audio_bytes <= 0:
            report.fail(f"Sarvam TTS ({model}, {speaker}) returned no audio")
        else:
            report.ok(
                f"Sarvam TTS ({model}, {settings.sarvam_tts_language}, "
                f"{speaker}) returned {audio_bytes} bytes"
            )
    except (Exception, asyncio.TimeoutError) as exc:  # noqa: BLE001
        report.fail(f"Sarvam TTS ({model}): {type(exc).__name__}: {exc}")
        if model != "bulbul:v3":
            report.info(
                "if this account lacks bulbul:v4-flash, retry with "
                "--tts-model bulbul:v3 --tts-speaker simran (or set "
                "SARVAM_TTS_MODEL=bulbul:v3 and SARVAM_TTS_SPEAKER=simran)"
            )
    finally:
        try:
            await tts.aclose()
        except Exception:  # noqa: BLE001
            pass


async def probe_tts(
    settings: Settings,
    report: Report,
    *,
    timeout: float,
    model_override: str | None,
    speaker_override: str | None,
) -> None:
    """Exercise the actual configured Sarvam TTS plugin end-to-end.

    This catches both wire-field mismatches (`target_language_code`) and accounts
    where `bulbul:v4-flash` is not enabled. Use
    ``--tts-model bulbul:v3 --tts-speaker simran`` to test the documented fallback
    without editing `.env`.
    """
    if not settings.sarvam_api_key:
        report.skipped("Sarvam TTS probe (SARVAM_API_KEY missing)")
        return

    model = (model_override or settings.sarvam_tts_model).strip()
    speaker = (speaker_override or settings.sarvam_tts_speaker).strip()
    probe_settings = settings.model_copy(
        update={"sarvam_tts_model": model, "sarvam_tts_speaker": speaker}
    )

    try:
        from livekit.agents.utils import http_context
    except Exception as exc:  # noqa: BLE001 - livekit is a hard runtime dependency
        report.fail(f"Sarvam TTS HTTP context: {type(exc).__name__}: {exc}")
        return

    try:
        # The Sarvam plugin resolves its aiohttp.ClientSession from the SDK HTTP
        # context, which is only bound inside an agent worker job. A standalone
        # CLI invocation has no job, so bind one here. This context owns the
        # session and closes it after the plugin's own cleanup has run.
        async with http_context.open():
            await _run_tts_probe(
                probe_settings,
                report,
                timeout=timeout,
                model=model,
                speaker=speaker,
            )
    except Exception as exc:  # noqa: BLE001
        report.fail(f"Sarvam TTS session ({model}): {type(exc).__name__}: {exc}")


async def probe_livekit(
    settings: Settings, report: Report, *, timeout: float
) -> None:
    """Read-only LiveKit API check. Never creates rooms or dispatches."""
    if not (
        settings.livekit_url.strip()
        and settings.livekit_api_key.strip()
        and settings.livekit_api_secret.strip()
    ):
        report.skipped("LiveKit probe (LIVEKIT_URL/API_KEY/API_SECRET missing)")
        return
    try:
        import aiohttp
        from livekit import api

        client = api.LiveKitAPI(
            url=settings.livekit_url,
            api_key=settings.livekit_api_key,
            api_secret=settings.livekit_api_secret,
            timeout=aiohttp.ClientTimeout(total=timeout),
        )
    except Exception as exc:  # noqa: BLE001
        report.fail(f"LiveKit client: {type(exc).__name__}: {exc}")
        return

    try:
        response = await asyncio.wait_for(
            client.room.list_rooms(api.ListRoomsRequest()), timeout=timeout + 1
        )
        report.ok(
            "LiveKit reachable (read-only ListRooms; "
            f"{len(response.rooms)} active room(s))"
        )
    except (Exception, asyncio.TimeoutError) as exc:  # noqa: BLE001
        report.fail(f"LiveKit ListRooms: {type(exc).__name__}: {exc}")
    finally:
        try:
            await client.aclose()
        except Exception:  # noqa: BLE001
            pass


async def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="run bounded provider probes (Sarvam/Gemini/Groq LLM, Google "
        "embeddings, Sarvam TTS, LiveKit). Without it, only configuration and "
        "loopback services are checked.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=8.0,
        help="per-probe timeout in seconds (default: 8)",
    )
    parser.add_argument(
        "--tts-model",
        default=None,
        help="override SARVAM_TTS_MODEL for the TTS probe (for example bulbul:v3)",
    )
    parser.add_argument(
        "--tts-speaker",
        default=None,
        help="override SARVAM_TTS_SPEAKER for the TTS probe "
        "(v3 needs a v3 name, for example simran)",
    )
    args = parser.parse_args()

    settings = get_settings()
    report = Report()

    print(f"mode: {'live' if args.live else 'offline'} (cwd={Path.cwd()})")
    print(f"env files: {settings.model_config.get('env_file')}\n")

    check_configuration(settings, report)
    await check_backend(settings, report, live=args.live, timeout=args.timeout)
    await check_database(settings, report, live=args.live, timeout=args.timeout)

    if args.live:
        print()
        await probe_llm(settings, report, timeout=args.timeout)
        await probe_embeddings(settings, report, timeout=args.timeout)
        await probe_tts(
            settings,
            report,
            timeout=args.timeout,
            model_override=args.tts_model,
            speaker_override=args.tts_speaker,
        )
        await probe_livekit(settings, report, timeout=args.timeout)

    print()
    if report.warnings:
        print(f"{len(report.warnings)} warning(s)")
    if not args.live:
        if settings.sarvam_api_key and settings.livekit_api_key:
            print(
                "info live audio/LLM/TTS were not exercised; re-run with --live "
                "once credentials are in place"
            )
        else:
            print(
                "info live audio verification is pending provider credentials "
                "(SARVAM_API_KEY, LIVEKIT_*); run with --live afterwards"
            )

    if report.problems:
        print(f"\n{len(report.problems)} problem(s):")
        for problem in report.problems:
            print(f"  - {problem}")
        return 1

    print("\nREADY" if args.live else "\nREADY (offline checks only)")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
