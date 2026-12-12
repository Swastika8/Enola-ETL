"""Configure and start the hosted ENOLA workspace."""

import argparse
import os
import sys
from collections.abc import Mapping
from urllib.parse import urlsplit

import sqlalchemy as sa

from etl import MigrationError, database_connection, destination_url
from imports import ImportStore


def hosted_destination() -> tuple[sa.URL, str, bool]:
    value = os.environ.get("ENOLA_DATABASE_URL", "").strip()
    table = os.environ.get("ENOLA_TARGET_TABLE", "").strip()
    if not value or not table:
        raise MigrationError("Set ENOLA_DATABASE_URL and ENOLA_TARGET_TABLE for the hosted workspace.")
    if value.startswith("postgres://"):
        value = "postgresql://" + value.removeprefix("postgres://")
    try:
        url = destination_url(value)
    except (sa.exc.ArgumentError, ValueError):
        raise MigrationError("Check the SQLAlchemy database URL in the server configuration.") from None
    return url, table, os.environ.get("ENOLA_ALLOW_SCHEMA_CHANGES") == "1"


def auth_mode(mode: str) -> str:
    auth = os.environ.get("ENOLA_AUTH_MODE", "local" if mode == "local" else "oidc")
    if auth not in {"local", "oidc"}:
        raise MigrationError("Set ENOLA_AUTH_MODE to local or oidc.")
    return auth


def oidc_roles(secrets: Mapping) -> dict[str, frozenset[str]]:
    try:
        auth = secrets.get("auth")
        roles = secrets.get("enola_roles", {})
    except FileNotFoundError:
        raise MigrationError("Provide the OIDC secrets file before starting hosted sign-in.") from None

    required = ("client_id", "client_secret", "server_metadata_url", "redirect_uri", "cookie_secret")
    if not isinstance(auth, Mapping) or any(
        not isinstance(auth.get(key), str) or not auth[key].strip() for key in required
    ):
        raise MigrationError("Fill in the OIDC client ID, client secret, discovery URL, redirect URI, and cookie secret.")
    try:
        redirect = urlsplit(auth["redirect_uri"])
        discovery = urlsplit(auth["server_metadata_url"])
    except ValueError:
        raise MigrationError("Check the OIDC redirect URI and discovery URL.") from None
    loopback = redirect.hostname in {"localhost", "127.0.0.1", "::1"}
    if not redirect.hostname or not redirect.path.endswith("/oauth2callback") or (
        redirect.scheme != "https" and not (loopback and redirect.scheme == "http")
    ):
        raise MigrationError("Set the OIDC redirect URI to the workspace's /oauth2callback URL.")
    if discovery.scheme != "https" or not discovery.hostname:
        raise MigrationError("Use the identity provider's HTTPS discovery URL.")
    if not isinstance(roles, Mapping):
        raise MigrationError("Use an [enola_roles] table for OIDC role assignments.")
    assignments = {}
    for subject, value in roles.items():
        requested = [value] if isinstance(value, str) else value
        if (
            not isinstance(subject, str) or not subject.strip() or len(subject) > 255
            or not isinstance(requested, list) or not requested
            or any(not isinstance(role, str) or role not in {"operator", "reviewer"} for role in requested)
        ):
            raise MigrationError("Assign operator or reviewer roles to each subject in [enola_roles].")
        assignments[subject] = frozenset(requested)
    return assignments


def server_port() -> int:
    value = os.environ.get("PORT") or os.environ.get("STREAMLIT_SERVER_PORT") or "8501"
    if not value.isascii() or not value.isdecimal() or len(value) > 5 or not 1 <= int(value) <= 65535:
        raise MigrationError("Set PORT to a valid TCP port from 1 through 65535.")
    return int(value)


def preflight(*, initialize: bool) -> None:
    mode = os.environ.get("ENOLA_MODE", "hosted")
    if mode not in {"local", "hosted"}:
        raise MigrationError("Set ENOLA_MODE to local or hosted.")
    auth = auth_mode(mode)
    hostname = os.environ.get("RENDER_EXTERNAL_HOSTNAME")
    if hostname and (mode != "hosted" or auth != "oidc"):
        raise MigrationError("Use hosted mode and OIDC sign-in on a public Render service.")

    if auth == "oidc":
        import streamlit as st

        oidc_roles(st.secrets)
    if mode == "hosted":
        url, table, allow_schema = hosted_destination()
        with database_connection(url) as connection:
            inspector = sa.inspect(connection)
            if not (allow_schema and connection.dialect.name != "mysql") and not inspector.has_table(
                table, schema=inspector.default_schema_name
            ):
                raise MigrationError("Create the destination table before starting this hosted workspace.")
        ImportStore(url, table, initialize=initialize, allow_schema_changes=allow_schema)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Validate settings and connectivity without creating tables.")
    args = parser.parse_args()
    os.environ.setdefault("ENOLA_MODE", "hosted")
    initialize = not args.check and os.environ.get("ENOLA_INIT_METADATA") == "1"
    try:
        port = server_port()
        preflight(initialize=initialize)
    except MigrationError as error:
        print(f"ENOLA startup check failed. {error}", file=sys.stderr, flush=True)
        return 1
    except (sa.exc.SQLAlchemyError, OSError):
        message = "ENOLA startup check failed. Check database connectivity, database grants, and secret file access."
        print(message, file=sys.stderr, flush=True)
        return 1

    print("ENOLA startup checks passed.", flush=True)
    if args.check:
        return 0

    hostname = os.environ.get("RENDER_EXTERNAL_HOSTNAME")
    if hostname:
        os.environ.setdefault("STREAMLIT_BROWSER_SERVER_ADDRESS", hostname)
        os.environ.setdefault("STREAMLIT_BROWSER_SERVER_PORT", "443")
    if initialize:
        os.environ["ENOLA_INIT_METADATA"] = "0"
    os.execv(sys.executable, [
        sys.executable, "-m", "streamlit", "run", "app.py", "--server.address=0.0.0.0",
        f"--server.port={port}", "--server.headless=true",
    ])


if __name__ == "__main__":
    raise SystemExit(main())
