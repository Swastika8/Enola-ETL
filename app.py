"""ENOLA's Streamlit workspace for preparing, approving, and auditing imports."""

import getpass
import hashlib
import json
import logging
import os
from dataclasses import asdict
from pathlib import Path

import pandas as pd
import sqlalchemy as sa
import streamlit as st

from etl import DRIVERS, MigrationError, destination_url
from generate_sample_data import sample_workbook
from hosting import auth_mode, hosted_destination, oidc_roles
from imports import Actor, ImportStore, prepare_draft
from sources import SourceError, read_source, worksheet_names
from validation import mapped_data, report_csv


LOGGER = logging.getLogger(__name__)
STATUS_LABELS = {"pending": "Awaiting approval", "approved": "Approved", "complete": "Completed"}


def _hero():
    st.html(Path(__file__).with_name("workspace.css"))
    st.html("""
        <div class="enola-hero">
            <div class="enola-wordmark"><span class="enola-mark" aria-hidden="true">E</span> ENOLA</div>
            <h1>Migration workspace</h1>
            <p>Excel and CSV imports with column mapping, approvals, and run history.</p>
        </div>
    """)


def _actor(mode: str) -> Actor:
    auth = auth_mode(mode)
    if auth == "local":
        username = getpass.getuser()
        return Actor(f"local/{username}", frozenset({"operator", "reviewer"}), local=True, name=username)
    role_config = oidc_roles(st.secrets)
    if not st.user.get("is_logged_in", False):
        if st.button("Sign in", type="primary"):
            st.login()
        st.stop()
    subject = st.user.get("sub")
    roles = role_config.get(subject) if isinstance(subject, str) else None
    if not roles:
        st.info("Your account is signed in. Ask the workspace administrator to assign you a role.")
        if isinstance(subject, str) and 0 < len(subject) <= 255:
            st.caption("Account subject for role assignment")
            st.code(subject, language=None, wrap_lines=True)
        if st.button("Sign out"):
            st.logout()
        st.stop()
    name = st.user.get("name", "")
    return Actor(subject, roles, name=name[:255] if isinstance(name, str) else "")


def _local_destination() -> tuple[sa.URL, str]:
    engine_field, table_field = st.columns(2)
    db_type = engine_field.selectbox("Database engine", list(DRIVERS))
    table = table_field.text_input("Target table", "inventory").strip()
    driver = DRIVERS[db_type]
    if db_type == "SQLite":
        default_path = os.environ.get("ENOLA_SQLITE_PATH", "enola_studio.db")
        path = st.text_input("SQLite database file", default_path).strip()
        return destination_url(sa.URL.create(driver, database=path)), table

    host_field, port_field = st.columns([3, 1])
    host = host_field.text_input("Database host", "localhost").strip()
    default_port = 5432 if db_type == "PostgreSQL" else 3306
    port = port_field.number_input("Port", min_value=1, max_value=65535, value=default_port, key=f"{db_type}_port")
    user_field, password_field = st.columns(2)
    user = user_field.text_input("Username", "postgres" if db_type == "PostgreSQL" else "root").strip()
    password = password_field.text_input("Password", type="password", key=f"{db_type}_password")
    database = st.text_input("Database name", "enola_db").strip()
    return destination_url(sa.URL.create(driver, username=user, password=password, host=host, port=port, database=database)), table


def _configured_destination(mode: str) -> tuple[sa.URL, str, bool]:
    if mode == "local":
        with st.expander("Connection settings", expanded="store" not in st.session_state):
            url, table = _local_destination()
        return url, table, True
    return hosted_destination()


def _connect(mode: str, actor: Actor):
    with st.container(border=True, key="destination"):
        url, table, allow_schema = _configured_destination(mode)
        summary, account, action = st.columns([2, 1.35, 1], vertical_alignment="center")
        summary.markdown("**Destination**")
        summary.text(f"{table or 'Choose a table'} · {url.get_backend_name()}")
        account.markdown("**Your access**")
        account.caption(" · ".join(role.title() for role in sorted(actor.roles)))
        if not actor.local and account.button("Sign out", key="sign_out"):
            st.logout()

        context = (url, table, allow_schema)
        active = st.session_state.get("store")
        if active is not None and active[0] != context:
            st.session_state.pop("store")
            active = None
        with action:
            if st.button("Test connection", key="test_connection", width="stretch", disabled=not table):
                st.session_state.pop("store", None)
                active = None
                try:
                    initialize = mode == "local" or os.environ.get("ENOLA_INIT_METADATA") == "1"
                    store = ImportStore(url, table, initialize=initialize, allow_schema_changes=allow_schema)
                    active = (context, store)
                    st.session_state.store = active
                except MigrationError as error:
                    st.error(str(error))
                except Exception as error:
                    LOGGER.warning("Database connection failed (%s)", type(error).__name__)
                    st.error("Could not connect. Check database credentials, connectivity, and permissions.")
            if active is not None:
                st.caption(":green[●] Connected")
        return (url, table, active[1]) if active is not None else None


def _source_preview():
    uploaded = st.file_uploader("Excel workbook or CSV", type=["xlsx", "xls", "csv"], key="upload")
    if uploaded is None:
        st.session_state.pop("source_workbook", None)
        st.session_state.pop("source_preview", None)
        st.download_button(
            "Download sample workbook", sample_workbook, "inventory.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", on_click="ignore",
        )
        return None

    content = uploaded.getvalue()
    file_key = (uploaded.name, hashlib.sha256(content).hexdigest())
    try:
        workbook = st.session_state.get("source_workbook")
        if workbook is None or workbook[0] != file_key:
            st.session_state.pop("source_preview", None)
            workbook = (file_key, worksheet_names(uploaded.name, content))
            st.session_state.source_workbook = workbook
        names = workbook[1]
        sheet = st.selectbox("Worksheet", names, key=f"worksheet_{file_key[1]}") if names else None
        source_key = (file_key, sheet)
        preview = st.session_state.get("source_preview")
        if preview is None or preview[0] != source_key:
            preview = (source_key, read_source(uploaded.name, content, sheet))
            st.session_state.source_preview = preview
    except SourceError as error:
        st.error(str(error))
        return None
    except Exception as error:
        LOGGER.warning("Source parsing failed (%s)", type(error).__name__)
        st.error("Could not read this file. Check the format and save a fresh copy before uploading.")
        return None

    data = preview[1]
    st.caption(f"{len(data):,} rows · {len(data.columns):,} columns · first {min(len(data), 8)} rows shown")
    st.dataframe(data.head(8).astype("string"), hide_index=True, width="stretch")
    return preview


def _mapping_editor(store, actor, source_key, data) -> dict[str, str | None]:
    templates = store.saved_mappings(actor)
    editor_id = hashlib.sha256(str((store.target, source_key)).encode()).hexdigest()[:16]
    with st.expander("Column mapping", expanded=False):
        template = st.selectbox(
            "Saved mapping", [None, *templates], format_func=lambda name: name or "Use source names",
            key=f"mapping_template_{editor_id}",
        )
        saved = templates.get(template, {})
        defaults = {name: saved.get(name, name) for name in data.columns}
        fields = pd.DataFrame({
            "Source column": list(defaults),
            "Destination column": [target or name for name, target in defaults.items()],
            "Include": [target is not None for target in defaults.values()],
        })
        template_id = hashlib.sha256(str((template, defaults)).encode()).hexdigest()[:12]
        edited = st.data_editor(
            fields, hide_index=True, disabled=["Source column"], key=f"mapping_{editor_id}_{template_id}",
            column_config={"Destination column": st.column_config.TextColumn(required=True),
                           "Include": st.column_config.CheckboxColumn(default=True)},
        )
        mapping = {
            source: str(target).strip() if include and pd.notna(target) else "" if include else None
            for source, target, include in edited.itertuples(index=False, name=None)
        }
        name_col, save_col = st.columns([2, 1], vertical_alignment="bottom")
        name = name_col.text_input("Mapping name", value=template or "", max_chars=100, key=f"mapping_name_{editor_id}_{template_id}")
        if save_col.button("Save mapping", key=f"save_mapping_{editor_id}", disabled=not name.strip()):
            try:
                mapped_data(data, mapping)
                store.save_mapping(actor, name, mapping)
                st.toast("Column mapping saved.")
                st.rerun()
            except ValueError as error:
                st.error(str(error))
    return mapping


def _plan_details(plan: dict):
    if plan["key_columns"]:
        st.text(f"Match key · {', '.join(plan['key_columns'])}")
    if plan["create_table"]:
        st.info("This import will create the destination table.")
    if plan["add_columns"]:
        st.write("Columns to add")
        st.text("\n".join(plan["add_columns"]))


def _recorded_mapping(plan: dict):
    mapping = plan.get("mapping", {})
    if mapping:
        with st.expander("Column mapping used for this import"):
            st.dataframe(
                pd.DataFrame({"Source": list(mapping), "Destination": [name or "Skipped" for name in mapping.values()]}),
                hide_index=True, width="stretch",
            )


def _counts(job):
    inserted, updated, unchanged = st.columns(3)
    inserted.metric("Inserted", f"{job['inserted']:,}")
    updated.metric("Updated", f"{job['updated']:,}")
    unchanged.metric("Unchanged", f"{job['unchanged']:,}")


def _show_validation(draft):
    plan = draft.prepared.plan
    if plan.issues or draft.prepared.issues:
        st.error("Resolve the validation issues before submitting.")
        for message in plan.issues:
            st.text(message)
        issues = draft.prepared.issues
        if issues:
            st.caption(f"{len(issues):,} validation issues")
            st.dataframe(pd.DataFrame(asdict(issue) for issue in issues[:15]), hide_index=True, width="stretch")
            st.download_button("Download validation report", report_csv(issues), "validation-report.csv", "text/csv")
        return False
    return True


def _run_controls(store, actor, draft):
    job = store.receipt(actor, draft)
    if job is not None and job["status"] == "complete":
        st.success(f"Import complete · {job['row_count']:,} rows processed")
        _counts(job)
        st.caption("This receipt also covers retries of the same import.")
        st.code(job["id"], language=None, wrap_lines=True)
        return
    if not _show_validation(draft):
        return

    _plan_details(asdict(draft.prepared.plan))
    if draft.prepared.plan.changes_schema and not store.allow_schema_changes:
        st.error("Ask the deployment administrator to prepare the destination table before importing.")
        return
    if job is None or job["plan"] != draft.plan_snapshot:
        if st.button("Request approval", type="primary", key="request_approval", width="stretch"):
            store.submit(actor, draft)
            st.rerun()
        return
    if job["status"] == "pending":
        st.info("Awaiting reviewer approval. Open Approvals if you have the reviewer role.")
        return
    st.success("Approved and ready to run.")
    if job["submitted_by"] != actor.subject:
        st.caption("The original operator can run this import.")
        return
    if st.button("Run migration", type="primary", key="run_migration", width="stretch"):
        with st.spinner("Applying the approved import…"):
            store.run(actor, draft)
        st.rerun()


def _import_panel(url, table, store, actor):
    source_panel, review_panel = st.columns([1.8, 1], gap="large")
    with source_panel, st.container(border=True, key="source-panel"):
        st.subheader("Source file")
        source = _source_preview()
        if source is not None:
            source_key, data = source
            mapping = _mapping_editor(store, actor, source_key, data)

    with review_panel, st.container(border=True, key="review-panel"):
        st.subheader("Review import")
        if source is None:
            st.caption("Upload a source file to prepare the import.")
            return
        mode = st.radio("Write mode", ["Append", "Upsert"], horizontal=True, key="write_mode")
        try:
            columns = mapped_data(data, mapping).columns.tolist()
        except ValueError as error:
            st.error(str(error))
            return
        keys = ()
        if mode == "Upsert":
            keys = tuple(st.multiselect("Match key", columns, key="match_keys"))
            st.caption("Matching keys update rows. New keys insert rows.")
        context = (url, table, source_key, tuple(mapping.items()), keys, mode)
        record = st.session_state.get("draft")
        if record is not None and record[0] != context:
            st.session_state.pop("draft")
            record = None

        if st.button("Review migration", key="review_migration", width="stretch", disabled=mode == "Upsert" and not keys):
            (filename, source_digest), sheet = source_key
            with st.spinner("Validating rows and checking the destination…"):
                draft = prepare_draft(url, table, data, mapping, keys, filename, sheet, source_digest)
            record = (context, draft)
            st.session_state.draft = record
        if record is not None:
            _run_controls(store, actor, record[1])


def _approvals(store, actor):
    st.subheader("Approval queue")
    pending = store.history(actor, pending=True, page_size=100)
    if not pending:
        st.caption("There are no imports awaiting approval.")
        return
    jobs = {job["id"]: job for job in pending}
    selected = st.selectbox("Import to review", list(jobs), format_func=lambda key: f"{jobs[key]['filename']} · {key[:10]}")
    job = jobs[selected]
    plan = json.loads(job["plan"])
    st.text(f"{plan['schema']}.{plan['table']} · {job['row_count']:,} rows")
    st.text(f"Submitted by {job['submitter_name'] or job['submitted_by']}")
    _plan_details(plan)
    _recorded_mapping(plan)
    if job["submitted_by"] == actor.subject and not actor.local:
        st.info("A different reviewer must approve this import.")
    elif st.button("Approve import", type="primary", key="approve_import"):
        store.approve(actor, selected, job["revision"])
        st.toast("Import approved.")
        st.rerun()


def _history(store, actor):
    with st.container(border=True, key="history-panel"):
        st.subheader("Import history")
        filter_column, page_column = st.columns(2)
        status = filter_column.selectbox(
            "Status", [None, *STATUS_LABELS], format_func=lambda value: STATUS_LABELS.get(value, "All statuses"),
        )
        page = page_column.number_input("History page", min_value=1, step=1, value=1, key=f"history_page_{status}")
        jobs = store.history(actor, status=status, page=page)
        if not jobs:
            st.caption("No imports match this page and status.")
            return
        st.download_button(
            "Download audit CSV", lambda: store.audit_csv(actor, status), "enola-audit.csv", "text/csv",
            on_click="ignore", help="Exports all visible imports that match the selected status.",
        )
        summary = pd.DataFrame({
            "Source": job["filename"], "Status": STATUS_LABELS[job["status"]],
            "Rows": job["row_count"], "Inserted": job["inserted"], "Updated": job["updated"],
            "Operator": job["operator_name"] or job["executed_by"] or job["submitter_name"] or job["submitted_by"],
            "Approved by": job["reviewer_name"] or job["approved_by"],
            "Submitted (UTC)": job["submitted_at"],
        } for job in jobs)
        st.dataframe(summary, hide_index=True, width="stretch", height=min(350, 42 + 35 * len(summary)))
        by_id = {job["id"]: job for job in jobs}
        selected = st.selectbox("Import receipt", list(by_id), format_func=lambda key: f"{by_id[key]['filename']} · {key[:10]}")
        job = by_id[selected]
        plan = json.loads(job["plan"])
        st.text(f"Destination · {plan['schema']}.{plan['table']}")
        _plan_details(plan)
        _recorded_mapping(plan)
        if job["status"] == "complete":
            _counts(job)
            timestamp = job["executed_at"].split("+")[0].replace("T", " ")
            st.text(f"Executed by {job['operator_name'] or job['executed_by']} · {timestamp} UTC")
        st.code(selected, language=None, wrap_lines=True)


def _render_panel(render, *args):
    try:
        render(*args)
    except (MigrationError, ValueError) as error:
        st.error(str(error))
    except sa.exc.IntegrityError:
        st.error("The destination rejected one or more rows. Check its unique, foreign key, and other constraints.")
    except Exception as error:
        LOGGER.warning("Workspace operation failed (%s)", type(error).__name__)
        st.error("The database could not confirm this action. Refresh the workspace before retrying.")


def main():
    st.set_page_config(page_title="ENOLA Data Migration Portal", layout="wide")
    _hero()
    mode = os.environ.get("ENOLA_MODE", "local")
    try:
        if mode not in {"local", "hosted"}:
            raise MigrationError("Set ENOLA_MODE to local or hosted.")
        actor = _actor(mode)
        connected = _connect(mode, actor)
    except MigrationError as error:
        st.error(str(error))
        return
    if connected is None:
        st.info("Test the database connection to open the workspace.")
        return

    url, table, store = connected
    views = []
    if "operator" in actor.roles:
        views.append(("Import", _import_panel, (url, table, store, actor)))
    if "reviewer" in actor.roles:
        views.append(("Approvals", _approvals, (store, actor)))
    views.append(("History", _history, (store, actor)))
    for tab, (_, render, args) in zip(st.tabs([view[0] for view in views]), views):
        with tab:
            _render_panel(render, *args)


if __name__ == "__main__":
    main()
