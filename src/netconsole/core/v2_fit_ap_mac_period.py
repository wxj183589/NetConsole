"""Explicit MAC namespaces for witnessed native FIT-AP identities."""

from dataclasses import dataclass

from netconsole.core.ap_identity.normalizers import normalize_mac_key
from netconsole.core.v2_integer_identity import require_id
from netconsole.utils.mac_utils import derive_h3c_r1_mac, derive_h3c_r2_mac

FIT_AP_MAC_KINDS = ("AP_CHASSIS_MAC", "BASE_BSSID", "MESH_PEER_MAC", "MESH_PEER_RADIO_MAC")
FIT_AP_MESH_PEER_MAC_KINDS = {"MESH_PEER_MAC", "MESH_PEER_RADIO_MAC"}
FIT_AP_MAC_PERIOD_FIELDS = (
    "period_id", "fit_ap_id", "ac_id", "assignment_period", "vendor", "mac",
    "effective_from_ns", "effective_until_ns", "evidence_reference", "recorded_at_ns",
    "close_evidence_reference", "closed_at_ns",
)


def require_fit_ap_mac(mac_kind: str, mac: str) -> str:
    if mac_kind not in FIT_AP_MAC_KINDS:
        raise ValueError("an explicit FIT-AP MAC namespace is required")
    key = normalize_mac_key(mac) if type(mac) is str else None
    if key is None or key == "000000000000" or int(key[:2], 16) & 1:
        raise ValueError("a valid unicast FIT-AP MAC is required")
    return key


def require_fit_ap_mac_evidence(reference: str) -> str:
    if (type(reference) is not str or not 1 <= len(reference) <= 255 or reference != reference.strip()
            or not reference.isprintable()):
        raise ValueError("a printable verified evidence reference is required")
    return reference


def _h3c_chassis_candidates(radio_mac: str) -> tuple[tuple[int, str], ...]:
    """Return possible indexed chassis keys for one canonical reported Radio MAC."""
    if not radio_mac.endswith("f"):
        return ()
    digit = int(radio_mac[-2], 16)
    r1 = (1, radio_mac[:-1] + "0")
    if digit == 0:
        return (r1,)
    return r1, (2, f"{radio_mac[:-2]}{digit - 1:x}0")


def h3c_fit_ap_radio_mac(vendor: str, chassis_mac: str, radio_id: int) -> str | None:
    """Apply the documented full H3C MAC rule to a confirmed physical input."""
    if vendor != "H3C" or not chassis_mac.endswith("0"):
        return None
    if radio_id == 1:
        return normalize_mac_key(derive_h3c_r1_mac(chassis_mac))
    if radio_id == 2 and chassis_mac[-2] != "f":
        return normalize_mac_key(derive_h3c_r2_mac(chassis_mac))
    return None


@dataclass(frozen=True, slots=True)
class FitApMacPeriod:
    period_id: int
    fit_ap_id: int
    ac_id: int
    assignment_period: int
    vendor: str
    mac: str
    effective_from_ns: int
    effective_until_ns: int | None
    evidence_reference: str
    recorded_at_ns: int
    close_evidence_reference: str | None
    closed_at_ns: int | None
    matched_radio_id: int | None = None

    @property
    def mac_kind(self) -> str:
        return "AP_CHASSIS_MAC"

    def __post_init__(self) -> None:
        for value in (self.period_id, self.fit_ap_id, self.ac_id, self.effective_from_ns, self.recorded_at_ns):
            require_id(value)
        if type(self.assignment_period) is not int or self.assignment_period != 0:
            require_id(self.assignment_period)
        if self.mac != require_fit_ap_mac(self.mac_kind, self.mac):
            raise ValueError("FIT-AP MAC evidence must use its canonical key")
        if (type(self.vendor) is not str or not 1 <= len(self.vendor) <= 64 or self.vendor != self.vendor.strip()
                or not self.vendor.isprintable()):
            raise ValueError("an explicit verified FIT-AP vendor is required")
        require_fit_ap_mac_evidence(self.evidence_reference)
        if self.effective_from_ns > self.recorded_at_ns:
            raise ValueError("FIT-AP MAC evidence begins after its verification")
        if self.effective_until_ns is not None and require_id(self.effective_until_ns) <= self.effective_from_ns:
            raise ValueError("FIT-AP MAC evidence interval must be nonempty")
        if self.closed_at_ns is not None:
            require_fit_ap_mac_evidence(self.close_evidence_reference)
            if (self.effective_until_ns is None or self.effective_until_ns > require_id(self.closed_at_ns)
                    or self.closed_at_ns < self.recorded_at_ns):
                raise ValueError("FIT-AP MAC closure does not follow the original verification")
        elif self.close_evidence_reference is not None:
            raise ValueError("FIT-AP MAC closure requires its own verification time")
