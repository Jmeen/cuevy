"""Measurements (01 F14): names and numbers only, never content."""

import re
import time

from server import db

NAME = re.compile(r"^[a-z][a-z0-9_]{1,63}$")


def record(account_id, meeting_id, name, value):
    if not NAME.match(name or ""):
        raise ValueError("bad event name")
    with db.account(account_id) as connection:
        connection.execute("INSERT INTO events(meeting, name, value, at) VALUES (?,?,?,?)",
                           (meeting_id, name, float(value), time.time()))
