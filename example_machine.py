"""An example of a machine that is not part of Thiqa: a simulated air compressor.

It sends its readings to Thiqa over HTTP, as a real one would. Add a machine in
Thiqa with "Use the example", copy its key, then run: python example_machine.py
"""
import random
import sys
import threading
import time

import httpx

URL = "http://127.0.0.1:8001"
BATCH = 50


class Compressor:
    def __init__(self, seed=None):
        self.random = random.Random(seed)
        self.target = self.demand = 0.7
        self.speed = 0.7
        self.oil = 60.0
        self.room = self.random.uniform(20, 26)
        self.blocked_cooler = False
        self.problem = None  # low, stuck or replay: what the oil temperature sensor does wrong
        self.recent = []
        self.age = 0

    def step(self):
        """One second. Returns what the five sensors say."""
        r = self.random
        if r.random() < 1 / 40:  # the factory needs more or less air
            self.target, self.demand = r.uniform(0.45, 1), r.uniform(0.5, 1)
        self.speed += (self.target - self.speed) / 5
        pressure = 5 + 3.5 * self.speed * (1.2 - 0.6 * self.demand)
        flow = 12 * self.speed * (1 - 0.02 * pressure)
        current = 8 + 0.9 * flow * pressure**0.6
        settled = self.room + 0.55 * current * (1.8 if self.blocked_cooler else 1) + 12
        self.oil += (settled - self.oil) / 35
        oil = round(self.oil + r.gauss(0, 0.2), 2)
        if self.problem is None:
            self.recent = (self.recent + [oil])[-40:]
        elif self.problem == "low":
            oil = round(oil - 25, 2)
        elif self.problem == "stuck":
            oil = self.recent[-1]
        elif self.problem == "replay":
            oil = self.recent[self.age % len(self.recent)]
        self.age += 1
        return {
            "Speed": round(3000 * self.speed + r.gauss(0, 5), 1),
            "Air flow": round(flow + r.gauss(0, 0.04), 3),
            "Pressure": round(pressure + r.gauss(0, 0.02), 3),
            "Current": round(current + r.gauss(0, 0.2), 2),
            "Oil temperature": oil,
        }

    def change(self, command):
        if command == "fix":
            self.problem, self.blocked_cooler = None, False
        elif command == "hot":
            self.blocked_cooler = True
        elif command in ("low", "stuck", "replay"):
            self.problem, self.age = command, 0
        else:
            return False
        return True


compressor = Compressor()
HELP = """
Type one of these and press Enter:
  low     the oil temperature sensor reads too low
  stuck   the oil temperature sensor is stuck on one value
  replay  the oil temperature sensor repeats old readings
  hot     the cooler is blocked, so the oil really gets hot
  fix     repair everything
"""


def listen():
    for line in sys.stdin:
        command = line.strip().lower()
        if command:
            print("Done." if compressor.change(command) else HELP)


def send(client, readings):
    while True:
        try:
            response = client.post(URL + "/readings", json={"readings": readings})
        except httpx.TransportError:
            print("Thiqa is not running. Trying again in 5 seconds.")
            time.sleep(5)
            continue
        if response.status_code == 401:
            sys.exit("Thiqa does not know this key. Copy it again, or make a new one in the machine's settings.")
        if response.status_code != 200:
            sys.exit(f"Thiqa did not accept the readings: {response.json()['detail']}")
        return response.json()


def main():
    key = sys.argv[1] if len(sys.argv) > 1 else input("Paste the machine key, then press Enter: ")
    with httpx.Client(headers={"X-Machine-Key": key.strip()}, timeout=60) as client:
        answer = send(client, [compressor.step()])
        while answer["status"] == "learning":  # a real machine needs 20 minutes for this
            print(f"Learning: {answer['learned']} of {answer['needed']} readings")
            answer = send(client, [compressor.step() for _ in range(BATCH)])
        print("Thiqa has learned this machine. Sending three readings a second now.")
        print(HELP)
        threading.Thread(target=listen, daemon=True).start()
        while True:
            send(client, [compressor.step()])
            time.sleep(1 / 3)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
