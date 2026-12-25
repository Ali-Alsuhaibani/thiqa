"""Find a sensor that cannot be trusted, by asking the other sensors.

Think of six witnesses. A model learned, from normal running, what each sensor
should say when you know what the others say. When they disagree, the detector
leaves out one witness at a time. If everyone left agrees once a certain one
is out, that one is the liar. If they still disagree whoever is out, the
sensors are probably honest and the machine itself has a problem.

One rule comes before all others: a reading that warns of danger is never
called a lie. If only the temperature is too high, the sensor may be broken,
but the cooling may be blocked too, so the answer is "check the machine".
"""
from collections import deque
from itertools import permutations
from pathlib import Path

import numpy as np

from plant import SENSORS, Pump

NAMES = list(SENSORS)
MODEL_FILE = Path(__file__).parent / "model.npz"
FAST, SLOW = 1 / 4, 1 / 40  # averages over about 4 and 40 seconds. Heat needs the slow one.
# How far a sensor may be from what the others expect: a bit more than the largest
# error seen in normal running. Each sensor has its own limit, because some are
# harder to predict. Temperature is the hardest, since the weather changes it too.
MARGIN = 1.6
SECONDS_NEEDED = 5  # a disagreement must last, so one bad reading is not enough
SAME_VALUE_SECONDS = 12
REPEAT_SECONDS = 15
# A reading on this side of what is expected could be a real warning
DANGER = {"temperature": "too_high", "vibration": "too_high", "current": "too_high",
          "pressure": "too_high", "flow": "too_low"}


def terms(values):
    """The values, their squares and their products, so the model can learn curves."""
    values = np.atleast_2d(values)
    columns = [np.ones(len(values))] + [values[:, i] for i in range(values.shape[1])]
    for i in range(values.shape[1]):
        for j in range(i, values.shape[1]):
            columns.append(values[:, i] * values[:, j])
    return np.stack(columns, axis=1)


def witnesses(target, left_out):
    """Column numbers (fast and slow averages) of the sensors that may be asked."""
    used = [i for i, name in enumerate(NAMES) if name not in (target, left_out)]
    return used + [i + len(NAMES) for i in used]


PAIRS = [(name, None) for name in NAMES] + list(permutations(NAMES, 2))


class Averages:
    def __init__(self):
        self.fast = self.slow = None

    def add(self, reported):
        now = np.array([reported[name] for name in NAMES])
        if self.fast is None:
            self.fast, self.slow = now.copy(), now.copy()
        self.fast += (now - self.fast) * FAST
        self.slow += (now - self.slow) * SLOW
        return np.concatenate([self.fast, self.slow])


def normal_running(seed, seconds):
    """Averages from a healthy pump, while its speed and valve are changed now and then."""
    pump, averages, rows = Pump(seed), Averages(), []
    for second in range(seconds + 200):
        if pump.random.random() < 1 / 60:
            pump.speed_target = pump.random.uniform(0.4, 1)
            pump.valve = pump.random.uniform(0.3, 1)
        row = averages.add(pump.step()[1])
        if second >= 200:
            rows.append(row)
    return np.array(rows)


def train():
    learn = np.concatenate([normal_running(seed, 2000) for seed in range(20)])
    check = np.concatenate([normal_running(seed, 2000) for seed in range(100, 106)])
    center, scale = learn.mean(axis=0), learn.std(axis=0)
    learn, check = (learn - center) / scale, (check - center) / scale
    model = {"center": center, "scale": scale}
    for target, left_out in PAIRS:
        columns, t = witnesses(target, left_out), NAMES.index(target)
        x = terms(learn[:, columns])
        weights = np.linalg.solve(x.T @ x + 1e-3 * np.eye(x.shape[1]), x.T @ learn[:, t])
        errors = check[:, t] - terms(check[:, columns]) @ weights  # on data it has not seen
        key = f"{target}|{left_out}"
        model[key], model[key + "|limit"] = weights, MARGIN * np.quantile(np.abs(errors), 0.999)
    np.savez_compressed(MODEL_FILE, **model)


class Detector:
    def __init__(self):
        if not MODEL_FILE.exists():
            train()
        self.model = dict(np.load(MODEL_FILE))
        self.averages = Averages()
        self.raw = {name: deque(maxlen=120) for name in NAMES}
        self.guess, self.guess_seconds = None, 0

    def expected(self, row, target, left_out=None):
        """What the other sensors say this one should be, and how far off it is (1 = at its limit)."""
        t = NAMES.index(target)
        key = f"{target}|{left_out}"
        value = (terms(row[witnesses(target, left_out)]) @ self.model[key])[0]
        surprise = abs(row[t] - value) / self.model[key + "|limit"]
        return value * self.model["scale"][t] + self.model["center"][t], surprise

    def add(self, reported):
        """Take one second of readings and return the verdict."""
        for name in NAMES:
            self.raw[name].append(reported[name])
        row = (self.averages.add(reported) - self.model["center"]) / self.model["scale"]
        expected, surprise = {}, {}
        for name in NAMES:
            expected[name], surprise[name] = self.expected(row, name)

        guess = self.blame(row, surprise)
        self.guess_seconds = self.guess_seconds + 1 if guess and guess == self.guess else bool(guess)
        self.guess = guess

        result = {"state": "ok", "sensor": None, "sign": None, "expected": expected}
        own_sign = self.own_sign()
        if own_sign:
            result.update(state="sensor", sensor=own_sign[0], sign=own_sign[1])
        elif self.guess_seconds >= SECONDS_NEEDED:
            if guess == "machine":
                result["state"] = "machine"
            else:
                sign = "too_low" if self.averages.fast[NAMES.index(guess)] < expected[guess] else "too_high"
                state = "unsure" if DANGER.get(guess) == sign else "sensor"
                result.update(state=state, sensor=guess, sign=sign)
        result["distance"] = self.distances(row, result["sensor"])
        return result

    def distances(self, row, doubted):
        """How far each sensor is from what the others expect. Below -1 or above 1 is past its limit.

        A doubted sensor is not asked about the others, or it would make them look wrong too.
        """
        result = {}
        for i, name in enumerate(NAMES):
            value, surprise = self.expected(row, name, doubted if doubted != name else None)
            real = row[i] * self.model["scale"][i] + self.model["center"][i]
            result[name] = float(surprise if real > value else -surprise)
        return result

    def blame(self, row, surprise):
        if max(surprise.values()) < 1:
            return None
        # For each sensor: with it left out, how much do the others still disagree?
        left = {out: max(self.expected(row, name, out)[1] for name in NAMES if name != out) for out in NAMES}
        suspect = min(left, key=left.get)
        return suspect if left[suspect] < 1 else "machine"

    def own_sign(self):
        """Signs that need no other sensor. A real one trembles a little, but only a little."""
        for name in NAMES:
            raw = list(self.raw[name])
            if len(raw) >= SAME_VALUE_SECONDS and len(set(raw[-SAME_VALUE_SECONDS:])) == 1:
                return name, "stuck"
            jumps = np.abs(np.diff(raw[-14:], n=2))  # a smooth change in speed is not a jump
            if len(jumps) == 12 and np.median(jumps) > 10 * SENSORS[name][1]:
                return name, "noisy"
            last = raw[-REPEAT_SECONDS:]
            for start in range(len(raw) - 2 * REPEAT_SECONDS + 1):
                if raw[start:start + REPEAT_SECONDS] == last:
                    return name, "repeating"
        return None
