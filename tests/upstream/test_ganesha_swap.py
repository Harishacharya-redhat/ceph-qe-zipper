"""Upstream Ganesha swap verification against a live Scale cluster.

These activate only when the deployment ran the upstream-ganesha workflow
(``services.ganesha.upstream.enabled: true`` in the context YAML, which the
deploy flow records in ``run.yaml`` as ``upstream_ganesha.enabled``).
"""

from __future__ import annotations

import pytest

from framework.fixtures.upstream_io import (
    ganesha_admin_ip,
    ganesha_versions,
    upstream_ganesha_info,
    verify_ganesha_version,
)
from helpers.ssh import CommandRunner


@pytest.mark.upstream
@pytest.mark.scale
@pytest.mark.nfs
def test_upstream_binary_is_serving(
    ganesha_admin_ip: str,
    ganesha_versions: dict[str, str],
    ssh_runner: CommandRunner,
) -> None:
    """The running daemon on the admin node reports an upstream release."""
    live = verify_ganesha_version(ssh_runner, ganesha_admin_ip)
    assert live, "ganesha.nfsd -v returned no release string"
    first_version = next(iter(ganesha_versions.values()))
    assert live == first_version, f"manifest says {first_version}, node reports {live}"
    assert live.startswith("V"), f"unexpected release format: {live!r}"


@pytest.mark.upstream
@pytest.mark.scale
@pytest.mark.nfs
def test_upstream_not_ibm_build(ganesha_admin_ip: str, ssh_runner: CommandRunner) -> None:
    """IBM's package is evicted; the upstream package owns /usr/bin."""
    out = ssh_runner.run(
        ganesha_admin_ip,
        ["bash", "-lc", "rpm -q gpfs.nfs-ganesha >/dev/null 2>&1; echo $?"],
    ).strip()
    assert out == "1", "gpfs.nfs-ganesha RPM still installed — evict step failed"
    owner = ssh_runner.run(
        ganesha_admin_ip,
        ["bash", "-lc", "rpm -qf /usr/bin/ganesha.nfsd 2>/dev/null || echo none"],
    ).strip()
    assert owner.startswith("nfs-ganesha-"), f"/usr/bin/ganesha.nfsd owned by {owner!r}"


@pytest.mark.upstream
@pytest.mark.scale
@pytest.mark.nfs
def test_nfs_port_serving(ganesha_admin_ip: str, ssh_runner: CommandRunner) -> None:
    """Port 2049 is listening and a ganesha process serves it.

    Checks the socket and process rather than ``systemctl is-active``: the
    upstream daemon may be started by the swap workflow outside systemd when
    CES management is disabled (the toolkit refuses upstream RPMs).
    """
    listening = ssh_runner.run(
        ganesha_admin_ip,
        ["bash", "-lc", "ss -tln | grep ':2049 ' | wc -l"],
    ).strip()
    assert listening != "0", "nothing listening on 2049"
    proc = ssh_runner.run(
        ganesha_admin_ip,
        ["bash", "-lc", "ps -C ganesha.nfsd --no-headers | wc -l"],
    ).strip()
    assert proc != "0", "no ganesha.nfsd process running"


@pytest.mark.upstream
@pytest.mark.scale
@pytest.mark.nfs
def test_ganesha_log_clean_start(
    ganesha_admin_ip: str, upstream_ganesha_info: dict, ssh_runner: CommandRunner
) -> None:
    """No FATAL/CRIT entries since the service last started."""
    del upstream_ganesha_info  # fixture gates the marker; content unused here
    since = ssh_runner.run(
        ganesha_admin_ip,
        ["bash", "-lc", "systemctl show nfs-ganesha -p ActiveEnterTimestamp --value"],
    ).strip()
    assert since, "could not read service start time"
    fatal = ssh_runner.run(
        ganesha_admin_ip,
        ["bash", "-lc", "journalctl -u nfs-ganesha --since '{}' | grep -ciE 'FATAL|CRIT' || true".format(since)],
    ).strip()
    assert fatal == "0", f"{fatal} FATAL/CRIT entries in journal since {since}"
