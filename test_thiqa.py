import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

import main
from detector import NAMES, Detector
from evaluate import run
from plant import SENSOR_FAULTS, Pump
import sanad


def states(verdicts):
    return {verdict["state"] for verdict in verdicts}


def test_healthy_pump_raises_no_alarm():
    assert states(run(1)) == {"ok"}


@pytest.mark.parametrize("sensor", NAMES)
@pytest.mark.parametrize("kind", SENSOR_FAULTS)
def test_the_right_sensor_is_found(sensor, kind):
    first = next(v for v in run(7, sensor, kind) if v["state"] != "ok")
    assert first["sensor"] == sensor


@pytest.mark.parametrize("fault", ["worn_bearing", "blocked_inlet"])
def test_an_honest_sensor_is_not_blamed_for_a_broken_machine(fault):
    found = states(run(7, machine=fault))
    assert "machine" in found
    assert "sensor" not in found


def test_a_warning_of_danger_is_never_called_a_lie():
    assert "sensor" not in states(run(7, "temperature", "offset_high"))
    assert "sensor" in states(run(7, "temperature", "offset_low"))


def test_a_low_reading_does_not_hide_a_hot_machine():
    """Found by hand: the cooling was blocked, and the sensor that should say so read too low."""
    for seed in range(10):
        pump, detector = Pump(seed), Detector()
        pump.machine_fault = "blocked_cooling"
        for _ in range(500):
            detector.add(pump.step()[1])
        pump.break_sensor("temperature", "offset_low")
        verdicts = [detector.add(pump.step()[1]) for _ in range(60)]
        assert (verdicts[-1]["state"], verdicts[-1]["sensor"]) == ("sensor", "temperature")


def test_replayed_readings_are_recognised():
    assert "repeating" in {v["sign"] for v in run(7, "temperature", "replay")}


def test_one_bad_reading_is_ignored():
    pump, detector = Pump(3), Detector()
    for _ in range(300):
        detector.add(pump.step()[1])
    reported = pump.step()[1]
    verdicts = [detector.add({**reported, "temperature": reported["temperature"] - 15})]
    verdicts += [detector.add(pump.step()[1]) for _ in range(30)]
    assert states(verdicts) == {"ok"}


def test_attack_is_found_while_the_control_room_sees_nothing():
    main.demo = main.Demo(seed=5)
    client = TestClient(main.app)  # without the live loop, so the test sets the pace
    assert client.get("/state").json()["verdict"]["state"] == "ok"
    client.post("/attack")
    for _ in range(120):
        main.demo.step()
    state = client.get("/state").json()
    last = state["history"][-1]
    assert (state["verdict"]["state"], state["verdict"]["sensor"]) == ("sensor", "temperature")
    assert last["true"]["temperature"] > 95 > last["reported"]["temperature"]


def test_wrong_requests_are_rejected():
    client = TestClient(main.app)
    assert client.post("/break-sensor", json={"sensor": "door", "kind": "stuck"}).status_code == 422
    assert client.post("/controls", json={"speed": 5, "valve": 1}).status_code == 422


# --- Reports to Sanad ---

def make_it_doubt(seed=5):
    demo = main.Demo(seed)
    demo.pump.break_sensor("temperature", "stuck")
    for _ in range(40):
        demo.step()
    return demo


def test_each_problem_is_reported_once(monkeypatch):
    sent = []
    monkeypatch.setattr(sanad, "send", lambda verdict, words: sent.append((verdict["sensor"], words)) or "ok")
    demo = make_it_doubt()
    for _ in range(3):
        asyncio.run(demo.report())
    assert [sensor for sensor, _ in sent] == ["temperature"]
    assert "by hand" in sent[0][1][2]


def test_a_healthy_pump_is_not_reported(monkeypatch):
    monkeypatch.setattr(sanad, "send", lambda *_: pytest.fail("nothing to report"))
    asyncio.run(main.Demo(5).report())


def test_thiqa_keeps_working_without_sanad(monkeypatch, tmp_path):
    demo = make_it_doubt()
    monkeypatch.setattr(sanad, "KEY_FILE", tmp_path / "missing.txt")
    assert "key was not found" in sanad.send(demo.verdict, demo.words)

    def refuse(*_, **__):
        raise httpx.ConnectError("refused")
    key = tmp_path / "key.txt"
    key.write_text("k")
    monkeypatch.setattr(sanad, "KEY_FILE", key)
    monkeypatch.setattr(httpx, "post", refuse)
    assert "not running" in sanad.send(demo.verdict, demo.words)


# --- The line of agreement on the page ---

def test_only_the_lying_sensor_leaves_the_line():
    demo = main.Demo(5)
    demo.pump.break_sensor("temperature", "offset_low")
    for _ in range(60):
        demo.step()
    distance = demo.verdict["distance"]
    assert demo.verdict["sensor"] == "temperature" and distance["temperature"] < -1
    assert all(abs(far) < 1 for name, far in distance.items() if name != "temperature")
