"""Persist mappings, approvals, and import receipts in the destination database."""

import csv
import hashlib
import json
import os
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from io import StringIO

import pandas as pd
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.engine import URL

from etl import (
    METADATA_TABLES,
    MigrationError,
    PreparedMigration,
    database_connection,
    destination_url,
    prepare_migration,
    write_migration,
    write_transaction,
)
from validation import mapped_data, safe_csv_cell


@dataclass(frozen=True)
class Actor:
    subject: str
    roles: frozenset[str]
    local: bool = False
    name: str = ""

    def require(self, role: str) -> None:
        if role not in self.roles:
            raise MigrationError(f"This action requires the {role} role.")


@dataclass(frozen=True)
class Draft:
    prepared: PreparedMigration
    data: pd.DataFrame
    filename: str
    worksheet: str | None
    source_digest: str
    mapping: dict[str, str | None]

    @property
    def plan_snapshot(self) -> str:
        return _json({**asdict(self.prepared.plan), "mapping": self.mapping})

    @property
    def import_id(self) -> str:
        plan = self.prepared.plan
        digest = hashlib.sha256()
        manifest = [1, plan.schema, plan.table, plan.key_columns, self.source_digest, self.worksheet,
                    list(self.data.columns), self.mapping]
        digest.update(_json(manifest).encode())
        for row in self.data.itertuples(index=False, name=None):
            values = [(type(value).__qualname__, value) for value in row]
            digest.update(_json(values).encode())
            digest.update(b"\n")
        return digest.hexdigest()

    def check(self, allow_schema_changes: bool) -> None:
        if self.data.empty or self.prepared.plan.issues or self.prepared.issues:
            raise MigrationError("Resolve the validation issues before submitting the import.")
        if self.prepared.plan.changes_schema and not allow_schema_changes:
            raise MigrationError("Ask the deployment administrator to prepare the destination table before importing.")


def prepare_draft(url, table, source, mapping, keys, filename, worksheet, source_digest) -> Draft:
    mapping = {name: mapping.get(name, name) for name in source.columns}
    data = mapped_data(source, mapping)
    match_keys = tuple(column for column in data.columns if column in keys)
    if len(match_keys) != len(keys):
        raise MigrationError("Choose match keys from the mapped columns.")
    prepared = prepare_migration(url, table, data, match_keys)
    return Draft(prepared, data, filename, worksheet, source_digest, mapping)


def _json(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _tables(schema: str) -> tuple[sa.Table, sa.Table]:
    metadata = sa.MetaData(schema=schema)
    large_text = sa.Text().with_variant(LONGTEXT(), "mysql")
    jobs = sa.Table(
        METADATA_TABLES[0], metadata,
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("target", sa.String(64), nullable=False, index=True),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("worksheet", sa.Text()),
        sa.Column("plan", large_text, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("submitted_by", sa.String(255), nullable=False),
        sa.Column("submitter_name", sa.String(255)),
        sa.Column("submitted_at", sa.String(35), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("approved_by", sa.String(255)),
        sa.Column("reviewer_name", sa.String(255)),
        sa.Column("approved_at", sa.String(35)),
        sa.Column("executed_by", sa.String(255)),
        sa.Column("operator_name", sa.String(255)),
        sa.Column("executed_at", sa.String(35)),
        sa.Column("inserted", sa.Integer()),
        sa.Column("updated", sa.Integer()),
        sa.Column("unchanged", sa.Integer()),
        mysql_engine="InnoDB",
    )
    mappings = sa.Table(
        METADATA_TABLES[1], metadata,
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("target", sa.String(64), nullable=False, index=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("owner", sa.String(255), nullable=False),
        sa.Column("mapping", large_text, nullable=False),
        mysql_engine="InnoDB",
    )
    return jobs, mappings


def _catalog(connection) -> tuple[sa.Table, sa.Table]:
    return _tables(sa.inspect(connection).default_schema_name)


def initialize_catalog(url: URL) -> None:
    # Keep MySQL's implicit DDL commits outside import transactions.
    try:
        with write_transaction(url) as connection:
            for table in _catalog(connection):
                connection.execute(sa.schema.CreateTable(table, if_not_exists=True))
                if connection.dialect.name != "mysql":
                    for index in table.indexes:
                        connection.execute(sa.schema.CreateIndex(index, if_not_exists=True))
    except sa.exc.SQLAlchemyError:
        # A concurrent initializer may have created the catalog while this one waited.
        with database_connection(url) as connection:
            inspector = sa.inspect(connection)
            if not all(inspector.has_table(name, schema=inspector.default_schema_name) for name in METADATA_TABLES):
                raise


def _insert_once(connection, table, values) -> None:
    try:
        with connection.begin_nested():
            connection.execute(table.insert(), values)
    except sa.exc.IntegrityError:
        found = connection.scalar(sa.select(table.c.id).where(table.c.id == values["id"]).with_for_update())
        if found is None:
            raise


class ImportStore:
    def __init__(self, url: URL, table: str, *, initialize: bool, allow_schema_changes: bool):
        self.url = url
        self.table = table
        self.allow_schema_changes = allow_schema_changes
        if initialize:
            initialize_catalog(url)
        with database_connection(url) as connection:
            inspector = sa.inspect(connection)
            self.jobs, self.mappings = _catalog(connection)
            existing = set(inspector.get_table_names(schema=self.jobs.schema))
            if not set(METADATA_TABLES) <= existing:
                raise MigrationError("Initialize the ENOLA metadata tables before opening this workspace.")
            if connection.dialect.name == "mysql":
                for name in METADATA_TABLES:
                    options = inspector.get_table_options(name, schema=self.jobs.schema)
                    if options.get("mysql_engine", "").lower() != "innodb":
                        raise MigrationError("Use InnoDB for ENOLA's metadata tables.")
            self.target = self._target_key(connection, table)

    @staticmethod
    def _target_key(connection, table: str) -> str:
        if connection.dialect.name == "sqlite":
            table = table.translate(str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"))
        elif connection.dialect.name == "mysql":
            if connection.exec_driver_sql("SELECT @@lower_case_table_names").scalar_one():
                table = table.lower()
        return hashlib.sha256(table.encode()).hexdigest()

    def _assert_scope(self, connection, draft: Draft) -> None:
        plan = draft.prepared.plan
        if plan.schema != self.jobs.schema or self._target_key(connection, plan.table) != self.target:
            raise MigrationError("Review the source against the current destination.")

    def _get(self, connection, import_id: str, *, lock: bool = False):
        statement = sa.select(self.jobs).where(self.jobs.c.target == self.target, self.jobs.c.id == import_id)
        return connection.execute(statement.with_for_update() if lock else statement).mappings().one_or_none()

    def _history_query(self, actor: Actor, status: str | None):
        statement = sa.select(self.jobs).where(self.jobs.c.target == self.target)
        if "reviewer" not in actor.roles:
            actor.require("operator")
            statement = statement.where(self.jobs.c.submitted_by == actor.subject)
        if status is not None:
            statement = statement.where(self.jobs.c.status == status)
        return statement

    def history(self, actor: Actor, *, pending: bool = False, status: str | None = None, page: int = 1, page_size: int = 25):
        if pending:
            actor.require("reviewer")
            status = "pending"
            order = self.jobs.c.submitted_at.asc()
        else:
            order = self.jobs.c.submitted_at.desc()
        statement = self._history_query(actor, status)
        with database_connection(self.url) as connection:
            statement = statement.order_by(order, self.jobs.c.id).offset((page - 1) * page_size).limit(page_size)
            return connection.execute(statement).mappings().all()

    def audit_csv(self, actor: Actor, status: str | None = None) -> bytes:
        fields = {
            "id": "Import ID", "filename": "Source", "worksheet": "Worksheet", "status": "Status",
            "row_count": "Rows", "inserted": "Inserted", "updated": "Updated", "unchanged": "Unchanged",
            "submitted_by": "Submitted by", "submitted_at": "Submitted at (UTC)",
            "approved_by": "Approved by", "approved_at": "Approved at (UTC)",
            "executed_by": "Executed by", "executed_at": "Executed at (UTC)",
        }
        columns = [self.jobs.c[field] for field in fields]
        statement = self._history_query(actor, status).with_only_columns(*columns).order_by(
            self.jobs.c.submitted_at.desc(), self.jobs.c.id,
        ).execution_options(yield_per=250)
        output = StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["Schema", "Destination", *fields.values()])
        destination = [safe_csv_cell(self.jobs.schema), safe_csv_cell(self.table)]
        with database_connection(self.url) as connection, connection.execute(statement) as result:
            for row in result:
                writer.writerow([*destination, *(safe_csv_cell(value) for value in row)])
        return output.getvalue().encode("utf-8-sig")

    def receipt(self, actor: Actor, draft: Draft):
        actor.require("operator")
        with database_connection(self.url) as connection:
            self._assert_scope(connection, draft)
            return self._get(connection, draft.import_id)

    def submit(self, actor: Actor, draft: Draft):
        actor.require("operator")
        draft.check(self.allow_schema_changes)
        import_id = draft.import_id
        snapshot = draft.plan_snapshot
        with write_transaction(self.url) as connection:
            self._assert_scope(connection, draft)
            _insert_once(connection, self.jobs, {
                "id": import_id, "target": self.target, "filename": draft.filename,
                "worksheet": draft.worksheet, "plan": snapshot, "status": "pending",
                "row_count": len(draft.data), "submitted_by": actor.subject, "submitter_name": actor.name,
                "submitted_at": _now(), "revision": 1,
            })
            job = self._get(connection, import_id, lock=True)
            if job["plan"] != snapshot and job["status"] != "complete":
                if job["submitted_by"] != actor.subject:
                    raise MigrationError("Ask the original operator to review this import again.")
                connection.execute(self.jobs.update().where(self.jobs.c.id == import_id).values(
                    plan=snapshot, status="pending", approved_by=None, reviewer_name=None, approved_at=None,
                    submitted_at=_now(), revision=job["revision"] + 1,
                ))
                job = self._get(connection, import_id)
        return job

    def approve(self, actor: Actor, import_id: str, revision: int) -> None:
        actor.require("reviewer")
        with write_transaction(self.url) as connection:
            job = self._get(connection, import_id, lock=True)
            if job is None or job["status"] != "pending" or job["revision"] != revision:
                raise MigrationError("Refresh the approval queue and review the current revision.")
            if job["submitted_by"] == actor.subject and not actor.local:
                raise MigrationError("A different reviewer must approve this import.")
            connection.execute(self.jobs.update().where(self.jobs.c.id == import_id).values(
                status="approved", approved_by=actor.subject, reviewer_name=actor.name, approved_at=_now(),
            ))

    def run(self, actor: Actor, draft: Draft):
        actor.require("operator")
        import_id = draft.import_id
        with write_transaction(self.url) as connection:
            self._assert_scope(connection, draft)
            job = self._get(connection, import_id, lock=True)
            if job is not None and job["status"] == "complete":
                return job
            if job is None or job["status"] != "approved" or job["submitted_by"] != actor.subject:
                raise MigrationError("The submitting operator can run this import after reviewer approval.")
            if job["plan"] != draft.plan_snapshot:
                raise MigrationError("Request approval again for the updated migration plan.")
            draft.check(self.allow_schema_changes)
            counts = write_migration(connection, draft.prepared.plan, draft.data)
            connection.execute(self.jobs.update().where(self.jobs.c.id == import_id).values(
                status="complete", executed_by=actor.subject, operator_name=actor.name,
                executed_at=_now(), **asdict(counts),
            ))
            return self._get(connection, import_id)

    def saved_mappings(self, actor: Actor) -> dict[str, dict[str, str | None]]:
        actor.require("operator")
        statement = sa.select(self.mappings.c.name, self.mappings.c.mapping).where(
            self.mappings.c.target == self.target, self.mappings.c.owner == actor.subject,
        ).order_by(self.mappings.c.name)
        with database_connection(self.url) as connection:
            return {name: json.loads(mapping) for name, mapping in connection.execute(statement)}

    def save_mapping(self, actor: Actor, name: str, mapping: dict[str, str | None]) -> None:
        actor.require("operator")
        name = name.strip()
        if not name or len(name) > 100:
            raise MigrationError("Enter a mapping name between 1 and 100 characters.")
        identifier = hashlib.sha256(_json([self.target, actor.subject, name]).encode()).hexdigest()
        body = _json(mapping)
        with write_transaction(self.url) as connection:
            _insert_once(connection, self.mappings, {
                "id": identifier, "target": self.target, "name": name, "owner": actor.subject, "mapping": body,
            })
            connection.execute(self.mappings.update().where(self.mappings.c.id == identifier).values(mapping=body))


if __name__ == "__main__":
    initialize_catalog(destination_url(os.environ["ENOLA_DATABASE_URL"]))
    print("ENOLA metadata tables initialized.")
