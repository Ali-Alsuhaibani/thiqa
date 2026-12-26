"""A test on a machine that people added.

Thiqa cannot break a real machine, and must not stop watching it. So a test
changes the readings of one sensor inside Thiqa only, and gives them to a second
detector. The real detector goes on with the real readings. If it finds a real
problem, the test ends at once.
"""
import random
from collections import deque

from messages import explain

READINGS = 300  # a test that someone forgets ends after this many readings


class Practice:
    def __init__(self, machine, sensor, kind, size, user):
        self.sensor, self.kind, self.size, self.user = sensor, kind, size, user
        self.sensors = machine.sensors
        self.detector = machine.detector.copy()
        self.tape = list(machine.detector.raw[sensor])[-40:]
        self.jump = 2 * float(machine.detector.jump_limit[machine.names.index(sensor)])
        self.age = 0
        self.history = deque(({**point, "true": point["reported"]} for point in machine.history), maxlen=120)
        self.verdict, self.words = machine.verdict, machine.words

    def wrong_value(self, value):
        if self.kind == "offset_low":
            return value - self.size
        if self.kind == "offset_high":
            return value + self.size
        if self.kind == "drift":
            return value - self.size * min(self.age / 60, 1.5)
        if self.kind == "stuck":
            return self.tape[-1]
        if self.kind == "replay":
            return self.tape[self.age % len(self.tape)]
        return value + random.gauss(0, self.jump)  # noisy

    def watch(self, real):
        changed = {**real, self.sensor: self.wrong_value(real[self.sensor])}
        self.age += 1
        self.verdict = self.detector.add(changed)
        self.words = explain(self.verdict, changed, self.sensors)
        self.history.append({"reported": changed, "expected": self.verdict["expected"], "true": real})

    def is_over(self):
        return self.age >= READINGS
