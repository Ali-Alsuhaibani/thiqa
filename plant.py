"""A simulated water pump with six sensors, and the ways its sensors can go wrong.

One step is one second. The formulas are simplified, but the sensors depend on
each other as they do in a real pump: more speed gives more flow, more flow
needs more current, and more current slowly heats the motor.
"""
import math
import random
from collections import deque

SENSORS = {
    # name: (unit, normal noise)
    "speed": ("rpm", 4),
    "flow": ("m³/h", 0.5),
    "pressure": ("bar", 0.03),
    "current": ("A", 0.25),
    "temperature": ("°C", 0.3),
    "vibration": ("mm/s", 0.06),
}
SENSOR_FAULTS = ["replay", "stuck", "drift", "offset_low", "offset_high", "noisy"]
MACHINE_FAULTS = ["worn_bearing", "blocked_cooling", "blocked_inlet"]
# How far a wrong value is from the truth
OFFSET = {"speed": 350, "flow": 18, "pressure": 0.9, "current": 8, "temperature": 20, "vibration": 1.5}
REPLAY_SECONDS = 40


class Pump:
    def __init__(self, seed=None):
        self.random = random.Random(seed)
        self.speed_target = 0.7  # share of full speed
        self.valve = 0.8  # share open
        self.machine_fault = None
        self.sensor_faults = {}  # sensor: {"kind", "age", ...}
        self.ambient = self.random.uniform(22, 28)
        self.speed = self.speed_target
        self.temperature = 55.0
        self.wear = 0.0  # a machine fault grows over a few seconds
        self.recent = {name: deque(maxlen=REPLAY_SECONDS) for name in SENSORS}

    def step(self):
        """Move one second forward. Returns the true values and what the sensors say."""
        true = self.true_values()
        reported = {}
        for name, (_, noise) in SENSORS.items():
            honest = round(true[name] + self.random.gauss(0, noise), 2)
            fault = self.sensor_faults.get(name)
            if fault is None:
                self.recent[name].append(honest)
                reported[name] = honest
            else:
                reported[name] = self.wrong_value(name, honest, fault)
                fault["age"] += 1
        return true, reported

    def true_values(self):
        self.speed += (self.speed_target - self.speed) / 5
        self.wear = min(1, self.wear + 0.1) if self.machine_fault else 0
        bearing = self.wear if self.machine_fault == "worn_bearing" else 0
        cooling = self.wear if self.machine_fault == "blocked_cooling" else 0
        inlet = self.wear if self.machine_fault == "blocked_inlet" else 0

        head = 60 * self.speed**2 * (1 - 0.35 * inlet)
        flow = math.sqrt(head / (0.002 + 0.004 / self.valve**2))
        head -= 0.002 * flow**2
        power = flow * head / 367 / 0.65 + 2 * self.speed**3
        current = (4 + 1.9 * power) * (1 + 0.12 * bearing)
        settled = self.ambient + 0.04 * current**2 * (1 + 0.9 * cooling) + 25 * bearing
        self.temperature += (settled - self.temperature) / 45
        return {
            "speed": 3000 * self.speed,
            "flow": flow,
            "pressure": head / 10,
            "current": current,
            "temperature": self.temperature,
            "vibration": 1 + 2.2 * self.speed**2 + 0.4 * (1 - self.valve) + 3 * bearing + 1.5 * inlet,
        }

    def break_sensor(self, name, kind):
        self.sensor_faults[name] = {"kind": kind, "age": 0, "tape": list(self.recent[name])}

    def wrong_value(self, name, honest, fault):
        kind, age, tape = fault["kind"], fault["age"], fault["tape"]
        if kind == "replay" and tape:
            return tape[age % len(tape)]
        if kind == "stuck" and tape:
            return tape[-1]
        offset = OFFSET[name]
        if kind == "drift":
            return round(honest - offset * min(age / 60, 1.5), 2)
        if kind == "offset_low":
            return round(honest - offset, 2)
        if kind == "offset_high":
            return round(honest + offset, 2)
        if kind == "noisy":
            return round(honest + self.random.gauss(0, offset / 2), 2)
        return honest
