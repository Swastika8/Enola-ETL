# ENOLA · Data Migration Portal

Import **Excel and CSV files into SQLite, PostgreSQL or MySQL**. ENOLA checks rows before writing, shows reviewers exactly which tables and columns will change, and records each import so a retry can reuse the same receipt.

> [!TIP]
> **[↓ Download ENOLA for Windows x64 · ZIP · 119 MB](https://github.com/Swastika8/Enola-ETL/releases/download/v1.0.0/ENOLA-Windows-x64.zip)**
>
> Python, SQLite and two sample workbooks are included. You can try the full workflow offline with one Windows account. [Release notes and SHA-256](https://github.com/Swastika8/Enola-ETL/releases/tag/v1.0.0)

[Run from source](#run-from-source) · [Deploy on free hosting](#deploy-online-on-render) · [Build the Windows ZIP](portable/README.md) · [View CI results](https://github.com/Swastika8/Enola-ETL/actions/workflows/ci.yml)

## Try the sample import

1. **Start ENOLA.** Right-click the downloaded ZIP, choose **Extract All**, and open `ENOLA\ENOLA.exe` in the extracted folder. The workspace opens in your browser.
2. **Connect.** Keep **SQLite** and the `inventory` table selected. Click **Test connection**.
3. **Preview the import.** Upload `examples\inventory.xlsx`. Select **Upsert** and choose **Item Name** as the **Match key**. Click **Review migration** to see the proposed table.
4. **Approve and run.** Click **Request approval**, then **Approvals → Approve import**. Return to **Import → Run migration**. The local demo gives you both roles.
5. **Check the result.** Repeat steps 3 and 4 with `examples\inventory_updated.xlsx`. Open **History** to compare the receipts or select **Download audit CSV**.

| What you try | What you should see | Rows in the table |
| --- | --- | ---: |
| Import the first workbook | ENOLA creates the table and inserts five items. | 5 |
| Import the revised workbook | Two new columns appear. ENOLA updates five items and adds a platter. | 6 |
| Review the revised workbook again with the same settings | The existing receipt appears. No rows are written twice. | 6 |

To stop the app, right-click the ENOLA icon in the Windows notification area and select **Exit ENOLA**. Keep the `data` folder when upgrading. It contains the local database, saved mappings and import history. The Windows launcher is unsigned.

## How it works

The Python app uses Streamlit for the workspace, pandas for tabular data and SQLAlchemy for database operations.

- **Validation** checks mapped values against destination types and required fields. A downloadable report identifies the original spreadsheet rows that need corrections. [Validation code](validation.py)
- **Approval** ties a reviewer’s decision to a specific import plan. A change to the destination schema triggers a new review. Hosted workspaces require a different account to approve the operator’s import. [Approval and receipt logic](imports.py)
- **Retry protection** records the data changes and completed receipt in one database transaction. Tests cover simultaneous retries and rollback after a failed write. [Import tests](tests/test_imports.py) · [Migration tests](tests/test_migration.py)

## Run from source

Use Python 3.13 and run these commands from the project root in PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe generate_sample_data.py
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Open [the local portal](http://127.0.0.1:8501) and follow [the sample import](#try-the-sample-import) from step 2. The generator writes both workbooks to the project root. The default SQLite database, saved mappings and receipts persist there as well.

## Run in Docker

This loopback-only example uses a fixed SQLite destination and a named volume for the database file.

```powershell
docker build -t enola-etl .
docker run --rm -p 127.0.0.1:8501:8501 --mount type=volume,source=enola-data,target=/data -e ENOLA_AUTH_MODE=local -e ENOLA_INIT_METADATA=1 -e ENOLA_DATABASE_URL=sqlite:////data/enola.db -e ENOLA_TARGET_TABLE=inventory -e ENOLA_ALLOW_SCHEMA_CHANGES=1 enola-etl
```

## Deploy online on Render

For a **free, low-traffic deployment**, run the Docker app on Render Free and store imports, mappings and receipts in Neon Free PostgreSQL. Render's free web service sleeps after 15 minutes without traffic and can take about a minute to wake. Its local files are temporary. Neon keeps the database separate from the app and has storage and compute limits. [Render free limits](https://render.com/docs/free) · [Neon free plan](https://neon.com/pricing)

The hosted workspace requires Google sign-in and an assigned role for each user. The Windows ZIP lets visitors try the sample immediately without requesting access.

### 1. Create the database and service

1. Create a **Free** project in Neon. Select **Connect**, turn off connection pooling, and copy the direct PostgreSQL connection string with its TLS parameters. Store it in the service's environment settings. [Neon connections](https://neon.com/docs/connect/connect-from-any-app)
2. In Render, select **New → Web Service**. Connect `Swastika8/Enola-ETL` or your fork, select `main`, choose **Docker** and the **Free** instance type. Leave **Root Directory** blank, use the Dockerfile's start command and set **Health Check Path** to `/_stcore/health`. [Render Docker services](https://render.com/docs/docker)
3. In **Environment**, set the values below. Create the service and copy its `https://…onrender.com` URL. The startup check will fail until you add the sign-in file in [Configure sign-in](#2-configure-sign-in). [Render environment settings](https://render.com/docs/configure-environment-variables)

| Environment variable | Value |
| --- | --- |
| `ENOLA_MODE` | `hosted` |
| `ENOLA_AUTH_MODE` | `oidc` |
| `ENOLA_DATABASE_URL` | The full Neon connection string, including `sslmode=require`. |
| `ENOLA_TARGET_TABLE` | `inventory` for the example, or the target table in the connection's default schema. |
| `ENOLA_INIT_METADATA` | `1` to create the ENOLA metadata tables on the first start with a database account that can create tables. |
| `ENOLA_ALLOW_SCHEMA_CHANGES` | `1` to let an approved import create the example table. Use `0` with an existing target when the service should only write rows. |

If you already use Render Postgres, use its **Internal Database URL** in the same region as the service. Render's free Postgres databases expire after 30 days. [Render Postgres connections](https://render.com/docs/postgresql-creating-connecting) · [Free database limits](https://render.com/docs/free#free-postgres)

### 2. Configure sign-in

1. In Google Cloud's **Google Auth Platform**, configure your app's audience and create an OAuth client of type **Web application**. Register `https://YOUR-SERVICE.onrender.com/oauth2callback` as the authorized redirect URI. If the app is in testing, add both the operator and reviewer as test users. [Google's OIDC setup](https://developers.google.com/identity/openid-connect/openid-connect)
2. In Render, open **Environment → Secret Files** and add `enola-secrets.toml`. Replace the placeholders with the service URL, your new client credentials, and a strong random cookie secret. Save and deploy. Use an empty roles table for the initial account setup. [Render secret files](https://render.com/docs/configure-environment-variables#secret-files) · [Streamlit sign-in settings](https://docs.streamlit.io/develop/api-reference/user/st.login)

```toml
[auth]
redirect_uri = "https://YOUR-SERVICE.onrender.com/oauth2callback"
cookie_secret = "replace-with-a-random-secret"
client_id = "your-client-id"
client_secret = "your-client-secret"
server_metadata_url = "https://accounts.google.com/.well-known/openid-configuration"

[enola_roles]
```

Generate a cookie secret locally with `python -c "import secrets; print(secrets.token_urlsafe(48))"` and put it in the secret file.

Open the app and sign in with each account. Copy its **Account subject** from the access screen. Replace the empty `[enola_roles]` section with the following assignments, substituting the actual subjects. Save and redeploy. Use two different Google accounts for operator and reviewer approval.

```toml
[enola_roles]
"operator-subject" = ["operator"]
"reviewer-subject" = ["reviewer"]
```

### 3. Verify the deployment

Sign in as the operator, choose **Test connection**, download the sample workbook, and submit it with **Item Name** as the match key. Approve with the reviewer account, run it with the operator account, and check **History** for five inserted rows and the downloadable audit CSV. `/_stcore/health` checks the running web process. The container separately checks configuration and database connectivity before it starts serving.

After the first import, set `ENOLA_INIT_METADATA=0`. Set `ENOLA_ALLOW_SCHEMA_CHANGES=0` when the destination schema is managed separately. For a least-privilege deployment, provision `enola_imports` and `enola_mappings` with `python -m imports` using a setup account and give the runtime account `SELECT`, `INSERT`, and `UPDATE` on those tables plus its required target permissions. The container's `python -m hosting --check` validates settings and connectivity without creating tables.

For another Docker host, mount the secret file at `/etc/secrets/enola-secrets.toml` so UID `10001` or group `1000` can read it. Set `STREAMLIT_BROWSER_SERVER_ADDRESS` and `STREAMLIT_BROWSER_SERVER_PORT` to the public hostname and port if your host does not provide Render's environment variables. [Streamlit configuration reference](https://docs.streamlit.io/develop/api-reference/configuration/config.toml)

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

The **Build Windows portable ZIP** workflow can be run manually from GitHub Actions. It builds and smoke-tests the archive on Windows x64 before attaching it to the run. [Windows package instructions](portable/README.md)
