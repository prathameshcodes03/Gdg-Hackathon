"""Mint a LiveKit join token, optionally dispatching the dental agent.

Usage (from services/agent, or from the repo root):
    python scripts/mint_token.py --identity caller
    python scripts/mint_token.py --room demo --identity caller

The default room is unique per run (`demo-<random>`), so repeated demo runs do
not stack dispatches in a stale room. Pass `--room` to reuse a specific room
(for example, one the frontend has already created). The chosen room is printed
to stderr; the JWT is printed to stdout.
"""

from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

from livekit import api

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.config import get_settings  # noqa: E402


def _dispatch(agent_name: str, deployment: str) -> api.RoomAgentDispatch:
    """Build a dispatch, using `deployment` where the installed API supports it."""
    kwargs: dict[str, str] = {"agent_name": agent_name}
    if not deployment:
        return api.RoomAgentDispatch(**kwargs)
    try:
        return api.RoomAgentDispatch(**kwargs, deployment=deployment)
    except TypeError as exc:
        raise SystemExit(
            "the installed livekit-api does not support RoomAgentDispatch.deployment; "
            "upgrade livekit-api or remove LIVEKIT_DEPLOYMENT/--deployment"
        ) from exc


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--room",
        default=None,
        help="room to join (default: unique demo-<random> so repeat runs do not collide)",
    )
    parser.add_argument("--identity", default="caller")
    parser.add_argument("--name", default="Caller")
    parser.add_argument(
        "--no-agent",
        action="store_true",
        help="mint a plain join token without an agent dispatch",
    )
    parser.add_argument(
        "--agent-name",
        default=None,
        help="dispatch name; defaults to LIVEKIT_AGENT_NAME "
        "(must match the worker's registered agent_name)",
    )
    parser.add_argument(
        "--deployment",
        default=None,
        help="optional LiveKit Cloud deployment override; defaults to "
        "LIVEKIT_DEPLOYMENT (empty targets production)",
    )
    args = parser.parse_args()

    if not settings.livekit_api_key.strip() or not settings.livekit_api_secret.strip():
        raise SystemExit(
            "LIVEKIT_API_KEY and LIVEKIT_API_SECRET are required; add them to "
            "the repo-root .env (see .env.example)"
        )

    # Explicit --room is preserved; only the default is unique per run.
    room = args.room or f"demo-{uuid.uuid4().hex[:8]}"
    agent_name = (
        args.agent_name
        if args.agent_name is not None
        else settings.livekit_agent_name
    ).strip()
    deployment = (
        args.deployment
        if args.deployment is not None
        else settings.livekit_deployment
    ).strip()

    token = (
        api.AccessToken(settings.livekit_api_key, settings.livekit_api_secret)
        .with_identity(args.identity)
        .with_name(args.name)
        .with_grants(api.VideoGrants(room_join=True, room=room))
    )

    if not args.no_agent:
        if not agent_name:
            raise SystemExit(
                "LIVEKIT_AGENT_NAME (or --agent-name) is required for dispatch; "
                "use --no-agent for a plain join token"
            )
        token = token.with_room_config(
            api.RoomConfiguration(
                agents=[_dispatch(agent_name, deployment)]
            )
        )
        suffix = f" @ deployment {deployment}" if deployment else ""
        print(f"dispatching agent {agent_name!r}{suffix}", file=sys.stderr)

    print(f"room: {room}", file=sys.stderr)
    print(token.to_jwt())


if __name__ == "__main__":
    main()
