"""SOLEIL II: the pinhole cameras of the storage ring

As SOLEIL gave them (December 2026) and as the V3636
nomenclature has them: the source points are markers of the lattice, the
devices are named as on the machine.

=========================  ======  ========
device                     marker  UUID
=========================  ======  ========
AN08-AR/DG-EMIT/PHC-CAM    PHC1    PHC1_001
AN18-AR/DG-EMIT/PHC-CAM    PHC2    PHC2_001
AN01-AR/DG-EMIT/MRSV-CAM   MRSV    MRSV_001
=========================  ======  ========

A camera's ``element`` is the marker's UUID (the lattice's elements are
found by UUID); its position comes from the lattice.

The twin serves them as ``PinholeCameraDevice``
(:mod:`dt4acc.custom_tango.ioc.devices.pinhole_camera_device`), with the
twin's attributes: those of SOLEIL's camera devices are not modelled.
"""
from dt4acc.core.bl.beam_spot import CameraGeometry
from dt4acc.core.bl.pinhole import PinholeCamera

#: placeholder, not the cameras' pixels: 200 x 200 of 2 um (0.4 mm x 0.4 mm), for a beam of
#: some um
GEOMETRY = CameraGeometry(width=200, height=200, pixel=0.002)

CAMERAS = (
    PinholeCamera("AN08-AR/DG-EMIT/PHC-CAM", element="PHC1_001", geometry=GEOMETRY),
    PinholeCamera("AN18-AR/DG-EMIT/PHC-CAM", element="PHC2_001", geometry=GEOMETRY),
    PinholeCamera("AN01-AR/DG-EMIT/MRSV-CAM", element="MRSV_001", geometry=GEOMETRY),
)

#: for the twin's device setup (tango_device_setup.PINHOLE_CAMERAS_ENV)
CAMERAS_SPEC = "dt4acc.custom_facility.soleil.cameras:CAMERAS"


def use_cameras() -> None:
    """the SOLEIL II ring twin serves these cameras (unless DT4ACC_PINHOLE_CAMERAS says otherwise);
    for its launcher and its device registration, and their spawned server processes"""
    import os

    os.environ.setdefault("DT4ACC_PINHOLE_CAMERAS", CAMERAS_SPEC)


__all__ = ["CAMERAS", "CAMERAS_SPEC", "GEOMETRY", "use_cameras"]
