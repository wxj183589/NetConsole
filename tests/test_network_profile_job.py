from __future__ import annotations

import pytest

from netconsole.services.job_center.job_context import BackgroundTaskCancelled
from netconsole.services.network_profile_job import run_network_profile_store


def _params(tmp_path, action: str, profile: dict[str, object] | None = None) -> dict[str, object]:
    return {
        "adapter_path": str(tmp_path / "adapter-profiles.json"),
        "route_path": str(tmp_path / "route-profiles.json"),
        "action": action,
        "profile": profile or {},
    }


def test_native_network_profile_job_round_trips_adapter_and_route_profiles(tmp_path):
    adapter = run_network_profile_store(
        _params(
            tmp_path,
            "save_adapter",
            {
                "profile_name": "MR-105",
                "adapter_match": {"name": "Ethernet", "mac": "00:11:22:33:44:55"},
                "ip_address": "192.0.2.10",
                "secondary_ips": [{"ip_address": "192.0.2.11", "prefix_length": 24}],
            },
        )
    )
    assert adapter["adapter_profiles"][0]["profile_name"] == "MR-105"
    assert adapter["adapter_profiles"][0]["secondary_ips"][0]["ip_address"] == "192.0.2.11"

    result = run_network_profile_store(
        _params(
            tmp_path,
            "save_route",
            {
                "profile_name": "site-route",
                "routes": [{
                    "destination_prefix": "10.0.0.0/8",
                    "next_hop": "192.0.2.1",
                    "interface_alias": "Ethernet",
                }],
            },
        )
    )
    assert result["route_profiles"][0]["routes"][0]["destination_prefix"] == "10.0.0.0/8"


def test_native_network_profile_job_honors_cancellation_before_write(tmp_path):
    with pytest.raises(BackgroundTaskCancelled):
        run_network_profile_store(
            _params(tmp_path, "save_adapter", {"profile_name": "cancelled"}),
            should_cancel=lambda: True,
        )
    assert not (tmp_path / "adapter-profiles.json").exists()


def test_native_network_profile_job_rejects_missing_storage_path(tmp_path):
    with pytest.raises(ValueError, match="adapter_path"):
        run_network_profile_store({"action": "load", "route_path": str(tmp_path / "routes.json")})


def test_registered_network_profile_uses_native_handler(tmp_path, monkeypatch):
    from netconsole.services.job_center.handlers import network_jobs
    from netconsole.services.job_center.job_models import JobSpec
    from netconsole.services.job_center.job_runner import run_job

    monkeypatch.setattr(
        network_jobs,
        "run_network_profile_store",
        lambda *_args: {"action": "load", "adapter_profiles": [], "route_profiles": []},
    )
    result = run_job(
        JobSpec(
            job_id="network-profile-native",
            task_type="network_profile_store",
            params={
                "adapter_path": str(tmp_path / "adapter.json"),
                "route_path": str(tmp_path / "route.json"),
            },
        )
    )
    assert result.ok is True
    assert result.result["action"] == "load"
