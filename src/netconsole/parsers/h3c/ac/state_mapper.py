from __future__ import annotations


STATE_DISPLAY = {
    "I": "Idle",
    "J": "Join",
    "JA": "JoinAck",
    "IL": "ImageLoad",
    "C": "Config",
    "DC": "DataCheck",
    "R": "Run",
    "M": "Run",
    "KU": "KeyUpdate",
    "KC": "KeyCfm",
    "R/M": "\u8fd0\u884c(\u4e3b)",
    "R/B": "\u8fd0\u884c(\u5907)",
}
FIT_AP_RUNNING_STATE_TOKENS = frozenset(
    {"R/M", "R/B", "R", "M", "RUN", "UP", "ONLINE", "ACTIVE", "ENABLED"}
)
FIT_AP_RUNNING_STATE_DISPLAYS = frozenset(
    {
        "run", "running", "online", "up", "active", "enabled",
        "运行", "运行(主)", "运行(备)", "在线",
    }
)


def normalize_fit_ap_state_token(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return text.split("=", 1)[0].strip().upper()


def classify_fit_ap_state(*values: object) -> str:
    """Classify explicit H3C FIT-AP state evidence for business consumers."""

    saw_explicit = False
    for value in values:
        text = str(value or "").strip()
        if not text:
            continue
        saw_explicit = True
        token = normalize_fit_ap_state_token(text)
        if (
            token in FIT_AP_RUNNING_STATE_TOKENS
            or text.casefold() in FIT_AP_RUNNING_STATE_DISPLAYS
        ):
            return "online"
    return "offline" if saw_explicit else "unknown"


def map_fit_ap_state(state_raw: object) -> str:
    text = normalize_fit_ap_state_token(state_raw)
    if text in STATE_DISPLAY:
        return STATE_DISPLAY[text]
    if text.startswith("R/"):
        return "\u8fd0\u884c"
    return text or "-"



def classify_reported_fit_ap_state(item: dict) -> str:
    """Classify only explicit, agreeing AP states; unknown is not offline."""
    categories = set()
    for key in ("state_raw", "state"):
        value = item.get(key)
        if type(value) is not str or not value.strip():
            continue
        token = normalize_fit_ap_state_token(value)
        if token in FIT_AP_RUNNING_STATE_TOKENS or value.strip().casefold() in FIT_AP_RUNNING_STATE_DISPLAYS:
            categories.add("running")
        elif token in {"OFFLINE", "DOWN"} or value.strip() == "离线":
            categories.add("offline")
        elif token in STATE_DISPLAY or token == "IDLE":
            categories.add("other_known")
        else:
            categories.add("unknown")
    return next(iter(categories)) if len(categories) == 1 else "unknown"
