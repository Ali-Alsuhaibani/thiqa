<img src="logo.svg" alt="Thiqa logo" width="160">

# Thiqa (ثقة): Sensor Lie Detector

*Thiqa* is Arabic for someone whose word can be trusted. One dot in the logo is red: the one that lies.

A pump has six sensors. If one of them breaks, or someone replays old readings to hide a problem, an ordinary alarm sees nothing wrong. Thiqa compares each sensor with the other five and names the one that does not fit.

![An attack that the ordinary alarm misses and Thiqa finds](screenshot.png)

Everything here is a simulation. This was built with AI assistance.

## Requirements

- Notice a sensor that is faulty or falsified, and say which one.
- Tell a broken sensor from a broken machine.
- Never call a reading a lie if it warns of danger. The answer is then "check the machine first".
- Say why in plain words, and what to do next.
- Send each problem once to [Sanad](https://github.com/Ali-Alsuhaibani/sanad), the maintenance system. If Sanad is off, keep working.

## How it works

1. A model learns from normal running what each sensor should say when the others are known. It is a regression with squares and products of the readings, written in NumPy.
2. Every second, each reading is compared with what the others expect. Each sensor has its own limit, taken from the errors in normal running.
3. If they disagree for five seconds, Thiqa leaves out one sensor at a time. If the rest agree once a certain one is out, that is the wrong one.
4. If they disagree whoever is left out, the machine itself probably has a problem.
5. Some signs need no other sensor: the same value every second, an exact repeat of old readings, or large jumps.

```mermaid
flowchart LR
    P[Simulated pump] -->|six readings a second| D[Detector]
    D --> V[Verdict in words]
    V --> W[Web page]
    V -->|once for each problem| S[Sanad]
```

| File | Purpose |
|---|---|
| `plant.py` | The simulated pump, and the ways it and its sensors can break |
| `detector.py` | Learns normal running and finds the wrong sensor |
| `messages.py` | Turns a verdict into words |
| `sanad.py` | Sends reports to Sanad |
| `main.py`, `index.html` | The live demo |
| `evaluate.py` | Measures how often the detector is right |
| `model.npz` | The trained model. It is made again if you delete it |
| `test_thiqa.py` | Tests |

## Results

From `python evaluate.py`, on simulated runs that were not used for training:

| Problem | Noticed | Result |
|---|---|---|
| One faulty sensor | 180 of 180 | The right sensor was named in all 180 |
| Machine fault, honest sensors | 59 of 60 | No honest sensor was called a liar |
| Machine and sensor faults together | 108 of 108 | An honest sensor was called a liar in 2 |
| Healthy pump, 3 minutes | 100 runs | No false alarms |

In 30 of the 180, the sensor was named but not called a liar, because its reading could have been a real warning.

## Run (Windows)

```
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --port 8001
```

Open http://127.0.0.1:8001 and press **Hide an overheating motor**.

To send reports to Sanad, run it on port 8000. Thiqa reads Sanad's `sensor_key.txt` from the `maintenance` folder in your user folder. If yours is somewhere else, set its path first:

```
set SANAD_KEY_FILE=C:\path\to\sensor_key.txt
```

## Tests

```
pytest -v
```

## Limitations

- The model was trained and tested on the same simulated pump, so these results say nothing about a real one. A real machine needs its own recorded data.
- The value the others expect assumes a healthy machine. It shows that a sensor is wrong, but it does not replace the sensor.
- A temperature that is wrong by less than about 8 °C can pass unnoticed.
- It is made for one wrong sensor at a time. Several sensors falsified to agree with each other could fool it.
- The demo has no login, so it should only run on your own computer.
