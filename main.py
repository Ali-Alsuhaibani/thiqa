"""Thiqa: watches machines, and finds the sensor that cannot be trusted."""
import asyncio
import hashlib
import secrets
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, FiniteFloat, StringConstraints, model_validator

import login
import machines
from login import current_user, manager
from machines import PumpDemo

HERE = Path(__file__).parent
SPEED_UP = 3  # simulated seconds in one real second
MAX_FILE = 5_000_000  # bytes
PumpSensor = Literal["speed", "flow", "pressure", "current", "temperature", "vibration"]
SensorProblem = Literal["replay", "stuck", "drift", "offset_low", "offset_high", "noisy"]

demo = PumpDemo()
added = {}  # id: Machine


async def keep_running():
    while True:
        demo.step()
        await demo.report()
        await asyncio.sleep(1 / SPEED_UP)


@asynccontextmanager
async def lifespan(app):
    machines.create_tables()
    added.clear()
    added.update(machines.load_machines())
    task = asyncio.create_task(keep_running())
    yield
    task.cancel()


app = FastAPI(title="Thiqa", lifespan=lifespan)
app.include_router(login.router)
app.mount("/static", StaticFiles(directory=HERE / "static"))


@app.exception_handler(RequestValidationError)
async def say_what_is_wrong(request, error):
    # Without the values that were sent: some, such as NaN, cannot be written as JSON
    return JSONResponse({"detail": [{"loc": e["loc"], "msg": e["msg"]} for e in error.errors()]}, status_code=422)


# --- Machines ---

class Sensor(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=24, pattern=r"^[^|,;]+$")]
    unit: Annotated[str, StringConstraints(strip_whitespace=True, max_length=10)] = ""
    danger: Literal["too_high", "too_low", "both", "none"]
    low_limit: FiniteFloat | None = None
    high_limit: FiniteFloat | None = None


class NewMachine(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    location: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ""
    sensors: list[Sensor] = Field(min_length=3, max_length=12)

    @model_validator(mode="after")
    def names_are_different(self):
        if len({sensor.name.lower() for sensor in self.sensors}) < len(self.sensors):
            raise ValueError("Two sensors have the same name")
        return self


class Readings(BaseModel):
    """One dictionary for each moment, oldest first: {"Speed": 1450, "Pressure": 4.1, ...}"""
    readings: list[dict[str, FiniteFloat]] = Field(min_length=1, max_length=200)


def new_key():
    key = secrets.token_urlsafe(32)
    return key, hash_key(key)


def hash_key(key):
    return hashlib.sha256(key.encode()).hexdigest()  # only this is stored


def find(machine_id: int):
    machine = demo if machine_id == demo.id else added.get(machine_id)
    if machine is None:
        raise HTTPException(404, "Machine not found")
    return machine


def find_added(machine_id: int):
    if machine_id not in added:
        raise HTTPException(404, "Machine not found")
    return added[machine_id]


# The login is checked first, so strangers cannot find out which machines exist.
# These are async so that they never run in the middle of a step
@app.get("/machines")
async def list_machines(user=Depends(current_user)):
    return [machine.summary() for machine in [demo, *added.values()]]


@app.get("/machines/{machine_id}")
async def show_machine(user=Depends(current_user), machine=Depends(find)):
    return machine.details()


@app.post("/machines")
async def add_machine(new: NewMachine, user=Depends(manager)):
    if (new.name.lower(), new.location.lower()) == (demo.name.lower(), demo.location.lower()):
        raise HTTPException(409, "This name is used by the simulated pump")
    key, key_hash = new_key()
    sensors = [{**sensor.model_dump(), "digits": 1, "full": 1} for sensor in new.sensors]
    try:
        machine = machines.add_machine(new.name, new.location, sensors, key_hash, user["username"])
    except sqlite3.IntegrityError:
        raise HTTPException(409, "There is already a machine with this name and location")
    added[machine.id] = machine
    return {"id": machine.id, "key": key}


@app.post("/machines/{machine_id}/normal-readings")
async def learn_from_file(request: Request, user=Depends(manager), machine=Depends(find_added)):
    """Learn from a CSV file of normal running, instead of waiting."""
    body = await request.body()
    if len(body) > MAX_FILE:
        raise HTTPException(413, "The file is too large")
    try:
        readings = machines.read_file(body.decode("utf-8"), machine.names)
        await machines.train(machine, readings)
    except UnicodeDecodeError:
        raise HTTPException(422, "This is not a CSV text file")
    except ValueError as error:
        raise HTTPException(422, str(error))
    return {"learned_from": len(readings)}


class Limit(BaseModel):
    low: FiniteFloat | None = None
    high: FiniteFloat | None = None


@app.put("/machines/{machine_id}/limits")
async def change_limits(limits: dict[str, Limit], user=Depends(manager), machine=Depends(find_added)):
    if set(limits) != set(machine.names):
        raise HTTPException(422, "Send a limit for each of these sensors: " + ", ".join(machine.names))
    if any(limit.low is not None and limit.high is not None and limit.low >= limit.high for limit in limits.values()):
        raise HTTPException(422, "A low alarm must be below its high alarm")
    machines.set_limits(machine, {name: (limit.low, limit.high) for name, limit in limits.items()})
    return {"ok": True}


@app.post("/machines/{machine_id}/learn-again")
async def learn_again(user=Depends(manager), machine=Depends(find_added)):
    machines.forget(machine)
    return {"ok": True}


@app.post("/machines/{machine_id}/key")
async def replace_key(user=Depends(manager), machine=Depends(find_added)):
    key, key_hash = new_key()
    machines.set_key(machine.id, key_hash)
    return {"key": key}


@app.delete("/machines/{machine_id}")
async def remove_machine(user=Depends(manager), machine=Depends(find_added)):
    machines.remove_machine(machine.id)
    del added[machine.id]
    return {"ok": True}


@app.post("/readings")
async def add_readings(body: Readings, x_machine_key: str = Header("")):
    """Machines send their readings here. The key says which machine it is."""
    machine = added.get(machines.machine_with_key(hash_key(x_machine_key)))
    if machine is None:
        raise HTTPException(401, "Wrong machine key")
    for reading in body.readings:
        if set(reading) != set(machine.names):
            raise HTTPException(422, "Each reading needs exactly these sensors: " + ", ".join(machine.names))
    await machines.take(machine, body.readings)
    await machine.report()
    return {"status": machine.status(), "learned": machine.learned, "needed": machines.LEARN_READINGS}


# --- Testing on a machine that people added ---

class Test(BaseModel):
    sensor: str
    kind: SensorProblem
    size: FiniteFloat = Field(0, ge=0)  # how wrong the sensor is, in its own unit


@app.post("/machines/{machine_id}/test")
async def start_test(test: Test, user=Depends(manager), machine=Depends(find_added)):
    if test.sensor not in machine.names:
        raise HTTPException(422, "This machine has no such sensor")
    try:
        machine.start_test(test.sensor, test.kind, test.size, user["username"])
    except ValueError as error:
        raise HTTPException(409, str(error))
    return {"ok": True}


@app.delete("/machines/{machine_id}/test")
async def stop_test(user=Depends(manager), machine=Depends(find_added)):
    machine.practice = None
    return {"ok": True}


# --- Testing on the simulated pump ---

class Controls(BaseModel):
    speed: float = Field(ge=0.4, le=1)
    valve: float = Field(ge=0.3, le=1)


class SensorFault(BaseModel):
    sensor: PumpSensor
    kind: SensorProblem


class MachineFault(BaseModel):
    kind: Literal["worn_bearing", "blocked_cooling", "blocked_inlet"]


@app.post("/test/controls")
async def set_controls(controls: Controls, user=Depends(manager)):
    demo.pump.speed_target, demo.pump.valve = controls.speed, controls.valve


@app.post("/test/break-sensor")
async def break_sensor(fault: SensorFault, user=Depends(manager)):
    demo.pump.break_sensor(fault.sensor, fault.kind)


@app.post("/test/break-machine")
async def break_machine(fault: MachineFault, user=Depends(manager)):
    demo.pump.machine_fault = fault.kind


@app.post("/test/attack")
async def attack(user=Depends(manager)):
    """Hide an overheating motor: replay old temperatures, stop the cooling, run at full speed."""
    demo.pump.break_sensor("temperature", "replay")
    demo.pump.machine_fault = "blocked_cooling"
    demo.pump.speed_target, demo.pump.valve = 1.0, 1.0


@app.post("/test/repair")
async def repair(user=Depends(manager)):
    global demo
    demo = PumpDemo()


# --- Pages ---

@app.get("/logo.svg")
async def logo():
    return FileResponse(HERE / "logo.svg")


@app.get("/icon.svg")
async def icon():
    return FileResponse(HERE / "icon.svg")


@app.get("/login")
async def login_page():
    return FileResponse(HERE / "login.html")


@app.get("/")
async def page():
    return FileResponse(HERE / "index.html")
