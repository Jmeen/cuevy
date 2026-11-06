"""A consistent copy of the data folder, and a check of one (02 4.4).

The daily Lightsail snapshot of the data disk is the backup. This module is for a copy before
an update or a move, and for the restore drill: save the counts, restore a snapshot, and check
the restored folder against them. It reads and writes counts only, never a transcript.
"""

import json
import os
import shutil
import sqlite3
import time
from pathlib import Path


def _databases(root):
    root = Path(root)
    if (root / "control.db").is_file():
        yield "control.db", root / "control.db"
    for path in sorted((root / "accounts").glob("*/data.db")):
        yield path.relative_to(root).as_posix(), path


def _inspect(path):
    """(integrity_check result, {table: rows}) of one database file."""
    connection = sqlite3.connect(path)
    try:
        verdict = connection.execute("PRAGMA integrity_check").fetchone()[0]
        tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        return verdict, {table: connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] for table in tables}
    finally:
        connection.close()


def _deck_files(root):
    return sum(1 for path in Path(root).glob("accounts/*/files/*") if path.is_file())


def counts(root):
    """What a folder holds, and what is wrong with it: ({"databases": …, "deck_files": n}, problems)."""
    found, problems = {}, []
    for name, path in _databases(root):
        try:
            verdict, tables = _inspect(path)
        except sqlite3.DatabaseError as exc:
            problems.append(f"{name}: {exc}")
            continue
        if verdict != "ok":
            problems.append(f"{name}: {verdict}")
        found[name] = tables
    if not found:
        problems.append("no control.db or account database here")
    return {"databases": found, "deck_files": _deck_files(root)}, problems


def compare(found, expected):
    """Problems where a restored folder holds less than the counts saved before."""
    problems = []
    for name, tables in expected["databases"].items():
        have = found["databases"].get(name)
        if have is None:
            problems.append(f"{name}: missing")
            continue
        problems += [f"{name}: {table} {have.get(table, 0)} < {rows}" for table, rows in tables.items()
                     if have.get(table, 0) < rows]
    if found["deck_files"] < expected["deck_files"]:
        problems.append(f"deck files {found['deck_files']} < {expected['deck_files']}")
    return problems


def copy(source, dest):
    """Copy the data folder at ``source`` into the empty folder ``dest`` while the server runs:
    each database through SQLite's online backup, the deck files and calendar tokens as files.
    Writes ``manifest.json`` (counts) next to them and returns it."""
    source, dest = Path(source), Path(dest)
    if dest.exists() and any(dest.iterdir()):
        raise ValueError(f"{dest} is not empty")
    dest.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        dest.chmod(0o700)  # it holds transcripts and calendar tokens
    for name, path in _databases(source):
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        reading, writing = sqlite3.connect(path), sqlite3.connect(target)
        try:
            reading.backup(writing)
        finally:
            reading.close()
            writing.close()
    for folder in sorted((source / "accounts").glob("*")):
        for item in folder.iterdir():
            if item.name.startswith("data.db"):
                continue
            target = dest / "accounts" / folder.name / item.name
            if item.is_dir():
                shutil.copytree(item, target)
            else:
                shutil.copy2(item, target)
    manifest, problems = counts(dest)
    if problems:
        raise RuntimeError("; ".join(problems))
    manifest["made"] = time.time()
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return manifest
