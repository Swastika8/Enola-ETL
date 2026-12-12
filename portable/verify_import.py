"""Smoke-test the portable copy with its own runtime and sample workbook."""

import importlib
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from streamlit.testing.v1 import AppTest


def main(root: Path) -> None:
    runtime = root / "runtime"
    assert sys.version_info[:2] == (3, 14)
    assert Path(sys.executable).resolve().is_relative_to(runtime)
    for package in ("streamlit", "pandas", "sqlalchemy", "openpyxl", "xlrd", "psycopg2", "pymysql"):
        module = importlib.import_module(package)
        assert Path(module.__file__).resolve().is_relative_to(runtime), package

    data = root / "data"
    database = data / "enola_studio.db"
    os.environ.update(ENOLA_MODE="local", ENOLA_AUTH_MODE="local", ENOLA_SQLITE_PATH=str(database))
    workbook = (root / "examples" / "inventory.xlsx").read_bytes()

    app = AppTest.from_file(str(root / "app" / "app.py"), default_timeout=20).run()
    app.button(key="test_connection").click().run()
    app.file_uploader(key="upload").set_value(("inventory.xlsx", workbook, "application/octet-stream")).run()
    app.button(key="review_migration").click().run()
    app.button(key="request_approval").click().run()
    app.button(key="approve_import").click().run()
    app.button(key="run_migration").click().run()
    assert not app.exception
    assert "Import complete · 5 rows processed" in [message.value for message in app.success]

    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM inventory").fetchone() == (5,)
    print("The extracted bundle imported five rows into data/enola_studio.db.")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
