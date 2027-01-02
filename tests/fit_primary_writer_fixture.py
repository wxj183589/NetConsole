"""SQLite reference model for W33 ONLY; no Product schema or writer integration.

A single TEST database makes the transaction boundary explicit. It does not
claim atomicity across the Product Static/Dynamic/Tasks/History databases.
"""
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3

from netconsole.core.runtime_mode import RuntimeMode
from netconsole.core.v2_integer_identity import require_id


class FitPrimaryWriter:
    def __init__(self, path: Path, *, mode: RuntimeMode):
        if mode is not RuntimeMode.TEST:
            raise ValueError("TEST-only fixture")
        self.path = path
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS fit_ap(site INTEGER, ap INTEGER, PRIMARY KEY(site,ap));
                CREATE TABLE IF NOT EXISTS ac(site INTEGER, ac INTEGER, PRIMARY KEY(site,ac));
                CREATE TABLE IF NOT EXISTS registration(
                    site INTEGER, ap INTEGER, ac INTEGER, PRIMARY KEY(site,ap,ac),
                    FOREIGN KEY(site,ap) REFERENCES fit_ap(site,ap),
                    FOREIGN KEY(site,ac) REFERENCES ac(site,ac));
                CREATE TABLE IF NOT EXISTS primary_relation(
                    site INTEGER, ap INTEGER, ac INTEGER, since INTEGER NOT NULL,
                    source INTEGER, PRIMARY KEY(site,ap),
                    FOREIGN KEY(site,ap,ac) REFERENCES registration(site,ap,ac));
                CREATE TABLE IF NOT EXISTS evidence(
                    id INTEGER PRIMARY KEY, site INTEGER, ap INTEGER, ac INTEGER,
                    source INTEGER, observed INTEGER, expires INTEGER, raw BLOB NOT NULL,
                    status TEXT NOT NULL, accepted INTEGER NOT NULL,
                    FOREIGN KEY(site,ap,ac) REFERENCES registration(site,ap,ac));
                CREATE TABLE IF NOT EXISTS current_value(
                    site INTEGER, ap INTEGER, evidence_id INTEGER NOT NULL,
                    PRIMARY KEY(site,ap), FOREIGN KEY(evidence_id) REFERENCES evidence(id));
                CREATE TABLE IF NOT EXISTS switch_audit(
                    site INTEGER, ap INTEGER, old_ac INTEGER, new_ac INTEGER, at INTEGER);
            """)

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db

    def add_fit_ap(self, site, ap):
        with self.db() as db:
            db.execute("INSERT INTO fit_ap VALUES (?,?)", (require_id(site), require_id(ap)))

    def add_ac(self, site, ac):
        with self.db() as db:
            db.execute("INSERT INTO ac VALUES (?,?)", (require_id(site), require_id(ac)))

    def register(self, site, ap, ac):
        with self.db() as db:
            db.execute("INSERT INTO registration VALUES (?,?,?)", tuple(map(require_id, (site, ap, ac))))

    def registrations(self, site, ap):
        with self.db() as db:
            return [row[0] for row in db.execute(
                "SELECT ac FROM registration WHERE site=? AND ap=? ORDER BY ac", (site, ap))]

    def primary(self, site, ap):
        with self.db() as db:
            row = db.execute("SELECT ac FROM primary_relation WHERE site=? AND ap=?", (site, ap)).fetchone()
            return row[0] if row else None

    def switch(self, site, ap, ac, *, expected, at, source, fail=False):
        for value in (site, ap, at):
            require_id(value)
        for value in (ac, expected, source):
            if value is not None:
                require_id(value)
        if (ac is None) != (source is None):
            raise ValueError("primary and trusted source must be selected together")
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT ac,since FROM primary_relation WHERE site=? AND ap=?", (site, ap)).fetchone()
            old = row[0] if row else None
            if old != expected or (row and at <= row[1]):
                return False
            if old == ac:
                return False
            db.execute("INSERT INTO primary_relation VALUES (?,?,?,?,?) "
                       "ON CONFLICT(site,ap) DO UPDATE SET ac=excluded.ac,since=excluded.since,source=excluded.source",
                       (site, ap, ac, at, source))
            db.execute("DELETE FROM current_value WHERE site=? AND ap=?", (site, ap))
            if fail:
                raise RuntimeError("injected switch failure")
            db.execute("INSERT INTO switch_audit VALUES (?,?,?,?,?)", (site, ap, old, ac, at))
            return True

    def observe(self, site, ap, ac, *, source, observed, expires, now, raw, status="OBSERVED"):
        for value in (site, ap, ac, source, observed, expires, now):
            require_id(value)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            relation = db.execute("SELECT ac,since,source FROM primary_relation WHERE site=? AND ap=?",
                                  (site, ap)).fetchone()
            last = db.execute("SELECT e.observed FROM current_value c JOIN evidence e ON e.id=c.evidence_id "
                              "WHERE c.site=? AND c.ap=?", (site, ap)).fetchone()
            accepted = bool(status == "OBSERVED" and relation and relation[0] == ac and relation[2] == source
                            and relation[1] < observed <= now < expires and (not last or last[0] < observed))
            evidence = db.execute("INSERT INTO evidence(site,ap,ac,source,observed,expires,raw,status,accepted) "
                                  "VALUES (?,?,?,?,?,?,?,?,?)",
                                  (site, ap, ac, source, observed, expires, raw, status, int(accepted))).lastrowid
            if accepted:
                db.execute("INSERT INTO current_value VALUES (?,?,?) ON CONFLICT(site,ap) "
                           "DO UPDATE SET evidence_id=excluded.evidence_id", (site, ap, evidence))
            return accepted

    def current(self, site, ap, *, now):
        with self.db() as db:
            row = db.execute("SELECT e.raw,e.observed FROM current_value c "
                             "JOIN evidence e ON e.id=c.evidence_id "
                             "JOIN primary_relation p ON p.site=c.site AND p.ap=c.ap "
                             "WHERE c.site=? AND c.ap=? AND e.site=p.site AND e.ap=p.ap "
                             "AND e.ac=p.ac AND e.source=p.source AND e.observed>p.since "
                             "AND e.observed<=? AND e.expires>? AND e.accepted=1 AND e.status='OBSERVED'",
                             (site, ap, now, now)).fetchone()
            return {"raw": row[0], "observed": row[1]} if row else None

    def evidence(self):
        with self.db() as db:
            return db.execute("SELECT raw,status,accepted FROM evidence ORDER BY id").fetchall()

    def audit(self):
        with self.db() as db:
            return db.execute("SELECT site,ap,old_ac,new_ac,at FROM switch_audit ORDER BY rowid").fetchall()
