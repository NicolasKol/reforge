"""Scenario definitions (plain data; the runner executes them)."""
from __future__ import annotations


def basic(seed: int = 12345, name: str = "basic") -> dict:
    """Lockstep: every action happens while the game is paused, time passes in whole days."""
    S = lambda **k: dict(k, snap=True)
    return {"name": name, "seed": seed, "map": [8, 8], "watch": {"interval_ms": 100},
            "steps": [
                {"do": "advance", "days": 3},
                {"do": "save", "name": "s0"},
                S(do="rcon", cmd="setting station_spread 20", expect_cmd=True, label="set_station_spread"),
                {"do": "save", "name": "s1"},
                {"do": "advance", "days": 2},
                S(do="gs", op="sign", x=100, y=100, text="mark A", label="sign"),
                {"do": "advance", "days": 2},
                S(do="gs", op="found_town", x=60, y=60, size=1, city=0, layout=0, label="found_town"),
                {"do": "advance", "days": 2},
                S(do="gs", op="town_growth", town=0, days=5, label="town_growth"),
                {"do": "advance", "days": 5},
                {"do": "save", "name": "s_end"},
            ]}


TOWN_SPOTS = [(60, 60), (200, 40), (40, 200), (220, 220), (128, 20), (20, 128), (150, 150)]


def action_steps(rep: int, kind: str, live: bool = False) -> list:
    """One instance of an action type; every instance asks for a different value."""
    if kind == "set_spread":
        return [dict(do="rcon", cmd=f"setting station_spread {13 + rep}", expect_cmd=True)]
    if kind == "set_growth":
        return [dict(do="rcon", cmd=f"setting town_growth_rate {[3, 1, 4, 0, 2, 3, 1][rep]}", expect_cmd=True)]
    if kind == "sign":
        return [dict(do="gs", op="sign", x=20 + 12 * rep, y=30, text=f"S{rep}")]
    if kind == "found_town":
        x, y = TOWN_SPOTS[rep % len(TOWN_SPOTS)]
        return [dict(do="gs", op="found_town", x=x, y=y, size=1, city=0, layout=0)]
    if kind == "town_growth":
        return [dict(do="gs", op="town_growth", town=rep, days=5 + rep)]
    if kind == "town_text":
        return [dict(do="gs", op="town_text", town=rep, text=f"T{rep} lab text")]
    if kind == "noop":            # control: a marked moment, nothing sent
        return [dict(do="mark")]
    if kind == "noop_gs":         # placebo through the game-script channel: a message with no game effect
        return [dict(do="gs", op="noop")]
    if kind == "noop_rcon":       # placebo through the console channel: a read-only command
        return [dict(do="rcon", cmd="getdate")]
    raise ValueError(kind)


KINDS = ["set_spread", "noop_rcon", "sign", "found_town", "noop", "set_growth", "noop_gs", "town_growth", "town_text"]
CONTROL_KINDS = ("noop", "noop_gs", "noop_rcon")


def lockstep_main(seed: int = 12345, name: str = "lockstep_main", reps: int = 5, kinds=None) -> dict:
    """Field-ideal: every action happens while the game is paused, bracketed by snapshots and
    saves; one game day passes between actions. `noop` instances are control marks."""
    kinds = kinds or KINDS
    steps = [{"do": "advance", "days": 2}]
    for r in range(reps):
        for k in kinds:
            st = action_steps(r, k)[0]
            st.update(snap=True, label=f"{k}#{r}", kind=k, rep=r)
            steps += [{"do": "save", "name": f"{k}_{r}_pre"}, st, {"do": "save", "name": f"{k}_{r}_post"},
                      {"do": "advance", "days": 1}]
    return {"name": name, "seed": seed, "map": [8, 8], "watch": {"interval_ms": 100}, "steps": steps}


def live_main(seed: int = 12345, name: str = "live_main", reps: int = 5, gap_s: float = 4.0,
              interval_ms: float = 100, kinds=None, saves: bool = True) -> dict:
    """Field-like: the game keeps running; actions at wall-clock times, each bracketed by marks
    (and by saves, like the field's save-act-save), with `noop` control marks in between."""
    kinds = kinds or KINDS
    steps = [{"do": "unpause"}, {"do": "sleep", "s": 3}]
    for r in range(reps):
        for k in kinds:
            st = action_steps(r, k, live=True)[0]
            st.update(label=f"{k}#{r}", kind=k, rep=r, snap=True)   # snapshots: for grading only
            if saves:
                steps.append({"do": "save", "name": f"{k}_{r}_pre"})
            steps += [{"do": "mark", "label": f"F9 {k}#{r} before"}, st, {"do": "mark", "label": f"F9 {k}#{r} after"}]
            if saves:
                steps.append({"do": "save", "name": f"{k}_{r}_post"})
            steps.append({"do": "sleep", "s": gap_s})
    return {"name": name, "seed": seed, "map": [8, 8], "watch": {"interval_ms": interval_ms}, "steps": steps}


def intervention(seed: int = 12345, name: str = "intervention", mode: str = "control", rva: int | None = None,
                 value: int = 0, size: int = 1, days: int = 90, reps: int = 0, setting: str = "town_growth_rate") -> dict:
    """Lockstep. mode: control (nothing), poke (write `value` into the cell at `rva`), setting
    (the console's own route to the same setting, as a reference). Census before and after."""
    steps = [{"do": "advance", "days": 2}, {"do": "gs", "op": "census", "label": "census_before"},
             {"do": "save", "name": "before"}]
    if mode == "poke":
        steps.append({"do": "poke", "rva": rva, "bytes": list(int(value).to_bytes(size, "little")), "label": "poke"})
    elif mode == "setting":
        steps.append({"do": "rcon", "cmd": f"setting {setting} {value}", "expect_cmd": True, "label": "setting"})
    for d in range(30, days + 1, 30):
        steps += [{"do": "advance", "days": 30}, {"do": "gs", "op": "census", "label": f"census_day{d}"}]
    steps.append({"do": "save", "name": "after"})
    return {"name": f"{name}_{mode}", "seed": seed, "map": [8, 8], "watch": {"interval_ms": 500}, "steps": steps}
