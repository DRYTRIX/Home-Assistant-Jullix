"""EMS and optimizer modes, and the monthly peak."""

from __future__ import annotations

from .installation import JullixInstallationSnapshot
from .util import power_value_to_watts, safe_int

# `mode` in the power summary -> state.
EMS_MODES = {
    "algo": "optimizer",
    "idle": "idle",
    "balancing": "balancing",
    "peakshaving": "peak_shaving",
    "force_charge": "force_charge",
    "ev_charging": "ev_charging",
    "ev_charging_block": "ev_charging_block",
    "algo_dyn_imbalance": "optimizer_imbalance",
}

# https://wiki.jullix.be/doku.php?id=nl:optimizer:monitoring:schedule
OPTIMIZER_MODES = {
    0: "balancing",
    1: "export_only",
    2: "discharge",
    3: "charge",
    4: "curtailment",
    5: "curtailment",
    6: "curtailment",
    7: "peak_shaving",
    10: "no_export",
    11: "charge_no_export",
    12: "import_only",
    13: "no_charge_no_export",
    14: "charge_import_only",
}
# Listed by the algorithm/mode endpoint as the modes that limit PV production.
CURTAILMENT_MODES = {4, 5, 6, 10, 12, 13, 14}


def captar_peak_watts(snap: JullixInstallationSnapshot) -> float | None:
    data = snap.captar_summary
    return power_value_to_watts(data.get("captar_max")) if isinstance(data, dict) else None


def optimizer_mode_number(snap: JullixInstallationSnapshot) -> int | None:
    data = snap.algorithm_mode
    return safe_int(data.get("mode")) if isinstance(data, dict) else None
