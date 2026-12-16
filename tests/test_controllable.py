"""Elements marked "controllable": false (e.g. SOLEIL II's permanent magnets) get
no device and no power converter: the data queries leave them out"""
import json

import pytest

from dt4acc.config.data import querries


@pytest.fixture
def setup_file(tmp_path):
    entries = [
        {"type": "Quadrupole", "name": "a/qp/q1", "pc": "a/qp/q1-pc", "uuid": "Q1", "controllable": False},
        {"type": "Bend", "name": "a/bd/b1", "pc": "a/bd/b1-pc", "uuid": "B1", "controllable": False},
        {"type": "Sextupole", "name": "a/sx/s1", "pc": "a/sx/s1-pc", "uuid": "S1"},
        {"type": "Steerer", "name": "a/cor/h1", "pc": "a/cor/h1-pc", "uuid": "S1", "controllable": True},
        {"type": "BPM", "name": "a/bpm/1", "uuid": "BPM1"},
    ]
    path = tmp_path / "accelerator_setup.json"
    path.write_text(json.dumps(entries))
    previous = querries.get_data_file()
    querries.configure_data_file(path)
    yield path
    querries.configure_data_file(previous)


def test_not_controllable_elements_left_out(setup_file):
    assert sorted(m["name"] for m in querries.get_controlled_elements()) == ["a/cor/h1", "a/sx/s1"]
    assert querries.get_unique_magnet_power_converters() == ["a/cor/h1-pc", "a/sx/s1-pc"]
    assert querries.get_unique_power_converters_for_types(["Quadrupole", "Bend"]) == []
    assert querries.get_elements_per_power_converter("a/qp/q1-pc") == []


def test_bpms_unaffected(setup_file):
    assert [b["name"] for b in querries.get_bpms()] == ["a/bpm/1"]
