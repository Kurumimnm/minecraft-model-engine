import json
from pathlib import Path

import pytest

from model_factory import performance
from model_factory.errors import ValidationError

RES = Path(__file__).resolve().parents[3] / "src/testmod/resources"


def test_shipped_files_are_valid():
    files = [*RES.rglob("*.vfx.json"), *RES.rglob("*.timeline.json")]
    assert len(files) >= 10
    for f in files:
        performance.validate(f)


# the same broken files as in EffectTest and TimelineTest, so both sides refuse the same
@pytest.mark.parametrize("layer", [
    {"type": "laser", "duration": 1}, {"type": "beam"}, {"type": "beam", "duration": -1},
    {"type": "beam", "duration": 1, "widht": 2}, {"type": "beam", "duration": 1, "direction": [0, 0, 0]},
    {"type": "beam", "duration": 1, "color": "red"}, {"type": "beam", "duration": 1, "width": [[0, 1], [0, 2]]},
    {"type": "beam", "duration": 1, "width": [[0, 1], [2, 2]]}, {"type": "beam", "duration": 1, "blend": "multiply"},
    {"type": "emitter", "duration": 1}, {"type": "emitter", "duration": 60, "rate": 1000, "life": 10},
    {"type": "emitter", "duration": 1, "rate": 10, "life": [2, 1]},
    {"type": "decal", "duration": 1, "texture": "no path"}])
def test_broken_effect(tmp_path, layer):
    p = tmp_path / "x.vfx.json"
    p.write_text(json.dumps({"schemaVersion": 1, "layers": [layer]}))
    with pytest.raises(ValidationError):
        performance.validate(p)


START, END = {"tick": 1, "type": "damage_window_start"}, {"tick": 2, "type": "damage_window_end"}


@pytest.mark.parametrize("events", [
    [START], [END], [START, {**START, "tick": 2}], [{"tick": 181, "type": "marker", "name": "m"}],
    [{"tick": 1.5, "type": "marker", "name": "m"}], [{"tick": 1, "type": "marker"}], [{"tick": 1, "type": "explode"}],
    [{"tick": 1, "type": "vfx", "effect": "Not An Id"}], [{"tick": 1, "type": "vfx", "effect": "a:b", "place": "self"}],
    [{"tick": 1, "type": "vfx", "effect": "a:b", "damage": 5}]])
def test_broken_timeline(tmp_path, events):
    p = tmp_path / "x.timeline.json"
    p.write_text(json.dumps({"schemaVersion": 1, "durationTicks": 180, "events": events}))
    with pytest.raises(ValidationError):
        performance.validate(p)
