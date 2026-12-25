"""Turn a verdict into words. The page and the reports to Sanad use the same ones."""
from plant import SENSORS

DIGITS = {"speed": 0, "flow": 1, "pressure": 2, "current": 1, "temperature": 1, "vibration": 2}
SIGNS = {
    "stuck": "It gives exactly the same value every second. A real reading always trembles a little.",
    "repeating": "It repeats its own old readings exactly. Real readings never do that, so someone may be replaying them.",
    "noisy": "It jumps far more than it should from one second to the next.",
    "too_low": "The other five agree with each other, and not with it.",
    "too_high": "The other five agree with each other, and not with it.",
}
CHECKS = {
    "temperature": "The cooling may be blocked, or the sensor may be wrong.",
    "vibration": "A bearing may be worn, or the sensor may be wrong.",
    "current": "The motor may be overloaded, or the sensor may be wrong.",
    "pressure": "Something may be blocked, or the sensor may be wrong.",
    "flow": "Something may be blocked, or the sensor may be wrong.",
}


def show(name, value):
    return f"{value:.{DIGITS[name]}f} {SENSORS[name][0]}"


def explain(verdict, reported):
    """Returns (title, why, what to do)."""
    state, name = verdict["state"], verdict["sensor"]
    if state == "ok":
        return "The sensors agree", "Each reading fits what the other five say.", ""
    if state == "machine":
        return ("Check the machine", "Several readings changed together, and no single sensor explains it. "
                "The sensors are probably telling the truth.", "")
    says = f"It says {show(name, reported[name])}, and the others expect about {show(name, verdict['expected'][name])}."
    if state == "unsure":
        return f"Check the machine: {name} is unusual", f"{says} {CHECKS[name]}", "Look at the machine first."
    # The expected value assumes a healthy machine, so it must not be used in place of the sensor
    return (f"Do not trust the {name} sensor", f"{says} {SIGNS[verdict['sign']]}",
            f"Measure the {name} by hand. The real value may be different from both.")
