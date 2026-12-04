from dataclasses import dataclass
from typing import Sequence


@dataclass
class TwissParameters:
    """
    Twiss parameters at one position: ``beta``, ``alpha`` and the phase
    advance ``nu`` (the literature also uses ``mu`` for the same quantity).
    """
    beta: float
    alpha: float
    nu: float


@dataclass
class TwissAtPosition:
    fam_name: str
    uid: str
    x: TwissParameters
    y: TwissParameters


@dataclass
class Twiss:
    twiss: Sequence[TwissAtPosition]