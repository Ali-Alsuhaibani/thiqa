"""The live demo: a simulated pump that anyone can try to fool."""
import asyncio
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

import sanad
from detector import Detector
from messages import explain
from plant import SENSORS, Pump

HERE = Path(__file__).parent
SPEED_UP = 3  # simulated seconds in one real second
REPORT_AFTER = 15  # a verdict must stay the same this long before it is reported
SensorName = Literal["speed", "flow", "pressure", "current", "temperature", "vibration"]


class Demo:
    def __init__(self, seed=None):
        self.pump, self.detector = Pump(seed), Detector()
        self.history = deque(maxlen=120)
        self.verdict = self.words = None
        self.same_for = 0
        self.reported = set()  # what was already sent to Sanad
        self.sanad = ""
        for _ in range(300):  # start with a warm pump
            self.step()

    def step(self):
        true, reported = self.pump.step()
        verdict = self.detector.add(reported)
        same = self.verdict and self.subject(verdict) == self.subject(self.verdict)
        self.same_for = self.same_for + 1 if same else 0
        self.verdict, self.words = verdict, explain(verdict, reported)
        self.history.append({"true": true, "reported": reported, "expected": self.verdict["expected"]})


    @staticmethod
    def subject(verdict):
        return verdict["state"], verdict["sensor"], verdict["sign"]

    async def report(self):
        """Tell Sanad once about each problem. Another thread waits for the answer."""
        subject = self.subject(self.verdict)
        if self.verdict["state"] == "ok" or self.same_for < REPORT_AFTER or subject in self.reported:
            return
        self.reported.add(subject)
        self.sanad = await asyncio.to_thread(sanad.send, self.verdict, self.words)


demo = Demo()


async def keep_running():
    while True:
        demo.step()
        await demo.report()
        await asyncio.sleep(1 / SPEED_UP)


@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(keep_running())
    yield
    task.cancel()


app = FastAPI(title="Thiqa", lifespan=lifespan)


class Controls(BaseModel):
    speed: float = Field(ge=0.4, le=1)
    valve: float = Field(ge=0.3, le=1)


class SensorFault(BaseModel):
    sensor: SensorName
    kind: Literal["replay", "stuck", "drift", "offset_low", "offset_high", "noisy"]


class MachineFault(BaseModel):
    kind: Literal["worn_bearing", "blocked_cooling", "blocked_inlet"]


# These are async so that they never run in the middle of a step
@app.get("/state")
async def state():
    pump = demo.pump
    return {
        "verdict": {key: demo.verdict[key] for key in ("state", "sensor", "sign")},
        "words": demo.words,
        "sanad": demo.sanad,
        "units": {name: unit for name, (unit, _) in SENSORS.items()},
        "distance": demo.verdict["distance"],
        "history": list(demo.history),
        "speed": pump.speed_target,
        "valve": pump.valve,
        "broken_sensors": {name: fault["kind"] for name, fault in pump.sensor_faults.items()},
        "machine_fault": pump.machine_fault,
    }


@app.post("/controls")
async def set_controls(controls: Controls):
    demo.pump.speed_target, demo.pump.valve = controls.speed, controls.valve


@app.post("/break-sensor")
async def break_sensor(fault: SensorFault):
    demo.pump.break_sensor(fault.sensor, fault.kind)


@app.post("/break-machine")
async def break_machine(fault: MachineFault):
    demo.pump.machine_fault = fault.kind


@app.post("/attack")
async def attack():
    """Hide an overheating motor: replay old temperatures, stop the cooling, run at full speed."""
    demo.pump.break_sensor("temperature", "replay")
    demo.pump.machine_fault = "blocked_cooling"
    demo.pump.speed_target, demo.pump.valve = 1.0, 1.0


@app.post("/reset")
async def reset():
    global demo
    demo = Demo()


@app.get("/logo.svg")
async def logo():
    return FileResponse(HERE / "logo.svg")


@app.get("/icon.svg")
async def icon():
    return FileResponse(HERE / "icon.svg")


@app.get("/")
async def page():
    return FileResponse(HERE / "index.html")
