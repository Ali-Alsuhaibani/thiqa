"""The machines that Thiqa watches: the simulated pump, and the ones people add."""
import asyncio
import csv
import io
import json
import math
import os
import sqlite3
import time
from collections import deque
from contextlib import closing
from pathlib import Path

import numpy as np

import sanad
from detector import MIN_LEARN, PUMP_DANGER, Detector, learn, pump_model
from messages import explain, explain_alarm
from plant import SENSORS, Pump
from practice import Practice

DB_FILE = Path(os.environ.get("THIQA_DB", Path(__file__).parent / "thiqa.db"))
LEARN_READINGS = 1200  # 20 minutes, at one reading a second
MAX_FILE_READINGS = 20000
REPORT_AFTER = 15  # a verdict must stay the same for this many readings before it is reported
ALARM_AFTER = 3  # one reading over its limit is often noise, so three in a row are needed
SOLVED_AFTER = 60  # after this many good readings, the same problem counts as a new one
TRY_AGAIN = 30  # seconds, if Sanad could not be reached
SILENT_AFTER = 15  # seconds without readings


def get_db():
    db = sqlite3.connect(DB_FILE)
    db.row_factory = sqlite3.Row
    return closing(db)


def create_tables():
    with get_db() as db, db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS machines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL COLLATE NOCASE,
                location TEXT NOT NULL COLLATE NOCASE,
                sensors TEXT NOT NULL,
                key_hash TEXT NOT NULL UNIQUE,
                model BLOB,
                added_by TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (name, location)
            );
            CREATE TABLE IF NOT EXISTS learning (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                machine_id INTEGER NOT NULL,
                reading TEXT NOT NULL
            );
        """)


class Machine:
    """Watches one machine. It learns first, if it has no model yet."""
    simulated = False

    def __init__(self, id, name, location, sensors, model=None, added_by=""):
        self.id, self.name, self.location, self.sensors, self.added_by = id, name, location, sensors, added_by
        self.names = [sensor["name"] for sensor in sensors]
        self.learned = 0
        self.problem = ""  # why learning did not work
        self.busy = False
        self.start(model)

    def start(self, model):
        self.forget_alarms()
        danger = {sensor["name"]: sensor["danger"] for sensor in self.sensors}
        self.model = model
        self.detector = Detector(self.names, danger, model) if model else None
        self.history = deque(maxlen=120)
        self.verdict = self.words = self.last_seen = None
        self.same_for = self.good_for = 0
        self.reported = set()  # what Sanad already knows
        self.try_at = 0
        self.sanad = ""
        self.practice = None

    def watch(self, reported, true=None):
        if self.silent():  # after a gap, the old averages say nothing about now
            self.start(self.model)
        verdict = self.detector.add(reported)
        same = self.verdict and self.subject(verdict) == self.subject(self.verdict)
        self.same_for = self.same_for + 1 if same else 0
        self.good_for = self.good_for + 1 if verdict["state"] == "ok" else 0
        if self.good_for >= SOLVED_AFTER:
            self.reported.clear()
        self.verdict, self.words = verdict, explain(verdict, reported, self.sensors)
        self.check_limits(reported)
        self.history.append({"reported": reported, "expected": verdict["expected"], **({"true": true} if true else {})})
        self.last_seen = time.monotonic()
        if self.practice:
            self.practice.watch(reported)
            if verdict["state"] != "ok" or self.alarms() or self.practice.is_over():
                self.practice = None  # a real problem comes before any test

    # --- Alarm limits ---

    def forget_alarms(self):
        self.recent = deque(maxlen=ALARM_AFTER)
        self.over = dict.fromkeys(self.names, 0)  # readings in a row over the limit
        self.fine = dict.fromkeys(self.names, 0)  # readings in a row inside it
        self.alarmed = {}  # sensor: the words, for each alarm that Sanad should know about
        self.delivered = set()

    def check_limits(self, reported):
        """The ordinary alarm. It also works while Thiqa is still learning."""
        self.recent.append(reported)
        for sensor in self.sensors:
            name, value = sensor["name"], reported[sensor["name"]]
            low, high = sensor["low_limit"], sensor["high_limit"]
            if not (low is not None and value < low or high is not None and value > high):
                self.over[name], self.fine[name] = 0, self.fine[name] + 1
                if self.fine[name] >= SOLVED_AFTER:  # if it comes back, it is a new problem
                    self.alarmed.pop(name, None)
                    self.delivered.discard(name)
                continue
            self.over[name], self.fine[name] = self.over[name] + 1, 0
            if self.over[name] >= ALARM_AFTER and name not in self.alarmed and not self.lies(name):
                self.alarmed[name] = explain_alarm(sensor, [reading[name] for reading in self.recent], self.verdict)

    def lies(self, name):
        return bool(self.verdict) and self.verdict["state"] == "sensor" and self.verdict["sensor"] == name

    def alarms(self):
        """The sensors that are over their limit now, and that are not known to lie."""
        return [name for name in self.names if self.over[name] >= ALARM_AFTER and not self.lies(name)]

    # --- Tests ---

    def cannot_test(self):
        """Why a test cannot start now, and what to do. Empty if it can."""
        return {
            "ok": "",
            "learning": "Thiqa is still learning this machine. Wait until it has finished.",
            "waiting": "The machine is not sending readings. Start it, then try again.",
            "no_signal": "The machine stopped sending readings. Start it again, then try again.",
            "starting": "Thiqa is looking at the first readings. Wait a few seconds.",
        }.get(self.status(), "Thiqa already sees a problem in this machine. Fix it first, then start a test.")

    def start_test(self, sensor, kind, size, user):
        if self.cannot_test():
            raise ValueError(self.cannot_test())
        self.practice = Practice(self, sensor, kind, size, user)

    @staticmethod
    def subject(verdict):
        return verdict["state"], verdict["sensor"], verdict["sign"]

    async def report(self):
        """Tell Sanad once about each problem. Another thread waits for the answer."""
        for name, words in list(self.alarmed.items()):
            if name not in self.delivered and time.monotonic() >= self.try_at:
                self.delivered.add(name)
                await self.send(name + " warning", "urgent", words, lambda: self.delivered.discard(name))
        if not self.verdict or self.verdict["state"] in ("ok", "starting") or self.same_for < REPORT_AFTER:
            return
        subject = self.subject(self.verdict)
        if subject in self.reported or time.monotonic() < self.try_at:
            return
        state, sensor, sign = subject
        if state == "unsure" and sensor in self.alarmed:
            return  # the alarm already said it
        self.reported.add(subject)
        # A warning and a later alarm from the same sensor are one fault. A lie is another one.
        about = {"machine": "machine", "unsure": f"{sensor} warning"}.get(state, sensor)
        await self.send(about, "urgent" if sign == "repeating" else "high", self.words, lambda: self.reported.discard(subject))

    async def send(self, about, priority, words, undo):
        delivered, self.sanad = await asyncio.to_thread(sanad.send, self.name, self.location, about, priority, words)
        if not delivered:
            undo()
            self.try_at = time.monotonic() + TRY_AGAIN

    def silent(self):
        return not self.simulated and self.last_seen is not None and time.monotonic() - self.last_seen > SILENT_AFTER

    def status(self):
        if not self.detector:
            return "alarm" if self.alarms() else "learning"
        if not self.last_seen:
            return "waiting"
        if self.silent():
            return "no_signal"
        # When Thiqa already doubts something, those words say more than the alarm
        return "alarm" if self.alarms() and self.verdict["state"] in ("ok", "starting") else self.verdict["state"]

    def summary(self):
        status = self.status()
        titles = {"learning": f"Learning, {self.learned} of {LEARN_READINGS} readings", "waiting": "Ready, waiting for readings",
                  "no_signal": "No signal"}
        title = self.alarm_words()[0] if status == "alarm" else titles.get(status) or self.words[0]
        if self.practice and status == "ok":
            status, title = self.practice.verdict["state"], "Test: " + self.practice.words[0]
        return {"id": self.id, "name": self.name, "location": self.location, "simulated": self.simulated,
                "status": status, "title": title}

    def alarm_words(self):
        name = self.alarms()[0]
        sensor = next(sensor for sensor in self.sensors if sensor["name"] == name)
        return explain_alarm(sensor, [reading[name] for reading in self.recent], self.verdict)

    def details(self):
        shown = self.practice or self  # during a test, the page shows the test
        test = self.practice and {"sensor": self.practice.sensor, "user": self.practice.user}
        return {
            **self.summary(),
            "test": test,
            "cannot_test": self.cannot_test(),
            "sensors": self.sensors,
            "learning": self.detector is None,
            "learned": self.learned,
            "needed": LEARN_READINGS,
            "file_needs": MIN_LEARN,
            "problem": self.problem,
            "added_by": self.added_by,
            "error_noticed": self.detector.error_noticed() if self.detector else {},
            "verdict": shown.verdict and {key: shown.verdict[key] for key in ("state", "sensor", "sign", "distance")},
            "words": self.alarm_words() if self.status() == "alarm" else shown.words,
            "sanad": "This is a test, so nothing is sent to Sanad." if test else self.sanad,
            "history": list(shown.history),
        }


# --- The simulated pump ---

PUMP_SENSORS = [
    {"name": name.capitalize(), "unit": SENSORS[name][0], "danger": PUMP_DANGER[name], "digits": digits, "full": full,
     "low_limit": None, "high_limit": limit, **({"cause": cause} if cause else {})}
    for name, digits, full, limit, cause in [
        ("speed", 0, 3200, None, None),
        ("flow", 1, 110, None, "Something may be blocked"),
        ("pressure", 2, 6, None, "Something may be blocked"),
        ("current", 1, 50, 45, "The motor may be overloaded"),
        ("temperature", 1, 110, 95, "The cooling may be blocked"),
        ("vibration", 2, 6, 5, "A bearing may be worn"),
    ]]


class PumpDemo(Machine):
    """A machine that anyone can break, to see what Thiqa says."""
    simulated = True

    def __init__(self, seed=None):
        self.pump = Pump(seed)
        super().__init__(0, "Pump 9", "Hall C", PUMP_SENSORS)
        for _ in range(300):  # start with a warm pump
            self.step()

    def start(self, model):
        super().start(model)
        self.detector = Detector([name.capitalize() for name in SENSORS],
                                 {name.capitalize(): side for name, side in PUMP_DANGER.items()}, pump_model_named())

    def step(self):
        true, reported = ({name.capitalize(): value for name, value in values.items()} for values in self.pump.step())
        self.watch(reported, true)

    def details(self):
        return {**super().details(), "speed": self.pump.speed_target, "valve": self.pump.valve}


def pump_model_named():
    """The pump's model, with the names as people see them."""
    named = {}
    for key, value in pump_model().items():
        parts = key.split("|")
        named["|".join(part.capitalize() if part in SENSORS else part for part in parts)] = value
    named["jump_limit"] = np.array([10 * noise for _, noise in SENSORS.values()])
    return named


# --- Machines that people add ---

def pack(model):
    file = io.BytesIO()
    np.savez_compressed(file, **model)
    return file.getvalue()


def load_machines():
    with get_db() as db:
        rows = db.execute("SELECT * FROM machines ORDER BY id").fetchall()
        found = {}
        for row in rows:
            model = dict(np.load(io.BytesIO(row["model"]))) if row["model"] else None
            machine = Machine(row["id"], row["name"], row["location"], json.loads(row["sensors"]), model, row["added_by"])
            machine.learned = db.execute("SELECT count(*) FROM learning WHERE machine_id = ?", (row["id"],)).fetchone()[0]
            found[row["id"]] = machine
    return found


def add_machine(name, location, sensors, key_hash, user):
    with get_db() as db, db:
        id = db.execute("INSERT INTO machines (name, location, sensors, key_hash, added_by) VALUES (?, ?, ?, ?, ?)",
                        (name, location, json.dumps(sensors), key_hash, user)).lastrowid
    return Machine(id, name, location, sensors, added_by=user)


def remove_machine(id):
    with get_db() as db, db:
        db.execute("DELETE FROM learning WHERE machine_id = ?", (id,))
        db.execute("DELETE FROM machines WHERE id = ?", (id,))


def set_key(id, key_hash):
    with get_db() as db, db:
        db.execute("UPDATE machines SET key_hash = ? WHERE id = ?", (key_hash, id))


def set_limits(machine, limits):
    """`limits` has (low, high) for each sensor, by name."""
    for sensor in machine.sensors:
        sensor["low_limit"], sensor["high_limit"] = limits[sensor["name"]]
        sensor["full"] = max(sensor["full"], (sensor["high_limit"] or 0) * 1.15)  # so the mark fits on the bar
    machine.forget_alarms()
    with get_db() as db, db:
        db.execute("UPDATE machines SET sensors = ? WHERE id = ?", (json.dumps(machine.sensors), machine.id))


def machine_with_key(key_hash):
    with get_db() as db:
        row = db.execute("SELECT id FROM machines WHERE key_hash = ?", (key_hash,)).fetchone()
    return row and row["id"]


def forget(machine):
    """Start learning again, for example after a repair that changed how the machine runs."""
    with get_db() as db, db:
        db.execute("DELETE FROM learning WHERE machine_id = ?", (machine.id,))
        db.execute("UPDATE machines SET model = NULL WHERE id = ?", (machine.id,))
    machine.learned, machine.problem = 0, ""
    machine.start(None)


async def train(machine, readings):
    """Learn from these readings. Raises ValueError with the reason if that is not possible."""
    if machine.busy:
        raise ValueError("Thiqa is already learning this machine. Wait a moment.")
    machine.busy = True
    try:
        model = await asyncio.to_thread(learn, machine.names, readings)
        for sensor, low, high in zip(machine.sensors, model["low"], model["high"]):
            top = max(high, sensor["high_limit"] or high)
            sensor["full"] = float(top * 1.15 if top > 0 else 1)
            sensor["digits"] = max(0, min(3, 2 - math.floor(math.log10(high - low))))
        with get_db() as db, db:
            db.execute("UPDATE machines SET model = ?, sensors = ? WHERE id = ?",
                       (pack(model), json.dumps(machine.sensors), machine.id))
            db.execute("DELETE FROM learning WHERE machine_id = ?", (machine.id,))
        machine.learned, machine.problem = 0, ""
        machine.start(model)
    finally:
        machine.busy = False


async def take(machine, readings):
    """New readings from a real machine: learn from them, or check them."""
    if machine.detector:
        for reading in readings:
            machine.watch(reading)
        return
    with get_db() as db, db:
        db.executemany("INSERT INTO learning (machine_id, reading) VALUES (?, ?)",
                       [(machine.id, json.dumps([reading[name] for name in machine.names])) for reading in readings])
        rows = db.execute("SELECT reading FROM learning WHERE machine_id = ? ORDER BY id DESC LIMIT ?",
                          (machine.id, LEARN_READINGS)).fetchall()
    machine.learned = len(rows)
    for reading in readings:
        machine.check_limits(reading)
    if len(rows) >= LEARN_READINGS and not machine.busy:
        try:
            await train(machine, [json.loads(row["reading"]) for row in reversed(rows)])
        except ValueError as error:
            machine.problem = str(error)  # keep collecting, and try again with newer readings


def read_file(text, names):
    """Readings from a CSV file with one column for each sensor. Raises ValueError with the reason."""
    first = text.lstrip("\ufeff").split("\n", 1)[0]
    table = csv.reader(io.StringIO(text.lstrip("\ufeff")), delimiter=";" if ";" in first and "," not in first else ",")
    header = [cell.strip().lower() for cell in next(table, [])]
    missing = [name for name in names if name.lower() not in header]
    if missing:
        raise ValueError("The first line must have the sensor names. Missing: " + ", ".join(missing))
    columns, readings = [header.index(name.lower()) for name in names], []
    for line, row in enumerate(table, start=2):
        if not any(cell.strip() for cell in row):
            continue
        try:
            values = [float(row[column]) for column in columns]
        except (ValueError, IndexError):
            raise ValueError(f"Line {line} has a value that is missing or is not a number.")
        if not all(map(math.isfinite, values)):
            raise ValueError(f"Line {line} has a value that is not a number.")
        readings.append(values)
        if len(readings) > MAX_FILE_READINGS:
            raise ValueError(f"The file has more than {MAX_FILE_READINGS} readings. Send a shorter part of it.")
    return readings
