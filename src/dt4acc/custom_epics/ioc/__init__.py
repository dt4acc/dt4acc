"""EPICS side of the twins: soft IOC records (softioc) and PVA servers (p4p)

softioc.builder is imported here, before any module of this package runs:
its module-level InitialiseDbd() / LoadDbdFile() publish the base record
types (ai, ao, ...) into epicsdbbuilder.records, which softioc.pythonSoftIoc
reads at import time. Without it, a bare
``from softioc.pythonSoftIoc import RecordWrapper`` crashes with
AttributeError: 'RecordTypes' object has no attribute 'ai'
(softioc 4.7.2 + epicsdbbuilder 1.5).
"""
import softioc.builder  # noqa: F401
