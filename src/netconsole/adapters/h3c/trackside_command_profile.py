"""Read-only H3C Comware commands for trackside collection."""

from netconsole.models.trackside_switch import TracksideCommandProfile


H3C_PROFILE_ID = "h3c_comware_trackside_v1"
H3C_TRACKSIDE_COMMAND_PROFILE = TracksideCommandProfile(
    profile_id=H3C_PROFILE_ID,
    vendor="H3C",
    platform="Comware",
    product_family="*",
    reference_version="",
    device_version=("display version",),
    interface_brief=("display interface brief",),
    interface_detail=("display interface <interface>",),
    optical_brief=("display transceiver diagnosis interface",),
    lldp_global_candidates=("display lldp neighbor-information list",),
)
