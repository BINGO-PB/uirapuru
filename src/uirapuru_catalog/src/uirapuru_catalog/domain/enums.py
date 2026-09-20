"""src/uirapuru_catalog/src/uirapuru_catalog/domain/enums.py

Closed vocabularies of the catalog.

Keeping these as enums (rather than free text) is what makes the catalog
queryable: "every product with ``calib_level = 0``", "every run that used a
``hot`` pass" and "every product derived by a ``calibration`` procedure" are
only answerable if the vocabulary is fixed at the boundary.

Note the deliberate disambiguation of the word *mode* (ADR-0011 §2):

- ``PassKind`` is the observing mode of a pass (the ``mode`` key of
  ``[[observations]]`` in ``observation.toml``: sky, hot, warm, cold);
- the *backend* mode (firmware + register map + control script, i.e. the
  ``device_profile`` of the plan) is phase **F2** and is not modelled here.

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

from enum import IntEnum, StrEnum


class RunStatus(StrEnum):
    """Lifecycle of a ``session_run`` (one SDHDF file)."""

    PLANNED = "planned"
    RUNNING = "running"
    COMPLETED = "completed"
    ABORTED = "aborted"
    ERROR = "error"


class PassKind(StrEnum):
    """Observing mode of a ``run_pass``."""

    SKY = "sky"
    HOT = "hot"
    WARM = "warm"
    COLD = "cold"
    NOISE = "noise"


class ProductKind(StrEnum):
    """What a registered product is."""

    SDHDF = "sdhdf"
    BITSTREAM = "bitstream"
    DIAGRAM = "diagram"
    SCRIPT = "script"
    NETCDF = "netcdf"
    CALIBRATION = "calibration"
    MANIFEST = "manifest"


class CalibrationLevel(IntEnum):
    """IVOA style calibration level of a product.

    ``RAW`` is what the telescope records; ``CALIBRATED`` is a product that has
    had a calibration applied (the ``calibration`` table records which one);
    ``ADVANCED`` is a further processed science product; ``PUBLISHED`` is part
    of a released set.
    """

    RAW = 0
    CALIBRATED = 1
    ADVANCED = 2
    PUBLISHED = 3


class Role(StrEnum):
    """Access role of an account (authorisation)."""

    OPERATOR = "operator"
    SCIENTIST = "scientist"
    ADMIN = "admin"


class MembershipRole(StrEnum):
    """Role of a person inside a project (attribution)."""

    PI = "pi"
    CO_INVESTIGATOR = "co-i"
    OPERATOR = "operator"
    STUDENT = "student"


class LineageRelation(StrEnum):
    """How a product relates to another one (W3C PROV flavoured)."""

    DERIVED_FROM = "derived_from"
    CALIBRATED_WITH = "calibrated_with"


class IoDirection(StrEnum):
    """Direction of a product in a pipeline run."""

    INPUT = "in"
    OUTPUT = "out"


class SourceKind(StrEnum):
    """Where the data came from during a pass."""

    BRAM = "bram"
    SPEAD = "spead"


class StreamTransport(StrEnum):
    """Transport between the acquisition and the recording process."""

    UDP = "udp"
    UNIX = "unix"


class HashStatus(StrEnum):
    """Outcome of checking a product against the file on disk."""

    OK = "ok"
    MISSING = "missing"
    MISMATCH = "mismatch"
    UNVERIFIED = "unverified"
    UNKNOWN = "unknown"


class HostRole(StrEnum):
    """What a machine of the installation is for (ADR-0011 §3)."""

    CONTROL = "control"
    ACQUISITION = "acquisition"
    STORAGE = "storage"
    MONITOR = "monitor"


class BackendModel(StrEnum):
    """Family of the digitising backend.

    ``OTHER`` is deliberate: the vocabulary is closed so the catalog stays
    queryable, but a new board must not be able to block a recording.
    """

    SKARAB = "skarab"
    USRP = "usrp"
    CALLISTO = "callisto"
    SDR = "sdr"
    OTHER = "other"


class MountType(StrEnum):
    """How an antenna moves."""

    FIXED = "fixed"
    ALT_AZ = "alt-az"
    EQUATORIAL = "equatorial"


class SnapshotSource(StrEnum):
    """Where a runtime snapshot comes from (ADR-0011 §6).

    ``MERGED`` is what the *intent* resolves to (defaults < profile < CLI);
    ``DEVICE_READBACK`` is what the board reported after being programmed. The
    two are different facts and are never conflated: when the board cannot be
    read back, the run has a ``MERGED`` snapshot and no readback, which is
    visible instead of assumed.
    """

    MERGED = "merged"
    DEVICE_READBACK = "device_readback"


class PointingSource(StrEnum):
    """Where a pointing record comes from."""

    PLAN = "plan"
    TRACKER = "tracker"
    FILE_CACHE = "file_cache"
