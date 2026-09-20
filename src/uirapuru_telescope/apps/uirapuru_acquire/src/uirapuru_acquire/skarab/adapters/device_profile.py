"""src/uirapuru_telescope/apps/uirapuru_acquire/src/uirapuru_acquire/skarab/adapters/device_profile.py

Device profile: the hardware truth of the acquisition machine, kept in a YAML
file next to the field pipeline.

``observation.toml`` **names** the profile (``[acquisition] device_profile``) and
decides the facts of *this run*; everything the board **is** -- SKARAB IP(s), the
FPG path, the register values, the ADC setup, the capture blocks -- lives in
``<device_profile>.config.yaml`` and is read here, on the machine that owns the
file (which is why the control plane passes a name, never a copy of the values).

The one fact the profile leaves open is the SPEAD destination: it ships
``spead.registers.dest_ip``/``dest_port`` as ``null`` slots, and the run fills
them from ``[acquisition] spead_host``/``spead_port`` -- see
:func:`spead_destination`.

Only the sections this application needs are read (``skarab``, ``fpg``,
``registers``, ``spead``); ``adc``, ``capture`` and ``runtime`` belong to the
field pipeline and are ignored here.

Written in the Python 2.7 + 3.x common subset (this module runs in the field
environment): no type annotations, no f-strings, no dataclasses.

# BINGO Collaboration
# @BINGO-PB
"""

import os

#: suffix the field pipeline uses for a device profile
CONFIG_SUFFIX = ".config.yaml"

#: register names the firmware uses to address the SPEAD stream
REG_DEST_IP = "dest_ip"
REG_DEST_PORT = "dest_port"


class DeviceProfileError(Exception):
    """Raised when a device profile is missing, unreadable or malformed."""


def coerce_register_value(value):
    """Convert a profile/CLI value into the integer ``casperfpga`` expects.

    Accepts integers, booleans, numeric strings (``'0x20'``, ``'8512'``) and
    IPv4 addresses (``'10.0.7.20'`` -> ``0x0a000714``).
    """
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    text = str(value).strip()
    parts = text.split(".")
    if len(parts) == 4 and all(part.isdigit() for part in parts):
        octets = [int(part) for part in parts]
        if any(octet > 255 for octet in octets):
            raise ValueError("invalid IPv4 address: %s" % text)
        return (octets[0] << 24) | (octets[1] << 16) | (octets[2] << 8) | octets[3]
    return int(text, 0)


def profile_path(name, directory=""):
    """Resolve a profile reference into a path.

    A reference that already looks like a file (``.yaml``/``.yml``) is returned
    as-is; anything else becomes ``<directory>/<name>.config.yaml`` -- the
    layout the field pipeline uses.
    """
    if name.endswith(".yaml") or name.endswith(".yml"):
        return name
    return os.path.join(directory, name + CONFIG_SUFFIX)


def _load_yaml():
    """Import PyYAML lazily, so the package stays importable without it."""
    try:
        import yaml
    except ImportError:
        raise DeviceProfileError(
            "PyYAML is required to read a device profile (pip install pyyaml)"
        )
    return yaml


def load_profile(path):
    """Read a device profile YAML into the fields this application uses.

    :return: dict with ``path``, ``ips`` (list of str), ``fpg_file`` (str),
             ``upload`` (bool), ``registers`` (dict), ``spead_enabled`` (bool)
             and ``spead_registers`` (dict, slots may be ``None``).
    """
    yaml = _load_yaml()
    if not os.path.isfile(path):
        raise DeviceProfileError("device profile not found: %s" % path)
    with open(path, "rb") as handle:
        try:
            raw = yaml.safe_load(handle.read()) or {}
        except yaml.YAMLError as exc:
            raise DeviceProfileError("invalid YAML in %s: %s" % (path, exc))
    if not isinstance(raw, dict):
        raise DeviceProfileError("%s: the YAML must be a map of sections" % path)

    skarab = raw.get("skarab") or {}
    fpg = raw.get("fpg") or {}
    spead = raw.get("spead") or {}
    ips = skarab.get("ips") or []
    if not isinstance(ips, list):
        ips = [ips]
    return {
        "path": path,
        "ips": [str(ip) for ip in ips],
        "fpg_file": str(fpg.get("file") or ""),
        "upload": bool(fpg.get("upload", True)),
        "registers": dict(raw.get("registers") or {}),
        "spead_enabled": bool(spead.get("enabled", True)),
        "spead_registers": dict(spead.get("registers") or {}),
    }


def spead_destination(profile, dest_host=None, dest_port=None):
    """Return the register writes that point the board at the receiver.

    ``dest_host``/``dest_port`` are the run's facts (``[acquisition]
    spead_host``/``spead_port`` in ``observation.toml``) and win over the
    profile slots; a slot that stays ``None`` is not written at all, which is
    how the profile says "leave this register alone".
    """
    values = dict(profile.get("spead_registers") or {})
    if dest_host is not None:
        values[REG_DEST_IP] = dest_host
    if dest_port is not None:
        values[REG_DEST_PORT] = dest_port
    return dict((name, value) for name, value in values.items() if value is not None)


def profile_registers(profile, dest_host=None, dest_port=None):
    """Return the full register map of a run as ``{name: int}``.

    Combines the profile's ``registers`` (the design's runtime values) with the
    SPEAD destination, coercing every value to the integer the board expects.
    """
    registers = dict(profile.get("registers") or {})
    registers.update(spead_destination(profile, dest_host, dest_port))
    return dict((name, coerce_register_value(value)) for name, value in registers.items())
