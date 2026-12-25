"""Send what Thiqa finds to Sanad, the maintenance system, if it is running."""
import os
from pathlib import Path

import httpx

URL = os.environ.get("SANAD_URL", "http://127.0.0.1:8000")
KEY_FILE = Path(os.environ.get("SANAD_KEY_FILE", Path.home() / "maintenance" / "sensor_key.txt"))
MACHINE = {"machine": "Pump 9", "location": "Hall C"}


def send(verdict, words):
    """Returns a short line for the page."""
    title, why, todo = words
    try:
        response = httpx.post(URL + "/thiqa-reports", timeout=5, headers={
            "X-Sensor-Key": KEY_FILE.read_text().strip()}, json={
            **MACHINE,
            "subject": verdict["sensor"] or "machine",
            "description": f"{title}. {why} {todo}".strip(),
            "priority": "urgent" if verdict["sign"] == "repeating" else "high",
        })
        response.raise_for_status()
    except FileNotFoundError:
        return "Not sent to Sanad: its sensor key was not found."
    except httpx.TransportError:
        return "Not sent to Sanad: it is not running."
    except httpx.HTTPStatusError as error:
        return f"Not sent to Sanad: it answered {error.response.status_code}."
    answer = response.json()
    return f"Sanad opened order #{answer['fault']}." if answer["new"] else f"Already open in Sanad as order #{answer['fault']}."
