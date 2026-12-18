"""Test bed for read commands on tango controller delegate

Without all the overhead of the tango control system

*NB* uses soleil setup
"""
import math
import os
from pathlib import Path

import pytest

from dt4acc.config.data import querries
from dt4acc.core.bl.controller import Controller
from dt4acc.core.bl.translating_command_execution_engine import (
    TranslatingCommandExecutionEngine,
)
from dt4acc.core.interfaces.view_interface import ViewInterface
from dt4acc_lib.interfaces.backend.calculation_states import CalculationStates
from dt4acc_lib.interfaces.simulator.accelerator_simulator import OpticsCalculationProhibitedError
from dt4acc_lib.model.output.calculated_track import CalculatedTrack
from dt4acc.custom_facility.soleil.liasion_translator_setup import load_managers
from dt4acc.core.bl.handle_lattice import LatticeLoader, lattice_loader
from dt4acc_lib.bl.command_rewritter import CommandRewriter
from dt4acc_lib.model.output.result import TranslatedReading
from dt4acc_lib.model.output.tune import Chromaticity
from dt4acc_lib.model.output.twiss import Twiss
from dt4acc_lib.model.utils.command import ReadCommand, Command, TransactionCommand
from dt4acc_lib.pyat_simulator.accelerator_simulator import PyATAcceleratorSimulator
from dt4acc_lib.pyat_simulator.simulator_backend import SimulatorBackend


#: the SOLEIL II lattice / dt4acc catalogue pair of the soleil-ii-lattice package
SOLEIL_II_STEM = os.environ.get(
    "SOLEIL_II_LATTICE_NAME", "SOLEIL_II_V3636_sym1_SB3_mult9_v001_GMAO_Nomenclature"
)

#: nominal (x, y) chromaticity of the known lattices (pyAT get_chrom), by lattice file stem;
#: another lattice is only checked for a finite chromaticity
NOMINAL_CHROMATICITY = {
    "SOLEIL_II_V3635_STAB_SYM1_SB3_MULT7_4SX60_V001_Nomenclature": (1.688, 1.39),
    "SOLEIL_II_V3636_sym1_SB3_mult9_v001_GMAO_Nomenclature": (1.363, 3.001),
}


def _soleil_inputs():
    """(lattice, catalogue): DT4ACC_LATTICE_FILE and DT4ACC_ACCELERATOR_SETUP_FILE
    when both are set, else the soleil-ii-lattice package; skip without them."""
    lattice = os.environ.get("DT4ACC_LATTICE_FILE")
    catalogue = os.environ.get("DT4ACC_ACCELERATOR_SETUP_FILE")
    if not (lattice and catalogue):
        try:
            from soleil_ii_lattice import configurations, lattices

            lattice = lattices[f"{SOLEIL_II_STEM}.m"]
            catalogue = configurations[f"dt4acc/{SOLEIL_II_STEM}_dt4acc_tango_pc-family.json"]
        except Exception as exc:
            pytest.skip(f"no SOLEIL lattice/catalogue (set DT4ACC_LATTICE_FILE and "
                        f"DT4ACC_ACCELERATOR_SETUP_FILE, or install soleil-ii-lattice): {exc}")
    lattice, catalogue = Path(lattice), Path(catalogue)
    if not (lattice.is_file() and catalogue.is_file()):
        pytest.skip(f"SOLEIL inputs not found: {lattice}, {catalogue}")
    return lattice, catalogue


@pytest.fixture(scope="module")
def soleil_inputs():
    lattice, catalogue = _soleil_inputs()
    previous = querries.get_data_file()
    previous_lattice = lattice_loader.path
    # as the twin's entry points: the catalogue and the twin's lattice
    # (load_managers may read the lattice: integrated strengths, correctors)
    querries.configure_data_file(catalogue)
    lattice_loader.set_lattice_file(lattice)
    load_managers.cache_clear()
    yield lattice, catalogue
    load_managers.cache_clear()
    lattice_loader.set_lattice_file(previous_lattice)
    querries.configure_data_file(previous)


@pytest.fixture(scope="function")
def backend(soleil_inputs):
    lattice_file, _ = soleil_inputs
    loader = LatticeLoader()
    loader.set_lattice_file(lattice_file)
    acc = loader.load()
    r = SimulatorBackend(
        name="Facility specific PYAT", acc=PyATAcceleratorSimulator(at_lattice=acc)
    )
    return r


@pytest.fixture(scope="module")
def managers(soleil_inputs):
    return load_managers()


@pytest.fixture(scope="function")
def mexec(managers, backend):
    _, lm, ts = managers

    cmd_rewriter = CommandRewriter(liaison_manager=lm, translation_service=ts)
    r = TranslatingCommandExecutionEngine(
        backend=backend,
        cmd_rewriter=cmd_rewriter,
        expected_view_for_output="design",
        num_readings=1,
    )
    return r

class ViewMockup(ViewInterface):

    async def dispatch(self, rcmd: ReadCommand, result: TranslatedReading) -> None:
        pass

    async def push_invalid(self) -> None:
        pass


@pytest.fixture(scope="function")
def controller(mexec):
    controller = Controller(
        name="tango-test-controller", mexec=mexec, default_delayed_reads=[], view=ViewMockup()
    )
    controller.start()
    return controller


@pytest.mark.asyncio
async def test_read_track(controller):
    rcmds = [ReadCommand(id="track", property="pos")]

    r = await controller.trigger_read(rcmds)
    (track_pkg,) = r.all_readings()
    track = track_pkg.payload
    assert isinstance(track, CalculatedTrack)
    assert len(track.track) > 1000
    track_pos, *_ = track.track
    # check that the element exists
    track_pos.fam_name
    track_pos.uid
    # typically undistoreted beam ... should be small
    assert abs(track_pos.x) < 1e-6
    assert abs(track_pos.y) < 1e-6


@pytest.mark.asyncio
async def test_read_chromaticity(controller, soleil_inputs):
    rcmds = [ReadCommand(id="chromaticity", property="transversal")]

    r = await controller.trigger_read(rcmds)
    (chroma_pkg,) = r.all_readings()
    chroma = chroma_pkg.payload
    assert isinstance(chroma, Chromaticity)
    assert not math.isnan(chroma.x)
    assert not math.isnan(chroma.y)
    lattice, _ = soleil_inputs
    expected = NOMINAL_CHROMATICITY.get(lattice.stem)  # the lattice loaded, not SOLEIL_II_LATTICE_NAME
    if expected is not None:
        assert (chroma.x, chroma.y) == pytest.approx(expected, abs=1e-2)


@pytest.mark.asyncio
async def test_read_twiss(controller):
    rcmds = [ReadCommand(id="twiss", property="parameters")]

    r = await controller.trigger_read(rcmds)
    (twiss_pkg,) = r.all_readings()
    twiss = twiss_pkg.payload
    assert isinstance(twiss, Twiss)
    assert len(twiss.twiss) > 1000
    twiss_for_element, *_ = twiss.twiss
    # check that these attributes exist
    twiss_for_element.x.beta
    twiss_for_element.y.beta
    twiss_for_element.x.nu
    twiss_for_element.y.nu


@pytest.mark.asyncio
async def test_reading_when_error_acknowledge(controller):
    rcmds = [ReadCommand(id="track", property="pos")]

    r = await controller.trigger_read(rcmds)
    (track_pkg,) = r.all_readings()
    track = track_pkg.payload
    assert isinstance(track, CalculatedTrack)
    for pos in track.track:
        assert math.isfinite(pos.x)
        assert math.isfinite(pos.y)

    # Now check normal run works ...
    # note ... only when data are read optics is calculated
    r = await controller.update(
        cmd=Command("SH3_VCOR_001", "x_kick", 0e-3, behaviour_on_error=None),
        reads=rcmds
    )
    assert controller.mexec.backend.get_state() == CalculationStates.finished

    # That should be still ok
    r = await controller.update(
        cmd=Command("SH3_VCOR_001", "y_kick", 1e-4, behaviour_on_error=None),
        reads=rcmds
    )
    assert controller.mexec.backend.get_state() == CalculationStates.finished

    # With that kick no orbit is found any more
    r = await controller.update(
        cmd=Command("SH3_VCOR_001", "y_kick", 2.5e-4, behaviour_on_error=None),
        reads=[]
    )
    assert controller.mexec.backend.get_state() == CalculationStates.pending

    r = await controller.trigger_read(reads=rcmds)
    (track_pkg,) = r.all_readings()
    track = track_pkg.payload
    assert track is None
    assert controller.mexec.backend.get_state() == CalculationStates.error

    with pytest.raises(OpticsCalculationProhibitedError):
        # controller needs to acknowledge the error only then it should go on
        # The ideas is to ensure that such calculation error does not go
        # unpassed
        await controller.update(
            cmd=Command("SH3_VCOR_001", "y_kick", 0.0e-4, behaviour_on_error=None),
            reads=[]
        )

    # Now set it to acknowledge ... now it should produce data, but track should
    # be None ... there is no data inside
    await controller.mexec.backend.acknowledge()
    assert controller.mexec.backend.get_state() == CalculationStates.acknowledged
    r = await controller.trigger_read(reads=rcmds)
    (track_pkg,) = r.all_readings()
    track = track_pkg.payload
    assert track is None

    # Need the steerer back otherwise it will not work ...
    await controller.update(
        cmd=Command("SH3_VCOR_001", "y_kick", 0.0e-4, behaviour_on_error=None),
        reads=[]
    )

    # Now reset it and check that the whole system works again
    await controller.mexec.backend.reset()
    r = await controller.trigger_read(rcmds)
    (track_pkg,) = r.all_readings()
    track = track_pkg.payload
    assert isinstance(track, CalculatedTrack)
    for pos in track.track:
        assert pos.x == pytest.approx(0.0, abs=1e-6)
        assert pos.y == pytest.approx(0.0, abs=1e-9)