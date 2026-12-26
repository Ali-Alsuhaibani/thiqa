"""Find a sensor that cannot be trusted, by asking the other sensors.

Think of six witnesses. A model learned, from normal running, what each sensor
should say when you know what the others say. When they disagree, the detector
leaves out one witness at a time. If everyone left agrees once a certain one
is out, that one is the liar. If they still disagree whoever is out, the
sensors are probably honest and the machine itself has a problem.

One rule comes before all others: a reading that warns of danger is never
called a lie. If only the temperature is too high, the sensor may be broken,
but the cooling may be blocked too, so the answer is "check the machine".

It works for any machine with 3 to 12 sensors that depend on each other. The
simulated pump comes with a model. Other machines learn theirs from their own
readings, with learn().
"""
from collections import deque
from copy import copy, deepcopy
from functools import lru_cache
from itertools import permutations
from pathlib import Path

import numpy as np

from plant import SENSORS, Pump

MODEL_FILE = Path(__file__).parent / "model.npz"
FAST, SLOW = 1 / 4, 1 / 40  # averages over about 4 and 40 readings. Heat needs the slow one.
# How far a sensor may be from what the others expect: a bit more than the largest
# error seen in normal running. Each sensor has its own limit, because some are
# harder to predict. Temperature is the hardest, since the weather changes it too.
MARGIN = 1.6
SECONDS_NEEDED = 5  # a disagreement must last, so one bad reading is not enough
SAME_VALUE_SECONDS = 12
REPEAT_SECONDS = 15
STARTING = 40  # readings before the slow averages can be trusted
MIN_LEARN = 600  # readings. Fewer give false alarms.
# A reading on this side of what is expected could be a real warning
PUMP_DANGER = {"speed": "none", "flow": "too_low", "pressure": "too_high", "current": "too_high",
               "temperature": "too_high", "vibration": "too_high"}


def terms(values, curves=True):
    """The values, their squares and their products, so the model can learn curves."""
    values = np.atleast_2d(values)
    columns = [np.ones(len(values))] + [values[:, i] for i in range(values.shape[1])]
    if curves:
        for i in range(values.shape[1]):
            for j in range(i, values.shape[1]):
                columns.append(values[:, i] * values[:, j])
    return np.stack(columns, axis=1)


@lru_cache(maxsize=None)
def witnesses(count, target, left_out):
    """Column numbers (fast and slow averages) of the sensors that may be asked."""
    used = [i for i in range(count) if i not in (target, left_out)]
    return used + [i + count for i in used]


class Averages:
    def __init__(self):
        self.fast = self.slow = None

    def add(self, now):
        now = np.asarray(now, dtype=float)
        if self.fast is None:
            self.fast, self.slow = now.copy(), now.copy()
        self.fast += (now - self.fast) * FAST
        self.slow += (now - self.slow) * SLOW
        return np.concatenate([self.fast, self.slow])


def solve(x, y):
    return np.linalg.solve(x.T @ x + 1e-3 * np.eye(x.shape[1]), x.T @ y)


def fit(names, learn, check=None, margin=MARGIN):
    """Learn what each sensor should say, and how wrong that usually is.

    The errors are always measured on readings that were not used for learning.
    Without `check`, each fifth of the readings takes a turn at being left out.
    """
    center, scale = learn.mean(axis=0), learn.std(axis=0)
    learn = (learn - center) / scale
    count = len(names)
    # With little data, straight lines are safer than curves
    inputs = 2 * (count - 1)
    curves = len(learn) >= 5 * (1 + inputs + inputs * (inputs + 1) / 2)
    model = {"center": center, "scale": scale, "curves": np.array(curves)}
    fifth = np.arange(len(learn)) * 5 // len(learn)
    for target, left_out in [(name, None) for name in names] + list(permutations(names, 2)):
        t = names.index(target)
        columns = witnesses(count, t, names.index(left_out) if left_out else None)
        x, y = terms(learn[:, columns], curves), learn[:, t]
        weights = solve(x, y)
        if check is not None:
            seen = (check - center) / scale
            errors = seen[:, t] - terms(seen[:, columns], curves) @ weights
        else:
            errors = np.concatenate([y[fifth == i] - x[fifth == i] @ solve(x[fifth != i], y[fifth != i])
                                     for i in range(5)])
        key = f"{target}|{left_out}"
        model[key], model[key + "|limit"] = weights, margin * np.quantile(np.abs(errors), 0.999)
    return model


# --- The simulated pump ---

def normal_running(seed, seconds):
    """Averages from a healthy pump, while its speed and valve are changed now and then."""
    pump, averages, rows = Pump(seed), Averages(), []
    for second in range(seconds + 200):
        if pump.random.random() < 1 / 60:
            pump.speed_target = pump.random.uniform(0.4, 1)
            pump.valve = pump.random.uniform(0.3, 1)
        row = averages.add(list(pump.step()[1].values()))
        if second >= 200:
            rows.append(row)
    return np.array(rows)


def pump_model():
    if not MODEL_FILE.exists():
        learn_rows = np.concatenate([normal_running(seed, 2000) for seed in range(20)])
        check_rows = np.concatenate([normal_running(seed, 2000) for seed in range(100, 106)])
        np.savez_compressed(MODEL_FILE, **fit(list(SENSORS), learn_rows, check_rows))
    return dict(np.load(MODEL_FILE))


# --- Any other machine ---

def median_jumps(values):
    """How much the readings jump, in each window as long as the one own_sign() looks at."""
    jumps = np.abs(np.diff(values, n=2))
    return np.median(np.lib.stride_tricks.sliding_window_view(jumps, 12), axis=1)


def longest_run(values):
    longest = run = 1
    for before, now in zip(values, values[1:]):
        run = run + 1 if now == before else 1
        longest = max(longest, run)
    return longest


def learn(names, readings, margin=MARGIN):
    """Learn a machine from its normal running. `readings` has one row for each moment, oldest first."""
    raw = np.asarray(readings, dtype=float)
    if len(raw) < MIN_LEARN:
        raise ValueError(f"At least {MIN_LEARN} readings are needed, and there are {len(raw)}.")
    for name, column in zip(names, raw.T):
        if np.ptp(column) == 0:
            raise ValueError(f"{name} never changed. Run the machine at different speeds or loads while Thiqa learns.")
    averages = Averages()
    rows = np.array([averages.add(row) for row in raw])[40:]
    model = fit(names, rows, margin=margin)
    model["low"], model["high"] = raw.min(axis=0), raw.max(axis=0)
    # Some honest sensors stand still or repeat, for example if they send whole numbers.
    # What is normal for this machine must not count as a sign against it.
    model["jump_limit"] = np.array([2.5 * median_jumps(column).max() for column in raw.T])
    model["same_needed"] = np.array([max(SAME_VALUE_SECONDS, 3 * longest_run(list(c))) for c in raw.T])
    repeats = []
    for column in raw.T:
        seen, found = {}, False
        for i in range(len(column) - REPEAT_SECONDS + 1):
            window = column[i:i + REPEAT_SECONDS].tobytes()
            found = found or i - seen.setdefault(window, i) >= REPEAT_SECONDS
        repeats.append(found)
    model["repeats"] = np.array(repeats)
    return model


class Detector:
    def __init__(self, names=None, danger=None, model=None):
        self.names = names or list(SENSORS)
        self.danger = danger or PUMP_DANGER
        self.model = model or pump_model()
        count = len(self.names)
        self.curves = bool(self.model.get("curves", True))
        self.jump_limit = self.model.get("jump_limit", np.array([10 * noise for _, noise in SENSORS.values()]))
        self.same_needed = self.model.get("same_needed", np.full(count, SAME_VALUE_SECONDS))
        self.repeats = self.model.get("repeats", np.zeros(count, bool))
        self.averages = Averages()
        self.raw = {name: deque(maxlen=max(120, int(self.same_needed.max()))) for name in self.names}
        self.guess, self.guess_seconds = None, 0
        self.starting = STARTING if "low" in self.model else 0  # the simulated pump starts warm

    def copy(self):
        """A second detector that goes on from the same moment."""
        twin = copy(self)
        twin.averages = deepcopy(self.averages)
        twin.raw = deepcopy(self.raw)
        return twin

    def error_noticed(self):
        """For each sensor, about how large an error must be before it is noticed."""
        return {name: float(self.model[f"{name}|None|limit"] * self.model["scale"][i])
                for i, name in enumerate(self.names)}

    def expected(self, row, target, left_out=None):
        """What the other sensors say this one should be, and how far off it is (1 = at its limit)."""
        t = self.names.index(target)
        out = self.names.index(left_out) if left_out else None
        key = f"{target}|{left_out}"
        value = (terms(row[witnesses(len(self.names), t, out)], self.curves) @ self.model[key])[0]
        surprise = abs(row[t] - value) / self.model[key + "|limit"]
        return float(value * self.model["scale"][t] + self.model["center"][t]), surprise

    def add(self, reported):
        """Take one moment of readings and return the verdict."""
        for name in self.names:
            self.raw[name].append(reported[name])
        row = self.averages.add([reported[name] for name in self.names])
        row = (row - self.model["center"]) / self.model["scale"]
        expected, surprise = {}, {}
        for name in self.names:
            expected[name], surprise[name] = self.expected(row, name)

        guess = self.blame(row, surprise)
        self.guess_seconds = self.guess_seconds + 1 if guess and guess == self.guess else int(bool(guess))
        self.guess = guess

        result = {"state": "ok", "sensor": None, "sign": None, "expected": expected}
        signs = self.own_signs()
        if len(signs) > len(self.names) / 2 and "stuck" in signs.values():
            result.update(state="machine", sign="still")
        elif signs:
            name, sign = next(iter(signs.items()))
            result.update(state="sensor", sensor=name, sign=sign)
        elif self.starting:
            self.starting -= 1
            self.guess_seconds = 0
            result["state"] = "starting"
        elif self.guess_seconds >= SECONDS_NEEDED:
            if self.is_new():
                result.update(state="machine", sign="new")
            elif guess == ("machine",):
                result["state"] = "machine"
            else:
                name = guess[1]
                sign = "too_low" if self.averages.fast[self.names.index(name)] < expected[name] else "too_high"
                state = "unsure" if self.danger[name] in (sign, "both") else "sensor"
                result.update(state=state, sensor=name, sign=sign)
        result["distance"] = self.distances(row, result["sensor"])
        return result

    def is_new(self):
        """Is the machine running in a way it did not learn? One liar cannot move two sensors."""
        if "low" not in self.model:
            return False
        low, high = self.model["low"], self.model["high"]
        space = 0.05 * (high - low)
        outside = (self.averages.fast < low - space) | (self.averages.fast > high + space)
        return outside.sum() >= 2

    def distances(self, row, doubted):
        """How far each sensor is from what the others expect. Below -1 or above 1 is past its limit.

        A doubted sensor is not asked about the others, or it would make them look wrong too.
        """
        result = {}
        for i, name in enumerate(self.names):
            value, surprise = self.expected(row, name, doubted if doubted != name else None)
            real = row[i] * self.model["scale"][i] + self.model["center"][i]
            result[name] = float(surprise if real > value else -surprise)
        return result

    def blame(self, row, surprise):
        """None if all agree, ("sensor", name) if one of them is alone, or ("machine",)."""
        if max(surprise.values()) < 1:
            return None
        # For each sensor: with it left out, how much do the others still disagree?
        left = {out: max(self.expected(row, name, out)[1] for name in self.names if name != out)
                for out in self.names}
        suspect = min(left, key=left.get)
        return ("sensor", suspect) if left[suspect] < 1 else ("machine",)

    def own_signs(self):
        """Signs that need no other sensor. A real one trembles a little, but only a little."""
        signs = {}
        for i, name in enumerate(self.names):
            raw, same = list(self.raw[name]), int(self.same_needed[i])
            if len(raw) >= same and len(set(raw[-same:])) == 1:
                signs[name] = "stuck"
                continue
            jumps = np.abs(np.diff(raw[-14:], n=2))  # a smooth change in speed is not a jump
            if len(jumps) == 12 and np.median(jumps) > self.jump_limit[i]:
                signs[name] = "noisy"
                continue
            if self.repeats[i]:
                continue
            raw = raw[-120:]
            last = raw[-REPEAT_SECONDS:]
            for start in range(len(raw) - 2 * REPEAT_SECONDS + 1):
                if raw[start:start + REPEAT_SECONDS] == last:
                    signs[name] = "repeating"
                    break
        return signs
