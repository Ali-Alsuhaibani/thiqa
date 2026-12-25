"""Measure how often the detector is right, on runs it was not trained on.

Run: python evaluate.py
"""
import collections

from detector import NAMES, Detector
from plant import MACHINE_FAULTS, SENSOR_FAULTS, Pump

WATCH_SECONDS = 180


def run(seed, sensor=None, kind=None, machine=None):
    """Start one problem in a running pump. Returns every verdict, one per second."""
    pump, detector = Pump(seed), Detector()
    pump.speed_target, pump.valve = pump.random.uniform(0.45, 0.95), pump.random.uniform(0.35, 1)
    for _ in range(300):
        detector.add(pump.step()[1])
    if sensor:
        pump.break_sensor(sensor, kind)
    pump.machine_fault = machine
    verdicts = []
    for second in range(WATCH_SECONDS):
        if second % 60 == 20:  # the work changes, as it does in a real day
            pump.speed_target, pump.valve = pump.random.uniform(0.45, 0.95), pump.random.uniform(0.35, 1)
        verdicts.append(detector.add(pump.step()[1]))
    return verdicts


def main(runs=5):
    print(f"{'Sensor problem':16}{'noticed':>9}{'right sensor':>14}{'called a lie':>14}{'median delay':>14}")
    seed = 1000
    for kind in SENSOR_FAULTS:
        noticed = right = lie = 0
        delays = []
        for sensor in NAMES:
            for _ in range(runs):
                seed += 1
                verdicts = run(seed, sensor, kind)
                first = next((i for i, v in enumerate(verdicts) if v["state"] != "ok"), None)
                if first is None:
                    continue
                noticed += 1
                delays.append(first + 1)
                right += verdicts[first]["sensor"] == sensor
                lie += any(v["state"] == "sensor" and v["sensor"] == sensor for v in verdicts)
        total = len(NAMES) * runs
        print(f"{kind:16}{noticed:>6}/{total}{right:>11}/{total}{lie:>11}/{total}{sorted(delays)[len(delays) // 2]:>12} s")

    print(f"\n{'Machine problem':16}{'noticed':>9}{'honest sensor called a liar':>30}")
    for fault in MACHINE_FAULTS:
        noticed = accused = 0
        for _ in range(20):
            seed += 1
            states = {v["state"] for v in run(seed, machine=fault)}
            noticed += states != {"ok"}
            accused += "sensor" in states
        print(f"{fault:16}{noticed:>6}/20{accused:>27}/20")

    noticed = wrong = total = 0
    for fault in MACHINE_FAULTS:
        for kind in SENSOR_FAULTS:
            for sensor in NAMES:
                seed += 1
                total += 1
                verdicts = run(seed, sensor, kind, fault)
                noticed += any(v["state"] != "ok" for v in verdicts)
                wrong += any(v["state"] == "sensor" and v["sensor"] != sensor for v in verdicts)
    print(f"\nMachine and sensor broken together: noticed {noticed}/{total}, honest sensor called a liar {wrong}/{total}")

    alarms = 0
    for _ in range(100):
        seed += 1
        alarms += any(v["state"] != "ok" for v in run(seed))
    print(f"\nHealthy pump: {alarms} false alarms in 100 runs of {WATCH_SECONDS // 60} minutes")


if __name__ == "__main__":
    main()
