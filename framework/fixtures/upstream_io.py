"""Fixtures for upstream NFS-Ganesha suites.

Activate when the deploy manifest contains ``upstream_ganesha.enabled: true``
(written by ``workflows/scale/upstream_ganesha.py`` during deploy). Tests
marked ``@pytest.mark.upstream`` skip automatically otherwise.
"""

from __future__ import annotations

from typing import Any

import pytest

from framework.fixtures.env import run_manifest  # noqa: F401 — re-export
from helpers.ssh import CommandRunner


@pytest.fixture(scope="session")
def upstream_ganesha_info(run_manifest: dict[str, Any]) -> dict[str, Any]:
    """The upstream_ganesha section of the run manifest (skip if absent)."""
    info = run_manifest.get("upstream_ganesha") or {}
    if not isinstance(info, dict) or not info.get("enabled"):
        pytest.skip("upstream ganesha not deployed (services.ganesha.upstream)")
    return info


@pytest.fixture(scope="session")
def ganesha_versions(upstream_ganesha_info: dict[str, Any]) -> dict[str, str]:
    """Map of node name → upstream daemon version (e.g. {"n1": "V15.14"})."""
    versions = upstream_ganesha_info.get("versions") or {}
    if not isinstance(versions, dict) or not versions:
        pytest.skip("no upstream ganesha versions in run manifest")
    return {str(k): str(v) for k, v in versions.items()}


@pytest.fixture(scope="session")
def ganesha_admin_ip(
    upstream_ganesha_info: dict[str, Any],
    run_manifest: dict[str, Any],
) -> str:
    """First protocol-node IP — the node where ganesha was built/first swapped."""
    nodes = run_manifest.get("nodes") or []
    for node in nodes:
        if isinstance(node, dict) and str(node.get("private_ip") or ""):
            return str(node["private_ip"])
    pytest.skip("no scale node IPs in run manifest")


@pytest.fixture(scope="session")
def ganesha_client_ip(
    run_manifest: dict[str, Any],
    client_private_ip: str,  # noqa: ARG001 — same source, kept for clarity
) -> str:
    """Protocol client that mounts the CES export."""
    return client_private_ip


def verify_ganesha_version(runner: CommandRunner, host: str) -> str:
    """Run ganesha.nfsd -v remotely and return the release string."""
    out = runner.run(host, ["bash", "-lc", "ganesha.nfsd -v 2>/dev/null || true"])
    for line in out.splitlines():
        if "NFS-Ganesha Release" in line:
            return line.split("=", 1)[-1].strip()
    return ""  # caller treats empty as "not an upstream build"
