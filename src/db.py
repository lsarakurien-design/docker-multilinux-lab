import sqlite3

def init_db(path="data/packages.db"):
    """Create database and tables if they don't exist."""
    conn = sqlite3.connect(path)
    cur = conn.cursor()
    # Table for packages
    cur.execute("""
        CREATE TABLE IF NOT EXISTS packages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            version TEXT,
            missing INTEGER
        )
    """)
    # Table for files
    cur.execute("""
        CREATE TABLE IF NOT EXISTS files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            package_id INTEGER,
            path TEXT,
            md5 TEXT,
            FOREIGN KEY (package_id) REFERENCES packages(id)
        )
    """)
    conn.commit()
    return conn


def save_package(conn, pkg):
    """Insert a package and its files into the database."""
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO packages(name, version, missing) VALUES (?,?,?)",
        (pkg.get("name"), pkg.get("version"), 1 if pkg.get("missing") else 0)
    )
    pid = cur.lastrowid  # package id
    for f in pkg.get("files", []):
        cur.execute(
            "INSERT INTO files(package_id, path, md5) VALUES (?,?,?)",
            (pid, f.get("path"), f.get("md5"))
        )
    conn.commit()
