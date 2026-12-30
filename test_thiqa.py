import asyncio
import re
import time

import httpx
import pytest
from fastapi.testclient import TestClient

import login
import machines
import main
from detector import Detector, learn
from evaluate import NAMES, run
from example_machine import Compressor
from machines import PumpDemo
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


# --- The app, with a stand-in for Sanad ---

USERS = {"tech-session": ("saleh", "technician"), "eng-session": ("abdullah", "engineer")}


class FakeSanad:
    """Answers as Sanad does, and can be turned off."""
    running = True

    async def ask(self, method, path, session=None, body=None):
        if not self.running:
            raise httpx.ConnectError("refused")
        request = httpx.Request(method, "http://sanad" + path)
        if path == "/setup":
            return httpx.Response(200, json={"needed": False}, request=request)
        if path == "/login":
            if body["password"] != "right-password":
                return httpx.Response(401, json={"detail": "Wrong username or password"}, request=request)
            return httpx.Response(200, json={"username": "abdullah", "role": "engineer"},
                                  headers={"set-cookie": "session=eng-session"}, request=request)
        if path == "/logout":
            USERS_OUT.add(session)
            return httpx.Response(200, json={"ok": True}, request=request)
        if session not in USERS or session in USERS_OUT:
            return httpx.Response(401, json={"detail": "Please log in"}, request=request)
        name, role = USERS[session]
        return httpx.Response(200, json={"id": 1, "username": name, "role": role}, request=request)


USERS_OUT = set()


@pytest.fixture
def fake(monkeypatch, tmp_path):
    fake = FakeSanad()
    USERS_OUT.clear()
    login.known.clear()
    monkeypatch.setattr(login, "ask_sanad", fake.ask)
    monkeypatch.setattr(machines, "DB_FILE", tmp_path / "test.db")
    monkeypatch.setattr(main, "demo", PumpDemo(seed=5))
    main.added.clear()
    machines.create_tables()
    return fake


@pytest.fixture
def engineer(fake):
    return TestClient(main.app, cookies={"session": "eng-session"})  # without the live loop, so the test sets the pace


@pytest.fixture
def technician(fake):
    return TestClient(main.app, cookies={"session": "tech-session"})


def test_attack_is_found_while_the_control_room_sees_nothing(engineer):
    assert engineer.get("/machines/0").json()["verdict"]["state"] == "ok"
    assert engineer.post("/test/attack").status_code == 200
    for _ in range(120):
        main.demo.step()
    state = engineer.get("/machines/0").json()
    last = state["history"][-1]
    assert (state["verdict"]["state"], state["verdict"]["sensor"]) == ("sensor", "Temperature")
    assert last["true"]["Temperature"] > 95 > last["reported"]["Temperature"]


def test_wrong_test_requests_are_rejected(engineer):
    assert engineer.post("/test/break-sensor", json={"sensor": "door", "kind": "stuck"}).status_code == 422
    assert engineer.post("/test/controls", json={"speed": 5, "valve": 1}).status_code == 422


# --- Logging in with a Sanad account ---

def test_everything_needs_a_login(fake):
    client = TestClient(main.app)
    calls = [("GET", "/me"), ("GET", "/machines"), ("GET", "/machines/0"), ("POST", "/machines"), ("DELETE", "/machines/1"),
             ("POST", "/machines/1/key"), ("POST", "/machines/1/learn-again"), ("POST", "/machines/1/normal-readings"), ("POST", "/machines/1/test"), ("PUT", "/machines/1/limits"), ("DELETE", "/machines/1/test"),
             ("POST", "/test/attack"), ("POST", "/test/repair"), ("POST", "/test/break-sensor"),
             ("POST", "/test/break-machine"), ("POST", "/test/controls")]
    assert {client.request(*call).status_code for call in calls} == {401}


def test_every_file_the_pages_need_is_there():
    client = TestClient(main.app)
    for page in ("/", "/login", "/static/style.css", "/static/app.js"):
        text = client.get(page).text
        links = re.findall(r'"(/[a-z]+(?:/[\w.-]+)?\.(?:svg|css|js))', text)
        links += ["/static/" + name for name in re.findall(r"url\((fonts/[\w.-]+)\)", text)]
        assert links, page
        for link in links:
            assert client.get(link).status_code == 200, link


def test_every_icon_exists():
    read = lambda name: (main.HERE / name).read_text(encoding="utf-8")
    icons = set(re.findall(r'id="([a-z]+)"', read("static/icons.svg")))
    used = set(re.findall(r"icons\.svg#([a-z]+)", read("index.html")))
    script = read("static/app.js")
    used |= set(re.findall(r'\["([a-z]+)", /', script)) | {"sensor", "machine", "silent", "warning", "check", "live", "out", "trash"}
    assert used <= icons


def test_login_and_logout_go_through_sanad(fake):
    client = TestClient(main.app)
    body = {"username": "abdullah", "password": "wrong-password"}
    assert client.post("/login", json=body).status_code == 401
    answer = client.post("/login", json={**body, "password": "right-password"})
    assert answer.status_code == 200
    assert "httponly" in answer.headers["set-cookie"].lower() and "samesite=strict" in answer.headers["set-cookie"].lower()
    assert client.get("/me").json()["role"] == "engineer"
    client.post("/logout")
    assert client.get("/me").status_code == 401
    assert USERS_OUT == {"eng-session"}


def test_a_technician_can_watch_but_not_change(technician):
    assert technician.get("/machines/0").status_code == 200
    assert technician.post("/machines", json=COMPRESSOR).status_code == 403
    assert technician.post("/test/attack").status_code == 403


def test_an_ended_session_stops_working(engineer, monkeypatch):
    assert engineer.get("/me").status_code == 200
    USERS_OUT.add("eng-session")  # for example, the supervisor deactivated the account
    monkeypatch.setattr(login, "ASK_AGAIN", 0)
    assert engineer.get("/me").status_code == 401


def test_people_can_keep_watching_if_sanad_stops(engineer, fake, monkeypatch):
    assert engineer.get("/me").status_code == 200
    fake.running = False
    monkeypatch.setattr(login, "ASK_AGAIN", 0)
    assert engineer.get("/machines/0").status_code == 200
    monkeypatch.setattr(login, "WITHOUT_SANAD", 0)
    assert engineer.get("/machines/0").status_code == 503
    assert TestClient(main.app).post("/login", json={"username": "a", "password": "12345678"}).status_code == 503


# --- Machines that people add ---

COMPRESSOR = {"name": "Compressor 2", "location": "Hall A", "sensors": [
    {"name": "Speed", "unit": "rpm", "danger": "none"},
    {"name": "Air flow", "unit": "m³/min", "danger": "too_low"},
    {"name": "Pressure", "unit": "bar", "danger": "too_high"},
    {"name": "Current", "unit": "A", "danger": "too_high"},
    {"name": "Oil temperature", "unit": "°C", "danger": "too_high", "high_limit": 95},
]}


def send(client, key, readings):
    return client.post("/readings", json={"readings": readings}, headers={"X-Machine-Key": key})


@pytest.fixture
def compressor(engineer):
    """A machine that Thiqa has learned over HTTP, and that has been running for a while."""
    added = engineer.post("/machines", json=COMPRESSOR).json()
    device, machine = Compressor(1), TestClient(main.app)  # the machine has no login, only its key
    for _ in range(machines.LEARN_READINGS // 200):
        answer = send(machine, added["key"], [device.step() for _ in range(200)]).json()
    assert answer["status"] == "waiting"
    assert send(machine, added["key"], [device.step() for _ in range(100)]).json()["status"] == "ok"
    return added["id"], added["key"], device, machine


def test_a_new_machine_learns_and_then_finds_the_liar(compressor, engineer):
    id, key, device, machine = compressor
    device.change("low")
    assert send(machine, key, [device.step() for _ in range(60)]).json()["status"] == "sensor"
    state = engineer.get(f"/machines/{id}").json()
    assert state["verdict"]["sensor"] == "Oil temperature"
    assert "oil temperature" in state["words"][0]


def test_a_hot_machine_is_not_called_a_lie(compressor):
    id, key, device, machine = compressor
    device.change("hot")
    seen = {send(machine, key, [device.step()]).json()["status"] for _ in range(120)}
    assert seen & {"unsure", "machine"} and "sensor" not in seen


def test_a_machine_is_still_known_after_a_restart(compressor, engineer):
    id, key, device, machine = compressor
    main.added.clear()
    main.added.update(machines.load_machines())
    assert engineer.get(f"/machines/{id}").json()["status"] == "waiting"
    assert send(machine, key, [device.step()]).json()["status"] == "starting"


def test_silence_is_noticed(compressor, engineer):
    id, key, device, machine = compressor
    main.added[id].last_seen = time.monotonic() - machines.SILENT_AFTER - 1
    assert engineer.get(f"/machines/{id}").json()["status"] == "no_signal"
    assert send(machine, key, [device.step()]).json()["status"] == "starting"


def test_a_machine_that_is_off_is_not_called_a_lie(compressor):
    id, key, device, machine = compressor
    last = device.step()
    assert send(machine, key, [last] * 100).json()["status"] == "machine"
    assert main.added[id].verdict["sign"] == "still"


def test_only_the_right_key_can_send_readings(compressor, engineer):
    id, key, device, machine = compressor
    assert send(machine, "wrong", [device.step()]).status_code == 401
    new = engineer.post(f"/machines/{id}/key").json()["key"]
    assert send(machine, key, [device.step()]).status_code == 401
    assert send(machine, new, [device.step()]).status_code == 200


def test_the_key_is_not_stored(compressor):
    assert compressor[1].encode() not in machines.DB_FILE.read_bytes()


def test_wrong_readings_are_rejected(compressor):
    id, key, device, machine = compressor
    good = device.step()
    assert send(machine, key, [{**good, "Door": 1}]).status_code == 422
    assert send(machine, key, [{"Speed": 1}]).status_code == 422
    raw = '{"readings": [{"Speed": NaN, "Air flow": 1, "Pressure": 1, "Current": 1, "Oil temperature": 1}]}'
    assert machine.post("/readings", content=raw, headers={"X-Machine-Key": key, "Content-Type": "application/json"}).status_code == 422


# --- Tests that people start on their own machine ---

def test_a_test_finds_the_lie_and_leaves_the_machine_alone(compressor, engineer, monkeypatch):
    id, key, device, machine = compressor
    monkeypatch.setattr(sanad, "send", lambda *_: pytest.fail("a test must not reach Sanad"))
    body = {"sensor": "Oil temperature", "kind": "offset_low", "size": 25}
    assert engineer.post(f"/machines/{id}/test", json=body).status_code == 200
    for _ in range(60):
        assert send(machine, key, [device.step()]).json()["status"] == "ok"  # the real watch goes on
    state = engineer.get(f"/machines/{id}").json()
    last = state["history"][-1]
    assert (state["status"], state["verdict"]["sensor"]) == ("sensor", "Oil temperature")
    assert last["true"]["Oil temperature"] - last["reported"]["Oil temperature"] == pytest.approx(25)
    assert state["title"].startswith("Test:") and "nothing is sent" in state["sanad"]
    engineer.delete(f"/machines/{id}/test")
    state = engineer.get(f"/machines/{id}").json()
    assert (state["status"], state["test"]) == ("ok", None)


@pytest.mark.parametrize("kind", ["stuck", "replay", "noisy", "drift"])
def test_each_kind_of_test_is_found(compressor, engineer, kind):
    id, key, device, machine = compressor
    engineer.post(f"/machines/{id}/test", json={"sensor": "Oil temperature", "kind": kind, "size": 25})
    send(machine, key, [device.step() for _ in range(100)])
    state = engineer.get(f"/machines/{id}").json()
    assert (state["status"], state["verdict"]["sensor"]) == ("sensor", "Oil temperature")


def test_a_real_problem_ends_the_test(compressor, engineer):
    id, key, device, machine = compressor
    engineer.post(f"/machines/{id}/test", json={"sensor": "Speed", "kind": "stuck"})
    device.change("low")
    send(machine, key, [device.step() for _ in range(60)])
    state = engineer.get(f"/machines/{id}").json()
    assert state["test"] is None and state["verdict"]["sensor"] == "Oil temperature"
    answer = engineer.post(f"/machines/{id}/test", json={"sensor": "Speed", "kind": "stuck"})
    assert answer.status_code == 409 and "Fix it first" in answer.json()["detail"]
    main.added[id].last_seen = time.monotonic() - machines.SILENT_AFTER - 1
    assert "stopped sending" in engineer.get(f"/machines/{id}").json()["cannot_test"]


def test_a_forgotten_test_ends(compressor, engineer):
    id, key, device, machine = compressor
    engineer.post(f"/machines/{id}/test", json={"sensor": "Speed", "kind": "stuck"})
    for _ in range(3):
        send(machine, key, [device.step() for _ in range(100)])
    assert main.added[id].practice is None


def test_who_and_what_can_be_tested(compressor, technician, engineer):
    path = f"/machines/{compressor[0]}/test"
    assert technician.post(path, json={"sensor": "Speed", "kind": "stuck"}).status_code == 403
    assert engineer.post(path, json={"sensor": "Door", "kind": "stuck"}).status_code == 422
    assert engineer.post("/machines/0/test", json={"sensor": "Speed", "kind": "stuck"}).status_code == 404


def test_learn_again_and_remove(compressor, engineer):
    id, key, device, machine = compressor
    engineer.post(f"/machines/{id}/learn-again")
    assert engineer.get(f"/machines/{id}").json()["status"] == "learning"
    engineer.delete(f"/machines/{id}")
    assert engineer.get(f"/machines/{id}").status_code == 404
    assert send(machine, key, [device.step()]).status_code == 401
    assert machines.load_machines() == {}


@pytest.mark.parametrize("change", [
    {"sensors": COMPRESSOR["sensors"][:2]},
    {"sensors": COMPRESSOR["sensors"][:2] + [{"name": "speed", "danger": "none"}]},
    {"name": " "},
])
def test_wrong_machines_are_rejected(engineer, change):
    assert engineer.post("/machines", json={**COMPRESSOR, **change}).status_code == 422


def test_two_machines_cannot_have_the_same_name(engineer):
    assert engineer.post("/machines", json=COMPRESSOR).status_code == 200
    assert engineer.post("/machines", json={**COMPRESSOR, "name": "COMPRESSOR 2"}).status_code == 409
    assert engineer.post("/machines", json={**COMPRESSOR, "name": "pump 9", "location": "hall c"}).status_code == 409


# --- Learning from a file ---

def csv_of(device, count, separator=","):
    rows = [device.step() for _ in range(count)]
    return "\n".join([separator.join(rows[0])] + [separator.join(map(str, row.values())) for row in rows])


@pytest.mark.parametrize("separator", [",", ";"])
def test_learning_from_a_file(engineer, separator):
    id = engineer.post("/machines", json=COMPRESSOR).json()["id"]
    text = "\ufeff" + csv_of(Compressor(2), 1200, separator)  # Excel puts this mark at the start
    assert engineer.post(f"/machines/{id}/normal-readings", content=text.encode()).json() == {"learned_from": 1200}
    assert engineer.get(f"/machines/{id}").json()["status"] == "waiting"


def test_a_wrong_file_says_what_is_wrong(engineer):
    id = engineer.post("/machines", json=COMPRESSOR).json()["id"]

    def answer(text):
        response = engineer.post(f"/machines/{id}/normal-readings", content=text.encode())
        assert response.status_code == 422
        return response.json()["detail"]
    good = csv_of(Compressor(2), 700)
    assert "Missing: Speed" in answer(good.replace("Speed", "Velocity", 1))
    assert "Line 702" in answer(good + "\n1,2,x,4,5")
    assert "At least" in answer(csv_of(Compressor(2), 50))
    lines = good.split("\n")
    stuck = "\n".join(lines[:1] + ["5," + line.split(",", 1)[1] for line in lines[1:]])
    assert "Speed never changed" in answer(stuck)


def test_whole_numbers_are_not_called_stuck():
    """A sensor that sends whole numbers often repeats itself, and that is normal for it."""
    def rows(device, count):
        return [{**row, "Pressure": round(row["Pressure"])} for row in (device.step() for _ in range(count))]
    names = [sensor["name"] for sensor in COMPRESSOR["sensors"]]
    danger = {sensor["name"]: sensor["danger"] for sensor in COMPRESSOR["sensors"]}
    device = Compressor(4)
    detector = Detector(names, danger, learn(names, [list(row.values()) for row in rows(device, 1200)]))
    signs = {detector.add(row)["sign"] for row in rows(device, 600)}
    assert not signs & {"stuck", "repeating", "noisy"}


# --- Reports to Sanad ---

def make_it_doubt(seed=5):
    demo = PumpDemo(seed)
    demo.pump.break_sensor("temperature", "stuck")
    for _ in range(40):
        demo.step()
    return demo


def test_each_problem_is_reported_once(monkeypatch):
    sent = []
    monkeypatch.setattr(sanad, "send", lambda *report: sent.append(report) or (True, "ok"))
    demo = make_it_doubt()
    for _ in range(3):
        asyncio.run(demo.report())
    (machine, location, about, priority, words), = sent
    assert (machine, location, about, priority) == ("Pump 9", "Hall C", "Temperature", "high")
    assert "by hand" in words[2]


def test_a_report_is_sent_again_if_sanad_was_off(monkeypatch):
    answers = [(False, "off"), (True, "opened")]
    monkeypatch.setattr(sanad, "send", lambda *report: answers.pop(0))
    demo = make_it_doubt()
    asyncio.run(demo.report())
    asyncio.run(demo.report())  # too soon to try again
    assert demo.sanad == "off"
    demo.try_at = 0
    asyncio.run(demo.report())
    assert demo.sanad == "opened"


def test_a_healthy_pump_is_not_reported(monkeypatch):
    monkeypatch.setattr(sanad, "send", lambda *_: pytest.fail("nothing to report"))
    asyncio.run(PumpDemo(5).report())


def test_thiqa_keeps_working_without_sanad(monkeypatch, tmp_path):
    demo = make_it_doubt()
    report = demo.name, demo.location, "Temperature", "high", demo.words
    monkeypatch.setattr(sanad, "KEY_FILE", tmp_path / "missing.txt")
    assert "key was not found" in sanad.send(*report)[1]

    def refuse(*_, **__):
        raise httpx.ConnectError("refused")
    key = tmp_path / "key.txt"
    key.write_text("k")
    monkeypatch.setattr(sanad, "KEY_FILE", key)
    monkeypatch.setattr(httpx, "post", refuse)
    delivered, line = sanad.send(*report)
    assert not delivered and "not running" in line


# --- Alarm limits ---

@pytest.fixture
def sent(monkeypatch):
    sent = []

    def send(machine, location, about, priority, words):
        sent.append((about, priority, words))
        return True, "ok"
    monkeypatch.setattr(sanad, "send", send)
    return sent


def limit(client, id, **high):
    limits = {sensor["name"]: {"high": high.get(sensor["name"])} for sensor in COMPRESSOR["sensors"]}
    return client.put(f"/machines/{id}/limits", json=limits)


def test_three_readings_over_the_limit_open_one_urgent_order(compressor, engineer, sent):
    id, key, device, machine = compressor
    assert limit(engineer, id, Speed=1).status_code == 200  # every reading is over this one
    send(machine, key, [device.step() for _ in range(2)])
    assert sent == []
    assert send(machine, key, [device.step()]).json()["status"] == "alarm"
    send(machine, key, [device.step() for _ in range(30)])
    (about, priority, words), = sent
    assert (about, priority) == ("Speed warning", "urgent")
    assert "The other sensors agree with it" in words[1]


def test_one_reading_over_the_limit_is_ignored(sent):
    machine = machines.Machine(1, "M", "", [{"name": "Heat", "unit": "°C", "danger": "too_high", "low_limit": None,
                                            "high_limit": 80, "digits": 0}])
    for value in (90, 60, 90, 90, 60):
        machine.check_limits({"Heat": value})
    asyncio.run(machine.report())
    assert machine.alarms() == [] and sent == []


def test_alarms_work_while_thiqa_is_learning(engineer, sent):
    answer = engineer.post("/machines", json=COMPRESSOR).json()
    limit(engineer, answer["id"], Speed=1)
    send(TestClient(main.app), answer["key"], [Compressor(1).step() for _ in range(5)])
    state = engineer.get(f"/machines/{answer['id']}").json()
    assert (state["status"], state["learning"], [about for about, *_ in sent]) == ("alarm", True, ["Speed warning"])


def test_a_warning_that_gets_worse_stays_one_order(sent):
    """The motor slowly overheats: first it is unusual, then it is over its limit."""
    demo = PumpDemo(5)
    demo.pump.machine_fault, demo.pump.speed_target, demo.pump.valve = "blocked_cooling", 1.0, 1.0
    for _ in range(200):
        demo.step()
        asyncio.run(demo.report())
    heat = [(about, priority) for about, priority, _ in sent if about != "machine"]
    assert heat == [("Temperature warning", "high"), ("Temperature warning", "urgent")]


def test_a_known_liar_does_not_raise_the_alarm(sent):
    demo = PumpDemo(5)
    demo.pump.break_sensor("temperature", "stuck")
    for _ in range(40):
        demo.step()
    demo.sensors = [{**sensor, "high_limit": 1 if sensor["name"] == "Temperature" else None} for sensor in demo.sensors]
    for _ in range(40):
        demo.step()
        asyncio.run(demo.report())
    assert [about for about, *_ in sent] == ["Temperature"]


def test_an_alarm_is_sent_again_if_sanad_was_off(compressor, engineer, monkeypatch):
    id, key, device, machine = compressor
    answers = [(False, "off"), (True, "opened")]
    monkeypatch.setattr(sanad, "send", lambda *_: answers.pop(0))
    limit(engineer, id, Speed=1)
    send(machine, key, [device.step() for _ in range(3)])
    main.added[id].try_at = 0
    send(machine, key, [device.step()])
    assert engineer.get(f"/machines/{id}").json()["sanad"] == "opened"


def test_limits_are_kept_and_checked(compressor, engineer, technician):
    id = compressor[0]
    assert limit(engineer, id, Pressure=12).status_code == 200
    assert next(s for s in machines.load_machines()[id].sensors if s["name"] == "Pressure")["high_limit"] == 12
    assert limit(technician, id).status_code == 403
    assert engineer.put(f"/machines/{id}/limits", json={"Speed": {"high": 1}}).status_code == 422
    both = {sensor["name"]: {"low": 5, "high": 4} for sensor in COMPRESSOR["sensors"]}
    assert engineer.put(f"/machines/{id}/limits", json=both).status_code == 422


# --- The line of agreement on the page ---

def test_only_the_lying_sensor_leaves_the_line():
    demo = PumpDemo(5)
    demo.pump.break_sensor("temperature", "offset_low")
    for _ in range(60):
        demo.step()
    distance = demo.verdict["distance"]
    assert demo.verdict["sensor"] == "Temperature" and distance["Temperature"] < -1
    assert all(abs(far) < 1 for name, far in distance.items() if name != "Temperature")
