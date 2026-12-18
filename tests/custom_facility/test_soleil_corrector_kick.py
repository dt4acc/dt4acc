"""SOLEIL twin: steerers hosted by an at.Corrector (SOLEIL II V3636)

An at.Corrector has no PolynomB / PolynomA, only KickAngle. Its steerers
address dt4acc_lib's x_kick / y_kick (KickAngle[0] / KickAngle[1]) and
publish the same value as a steerer hosted by a multipole with the
equivalent dipole term: the kick angle with integrated strengths, else
B1 = -KickAngle[0] / L, A1 = +KickAngle[1] / L. dt4acc_lib stays a plain
pyAT wrapper. No Tango server needed.
"""

import asyncio
import json
import os

import at
import numpy as np
import pytest

from dt4acc_lib.model.utils.command import BehaviourOnError, Command
from dt4acc_lib.model.utils.identifiers import (
    ConversionID,
    DevicePropertyID,
    LatticeElementPropertyID,
)
from dt4acc_lib.pyat_simulator.proxies.proxy_factory import ElementProxyFactory

from dt4acc.config.data import querries
from dt4acc.core.bl.translating_command_execution_engine import TranslatingCommandExecutionEngine
from dt4acc.custom_facility.model import at_integrated_strength
from dt4acc.custom_facility.soleil import liasion_translator_setup as soleil

ENERGY = 2.75e9
# SOLEIL II names: thick and thin correctors, one H and one V steerer each
H_THICK = "AN01-AR/EM-COR/CDRH.01"
V_THICK = "AN01-AR/EM-COR/CDRV.01"
H_THIN = "AN01-AR/EI-COR/CH.02"
V_THIN = "AN01-AR/EI-COR/CV.02"
H_MULT = "AN01-AR/EM-COR/CH.03"      # hosted by a multipole: B1, as before
LENGTHS = {"COR_THICK": 0.2, "COR_THIN": 0.0}

_CATALOG = [
    {"uuid": "COR_THICK", "type": "Steerer", "FamName": "COR_THICK", "name": H_THICK},
    {"uuid": "COR_THICK", "type": "Steerer", "FamName": "COR_THICK", "name": V_THICK},
    {"uuid": "COR_THIN", "type": "Steerer", "FamName": "COR_THIN", "name": H_THIN},
    {"uuid": "COR_THIN", "type": "Steerer", "FamName": "COR_THIN", "name": V_THIN},
    {"uuid": "MUL_001", "type": "Steerer", "FamName": "MUL_001", "name": H_MULT},
]
STEERERS = {
    H_THICK: ("COR_THICK", "x_kick"),
    V_THICK: ("COR_THICK", "y_kick"),
    H_THIN: ("COR_THIN", "x_kick"),
    V_THIN: ("COR_THIN", "y_kick"),
}


def _lattice():
    elems = [at.Corrector(uuid, length, [0.0, 0.0]) for uuid, length in LENGTHS.items()]
    elems.append(at.Multipole("MUL_001", 0.1, [0.0, 0.0], [0.0, 0.0]))
    for elem in elems:
        elem.UUID = elem.FamName
    return at.Lattice([at.Drift("D", 1.0), *elems], energy=ENERGY)


def _managers(tmp_path_factory, integrated_strength: bool):
    catalog = tmp_path_factory.mktemp("soleil") / "accelerator_setup.json"
    entries = [{"magnetic_strength": 1.0, "k": 1.0, "pc": e["name"] + "-pc", **e} for e in _CATALOG]
    catalog.write_text(json.dumps(entries))
    acc = _lattice()
    previous_file = querries.get_data_file()
    previous_load = soleil.lattice_loader.load
    previous_env = os.environ.pop(at_integrated_strength.ENABLE_ENV, None)
    if integrated_strength:
        os.environ[at_integrated_strength.ENABLE_ENV] = "1"
    querries.configure_data_file(catalog)
    soleil.load_managers.cache_clear()
    soleil.lattice_loader.load = lambda: acc
    try:
        # the twin's entry point: the lattice loaded once
        return soleil.load_managers(), acc
    finally:
        soleil.load_managers.cache_clear()
        querries.configure_data_file(previous_file)
        soleil.lattice_loader.load = previous_load
        os.environ.pop(at_integrated_strength.ENABLE_ENV, None)
        if previous_env is not None:
            os.environ[at_integrated_strength.ENABLE_ENV] = previous_env


@pytest.fixture(scope="module")
def enabled(tmp_path_factory):
    return _managers(tmp_path_factory, integrated_strength=True)


@pytest.fixture(scope="module")
def disabled(tmp_path_factory):
    return _managers(tmp_path_factory, integrated_strength=False)


def _slope(ts, element, lat_prop, device):
    conversion = ts.lut.get(ConversionID(
        LatticeElementPropertyID(element_name=element, property=lat_prop),
        DevicePropertyID(device_name=device, property=lat_prop),
    ))
    assert not conversion.energy_dependent
    return list(conversion.coeffs)


def _effective_length(uuid):
    return LENGTHS[uuid] or 1.0


@pytest.mark.parametrize("name", list(STEERERS))
def test_corrector_steerers_address_the_kick_angle(enabled, name):
    (_, lm, _), _ = enabled
    uuid, kick = STEERERS[name]
    assert list(lm.inverse(DevicePropertyID(device_name=name, property=kick))) == [
        LatticeElementPropertyID(element_name=uuid, property=kick)
    ]


def test_multipole_steerer_keeps_its_dipole_term(enabled):
    (_, lm, ts), _ = enabled
    assert list(lm.inverse(DevicePropertyID(device_name=H_MULT, property="B1"))) == [
        LatticeElementPropertyID(element_name="MUL_001", property="B1")
    ]
    assert _slope(ts, "MUL_001", "B1", H_MULT) == pytest.approx([0.0, -0.1])


@pytest.mark.parametrize("name", list(STEERERS))
def test_slopes_integrated_strength(enabled, name):
    """the kick angle in rad, published unchanged"""
    (_, _, ts), _ = enabled
    uuid, kick = STEERERS[name]
    assert _slope(ts, uuid, kick, name) == pytest.approx([0.0, 1.0])


@pytest.mark.parametrize("name", list(STEERERS))
def test_slopes_lattice_coefficient(disabled, name):
    """B1 = -KickAngle[0] / L, A1 = +KickAngle[1] / L, L = 1 when thin"""
    (_, _, ts), _ = disabled
    uuid, kick = STEERERS[name]
    sign = -1.0 if kick == "x_kick" else 1.0
    assert _slope(ts, uuid, kick, name) == pytest.approx([0.0, sign / _effective_length(uuid)])


def test_without_the_lattice_every_steerer_keeps_its_dipole_term(enabled, tmp_path):
    catalog = tmp_path / "accelerator_setup.json"
    catalog.write_text(json.dumps([{"magnetic_strength": 1.0, "k": 1.0, "pc": "pc", **e} for e in _CATALOG]))
    previous_file = querries.get_data_file()
    querries.configure_data_file(catalog)
    try:
        _, lm, _ = soleil.build_managers()
    finally:
        querries.configure_data_file(previous_file)
    assert list(lm.inverse(DevicePropertyID(device_name=V_THICK, property="A1"))) == [
        LatticeElementPropertyID(element_name="COR_THICK", property="A1")
    ]


class _Backend:
    """Lattice values, as the simulator backend (design view) holds them"""

    def __init__(self):
        self.values = {}

    def get_natural_view_name(self):
        return "design"

    async def set(self, dev_id, prop_id, value):
        self.values[(dev_id, prop_id)] = value

    async def read(self, dev_id, prop_id):
        return self.values.get((dev_id, prop_id), 0.0)


def _engine(managers):
    from dt4acc.custom_tango.ioc.virtual_pass_through_command_rewriter import (
        VirtualPassthroughCommandRewriter,
    )

    (_, lm, ts), _ = managers
    backend = _Backend()
    return TranslatingCommandExecutionEngine(
        backend=backend,
        cmd_rewriter=VirtualPassthroughCommandRewriter(liaison_manager=lm, translation_service=ts),
        expected_view_for_output="device",
        num_readings=1,
    ), backend


def _px_py_after(element):
    """px, py of a particle on axis after the element, as AT tracks it"""
    ring = at.Lattice([element], energy=ENERGY)
    r_out = ring.track(np.zeros((6, 1)), nturns=1)[0]
    return float(r_out[1, 0, 0, 0]), float(r_out[3, 0, 0, 0])


@pytest.mark.parametrize("flag", ["enabled", "disabled"])
@pytest.mark.parametrize("uuid", list(LENGTHS))
def test_same_kick_as_a_multipole_steerer(request, flag, uuid):
    """A device value written on a Corrector's steerers kicks the beam as the
    same device value on a multipole's steerers (B1 / A1)"""
    managers = request.getfixturevalue(flag)
    mexec, backend = _engine(managers)
    h_name, v_name = [n for n, (u, _) in STEERERS.items() if u == uuid]
    h_value, v_value = 2e-4, -5e-5
    for name, value, kick in ((h_name, h_value, "x_kick"), (v_name, v_value, "y_kick")):
        asyncio.run(mexec.set([Command(id=name, property=kick, value=value,
                                       behaviour_on_error=BehaviourOnError.stop)]))

    # the lattice values, through dt4acc_lib's proxy, as the backend applies them
    length = LENGTHS[uuid]
    cor = at.Corrector(uuid, length, [0.0, 0.0])
    proxy = ElementProxyFactory(get_reference_energy=lambda: ENERGY).get_proxy(cor, element_id=uuid)
    for kick in ("x_kick", "y_kick"):
        handler = proxy.get_property_proxy(kick)
        asyncio.run(handler.update(cor, backend.values[(uuid, kick)]))

    # the multipole steerer with the same device values
    integrated = flag == "enabled"
    leff = length or 1.0
    if integrated:
        # published kick angle: -PolynomB[0] * L, +PolynomA[0] * L
        b1, a1 = -h_value / leff, v_value / leff
    else:
        b1, a1 = h_value, v_value
    if length > 0:
        mul = at.Multipole("MUL", length, [a1, 0.0], [b1, 0.0])
    else:
        mul = at.ThinMultipole("MUL", [a1, 0.0], [b1, 0.0])

    px_c, py_c = _px_py_after(cor)
    px_m, py_m = _px_py_after(mul)
    assert px_c == pytest.approx(px_m, rel=1e-9, abs=1e-15)
    assert py_c == pytest.approx(py_m, rel=1e-9, abs=1e-15)
    if integrated:
        assert px_c == pytest.approx(h_value, rel=1e-9)
        assert py_c == pytest.approx(v_value, rel=1e-9)


def test_vertical_class_for_y_kick(monkeypatch):
    pytest.importorskip("tango")
    from dt4acc.custom_tango.ioc.devices import tango_device_setup

    props = {"H": "x_kick", "V": "y_kick", "HM": "B1", "VM": "A1"}
    monkeypatch.setattr(tango_device_setup, "_lattice_property_for_magnet", props.get)
    assert tango_device_setup._steerer_class("V") == "VerticalSteererDevice"
    assert tango_device_setup._steerer_class("VM") == "VerticalSteererDevice"
    assert tango_device_setup._steerer_class("H") == "HorizontalSteererDevice"
    assert tango_device_setup._steerer_class("HM") == "HorizontalSteererDevice"
