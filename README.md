<img src="logo.svg" alt="Thiqa logo" width="160">

# Thiqa (ثقة): Sensor Lie Detector

*Thiqa* is Arabic for someone whose word can be trusted. One dot in the logo is red: the one that lies.

If a sensor breaks, or someone replays its old readings to hide a problem, an ordinary alarm sees nothing wrong. Thiqa compares each sensor of a machine with the others, and names the one that does not fit.

![An attack that the ordinary alarm misses and Thiqa finds](pictures/attack.png)

In this test, the temperature sensor repeats old readings while the motor overheats. It says 33.4 °C, the motor is really at 126.8 °C, and the control room sees nothing wrong. Thiqa notices that the other sensors do not fit, names the sensor, and opens an order in Sanad.

It comes with a simulated pump to test on. You can add your own machines: Thiqa learns how each one runs, and then watches it. It has only been tried on simulated machines so far.

The pages also fit a screen as small as a phone. This is the same attack:

![The attack at the size of a phone](pictures/phone.png)

## Requirements

- Notice a sensor that is faulty or falsified, and say which one.
- Raise the ordinary alarm too: if a reading stays past its limit for three readings in a row, open an urgent order. One high reading alone is ignored.
- Tell a broken sensor from a broken machine.
- Never call a reading a lie if it warns of danger. The answer is then "check the machine first".
- Say why in plain words, and what to do next.
- Watch more than one machine, and learn a new one from its own readings.
- Use the same accounts as Sanad. Technicians watch, and engineers and supervisors also change things.
- Send each problem once to [Sanad](https://github.com/Ali-Alsuhaibani/sanad), the maintenance system. If Sanad is off, keep watching and send it later.

## How it works

1. For each machine, a model learns from normal running what each sensor should say when the others are known. It is a regression with squares and products of the readings, written in NumPy.
2. Every second, each reading is compared with what the others expect. Each sensor has its own limit, taken from the errors in normal running.
3. If they disagree for five readings, Thiqa leaves out one sensor at a time. If the rest agree once a certain one is out, that is the wrong one.
4. If they disagree whoever is left out, the machine itself probably has a problem.
5. Some signs need no other sensor: the same value every second, an exact repeat of old readings, or large jumps.
6. The alarm limits work beside all this, also while Thiqa is learning. A sensor that is known to lie does not raise the alarm. If a warning gets worse and passes its limit, Sanad keeps one order and makes it urgent.

This is step 4. The bearing of the pump is worn, so the vibration and the temperature rise, and the current changes. No single sensor explains that, so Thiqa blames none of them:

![A machine fault, where Thiqa says to check the machine](pictures/machine-fault.png)

```mermaid
flowchart LR
    P[Simulated pump] -->|six readings a second| D[A detector for each machine]
    M[Your machines] -->|HTTP, each with its own key| D
    D --> V[Verdict in words]
    V --> W[Web page]
    V -->|once for each problem| S[Sanad]
    W <-->|accounts and login| S
```

| File | Purpose |
|---|---|
| `detector.py` | Learns normal running and finds the wrong sensor |
| `machines.py` | The machines: learning, watching, storing and reporting |
| `practice.py` | Tests on your own machines, without touching them |
| `login.py` | Logs people in with their Sanad account |
| `main.py` | The API |
| `index.html`, `login.html` | The pages |
| `static/` | Their style, script, drawings and fonts |
| `pictures/` | The pictures on this page |
| `messages.py` | Turns a verdict into words |
| `sanad.py` | Sends reports to Sanad |
| `plant.py` | The simulated pump, and the ways it and its sensors can break |
| `example_machine.py` | A simulated compressor that connects from outside, as a real machine would |
| `evaluate.py` | Measures how often the detector is right |
| `model.npz` | The trained model of the pump. It is made again if you delete it |
| `test_thiqa.py` | Tests |

## Adding a machine

![The page for adding a machine and its sensors](pictures/add-machine.png)

1. Press **Add a machine**, and name 3 to 12 sensors that depend on each other. For each one, say which side is dangerous, and its alarm limits if it has any. An engineer can change the limits later.
2. Copy the key. Only a hash of it is stored, so it is shown once.
3. The machine sends all its sensors together, once a second, to `POST /readings` with the header `X-Machine-Key`. The page shows an example.
4. Thiqa learns from the first 1200 readings, about 20 minutes. If you already have old readings, send them as a CSV file instead.

The machine must be healthy, and run at all its usual speeds and loads, while Thiqa learns. After that, Thiqa watches it:

![A machine that was added, with sensors that agree](pictures/healthy.png)

The **Settings** page shows how large an error Thiqa can notice in each sensor, the alarm limits, and how to send the readings:

![The settings of a machine](pictures/settings.png)

### Testing Thiqa on your machine

Choose the machine, open **Tests**, choose a sensor and a problem, and see if Thiqa finds the lie. The test changes the readings inside Thiqa only:

- The machine is not touched, and nothing is sent to Sanad.
- A second detector gets the changed readings. The real one goes on with the real readings, and if it finds a problem, the test ends.
- A test that someone forgets ends after 300 readings.

![A test on a machine that was added](pictures/tests.png)

To try it without a real machine, press **Use the example**, then run `python example_machine.py` and paste the key.

## Results

From `python evaluate.py`, on runs of the simulated pump that were not used for training:

| Problem | Noticed | Result |
|---|---|---|
| One faulty sensor | 180 of 180 | The right sensor was named in all 180 |
| Machine fault, honest sensors | 59 of 60 | No honest sensor was called a liar |
| Machine and sensor faults together | 108 of 108 | An honest sensor was called a liar in 2 |
| Healthy pump, 3 minutes | 100 runs | No false alarms |

In 30 of the 180, the sensor was named but not called a liar, because its reading could have been a real warning.

And on the example compressor, learned ten times from 1200 readings each:

| Problem | Result |
|---|---|
| Oil temperature too low, stuck or replayed | The right sensor was named in 30 of 30 |
| Blocked cooler, honest sensors | Noticed in 10 of 10, and no sensor was called a liar |
| Healthy, 150 minutes | 2 false alarms |

## Run (Windows)

Start [Sanad](https://github.com/Ali-Alsuhaibani/sanad) first, on port 8000, because Thiqa uses its accounts. Then:

```
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --port 8001
```

Open http://127.0.0.1:8001 and log in with your Sanad account. If you are already logged in to Sanad, you are logged in here too. Open **Tests** and press **Hide an overheating motor**.

![The tests of the simulated pump](pictures/tests-pump.png)

To send reports, Thiqa reads Sanad's `sensor_key.txt` from the `maintenance` folder in your user folder. If yours is somewhere else, set its path first:

```
set SANAD_KEY_FILE=C:\path\to\sensor_key.txt
```

## Tests

```
pytest -v
```

## Limitations

- It has only been tried on simulated machines, so these results say nothing about a real one.
- The value the others expect assumes a healthy machine. It shows that a sensor is wrong, but it does not replace the sensor.
- If a machine is not healthy while Thiqa learns, Thiqa takes the fault as normal.
- If sensors do not depend on each other, only clear signs are noticed, such as a stuck sensor.
- On the pump, a temperature that is wrong by less than about 8 °C can pass unnoticed.
- The alarm limits are examples. Real ones come from the manual of each machine.
- It is made for one wrong sensor at a time. Several sensors falsified to agree with each other could fool it.
- Both apps must run at the same address, such as 127.0.0.1, to share a login. On a network, they need HTTPS.

## Credits

The font is [IBM Plex Sans](https://github.com/IBM/plex) (SIL Open Font License), and most icons are from [Lucide](https://lucide.dev) (ISC License). Both licenses are in the `static` folder.
