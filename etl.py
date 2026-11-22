"""Inspect and write migrations using SQLAlchemy connections and transactions."""

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass

import pandas as pd
import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine, URL, make_url
from sqlalchemy.pool import NullPool

from validation import RowIssue, validate_rows


DRIVERS = {
    "SQLite": "sqlite+pysqlite",
    "PostgreSQL": "postgresql+psycopg2",
    "MySQL": "mysql+pymysql",
}
SQLITE_CASE_FOLD = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
METADATA_TABLES = ("enola_imports", "enola_mappings")


class MigrationError(ValueError):
    """A migration error that can be displayed without exposing database details."""


@dataclass(frozen=True)
class MigrationPlan:
    schema: str
    table: str
    create_table: bool
    add_columns: tuple[str, ...] = ()
    destination_columns: tuple[tuple[str, str, bool], ...] = ()
    issues: tuple[str, ...] = ()
    key_columns: tuple[str, ...] = ()

    @property
    def changes_schema(self) -> bool:
        return self.create_table or bool(self.add_columns)


@dataclass(frozen=True)
class RowCounts:
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0


@dataclass(frozen=True)
class PreparedMigration:
    plan: MigrationPlan
    rows: pd.DataFrame
    issues: tuple[RowIssue, ...]


def destination_url(value: str | URL) -> URL:
    url = make_url(value)
    driver = url.drivername
    for supported in DRIVERS.values():
        if driver in {supported, supported.split("+")[0]}:
            url = url.set(drivername=supported)
            break
    else:
        raise MigrationError("Choose SQLite, PostgreSQL, or MySQL with a supported SQLAlchemy driver.")

    if not url.database or url.database == ":memory:":
        raise MigrationError("Enter a database name or a persistent SQLite file path.")
    return url


def _enable_foreign_keys(dbapi_connection, _connection_record) -> None:
    dbapi_connection.execute("PRAGMA foreign_keys = ON")


def _engine(url: URL) -> Engine:
    backend = url.get_backend_name()
    connect_args = {
        "sqlite": {"autocommit": sqlite3.LEGACY_TRANSACTION_CONTROL},
        "postgresql": {"connect_timeout": 5},
        "mysql": {"connect_timeout": 5, "read_timeout": 60, "write_timeout": 60},
    }[backend]
    if backend == "postgresql" and "options" not in url.query:
        connect_args["options"] = "-c lock_timeout=5000 -c statement_timeout=60000"
    engine = sa.create_engine(url, poolclass=NullPool, hide_parameters=True, connect_args=connect_args)
    if backend == "sqlite":
        sa.event.listen(engine, "connect", _enable_foreign_keys)
    return engine


def check_connection(url: URL) -> None:
    with database_connection(url) as connection:
        connection.exec_driver_sql("SELECT 1")


def database_connection(url: URL) -> Connection:
    return _engine(url).connect()


@contextmanager
def write_transaction(url: URL):
    with _engine(url).begin() as connection:
        if connection.dialect.name == "sqlite":
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        if connection.dialect.name == "mysql":
            _set_mysql_strict_mode(connection)
        yield connection


def _validate_identifiers(connection: Connection, names: list[str]) -> None:
    dialect = connection.dialect
    for name in names:
        if not name.strip() or any(ord(char) < 32 for char in name):
            raise MigrationError("Use non-empty table and column names without control characters.")
        length = len(name.encode("utf-8")) if dialect.name == "postgresql" else len(name)
        if length > dialect.max_identifier_length:
            unit = "bytes" if dialect.name == "postgresql" else "characters"
            raise MigrationError(f"Limit table and column names to {dialect.max_identifier_length} {unit}.")


def _identifier_key(name: str, backend: str) -> str:
    if backend == "sqlite":
        return name.translate(SQLITE_CASE_FOLD)
    return name.lower() if backend == "mysql" else name


def _generates_id(connection: Connection, table: sa.Table, column: sa.Column) -> bool:
    if column.autoincrement is True:
        return True
    if connection.dialect.name != "sqlite" or column is not table.autoincrement_column:
        return False

    # SQLite's rowid alias generates IDs. An indexed primary key requires a value.
    indexed = connection.execute(
        sa.text("SELECT 1 FROM pragma_index_list(:name, :schema) WHERE origin = 'pk'"),
        {"name": table.name, "schema": table.schema},
    ).first()
    return indexed is None


def _has_unique_key(table: sa.Table, keys: tuple[str, ...], backend: str) -> bool:
    expected = set(keys)
    for constraint in table.constraints:
        if isinstance(constraint, (sa.PrimaryKeyConstraint, sa.UniqueConstraint)) and set(constraint.columns.keys()) == expected:
            return True
    return any(
        index.unique
        and index.dialect_options[backend].get("where") is None
        and all(isinstance(expression, sa.Column) for expression in index.expressions)
        and set(index.columns.keys()) == expected
        for index in table.indexes
    )


def _inspect_target(
    connection: Connection, name: str, data: pd.DataFrame, key_columns: tuple[str, ...] = ()
) -> tuple[MigrationPlan, sa.Table | None]:
    _validate_identifiers(connection, [name, *data.columns])
    inspector = sa.inspect(connection)
    schema = inspector.default_schema_name
    dialect = connection.dialect
    backend = dialect.name
    mysql = backend == "mysql"
    if _identifier_key(name, backend) in METADATA_TABLES:
        raise MigrationError("Choose a destination outside the ENOLA metadata tables.")
    if set(key_columns) - set(data.columns) or len(set(key_columns)) != len(key_columns):
        raise MigrationError("Choose distinct match keys from the mapped columns.")
    source_keys = {_identifier_key(column, backend) for column in data.columns}
    if len(source_keys) != len(data.columns):
        raise MigrationError("Give source columns distinct names for the destination database.")

    if not inspector.has_table(name, schema=schema):
        issues = ("Create an InnoDB table with the source columns before importing into MySQL.",) if mysql else ()
        return MigrationPlan(schema, name, create_table=not mysql, issues=issues, key_columns=key_columns), None

    base_tables = inspector.get_table_names(schema=schema)
    if name not in base_tables:
        key = _identifier_key(name, backend)
        matching = next((candidate for candidate in base_tables if _identifier_key(candidate, backend) == key), None)
        if matching is None:
            issues = ("Choose an existing base table or an unused table name.",)
            return MigrationPlan(schema, name, False, issues=issues, key_columns=key_columns), None
        name = matching

    table = sa.Table(name, sa.MetaData(), schema=schema, autoload_with=connection, resolve_fks=False)
    extra = tuple(name for name in data.columns if name not in table.c)
    destination_columns = tuple(
        (col.name, str(col.type.compile(dialect=dialect)), col.nullable) for col in table.columns
    )
    issues = []
    if key_columns and not _has_unique_key(table, key_columns, backend):
        issues.append("Choose columns that together form a primary key or unique constraint in the destination.")
    if mysql:
        options = inspector.get_table_options(name, schema=schema)
        if options.get("mysql_engine", "").lower() != "innodb":
            issues.append("The MySQL destination must use InnoDB so row inserts can be rolled back.")
        if extra:
            issues.append("Add the extra columns to the MySQL table first. MySQL commits schema changes separately.")

    names_by_key = {_identifier_key(col.name, backend): col.name for col in table.columns}
    for name_in_source in extra:
        existing = names_by_key.get(_identifier_key(name_in_source, backend))
        if existing is not None:
            issues.append(f"Rename source column {name_in_source!r} to match {existing!r} in the destination.")

    for col in table.columns:
        generated = col.computed is not None or (col.identity is not None and col.identity.always)
        if col.name in data.columns:
            if generated:
                issues.append(f"Remove the generated column {col.name!r} from the source.")
            elif not col.nullable:
                blanks = int(data[col.name].isna().sum())
                if blanks:
                    issues.append(f"Fill {blanks} blank values in required column {col.name!r}.")
        elif not col.nullable and col.server_default is None and not _generates_id(connection, table, col):
            issues.append(f"The source is missing required destination column {col.name!r}.")

    return MigrationPlan(schema, name, False, extra, destination_columns, tuple(issues), key_columns), table


def review_migration(url: URL, table_name: str, data: pd.DataFrame, keys: tuple[str, ...] = ()) -> MigrationPlan:
    with database_connection(url) as connection:
        plan, _ = _inspect_target(connection, table_name, data, keys)
        return plan


def _new_column(name: str, values: pd.Series, primary_key: bool = False) -> sa.Column:
    inferred = pd.api.types.infer_dtype(values, skipna=True)
    sql_type = {
        "boolean": sa.Boolean,
        "integer": sa.BigInteger,
        "floating": sa.Double,
        "mixed-integer-float": sa.Double,
        "datetime": sa.DateTime,
        "datetime64": sa.DateTime,
        "date": sa.Date,
        "time": sa.Time,
    }.get(inferred, sa.Text)
    return sa.Column(name, sql_type(), primary_key=primary_key, autoincrement=False)


def _column_layout(plan: MigrationPlan, table: sa.Table | None, data: pd.DataFrame) -> sa.Table:
    if table is None:
        columns = [_new_column(name, data[name], name in plan.key_columns) for name in data.columns]
        return sa.Table(plan.table, sa.MetaData(), *columns, schema=plan.schema)
    for name in plan.add_columns:
        table.append_column(_new_column(name, data[name]))
    return table


def prepare_migration(url: URL, table_name: str, data: pd.DataFrame, keys: tuple[str, ...]) -> PreparedMigration:
    with database_connection(url) as connection:
        plan, table = _inspect_target(connection, table_name, data, keys)
        layout = _column_layout(plan, table, data)
        rows, issues = validate_rows(data, layout, keys, connection.dialect.name)
    return PreparedMigration(plan, rows, issues)


def _write_rows(connection: Connection, table: sa.Table, data: pd.DataFrame) -> int:
    statement = table.insert().execution_options(preserve_rowcount=True)
    inserted = 0
    for start in range(0, len(data), 500):
        records = data.iloc[start : start + 500].to_dict("records")
        result = connection.execute(statement, records)
        if result.rowcount != len(records):
            raise MigrationError("Could not verify the inserted row count. The import was rolled back.")
        inserted += result.rowcount
    return inserted


def _set_mysql_strict_mode(connection: Connection) -> None:
    modes = connection.exec_driver_sql("SELECT @@SESSION.sql_mode").scalar_one().split(",")
    if "STRICT_ALL_TABLES" not in modes and "STRICT_TRANS_TABLES" not in modes:
        mode = ",".join([*filter(None, modes), "STRICT_ALL_TABLES"])
        connection.execute(sa.text("SET SESSION sql_mode = :mode"), {"mode": mode})


def _write_upserts(connection: Connection, table: sa.Table, data: pd.DataFrame, keys: tuple[str, ...]) -> RowCounts:
    # Compare keys in the database so collation and SQL type coercion are respected.
    # MySQL's ON DUPLICATE KEY can match an unrelated unique constraint.
    inserted = updated = unchanged = 0
    consumed = set()
    columns = list(data.columns)
    json_null_checks = {
        name: table.c[name].is_(None).label(None)
        for name in columns
        if name not in keys and isinstance(table.c[name].type, sa.JSON)
    }
    lookup_columns = [*(table.c[name] for name in columns), *json_null_checks.values()]
    for index, values in enumerate(data.itertuples(index=False, name=None)):
        row = dict(zip(columns, values))
        match = [table.c[name] == row[name] for name in keys]
        lookup = sa.select(*lookup_columns).where(*match).with_for_update()
        existing = connection.execute(lookup).mappings().one_or_none()
        if existing is None:
            connection.execute(table.insert(), row)
            existing = connection.execute(lookup).mappings().one()
            inserted += 1
        else:
            changes = {}
            for name, value in row.items():
                if name in keys:
                    continue
                if name in json_null_checks and value is sa.null():
                    changed = not existing[json_null_checks[name]]
                elif name in json_null_checks and value is sa.JSON.NULL:
                    changed = existing[name] is not None or existing[json_null_checks[name]]
                else:
                    changed = value != existing[name]
                if changed:
                    changes[name] = value
            if changes:
                connection.execute(table.update().where(*match).values(changes))
                updated += 1
            else:
                unchanged += 1
        key = tuple(existing[name] for name in keys)
        if key in consumed:
            positions = data.attrs.get("source_rows", range(2, len(data) + 2))
            raise MigrationError(f"Source row {positions[index]} repeats a match key under the destination's comparison rules.")
        consumed.add(key)
    return RowCounts(inserted, updated, unchanged)


def write_migration(connection: Connection, approved: MigrationPlan, data: pd.DataFrame) -> RowCounts:
    current, table = _inspect_target(connection, approved.table, data, approved.key_columns)
    if current != approved:
        raise MigrationError("The destination changed after review. Review the current schema and try again.")

    layout = _column_layout(current, table, data)
    rows, issues = validate_rows(data, layout, current.key_columns, connection.dialect.name)
    if issues:
        raise MigrationError("The source has invalid values. Review it again to get the row report.")

    if table is None:
        layout.create(connection)
    else:
        dialect = connection.dialect
        table_name = dialect.identifier_preparer.format_table(layout)
        for name in current.add_columns:
            definition = sa.schema.CreateColumn(layout.c[name]).compile(dialect=dialect)
            connection.exec_driver_sql(f"ALTER TABLE {table_name} ADD COLUMN {definition}")

    if current.key_columns:
        return _write_upserts(connection, layout, rows, current.key_columns)
    return RowCounts(inserted=_write_rows(connection, layout, rows))


def execute_migration(url: URL, approved: MigrationPlan, data: pd.DataFrame, *, approve_schema: bool) -> int:
    if data.empty or approved.issues:
        raise MigrationError("Resolve the review issues before running the migration.")
    if approved.changes_schema and not approve_schema:
        raise MigrationError("Approve the displayed schema changes before importing.")

    with write_transaction(url) as connection:
        counts = write_migration(connection, approved, data)
    return counts.inserted + counts.updated + counts.unchanged
