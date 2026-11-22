# ENOLA Data Migration Portal

ENOLA is a workspace for importing Excel and CSV data into SQLite, PostgreSQL, or MySQL. Operators map and validate files, reviewers approve a specific plan, and each committed import produces a durable receipt.

## Run locally

Use Python 3.13 and run these commands from the project root in PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe generate_sample_data.py
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Open [the local portal](http://127.0.0.1:8501), select SQLite, and test the default destination. Local mode gives the desktop user both roles for this example.

1. Upload `inventory.xlsx`. Select **Upsert** and choose **Item Name** as the match key.
2. Select **Review migration** and **Request approval**. Open **Approvals** and approve the import.
3. Return to **Import** and select **Run migration**. The receipt shows five inserted rows. Open **History** to see the approval, operator, and import ID.
4. Repeat with `inventory_updated.xlsx` and the same key. The revised workbook adds one row and updates five. Reviewing the same file and options again shows the existing receipt.

The SQLite database, saved mappings, and receipts persist in the working directory.

## Run in Docker

This loopback-only example uses a fixed SQLite destination and a named volume for the database file.

```powershell
docker build -t enola-etl .
docker run --rm -p 127.0.0.1:8501:8501 --mount type=volume,source=enola-data,target=/data -e ENOLA_AUTH_MODE=local -e ENOLA_INIT_METADATA=1 -e ENOLA_DATABASE_URL=sqlite:////data/enola.db -e ENOLA_TARGET_TABLE=inventory -e ENOLA_ALLOW_SCHEMA_CHANGES=1 enola-etl
```

### Host for a team

Run the container behind HTTPS ingress that supports WebSockets. Set `STREAMLIT_BROWSER_SERVER_ADDRESS` to the deployed hostname and `STREAMLIT_BROWSER_SERVER_PORT` to the public port. Use OIDC for team sign-in. Mount the Streamlit secrets file at `/app/.streamlit/secrets.toml` and make it readable by UID `10001`, the app's container user. Bind-mounted SQLite directories must also be writable by that user. [Streamlit configuration reference](https://docs.streamlit.io/develop/api-reference/configuration/config.toml)

| Setting | Hosted configuration |
| --- | --- |
| `ENOLA_MODE` | `hosted` is the image default. It fixes the database and table on the server. `local` enables editable destinations for loopback use. |
| `ENOLA_AUTH_MODE` | Defaults to `oidc` in hosted mode. Use `local` for a loopback demo with one user holding both roles. |
| `ENOLA_DATABASE_URL` | Required SQLAlchemy URL, such as `postgresql+psycopg2://user:password@db:5432/enola?sslmode=require`. URL-encode special characters in credentials and follow your database provider's TLS settings. |
| `ENOLA_TARGET_TABLE` | Required table name in the database connection's default schema. |
| `ENOLA_ALLOW_SCHEMA_CHANGES` | Defaults to disabled in hosted mode. Set to `1` to allow reviewed table creation or column additions on SQLite and PostgreSQL. |
| `ENOLA_INIT_METADATA` | Set to `1` to initialize the metadata on connection. For a least-privilege deployment, provision metadata separately with `python -m imports` using a database account that can create tables. |

Inject `ENOLA_DATABASE_URL` through the host's secrets configuration. ENOLA keeps `enola_imports` and `enola_mappings` in the destination database's default schema. Grant the runtime account `SELECT`, `INSERT`, and `UPDATE` on those tables and the permissions needed for its import modes on the target. Keeping the receipt and the row writes in one database lets them commit together.

Set the callback URI at your identity provider and assign roles using the subjects from that provider's ID tokens. Operators submit and run their own approved imports. Reviewers can approve imports and view their history. Hosted OIDC approval requires a different signed-in identity from the operator. [Streamlit OIDC configuration](https://docs.streamlit.io/develop/api-reference/user/st.login)

```toml
[auth]
redirect_uri = "https://enola.example.com/oauth2callback"
cookie_secret = "replace-with-a-random-secret"
client_id = "your-client-id"
client_secret = "your-client-secret"
server_metadata_url = "https://id.example.com/.well-known/openid-configuration"

[enola_roles]
"operator-subject" = ["operator"]
"reviewer-subject" = ["reviewer"]
```

Route traffic to port `8501`. Use `/_stcore/health` as the HTTP liveness probe. The separate **Test connection** button checks database connectivity. [Streamlit Docker deployment guide](https://docs.streamlit.io/deploy/tutorials/docker)

## Import behavior

- Upload `.xlsx`, `.xls`, or a UTF-8 comma-separated `.csv`. Use a header row with unique, non-empty names. Limits are 10 MB per upload and up to 50,000 data rows, 200 columns, and 2 million cells.
- Saved mappings can rename or skip source columns. The validation report identifies original source row numbers, destination columns, and corrections for invalid values. The destination enforces its own constraints at write time.
- Append inserts a new set of rows. Upsert uses the selected primary key or unique columns to insert new keys and update matching rows. New SQLite and PostgreSQL tables can create the selected key. Review requires fresh approval when the destination schema changes.
- A completed import ID is based on the source, worksheet, mapping, destination, and match key. Repeating the same import returns that receipt. Audit records store the mapping, approver, operator, schema changes, and inserted, updated, and unchanged row counts.
- CSV fields preserve text such as `001`. Excel cell types inform new columns. Blank values become SQL `NULL` in nullable columns. A JSON field containing the literal `null` stores JSON `null`. Mapped values are checked against common destination types. An operator can reopen a pending import by uploading the same workbook and selecting the same mapping and key.
- MySQL imports use a pre-created InnoDB table with the mapped columns. MySQL commits schema changes separately from row writes. [MySQL transaction reference](https://dev.mysql.com/doc/refman/8.0/en/implicit-commit.html)

## Verify changes

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

GitHub Actions runs the import tests with disposable PostgreSQL and MySQL services, builds the Docker image, and checks its health endpoint. To run the server database tests locally, set `ENOLA_TEST_POSTGRES_URL` and `ENOLA_TEST_MYSQL_URL` to disposable databases.
