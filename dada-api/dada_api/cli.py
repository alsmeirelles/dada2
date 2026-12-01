"""Operational command-line entrypoints for the DADA API."""

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from getpass import getpass
from pathlib import Path

from dada_api.core.config import get_settings
from dada_api.db.session import async_session_factory, close_database
from dada_api.services import learning_runs, resolution_runs, resolver_quarantines
from dada_api.services.bootstrap import (
    BootstrapError,
    bootstrap_administrator,
    replace_bootstrap_administrator,
)
from dada_api.services.resolver_quarantines import QuarantineError
from dada_api.workers.celery_app import send, send_learning


def export_openapi(output: Path) -> None:
    """Write the generated OpenAPI contract deterministically.

    Args:
        output: Destination JSON path.
    """
    from dada_api.main import create_app

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(create_app().openapi(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def resolve_bootstrap_identity() -> tuple[str, str, str]:
    """Resolve the bootstrap identity from settings, prompting for what is missing.

    Returns:
        The username, display name, and plaintext password.

    Raises:
        BootstrapError: When any part of the identity is empty.
    """
    settings = get_settings()
    username = settings.seed_admin_username or input("Administrator username: ")
    display_name = settings.seed_admin_display_name or input("Display name: ")
    password = (
        settings.seed_admin_password.get_secret_value()
        if settings.seed_admin_password is not None
        else getpass("Password: ")
    )

    username, display_name = username.strip(), display_name.strip()
    if not username or not display_name or not password:
        raise BootstrapError(
            "Username, display name, and password are all required. Set "
            "DADA_SEED_ADMIN_USERNAME, DADA_SEED_ADMIN_DISPLAY_NAME, and "
            "DADA_SEED_ADMIN_PASSWORD, or supply them interactively."
        )
    return username, display_name, password


def confirm_previous_demotion() -> bool:
    """Ask whether the previous administrator should lose its global authority.

    A run with no answer available keeps that authority, because withdrawing
    someone's access is never the safe default to assume.

    Returns:
        True when the operator confirmed the demotion.
    """
    try:
        answer = input("Remove the previous administrator's global authority? [y/N]: ")
    except EOFError:
        return False
    return answer.strip().lower() in {"y", "yes"}


async def run_bootstrap(replace: bool) -> str:
    """Create or replace the bootstrap administrator.

    Args:
        replace: Whether to repoint the bootstrap record at a new identity.

    Returns:
        A message describing what happened, never containing the password.
    """
    username, display_name, password = resolve_bootstrap_identity()
    demote_previous = confirm_previous_demotion() if replace else False
    try:
        async with async_session_factory() as session:
            if replace:
                user, demoted = await replace_bootstrap_administrator(
                    session,
                    username,
                    display_name,
                    password,
                    demote_previous=demote_previous,
                )
                message = f"Bootstrap administrator replaced with {user.username!r}."
                if demoted is not None:
                    message += f" {demoted!r} is no longer an administrator."
                return message

            user, created = await bootstrap_administrator(
                session, username, display_name, password
            )
            if created:
                return f"Bootstrap administrator {user.username!r} created."
            return f"Bootstrap administrator {user.username!r} already exists."
    finally:
        await close_database()


async def run_consensus_relay(interval_seconds: float) -> None:
    """Run the outbox relay until interrupted.

    Each pass turns readiness events into resolver runs, re-queues runs whose
    worker vanished, and dispatches queued runs to Celery. The same pass
    opens acquisition iterations for resolved batches, fails learning runs
    that outlived their limit, and dispatches queued learning runs (D4).

    Args:
        interval_seconds: Pause between passes.
    """
    try:
        while True:
            async with async_session_factory() as session:
                await resolution_runs.relay_once(session, send, datetime.now(UTC))
            async with async_session_factory() as session:
                await learning_runs.relay_once(
                    session, send_learning, datetime.now(UTC)
                )
            await asyncio.sleep(interval_seconds)
    finally:
        await close_database()


async def run_resolver_quarantine(
    action: str, key: str | None, reason: str | None, username: str | None
) -> str:
    """List, add, or release resolver quarantines.

    Args:
        action: ``list``, ``add``, or ``release``.
        key: ``identifier@version`` for ``add`` and ``release``.
        reason: Audit reason for ``add`` and ``release``.
        username: Active administrator recorded as the operator.

    Returns:
        A message describing the open quarantines or what changed.
    """
    try:
        async with async_session_factory() as session:
            now = datetime.now(UTC)
            if action == "add":
                await resolver_quarantines.quarantine(
                    session, key, reason, username, now
                )
                return f"{key} quarantined."
            if action == "release":
                await resolver_quarantines.release(session, key, reason, username, now)
                return f"{key} released; its health fixture passed."
            entries = await resolver_quarantines.list_open(session)
            return (
                "\n".join(
                    f"{entry.identifier}@{entry.version}\t{entry.reason}\t"
                    f"{entry.triggered_at.isoformat()}"
                    for entry in entries
                )
                or "No open quarantines."
            )
    finally:
        await close_database()


def main() -> None:
    """Dispatch operational commands."""
    parser = argparse.ArgumentParser(prog="dada-api")
    subparsers = parser.add_subparsers(dest="command", required=True)
    openapi_parser = subparsers.add_parser("export-openapi")
    openapi_parser.add_argument(
        "--output", type=Path, default=Path("openapi.json"), help="Output JSON path."
    )
    subparsers.add_parser(
        "bootstrap-admin",
        help="Create the initial administrator. Safe to rerun.",
    )
    subparsers.add_parser(
        "replace-bootstrap-admin",
        help="Explicitly change which identity is the bootstrap administrator.",
    )
    subparsers.add_parser(
        "ingestion-worker",
        help="Verify and register queued image uploads until interrupted.",
    )
    relay_parser = subparsers.add_parser(
        "consensus-relay",
        help="Dispatch consensus and learning runs from the outbox until interrupted.",
    )
    relay_parser.add_argument(
        "--interval", type=float, default=2.0, help="Seconds between passes."
    )
    quarantine_parser = subparsers.add_parser(
        "resolver-quarantine",
        help="List, add, or release resolver pipeline quarantines.",
    )
    quarantine_actions = quarantine_parser.add_subparsers(dest="action", required=True)
    quarantine_actions.add_parser("list", help="Show open quarantines.")
    for action, text in (
        ("add", "Quarantine a faulty pipeline version."),
        ("release", "Release a quarantine once its health fixture passes."),
    ):
        action_parser = quarantine_actions.add_parser(action, help=text)
        action_parser.add_argument("key", help="Pipeline as identifier@version.")
        action_parser.add_argument("--reason", required=True, help="Audit reason.")
        action_parser.add_argument(
            "--by", required=True, help="Username of the operating administrator."
        )
    arguments = parser.parse_args()

    if arguments.command == "export-openapi":
        export_openapi(arguments.output)
        return
    if arguments.command == "ingestion-worker":
        from dada_api.core.logging import configure_logging
        from dada_api.workers.ingestion import run_worker

        # The API owns the rotating file. The worker supervisor captures stderr.
        configure_logging(get_settings().model_copy(update={"log_file": None}))
        asyncio.run(run_worker())
        return
    if arguments.command == "consensus-relay":
        asyncio.run(run_consensus_relay(arguments.interval))
        return
    if arguments.command == "resolver-quarantine":
        try:
            print(
                asyncio.run(
                    run_resolver_quarantine(
                        arguments.action,
                        getattr(arguments, "key", None),
                        getattr(arguments, "reason", None),
                        getattr(arguments, "by", None),
                    )
                )
            )
        except QuarantineError as error:
            print(error, file=sys.stderr)
            raise SystemExit(1) from error
        return

    replace = arguments.command == "replace-bootstrap-admin"
    try:
        print(asyncio.run(run_bootstrap(replace)))
    except BootstrapError as error:
        print(error, file=sys.stderr)
        raise SystemExit(1) from error
