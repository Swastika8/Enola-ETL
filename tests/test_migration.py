import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pandas as pd
import sqlalchemy as sa
from streamlit.testing.v1 import AppTest

from etl import MigrationError, destination_url, execute_migration, review_migration
from sources import SourceError, read_source, worksheet_names


def workbook_bytes() -> bytes:
    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as workbook:
        pd.DataFrame({"note": ["Use Inventory"]}).to_excel(workbook, sheet_name="Notes", index=False)
        pd.DataFrame({"sku": ["001", "NA"], "quantity": [12, 7]}).to_excel(
            workbook, sheet_name="Inventory", index=False
        )
    return output.getvalue()


class SourceTests(unittest.TestCase):
    def test_selected_worksheet_preserves_literal_text_and_numbers(self):
        content = workbook_bytes()
        self.assertEqual(worksheet_names("inventory.xlsx", content), ("Notes", "Inventory"))
        data = read_source("inventory.xlsx", content, "Inventory")
        self.assertEqual(data.to_dict("records"), [{"sku": "001", "quantity": 12}, {"sku": "NA", "quantity": 7}])

    def test_csv_preserves_identifiers_and_rejects_ambiguous_headers(self):
        data = read_source("inventory.csv", b"sku,note\n001,NA\n002,\n")
        self.assertEqual(data.to_dict("records"), [{"sku": "001", "note": "NA"}, {"sku": "002", "note": None}])
        with self.assertRaisesRegex(SourceError, "unique header"):
            read_source("inventory.csv", b"sku,sku\n001,002\n")
        with self.assertRaisesRegex(SourceError, "different field count"):
            read_source("inventory.csv", b"sku,note\n001,\n002\n")


class SQLiteTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.url = destination_url(sa.URL.create("sqlite", database=str(Path(directory) / "inventory.db")))
        self.engine = sa.create_engine(self.url)
        self.addCleanup(self.engine.dispose)

    def test_review_blocks_required_columns_and_blanks(self):
        with self.engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE Inventory (id BIGINT PRIMARY KEY NOT NULL, sku TEXT NOT NULL, quantity BIGINT NOT NULL)"
            )
        plan = review_migration(self.url, "inventory", pd.DataFrame({"sku": [None]}))
        self.assertEqual(plan.table, "Inventory")
        self.assertEqual(len(plan.issues), 3)
        self.assertIn("'id'", plan.issues[0])
        self.assertIn("'sku'", plan.issues[1])
        self.assertIn("'quantity'", plan.issues[2])

    def test_failed_append_rolls_back_rows_and_added_column(self):
        assert_schema_and_rows_rollback(self, self.url, self.engine)

    def test_review_becomes_stale_after_another_session_creates_table(self):
        data = pd.DataFrame({"sku": ["001"]})
        plan = review_migration(self.url, "inventory", data)
        with self.assertRaisesRegex(MigrationError, "Approve"):
            execute_migration(self.url, plan, data, approve_schema=False)
        self.assertEqual(execute_migration(self.url, plan, data, approve_schema=True), 1)
        with self.assertRaisesRegex(MigrationError, "changed after review"):
            execute_migration(self.url, plan, data, approve_schema=True)
        with self.engine.connect() as connection:
            self.assertEqual(connection.exec_driver_sql("SELECT COUNT(*) FROM inventory").scalar_one(), 1)

    def test_ui_reviews_selected_sheet_and_writes_only_on_approval(self):
        app_path = Path(__file__).resolve().parents[1] / "app.py"
        env = {
            "ENOLA_MODE": "hosted",
            "ENOLA_DATABASE_URL": self.url.render_as_string(hide_password=False),
            "ENOLA_TARGET_TABLE": "inventory",
            "ENOLA_ALLOW_SCHEMA_CHANGES": "1",
            "ENOLA_AUTH_MODE": "local",
            "ENOLA_INIT_METADATA": "1",
        }
        with patch.dict(os.environ, env):
            app = AppTest.from_file(str(app_path), default_timeout=20).run()
            self.assertFalse(app.exception)
            self.assertFalse(app.text_input)
            app.button(key="test_connection").click().run()
            upload = ("inventory.xlsx", workbook_bytes(), "application/octet-stream")
            app.file_uploader(key="upload").set_value(upload).run()
            app.button(key="review_migration").click().run()
            self.assertFalse(any(button.key == "run_migration" for button in app.button))
            self.assertFalse(sa.inspect(self.engine).has_table("inventory"))

            app.selectbox[0].select("Inventory").run()
            self.assertFalse(any(button.key == "run_migration" for button in app.button))
            app.button(key="review_migration").click().run()
            app.button(key="request_approval").click().run()
            self.assertFalse(any(button.key == "run_migration" for button in app.button))
            app.button(key="approve_import").click().run()
            app.button(key="run_migration").click().run()
            self.assertFalse(app.exception)
            self.assertIn("Import complete · 2 rows processed", [message.value for message in app.success])
            self.assertFalse(any(button.key == "run_migration" for button in app.button))

        with self.engine.connect() as connection:
            records = connection.exec_driver_sql("SELECT sku, quantity FROM inventory ORDER BY sku").all()
            self.assertEqual(records, [("001", 12), ("NA", 7)])


def assert_schema_and_rows_rollback(test, url, engine):
    name = f"enola_test_{uuid4().hex[:12]}"
    table = sa.Table(name, sa.MetaData(), sa.Column("sku", sa.Text, nullable=False, unique=True))
    table.create(engine)
    test.addCleanup(table.drop, engine, checkfirst=True)
    header = 'Yield % "Q1"'
    data = pd.DataFrame({"sku": [f"item-{i}" for i in range(501)] + ["item-0"], header: [12] * 502})
    plan = review_migration(url, name, data)
    test.assertEqual(plan.add_columns, (header,))
    with test.assertRaises(sa.exc.IntegrityError):
        execute_migration(url, plan, data, approve_schema=True)
    test.assertEqual([col["name"] for col in sa.inspect(engine).get_columns(name)], ["sku"])
    with engine.connect() as connection:
        test.assertEqual(connection.scalar(sa.select(sa.func.count()).select_from(table)), 0)

    valid = data.iloc[:2]
    plan = review_migration(url, name, valid)
    test.assertEqual(execute_migration(url, plan, valid, approve_schema=True), 2)
    test.assertIn(header, [col["name"] for col in sa.inspect(engine).get_columns(name)])


class ServerDatabaseTests(unittest.TestCase):
    def _test_database(self, env_name):
        value = os.environ.get(env_name)
        if not value:
            self.skipTest(f"Set {env_name} to run against a disposable database.")
        url = destination_url(value)
        engine = sa.create_engine(url)
        self.addCleanup(engine.dispose)
        return url, engine

    def test_postgres_rolls_back_schema_and_rows(self):
        url, engine = self._test_database("ENOLA_TEST_POSTGRES_URL")
        assert_schema_and_rows_rollback(self, url, engine)

    def test_mysql_requires_prepared_innodb_table_and_rolls_back_append(self):
        url, engine = self._test_database("ENOLA_TEST_MYSQL_URL")
        name = f"enola_test_{uuid4().hex[:12]}"
        data = pd.DataFrame({"sku": [f"item-{i}" for i in range(501)] + ["item-0"]})
        self.assertTrue(review_migration(url, name, data).issues)

        table = sa.Table(
            name, sa.MetaData(), sa.Column("sku", sa.String(32), nullable=False, unique=True), mysql_engine="InnoDB"
        )
        table.create(engine)
        self.addCleanup(table.drop, engine, checkfirst=True)
        self.assertTrue(review_migration(url, name, data.assign(quantity=1)).issues)
        plan = review_migration(url, name, data)
        self.assertFalse(plan.issues)
        with self.assertRaises(sa.exc.IntegrityError):
            execute_migration(url, plan, data, approve_schema=False)
        with engine.connect() as connection:
            self.assertEqual(connection.scalar(sa.select(sa.func.count()).select_from(table)), 0)

        valid = data.iloc[:2]
        plan = review_migration(url, name, valid)
        self.assertEqual(execute_migration(url, plan, valid, approve_schema=False), 2)


if __name__ == "__main__":
    unittest.main()
