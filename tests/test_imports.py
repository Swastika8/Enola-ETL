import csv
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from pathlib import Path
from uuid import uuid4

import pandas as pd
import sqlalchemy as sa

from etl import MigrationError, destination_url
from imports import Actor, ImportStore, prepare_draft
from sources import read_source
from validation import report_csv


OPERATOR = Actor("operator-1", frozenset({"operator"}))
REVIEWER = Actor("reviewer-1", frozenset({"reviewer"}))


def draft_for(url, table, source, keys=("sku",), mapping=None):
    return prepare_draft(url, table, source, mapping or {}, keys, "inventory.csv", None, "source-digest")


def approve(store, draft):
    job = store.submit(OPERATOR, draft)
    store.approve(REVIEWER, job["id"], job["revision"])
    return job


def assert_json_nulls(test, url, engine):
    name = f"enola_json_{uuid4().hex[:12]}"
    table = sa.Table(
        name, sa.MetaData(), sa.Column("sku", sa.String(32), primary_key=True),
        sa.Column("payload", sa.JSON), mysql_engine="InnoDB",
    )
    table.create(engine)
    test.addCleanup(table.drop, engine, checkfirst=True)
    store = ImportStore(url, name, initialize=False, allow_schema_changes=False)

    initial = read_source("inventory.csv", b"sku,payload\nA,\nB,null\n")
    draft = draft_for(url, name, initial, keys=())
    approve(store, draft)
    test.assertEqual(store.run(OPERATOR, draft)["inserted"], 2)
    null_flags = sa.select(table.c.sku, table.c.payload.is_(None)).order_by(table.c.sku)
    with engine.connect() as connection:
        test.assertEqual(connection.execute(null_flags).all(), [("A", True), ("B", False)])

    revised = read_source("inventory.csv", b"sku,payload\nA,null\nB,\nC,\n")
    draft = draft_for(url, name, revised)
    approve(store, draft)
    receipt = store.run(OPERATOR, draft)
    test.assertEqual((receipt["inserted"], receipt["updated"]), (1, 2))
    with engine.connect() as connection:
        test.assertEqual(connection.execute(null_flags).all(), [("A", False), ("B", True), ("C", True)])

    repeated = prepare_draft(url, name, revised, {}, ("sku",), "inventory.csv", None, "re-exported")
    approve(store, repeated)
    receipt = store.run(OPERATOR, repeated)
    test.assertEqual((receipt["updated"], receipt["unchanged"]), (0, 3))

    malformed = read_source("inventory.csv", b"sku,payload\nA,NaN\nB,1e999\n")
    draft = draft_for(url, name, malformed)
    test.assertEqual([(issue.row, issue.column) for issue in draft.prepared.issues], [(2, "payload"), (3, "payload")])


class ImportsTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.url = destination_url(sa.URL.create("sqlite", database=str(Path(directory) / "imports.db")))
        self.store = ImportStore(self.url, "inventory", initialize=True, allow_schema_changes=True)
        self.engine = sa.create_engine(self.url)
        self.addCleanup(self.engine.dispose)

    def test_approval_scope_and_concurrent_retry_have_one_receipt(self):
        data = pd.DataFrame({"sku": ["001", "002"], "quantity": [2, 6]})
        draft = draft_for(self.url, "inventory", data)
        locked = ImportStore(self.url, "inventory", initialize=False, allow_schema_changes=False)
        with self.assertRaisesRegex(MigrationError, "prepare the destination table"):
            locked.submit(OPERATOR, draft)
        job = self.store.submit(OPERATOR, draft)
        with self.assertRaisesRegex(MigrationError, "reviewer role"):
            self.store.approve(OPERATOR, job["id"], job["revision"])
        dual_role = Actor(OPERATOR.subject, frozenset({"operator", "reviewer"}))
        with self.assertRaisesRegex(MigrationError, "different reviewer"):
            self.store.approve(dual_role, job["id"], job["revision"])
        with self.assertRaisesRegex(MigrationError, "after reviewer approval"):
            self.store.run(OPERATOR, draft)
        other = ImportStore(self.url, "other", initialize=False, allow_schema_changes=True)
        with self.assertRaisesRegex(MigrationError, "current revision"):
            other.approve(REVIEWER, job["id"], job["revision"])

        self.store.approve(REVIEWER, job["id"], job["revision"])
        with self.assertRaisesRegex(MigrationError, "submitting operator"):
            self.store.run(Actor("operator-2", OPERATOR.roles), draft)

        with ThreadPoolExecutor(max_workers=2) as executor:
            first, second = executor.map(lambda _: self.store.run(OPERATOR, draft), range(2))
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(first["inserted"], 2)
        self.assertEqual(first["approved_by"], REVIEWER.subject)
        self.assertEqual(first["executed_by"], OPERATOR.subject)

        reopened = ImportStore(self.url, "inventory", initialize=False, allow_schema_changes=True)
        repeated = draft_for(self.url, "inventory", data)
        self.assertEqual(reopened.receipt(OPERATOR, repeated)["id"], first["id"])
        self.assertEqual(reopened.run(OPERATOR, repeated)["inserted"], 2)
        with self.engine.connect() as connection:
            self.assertEqual(connection.exec_driver_sql("SELECT COUNT(*) FROM inventory").scalar_one(), 2)

    def test_revised_upsert_counts_inserted_updated_and_unchanged(self):
        first = draft_for(self.url, "inventory", pd.DataFrame({"sku": ["001", "002"], "quantity": [2, 6]}))
        approve(self.store, first)
        self.store.run(OPERATOR, first)

        revised = pd.DataFrame({"sku": ["001", "002", "003"], "quantity": [4, 6, 8]})
        next_draft = draft_for(self.url, "inventory", revised)
        approve(self.store, next_draft)
        receipt = self.store.run(OPERATOR, next_draft)
        self.assertEqual((receipt["inserted"], receipt["updated"], receipt["unchanged"]), (1, 1, 1))
        with self.engine.connect() as connection:
            rows = connection.exec_driver_sql("SELECT sku, quantity FROM inventory ORDER BY sku").all()
            self.assertEqual(rows, [("001", 4), ("002", 6), ("003", 8)])

    def test_saved_mapping_and_validation_report_refer_to_original_source_rows(self):
        with self.engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE inventory (sku TEXT PRIMARY KEY, quantity INTEGER NOT NULL)")
        source = read_source("inventory.csv", b"Scanned code,Stock,Comment\n001,3,ok\n\n002,wrong,fix\n001,4,repeat\n")
        mapping = {"Scanned code": "sku", "Stock": "quantity", "Comment": None}
        self.store.save_mapping(OPERATOR, "Warehouse intake", mapping)
        reopened = ImportStore(self.url, "inventory", initialize=False, allow_schema_changes=True)
        self.assertEqual(reopened.saved_mappings(OPERATOR)["Warehouse intake"], mapping)
        self.assertEqual(reopened.saved_mappings(Actor("other", OPERATOR.roles)), {})
        draft = draft_for(self.url, "inventory", source, mapping=mapping)
        self.assertEqual(set(issue.row for issue in draft.prepared.issues), {2, 4, 5})
        self.assertIn(b"4,quantity", report_csv(draft.prepared.issues))
        with self.assertRaisesRegex(MigrationError, "validation issues"):
            reopened.submit(OPERATOR, draft)

    def test_schema_drift_requires_a_fresh_approval(self):
        with self.engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE inventory (sku TEXT PRIMARY KEY, quantity INTEGER)")
        data = pd.DataFrame({"sku": ["001"], "quantity": [4]})
        draft = draft_for(self.url, "inventory", data)
        first = approve(self.store, draft)
        with self.engine.begin() as connection:
            connection.exec_driver_sql("ALTER TABLE inventory ADD COLUMN notes TEXT")
        with self.assertRaisesRegex(MigrationError, "changed after review"):
            self.store.run(OPERATOR, draft)
        revised = draft_for(self.url, "inventory", data)
        updated = self.store.submit(OPERATOR, revised)
        self.assertEqual(updated["id"], first["id"])
        self.assertEqual(updated["status"], "pending")
        with self.assertRaisesRegex(MigrationError, "current revision"):
            self.store.approve(REVIEWER, first["id"], first["revision"])
        self.store.approve(REVIEWER, updated["id"], updated["revision"])
        self.assertEqual(self.store.run(OPERATOR, revised)["inserted"], 1)

    def test_json_nulls_are_distinct_during_append_and_upsert(self):
        assert_json_nulls(self, self.url, self.engine)

    def test_audit_export_filters_status_and_respects_operator_scope(self):
        input_rows = pd.DataFrame({"sku": ["001"]})
        draft = prepare_draft(self.url, "inventory", input_rows, {}, ("sku",), "=inventory.xlsx", None, "one")
        approve(self.store, draft)
        completed = self.store.run(OPERATOR, draft)
        coworker = Actor("operator-2", OPERATOR.roles)
        pending = self.store.submit(coworker, draft_for(self.url, "inventory", pd.DataFrame({"sku": ["002"]})))

        def records(actor, status=None):
            content = self.store.audit_csv(actor, status=status).decode("utf-8-sig")
            return list(csv.DictReader(StringIO(content)))

        own_export = records(OPERATOR)
        self.assertEqual([row["Import ID"] for row in own_export], [completed["id"]])
        self.assertEqual(own_export[0]["Source"], "'=inventory.xlsx")
        self.assertEqual(own_export[0]["Executed by"], OPERATOR.subject)
        self.assertEqual(own_export[0]["Destination"], "inventory")
        self.assertEqual([row["Import ID"] for row in records(REVIEWER, "pending")], [pending["id"]])
        self.assertEqual(self.store.history(OPERATOR, status="pending"), [])
        self.assertEqual(self.store.history(REVIEWER, status="pending")[0]["id"], pending["id"])


class ServerUpsertTests(unittest.TestCase):
    def _exercise(self, variable):
        url_string = os.environ.get(variable)
        if not url_string:
            self.skipTest(f"Set {variable} to run against a disposable database.")
        url = destination_url(url_string)
        engine = sa.create_engine(url)
        self.addCleanup(engine.dispose)
        name = f"enola_upsert_{uuid4().hex[:12]}"
        table = sa.Table(
            name, sa.MetaData(),
            sa.Column("sku", sa.String(32), primary_key=True),
            sa.Column("barcode", sa.String(32), nullable=False, unique=True),
            sa.Column("quantity", sa.Integer),
            mysql_engine="InnoDB",
        )
        table.create(engine)
        self.addCleanup(table.drop, engine, checkfirst=True)
        store = ImportStore(url, name, initialize=True, allow_schema_changes=False)
        first = draft_for(url, name, pd.DataFrame({"sku": ["A"], "barcode": ["123"], "quantity": [5]}))
        approve(store, first)
        self.assertEqual(store.run(OPERATOR, first)["inserted"], 1)
        second = draft_for(url, name, pd.DataFrame({"sku": ["A"], "barcode": ["123"], "quantity": [8]}))
        approve(store, second)
        self.assertEqual(store.run(OPERATOR, second)["updated"], 1)
        self.assertEqual(store.run(OPERATOR, second)["updated"], 1)

        # A collision on the separate barcode constraint must never update SKU A.
        other = draft_for(url, name, pd.DataFrame({"sku": ["B"], "barcode": ["123"], "quantity": [99]}))
        approve(store, other)
        with self.assertRaises(sa.exc.IntegrityError):
            store.run(OPERATOR, other)
        self.assertEqual(store.receipt(OPERATOR, other)["status"], "approved")
        with engine.connect() as conn:
            self.assertEqual(conn.execute(table.select()).all(), [("A", "123", 8)])
        assert_json_nulls(self, url, engine)

    def test_postgresql_upsert_and_retry(self):
        self._exercise("ENOLA_TEST_POSTGRES_URL")

    def test_mysql_upsert_only_matches_the_selected_key(self):
        self._exercise("ENOLA_TEST_MYSQL_URL")


if __name__ == "__main__":
    unittest.main()
