# ==============================================================================
# ENOLA DATA MIGRATION PORTAL - UTILITIES & ETL PIPELINE (app.py)
# ==============================================================================
# This single-file Streamlit application acts as an intelligent Excel-to-Database
# data migration portal.
#
# STRUCTURAL LAYOUT:
# - Main Centered Panel: Step 1 (Database Connection & Table Name), Step 2 (Excel Upload 
#   & Inspection), Step 3 (Schema Check), and Step 4 (ETL Migration).
# - ABSOLUTELY NO SIDEBAR: All controls run sequentially in the main content container.
# ==============================================================================

import streamlit as st
import pandas as pd
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.exc import SQLAlchemyError
import io
import os

# ------------------------------------------------------------------------------
# 1. UI CUSTOM CSS STYLING (SCRABBLE TILES & ACCENTS & CARD LAYOUTS)
# ------------------------------------------------------------------------------
def inject_custom_styles():
    """
    Injects custom CSS to style the Streamlit interface.
    - Background: Uses the user's Scrabble Tiles URL placeholder overlaid with a 
      semi-transparent warm cream tint (#F4F1EA at 88% opacity) directly on the main container.
    - Buttons & Accents: Deep Earthy Olive (#3D4A3E).
    """
    scrabble_tiles_url = "[INSERT_YOUR_SCRABBLE_TILES_IMAGE_DIRECT_URL_HERE]"
    
    st.markdown(
        f"""
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Outfit:wght@300;400;500;600;700&display=swap');
        
        /* Global font and background setups targeting the main page container (.stApp) */
        html, body, [class*="css"], .stApp {{
            font-family: 'Outfit', sans-serif !important;
            background-image: linear-gradient(rgba(244, 241, 234, 0.88), rgba(244, 241, 234, 0.88)), 
                              url("{scrabble_tiles_url}");
            background-size: cover;
            background-repeat: no-repeat;
            background-attachment: fixed;
            color: #2B2621 !important;
        }}
        
        /* Ensure alert texts and descriptions wrap correctly to avoid clipping */
        .stAlert, div[data-testid="stNotification"] {{
            word-wrap: break-word !important;
            word-break: break-word !important;
            white-space: normal !important;
        }}

        /* Clean editorial titles and header weights */
        h1, h2, h3, h4, h5, h6 {{
            font-family: 'Outfit', sans-serif !important;
            color: #3D4A3E !important;
            font-weight: 600 !important;
            letter-spacing: -0.01em !important;
            margin-top: 1rem !important;
        }}
        
        /* Warm Sand card containers */
        .enola-card {{
            background-color: #D9D2C5 !important;
            padding: 1.5rem !important;
            border-radius: 12px !important;
            border: 1px solid #C4BCAC !important;
            margin-bottom: 2rem !important;
            box-shadow: 0 4px 12px rgba(52, 38, 33, 0.04) !important;
            color: #2B2621 !important;
        }}
        
        /* Input controls background alignments */
        .stApp input, .stApp select, .stApp textarea, div[role="listbox"] {{
            background-color: #F4F1EA !important;
            border: 1px solid #C4BCAC !important;
            color: #2B2621 !important;
            border-radius: 6px !important;
        }}
        
        /* Active focus outline override */
        input:focus, select:focus {{
            border-color: #3D4A3E !important;
            box-shadow: 0 0 0 1px #3D4A3E !important;
        }}
        
        /* Olive active action buttons with transition animations */
        div.stButton > button {{
            background-color: #3D4A3E !important;
            color: #F4F1EA !important;
            border: 1px solid #3D4A3E !important;
            border-radius: 8px !important;
            padding: 0.6rem 2rem !important;
            font-weight: 500 !important;
            font-size: 1rem !important;
            cursor: pointer !important;
            transition: all 0.25s cubic-bezier(0.25, 0.8, 0.25, 1) !important;
            box-shadow: 0 2px 5px rgba(0,0,0,0.05) !important;
            width: 100% !important;
        }}
        
        div.stButton > button:hover {{
            background-color: #2B352C !important;
            border-color: #2B352C !important;
            color: #F4F1EA !important;
            transform: translateY(-2px) !important;
            box-shadow: 0 6px 16px rgba(61, 74, 62, 0.2) !important;
        }}
        
        div.stButton > button:active {{
            transform: translateY(0) !important;
        }}
        </style>
        """,
        unsafe_allow_html=True
    )

def render_custom_alert(message, level="info"):
    """
    Utility replacing bootstrap alerts with structured, olive-tinted sand HTML boxes.
    """
    if level == "success":
        bg_color = "#E0E7E1"       # Soft light olive
        border_color = "#3D4A3E"   # Deep olive accent
        icon = "🟢"
    elif level == "warning":
        bg_color = "#ECE5D8"       # Soft sand clay
        border_color = "#A39785"   # Medium sand
        icon = "⚠️"
    else: # info
        bg_color = "#ECE7DE"       # Muted cream sand
        border_color = "#C4BCAC"   # Light border sand
        icon = "ℹ️"
    
    st.markdown(
        f"""
        <div style="
            background-color: {bg_color};
            border-left: 4px solid {border_color};
            color: #2B2621;
            padding: 1rem 1.25rem;
            border-radius: 8px;
            margin: 1rem 0;
            font-family: 'Outfit', sans-serif;
            font-size: 0.95rem;
            line-height: 1.5;
            border-top: 1px solid {border_color}33;
            border-right: 1px solid {border_color}33;
            border-bottom: 1px solid {border_color}33;
            box-shadow: 0 3px 6px rgba(0,0,0,0.01);
            word-wrap: break-word;
            word-break: break-word;
            white-space: normal;
        ">
            <span style="margin-right: 0.6rem; font-size: 1.1em;">{icon}</span>
            {message}
        </div>
        """,
        unsafe_allow_html=True
    )

def render_connection_cheat_sheet():
    """
    Displays a prominent, styled connection cheat sheet inside Step 1 to assist
    beginners on defaults and file-level requirements.
    """
    st.markdown(
        """
        <div style="
            background-color: #ECE5D8;
            border-left: 4px solid #3D4A3E;
            color: #2B2621;
            padding: 1.25rem;
            border-radius: 8px;
            margin-bottom: 1.5rem;
            font-family: 'Outfit', sans-serif;
            font-size: 0.95rem;
            line-height: 1.5;
            box-shadow: 0 2px 8px rgba(0, 0, 0, 0.02);
        ">
            <h4 style="margin: 0 0 0.5rem 0; color: #3D4A3E; font-size: 1.1rem; font-weight: 600;">💡 Connection Quick-Start Guide</h4>
            <ul style="margin: 0; padding-left: 1.2rem; list-style-type: square;">
                <li style="margin-bottom: 0.4rem;">
                    <strong>SQLite (Recommended / Default):</strong> No database server setup required. 
                    Simply enter a file path (e.g., <code>enola_studio.db</code>). 
                    Clicking test/save automatically creates the database in your app folder.
                </li>
                <li>
                    <strong>PostgreSQL Defaults:</strong> 
                    Host: <code>localhost</code> (runs on your local machine) | 
                    Port: <code>5432</code> (default PostgreSQL channel) | 
                    Username: <code>postgres</code> (default master user) | 
                    Password: [your database password] | 
                    Database Name: An existing database name configured in pgAdmin (e.g., <code>postgres</code> or <code>enola_db</code>).
                </li>
            </ul>
        </div>
        """,
        unsafe_allow_html=True
    )

# ------------------------------------------------------------------------------
# 2. CORE DATABASE DIALECT HELPER OPERATIONS & FRIENDLY ERRORS
# ------------------------------------------------------------------------------
def build_connection_url(db_type, host="", port="", user="", password="", db_name="", sqlite_path=""):
    """
    Constructs a SQLAlchemy connection string.
    SQLite: sqlite:///path_to_db
    PostgreSQL: postgresql+psycopg2://user:pass@host:port/dbname
    MySQL: mysql+pymysql://user:pass@host:port/dbname
    """
    if db_type == "SQLite":
        return f"sqlite:///{sqlite_path.strip()}"
    elif db_type == "PostgreSQL":
        return f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{db_name}"
    elif db_type == "MySQL":
        return f"mysql+pymysql://{user}:{password}@{host}:{port}/{db_name}"
    return ""

def test_db_connection(url):
    """
    Tests engine connectivity using short execution query logic.
    Catches driver operational errors and intercepts them to provide clean,
    user-friendly plain English explanations instead of raw tracebacks.
    """
    try:
        engine = sa.create_engine(url)
        with engine.connect() as connection:
            connection.execute(sa.text("SELECT 1"))
        return True, "Connection successful."
    except Exception as e:
        err_msg = str(e)
        # Check for common database driver operational errors (e.g. host unreachable, driver missing)
        if "OperationalError" in err_msg or "Connection refused" in err_msg or "can't translate host name" in err_msg:
            friendly_msg = "Could not reach the database server. Please verify your Database Host / Port settings, check if the server is running, or switch the engine to SQLite for local sandbox testing."
        elif "Access denied" in err_msg or "password authentication failed" in err_msg:
            friendly_msg = "Access Denied. Please verify that your Username and Password credentials match the database rules."
        elif "database does not exist" in err_msg or "Unknown database" in err_msg:
            friendly_msg = "The specified Database Name does not exist on the server. Please check the name or verify it has been created."
        elif "psycopg2" in err_msg and "ModuleNotFoundError" in err_msg:
            friendly_msg = "The PostgreSQL driver (psycopg2) is not installed on this system. Please run 'pip install psycopg2-binary' to enable PostgreSQL support."
        elif "pymysql" in err_msg and "ModuleNotFoundError" in err_msg:
            friendly_msg = "The MySQL driver (pymysql) is not installed on this system. Please run 'pip install pymysql' to enable MySQL support."
        else:
            friendly_msg = f"Database connection issue: {err_msg}"
        return False, friendly_msg

# ------------------------------------------------------------------------------
# 3. INTERACTIVE WEB ENGINE & LAYOUT
# ------------------------------------------------------------------------------
def main():
    inject_custom_styles()
    
    # Header area
    st.markdown('<h1 style="text-align: center; font-size: 2.8rem; margin-bottom: 0.5rem;">ENOLA Data Migration Portal</h1>', unsafe_allow_html=True)
    st.markdown('<div style="text-align: center; color: #5A5449; font-size: 1.1rem; margin-bottom: 2.5rem; font-style: italic;">Intelligent, database-agnostic ETL migration tools.</div>', unsafe_allow_html=True)
    
    # Initialize connection parameters inside Streamlit session states
    if "connection_valid" not in st.session_state:
        st.session_state["connection_valid"] = False
    if "active_db_url" not in st.session_state:
        st.session_state["active_db_url"] = ""
    if "active_db_type" not in st.session_state:
        st.session_state["active_db_type"] = ""

    # ==========================================================================
    # STEP 1: DATABASE SETUP (CENTERED MAIN WORKSPACE)
    # ==========================================================================
    st.markdown('<div class="enola-card">', unsafe_allow_html=True)
    st.markdown('### Step 1: Database Setup')
    
    # Renders the tutorial cheat sheet guide directly inside Step 1
    render_connection_cheat_sheet()
    
    # Use columns to lay out inputs side-by-side preventing vertical stretch
    col_engine, col_table = st.columns([1, 1])
    with col_engine:
        # Defaults to SQLite selection
        db_type = st.selectbox(
            "Database Engine",
            ["SQLite", "PostgreSQL", "MySQL"],
            index=0,
            help="Select database dialect to migrate raw datasets into."
        )
    with col_table:
        target_table = st.text_input(
            "Target Table Name",
            value="inventory",
            help="Name of table to receive spreadsheet records."
        ).strip()
    
    db_url = ""
    
    # Dynamically toggle input boxes: Hiding server fields entirely for SQLite
    if db_type == "SQLite":
        col_path, = st.columns([1])
        with col_path:
            sqlite_path = st.text_input(
                "SQLite Database File Name", 
                value="enola_studio.db",
                help="Filename or relative path. File automatically generated if it does not exist."
            )
            db_url = build_connection_url(db_type, sqlite_path=sqlite_path)
    else:
        # Render server fields side-by-side in columns for PostgreSQL / MySQL
        row1_col1, row1_col2 = st.columns([3, 1])
        with row1_col1:
            host = st.text_input("Database Host", value="localhost")
        with row1_col2:
            default_port = "5432" if db_type == "PostgreSQL" else "3306"
            port = st.text_input("Port", value=default_port)
            
        row2_col1, row2_col2 = st.columns([1, 1])
        with row2_col1:
            user = st.text_input("Username", value="postgres" if db_type == "PostgreSQL" else "root")
        with row2_col2:
            password = st.text_input("Password", type="password")
            
        row3_col1, = st.columns([1])
        with row3_col1:
            db_name = st.text_input("Database Name", value="enola_db")
            
        db_url = build_connection_url(db_type, host, port, user, password, db_name)
    
    st.markdown("<br>", unsafe_allow_html=True)
    col_btn, col_status = st.columns([1, 2])
    
    with col_btn:
        if st.button("Test & Save Connection"):
            if not target_table:
                st.error("Target table name must be set.")
            else:
                is_ok, msg = test_db_connection(db_url)
                if is_ok:
                    st.session_state["connection_valid"] = True
                    st.session_state["active_db_url"] = db_url
                    st.session_state["active_db_type"] = db_type
                else:
                    st.session_state["connection_valid"] = False
                    st.session_state["active_db_url"] = ""
                    st.session_state["active_db_type"] = ""
                    st.error(msg)
                    
    with col_status:
        # Show active connection state dynamically on the main workspace
        if st.session_state["connection_valid"]:
            st.markdown(
                f'<div style="padding: 0.5rem 1rem; text-align: center; border-radius: 6px; background-color: #E0E7E1; color: #3D4A3E; font-weight: 500; border: 1px solid #3D4A3E;">'
                f'🟢 Connected: {st.session_state["active_db_type"]}</div>', 
                unsafe_allow_html=True
            )
        else:
            st.markdown(
                '<div style="padding: 0.5rem 1rem; text-align: center; border-radius: 6px; background-color: #ECE5D8; color: #8A7F71; font-weight: 500; border: 1px solid #A39785;">'
                '🔴 Offline: Establish Database Connection</div>', 
                unsafe_allow_html=True
            )
            
    st.markdown('</div>', unsafe_allow_html=True)

    # ==========================================================================
    # STEP 2: EXCEL FILE UPLOAD & INSPECTION (MAIN PANEL)
    # ==========================================================================
    st.markdown('<div class="enola-card">', unsafe_allow_html=True)
    st.markdown('### Step 2: Excel File Upload & Inspection')
    
    uploaded_file = st.file_uploader(
        "Upload Source File (.xlsx, .xls)", 
        type=["xlsx", "xls"],
        help="Upload tabular Excel workbook sheet to migrate."
    )
    
    df = None
    if uploaded_file is not None:
        try:
            # WHY PANDAS?
            # Pandas is the industry standard for tabular data manipulation in Python.
            # Compared to native Python loops or the built-in 'csv'/'openpyxl' readers:
            # 1. Performance: Pandas is built on top of NumPy (C-optimized array operations), 
            #    meaning operations are vectorized rather than iteratively processed.
            # 2. Data Type Inference: It automatically detects numeric, date, and text types.
            # 3. Direct DB Writing: It integrates natively with SQLAlchemy via 'to_sql()', 
            #    completely bypassing manual INSERT statement generation.
            df = pd.read_excel(uploaded_file)
            
            # Displays preview only after sheet parsing, avoiding empty card blocks
            st.dataframe(df.head(5), use_container_width=True)
            st.markdown(f"📁 **File Loaded:** `{uploaded_file.name}` | Rows: `{df.shape[0]}` | Columns: `{df.shape[1]}`")
        except Exception as e:
            st.error(f"Failed to read file: {e}")
            
    st.markdown('</div>', unsafe_allow_html=True)

    # ==========================================================================
    # STEP 3: SCHEMA COMPARISON & ALIGNMENT (MAIN PANEL - CONDITIONAL VISIBILITY)
    # ==========================================================================
    schema_ready = False
    columns_to_add = []
    table_exists = False
    auto_adjust = False

    # This component block remains hidden until db connects and workbook loads
    if st.session_state["connection_valid"] and df is not None:
        st.markdown('<div class="enola-card">', unsafe_allow_html=True)
        st.markdown('### Step 3: Schema Comparison & Mismatch Resolution')
        
        try:
            active_url = st.session_state["active_db_url"]
            engine = sa.create_engine(active_url)
            
            # WHY INSPECT?
            # To compare the schema of our Excel sheet to a database table, we need metadata.
            # 'inspect' is a SQLAlchemy module that queries system catalogs (like information_schema 
            # in Postgres or sqlite_master in SQLite) and returns them as uniform Python dictionaries.
            # Using 'inspect' is vastly superior to running 'SELECT * FROM table LIMIT 0' because:
            # - It is database-agnostic.
            # - It avoids executing database queries on possibly large tables, saving resources.
            # - It avoids SQL injection vulnerabilities since we do not concatenate table names into raw queries.
            inspector = inspect(engine)
            table_exists = inspector.has_table(target_table)
            
            if table_exists:
                db_cols_info = inspector.get_columns(target_table)
                existing_db_columns = [col['name'] for col in db_cols_info]
                excel_columns = list(df.columns)
                
                columns_to_add = [col for col in excel_columns if col not in existing_db_columns]
                
                if len(columns_to_add) == 0:
                    render_custom_alert("Perfect Match! The spreadsheet matches the target schema precisely.", "success")
                    schema_ready = True
                else:
                    cols_list = ", ".join([f"'{c}'" for c in columns_to_add])
                    render_custom_alert(
                        f"Target table exists but is missing these columns: {cols_list}.", 
                        "warning"
                    )
                    
                    auto_adjust = st.checkbox(
                        "Automatically adjust database schema (Add missing columns)",
                        value=True,
                        help="Check this box to automatically run ALTER TABLE statements during execution."
                    )
                    
                    if auto_adjust:
                        schema_ready = True
                    else:
                        schema_ready = False
            else:
                render_custom_alert(
                    f"Table '{target_table}' does not exist. A brand new table matching the spreadsheet schema will be automatically created.", 
                    "info"
                )
                schema_ready = True
                
        except Exception as e:
            st.error(f"Schema comparison analysis failed: {e}")
            
        st.markdown('</div>', unsafe_allow_html=True)

    # ==========================================================================
    # STEP 4: DATA MIGRATION EXECUTION (MAIN PANEL - CONDITIONAL VISIBILITY)
    # ==========================================================================
    # Hidden until database connected, sheet uploaded, and schema check passes
    is_ready_to_migrate = st.session_state["connection_valid"] and (df is not None) and schema_ready
    
    if is_ready_to_migrate:
        st.markdown('<div class="enola-card">', unsafe_allow_html=True)
        st.markdown('### Step 4: Data Migration Execution')
        
        render_custom_alert("All validation stages verified. Click execute to begin database insertion.", "success")
        
        if st.button("Execute Migration"):
            with st.spinner("Processing transaction..."):
                try:
                    active_url = st.session_state["active_db_url"]
                    engine = sa.create_engine(active_url)
                    
                    # WHY ENGINE.BEGIN() / TRANSACTION MANAGEMENT?
                    # Transactions are a fundamental pillar of database consistency (ACID properties).
                    # When we load data, we might need to modify schema (ALTER TABLE) and then write rows.
                    # If the row insertion fails midway, we do not want to leave the database in a 
                    # corrupted or partially-inserted state.
                    # 'engine.begin()' is a context manager that:
                    # 1. Automatically initiates a transaction.
                    # 2. Automatically commits all changes to the database on successful block exit.
                    # 3. Automatically rolls back ALL modifications (including table changes if supported) 
                    #    if an exception occurs, preserving data integrity.
                    with engine.begin() as conn:
                        # Alter schema if missing columns detected and selection active
                        if table_exists and len(columns_to_add) > 0 and auto_adjust:
                            for col in columns_to_add:
                                if engine.dialect.name == "mysql":
                                    escaped_table = f"`{target_table}`"
                                    escaped_col = f"`{col}`"
                                    col_type = "VARCHAR(255)"
                                else:
                                    escaped_table = f'"{target_table}"'
                                    escaped_col = f'"{col}"'
                                    col_type = "TEXT"
                                
                                alter_sql = f"ALTER TABLE {escaped_table} ADD COLUMN {escaped_col} {col_type};"
                                conn.execute(sa.text(alter_sql))
                                
                        # Insert dataset records
                        if_exists_mode = 'append' if table_exists else 'fail'
                        df.to_sql(
                            name=target_table,
                            con=conn,
                            if_exists=if_exists_mode,
                            index=False
                        )
                        
                    render_custom_alert(
                        f"Migration complete! Successfully migrated {df.shape[0]} rows into '{target_table}'.",
                        "success"
                    )
                    
                except SQLAlchemyError as err:
                    err_msg = str(err)
                    if "OperationalError" in err_msg:
                        friendly_msg = "Could not write to database due to active server connection issues. Please check your database rules and configuration settings."
                    else:
                        friendly_msg = f"Database Transaction Failed (Safely Rolled Back): {err_msg}"
                    st.error(friendly_msg)
                except Exception as e:
                    st.error(f"Migration execution failed: {e}")
                    
        st.markdown('</div>', unsafe_allow_html=True)

if __name__ == "__main__":
    main()
