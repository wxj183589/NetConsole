"""usage: add_indexes.py DEVICES_DB  — add the experiment indexes (add_indexes.sql) to a seeded copy."""
import sys
from pathlib import Path

from netconsole.core.sqlite_utils import connect_sqlite

conn = connect_sqlite(Path(sys.argv[1]))  # registers the SQL functions the schema triggers use
conn.executescript(Path(__file__).with_name("add_indexes.sql").read_text(encoding="utf-8"))
conn.commit()
conn.close()
print("indexes added")
