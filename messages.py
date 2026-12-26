"""Turn a verdict into words. The page and the reports to Sanad use the same ones."""
SIGNS = {
    "stuck": "It gives exactly the same value again and again. A real reading always trembles a little.",
    "repeating": "It repeats its own old readings exactly. Real readings never do that, so someone may be replaying them.",
    "noisy": "It jumps far more than it should from one reading to the next.",
    "too_low": "The others agree with each other, and not with it.",
    "too_high": "The others agree with each other, and not with it.",
}
MACHINE = {
    None: "Several readings changed together, and no single sensor explains it. The sensors are probably telling the truth.",
    "new": "Several readings are outside what Thiqa learned. It may be a fault, or a way of running it has not seen. "
           "If the machine is healthy, let Thiqa learn it again.",
    "still": "Most readings stopped changing together. The machine may be off, or the connection may be sending old readings.",
}


def in_a_sentence(name):
    """Temperature becomes temperature, but CO2 stays as it is."""
    return name[0].lower() + name[1:] if name[1:].islower() else name


def show(sensor, value):
    return f"{value:.{sensor['digits']}f} {sensor['unit']}".strip()


def explain_alarm(sensor, values, verdict):
    """A reading that stays over its limit. `verdict` is None while Thiqa is learning."""
    name = sensor["name"]
    high = sensor["high_limit"] is not None and values[-1] > sensor["high_limit"]
    limit = show(sensor, sensor["high_limit"] if high else sensor["low_limit"])
    numbers = ", ".join(f"{value:.{sensor['digits']}f}" for value in values)
    why = f"It stayed {'over' if high else 'under'} {limit}. Last {len(values)} readings: {numbers} {sensor['unit']}".strip() + "."
    if verdict and verdict["state"] == "ok":
        why += " The other sensors agree with it, so this is not a lie."
    elif verdict and verdict["state"] != "starting":
        why += " The others do not agree with it, but a warning is never treated as a lie."
    return f"{name} is {'over' if high else 'under'} its limit", why, "Look at the machine now."


def explain(verdict, reported, sensors):
    """Returns (title, why, what to do)."""
    state = verdict["state"]
    if state == "ok":
        return "The sensors agree", "Each reading fits what the others say.", ""
    if state == "starting":
        return "Starting", "Thiqa is looking at the first readings before it judges.", ""
    if state == "machine":
        return "Check the machine", MACHINE[verdict["sign"]], ""
    sensor = next(s for s in sensors if s["name"] == verdict["sensor"])
    name = in_a_sentence(sensor["name"])
    says = (f"It says {show(sensor, reported[sensor['name']])}, "
            f"and the others expect about {show(sensor, verdict['expected'][sensor['name']])}.")
    if state == "unsure":
        cause = sensor.get("cause", "The machine may have a problem")
        return f"Check the machine: {name} is unusual", f"{says} {cause}, or the sensor may be wrong.", "Look at the machine first."
    # The expected value assumes a healthy machine, so it must not be used in place of the sensor
    return (f"Do not trust the {name} sensor", f"{says} {SIGNS[verdict['sign']]}",
            f"Measure the {name} by hand. The real value may be different from both.")
