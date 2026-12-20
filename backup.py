"""Save a portable copy of reviews, without login sessions or project access keys."""

import argparse
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory


def backup(source, destination):
    if not source.is_file():
        raise FileNotFoundError("Review database not found")
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(destination)) as copy:
            src.backup(copy)
            copy.execute("PRAGMA journal_mode=DELETE")
            with copy:
                copy.execute("DELETE FROM sessions")
                for table in ("deployment_settings", "agent_shares", "agent_pending", "agent_extra_projects", "agent_all_projects", "agent_connections", "agent_clients"):
                    if copy.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
                    ).fetchone():
                        copy.execute("DELETE FROM " + table)
                copy.execute("UPDATE projects SET keyhash=NULL")
            copy.execute("VACUUM")
            if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("The exported database failed its integrity check.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        type=Path,
        default=Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parent / "data"))
        / "desk.sqlite3",
    )
    parser.add_argument("output", help="A new filename, or - to write to a pipe")
    args = parser.parse_args()
    if args.output == "-" and sys.stdout.isatty():
        parser.error("Redirect the backup to a private file.")
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "copy.sqlite3"
        backup(args.source, path)
        import shutil

        with path.open("rb") as src:
            if args.output == "-":
                shutil.copyfileobj(src, sys.stdout.buffer)
            else:
                with open(
                    args.output, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)
                ) as dst:
                    shutil.copyfileobj(src, dst)


if __name__ == "__main__":
    main()
