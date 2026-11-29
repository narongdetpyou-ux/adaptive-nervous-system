"""Publish verified consecutive OSM updates as one transaction in the reader database."""

import argparse
import fcntl
import os
import subprocess
from contextlib import contextmanager
from datetime import UTC
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir

import psycopg
from psycopg import sql

from fingerprint import TABLES
from inputs import STYLE_SHA, September, digest, require
from merge_in_order import merge

STYLE = Path("/usr/share/osm2pgsql/default.style")
LOCK_KEY = 48784908


def connect(database, **options):
    return psycopg.connect(dbname=database, **options)


@contextmanager
def reader(database):
    """Use ordinary public map tables and metadata in the same stable snapshot."""
    with connect(database) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        yield conn


def revision(conn):
    row = conn.execute("""
        SELECT last_seq, state_time, state_sha256
        FROM ans_publication.revisions ORDER BY last_seq DESC LIMIT 1
    """).fetchone()
    return row[0], row[1].astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), row[2]


def osm2pgsql(database, path, style, mode, pass_fds=()):
    subprocess.run(
        ["osm2pgsql", mode, "--slim", "--hstore-all", "--output=pgsql", "--style", style,
         "-C", "512", "--number-processes", "4", "-d", database, path],
        check=True, pass_fds=pass_fds,
    )


def append_ordered(database, inputs, first, last, style, writer_fd):
    with TemporaryDirectory(prefix="ans-osm-") as temp:
        change = Path(temp) / "ordered.osc.gz"
        merge(inputs.replication, first, last, change)
        osm2pgsql(database, change, style, "--append", pass_fds=(writer_fd,))


def clone(database, template):
    subprocess.run(["createdb", "--strategy", "file_copy", "--template", template, database],
                   check=True)


def install_journal(conn):
    conn.execute("""
        CREATE SCHEMA ans_stage;
        CREATE TABLE ans_stage.changed (
            table_name text NOT NULL,
            osm_id bigint NOT NULL,
            PRIMARY KEY (table_name, osm_id)
        );
        CREATE FUNCTION ans_stage.record_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP IN ('UPDATE', 'DELETE') THEN
                INSERT INTO ans_stage.changed VALUES (TG_TABLE_NAME, OLD.osm_id)
                    ON CONFLICT DO NOTHING;
            END IF;
            IF TG_OP IN ('INSERT', 'UPDATE') THEN
                INSERT INTO ans_stage.changed VALUES (TG_TABLE_NAME, NEW.osm_id)
                    ON CONFLICT DO NOTHING;
            END IF;
            RETURN NULL;
        END
        $$;
    """)
    for name in TABLES:
        conn.execute(sql.SQL("""
            CREATE TRIGGER ans_record_change AFTER INSERT OR UPDATE OR DELETE ON public.{}
            FOR EACH ROW EXECUTE FUNCTION ans_stage.record_change()
        """).format(sql.Identifier(name)))


def record_revision(conn, inputs, first, last):
    state = inputs.states[last]
    conn.execute("INSERT INTO ans_publication.revisions VALUES (%s, %s, %s, %s)",
                 (first, last, state["timestamp"], state["state_sha256"]))


def initialize_stage(base, stage):
    clone(stage, base)
    with connect(stage) as conn:
        install_journal(conn)


def initialize(inputs, base, live, stage):
    """Create disposable reader and staging databases from the same immutable base."""
    require(len({base, live, stage}) == 3, "Use three distinct database names")
    initialize_stage(base, stage)
    initialize_reader(inputs, base, live, stage)


def initialize_reader(inputs, base, live, stage):
    inputs.verify_range(inputs.first, inputs.first)
    subprocess.run(["createdb", live], check=True)
    with connect(live) as conn:
        conn.execute("""
            CREATE EXTENSION postgis;
            CREATE EXTENSION hstore;
            CREATE SCHEMA ans_publication;
            CREATE TABLE ans_publication.revisions (
                first_seq integer NOT NULL CHECK (first_seq >= 0),
                last_seq integer PRIMARY KEY CHECK (last_seq >= first_seq),
                state_time timestamptz NOT NULL,
                state_sha256 text NOT NULL
            );
            CREATE TABLE ans_publication.control (
                singleton boolean PRIMARY KEY CHECK (singleton),
                base_db name NOT NULL,
                stage_db name NOT NULL,
                pending_end integer,
                ready boolean NOT NULL DEFAULT false,
                CHECK (NOT ready OR pending_end IS NOT NULL)
            );
        """)
        conn.execute("INSERT INTO ans_publication.control VALUES (true, %s, %s)",
                     (base, stage))

    # The reader needs the same columns and indexes, without importer-specific triggers.
    with subprocess.Popen(
        ["pg_dump", "--no-owner", "--no-privileges", "--section=pre-data", "--section=data",
         "-d", base,
         *(arg for table in TABLES for arg in ("--table", f"public.{table}"))],
        stdout=subprocess.PIPE,
    ) as dump:
        with dump.stdout:
            subprocess.run(["psql", "-Xq", "-v", "ON_ERROR_STOP=1", "-1", "-d", live],
                           stdin=dump.stdout, check=True)
        if dump.wait():
            raise RuntimeError("The initial map dump failed")
    with reader(base) as source:
        indexes = source.execute("""
            SELECT indexdef FROM pg_indexes
            WHERE schemaname = 'public' AND tablename = ANY(%s) ORDER BY indexname
        """, (list(TABLES),)).fetchall()
    with connect(live) as conn:
        for statement, in indexes:
            conn.execute(statement)
        record_revision(conn, inputs, inputs.first, inputs.first)


def copy_rows(source, target, query, destination):
    with source.copy(sql.SQL("COPY ({}) TO STDOUT (FORMAT binary)").format(query)) as output:
        with target.copy(sql.SQL("COPY {} FROM STDIN (FORMAT binary)").format(destination)) as sink:
            for block in output:
                sink.write(block)


def replace_changed(source, destination, name):
    table = sql.Identifier("public", name)
    changed = sql.SQL("SELECT osm_id FROM ans_stage.changed WHERE table_name = {}").format(
        sql.Literal(name))
    destination.execute("CREATE TEMP TABLE dirty (osm_id bigint PRIMARY KEY) ON COMMIT DROP")
    copy_rows(source, destination, changed, sql.Identifier("dirty"))
    destination.execute(sql.SQL("""
        DELETE FROM {} AS map USING dirty WHERE map.osm_id = dirty.osm_id
    """).format(table))
    copy_rows(source, destination, sql.SQL("""
        SELECT map.* FROM {} AS map JOIN ({}) AS dirty USING (osm_id)
    """).format(table, changed), table)
    destination.execute("DROP TABLE dirty")


def rebuild_stage(conn, base, stage, inputs, style, writer_fd):
    # Recreate only the private, registered staging DB. DROP without FORCE rejects active writers.
    subprocess.run(["dropdb", "--if-exists", stage], check=True)
    clone(stage, base)
    rows = conn.execute("""
        SELECT first_seq, last_seq FROM ans_publication.revisions WHERE last_seq > %s
        ORDER BY last_seq
    """, (inputs.first,)).fetchall()
    for first, last in rows:
        inputs.verify_range(first, last)
        append_ordered(stage, inputs, first, last, style, writer_fd)
    with connect(stage) as working:
        install_journal(working)


@contextmanager
def local_writer(database):
    # Inherit the lock across osm2pgsql so a surviving child finishes before a local retry.
    name = sha256(database.encode()).hexdigest()
    with (Path(gettempdir()) / f"ans-osm-{name}.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield lock.fileno()


def publish(inputs, live, end, style=STYLE, fail_at=None):
    require(digest(style) == STYLE_SHA, "Unexpected osm2pgsql style")
    with local_writer(live) as writer_fd, connect(live, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (LOCK_KEY,))
        current = revision(conn)[0]
        require(inputs.first < end <= inputs.last, f"Outside update range: {end}")
        if end <= current:
            require(conn.execute("SELECT 1 FROM ans_publication.revisions WHERE last_seq = %s",
                                 (end,)).fetchone(), f"No published boundary at {end}")
            return False
        base, stage, pending, ready = conn.execute("""
            SELECT base_db, stage_db, pending_end, ready FROM ans_publication.control
        """).fetchone()
        require(pending in (None, end), f"Resume pending batch ending at {pending} first")
        inputs.verify_range(current + 1, end)
        if not ready:
            if pending is not None:
                rebuild_stage(conn, base, stage, inputs, style, writer_fd)
            conn.execute("UPDATE ans_publication.control SET pending_end = %s", (end,))
            with connect(stage) as working:
                working.execute("TRUNCATE ans_stage.changed")
            append_ordered(stage, inputs, current + 1, end, style, writer_fd)
            if fail_at:
                fail_at("imported")
            conn.execute("UPDATE ans_publication.control SET ready = true")

        if fail_at:
            fail_at("staged")
        with reader(stage) as working, working.cursor() as source:
            with conn.transaction(), conn.cursor() as destination:
                for name in TABLES:
                    replace_changed(source, destination, name)
                record_revision(conn, inputs, current + 1, end)
                conn.execute("UPDATE ans_publication.control SET pending_end = NULL, ready = false")
                if fail_at:
                    fail_at("before_commit")

        if fail_at:
            fail_at("committed")
        return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("database")
    parser.add_argument("end", type=int)
    parser.add_argument("--style", type=Path, default=STYLE)
    parser.add_argument("--interrupt-at", choices=("imported", "staged", "before_commit", "committed"),
                        help="Terminate the gate test process at the selected boundary")
    args = parser.parse_args()

    def interrupt(moment):
        if moment == args.interrupt_at:
            os._exit(75)

    published = publish(September(args.inputs), args.database, args.end, args.style, interrupt)
    print("published" if published else "already published", flush=True)


if __name__ == "__main__":
    main()
