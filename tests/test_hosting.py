import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import sqlalchemy as sa

from etl import MigrationError
from hosting import hosted_destination, oidc_roles, preflight, server_port


class HostingTests(unittest.TestCase):
    def test_platform_port_and_postgres_url(self):
        env = {
            "PORT": "10000", "STREAMLIT_SERVER_PORT": "8501",
            "ENOLA_DATABASE_URL": "postgres://operator:password@database/workspace",
            "ENOLA_TARGET_TABLE": "inventory",
        }
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(server_port(), 10000)
            self.assertEqual(hosted_destination()[0].drivername, "postgresql+psycopg2")
            os.environ["PORT"] = "0"
            with self.assertRaisesRegex(MigrationError, "valid TCP port"):
                server_port()

    def test_oidc_configuration_allows_onboarding_before_roles_are_assigned(self):
        secrets = {
            "auth": {
                "client_id": "example-client", "client_secret": "test-only", "cookie_secret": "test-only",
                "redirect_uri": "https://enola.example.com/oauth2callback",
                "server_metadata_url": "https://id.example.com/.well-known/openid-configuration",
            },
        }
        self.assertEqual(oidc_roles(secrets), {})
        secrets["enola_roles"] = {"first": ["operator"], "second": "reviewer"}
        self.assertEqual(oidc_roles(secrets), {"first": {"operator"}, "second": {"reviewer"}})
        secrets["enola_roles"]["second"] = ["admin"]
        with self.assertRaisesRegex(MigrationError, "operator or reviewer"):
            oidc_roles(secrets)

    def test_public_render_service_requires_oidc(self):
        env = {"ENOLA_MODE": "hosted", "ENOLA_AUTH_MODE": "local", "RENDER_EXTERNAL_HOSTNAME": "enola.onrender.com"}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(MigrationError, "OIDC sign-in"):
                preflight(initialize=False)

    def test_check_is_read_only_and_startup_can_initialize_metadata(self):
        with TemporaryDirectory() as directory:
            url = sa.URL.create("sqlite", database=str(Path(directory) / "hosted.db"))
            env = {
                "ENOLA_MODE": "hosted", "ENOLA_AUTH_MODE": "local", "RENDER_EXTERNAL_HOSTNAME": "",
                "ENOLA_DATABASE_URL": url.render_as_string(), "ENOLA_TARGET_TABLE": "inventory",
                "ENOLA_ALLOW_SCHEMA_CHANGES": "0",
            }
            engine = sa.create_engine(url)
            try:
                with patch.dict(os.environ, env):
                    with self.assertRaisesRegex(MigrationError, "Create the destination table"):
                        preflight(initialize=False)
                    os.environ["ENOLA_ALLOW_SCHEMA_CHANGES"] = "1"
                    with self.assertRaisesRegex(MigrationError, "Initialize the ENOLA metadata tables"):
                        preflight(initialize=False)
                    self.assertEqual(sa.inspect(engine).get_table_names(), [])
                    preflight(initialize=True)
                    preflight(initialize=False)
                    self.assertEqual(sa.inspect(engine).get_table_names(), ["enola_imports", "enola_mappings"])
            finally:
                engine.dispose()
