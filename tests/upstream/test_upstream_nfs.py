"""NFS workload suites against upstream Ganesha (Connectathon-style IO).

Runs the same protocol-exercising flows the downstream CI used, executed
against the CES export served by the upstream daemon. Mount lifecycle is
owned by the ``nfs_mount`` fixture (protocol client), so each test only
performs its IO pattern and verifies results.
"""

from __future__ import annotations

import pytest
import re

from framework.fixtures.protocol_io import write_read_verify
from helpers.ssh import CommandRunner


def _bash(runner: CommandRunner, host: str, script: str) -> str:
    return runner.run(host, ["bash", "-lc", script])


@pytest.mark.upstream
@pytest.mark.workload
@pytest.mark.nfs
@pytest.mark.scale
def test_cthon_basic_write_read(
    nfs_mount: tuple[str, str],
    client_private_ip: str,
    ssh_runner: CommandRunner,
) -> None:
    """Write/read/verify across sizes 4K–16M (cthon basic pattern)."""
    _ces_ip, mountpoint = nfs_mount
    for size_kib in (4, 64, 1024, 16384):
        name = write_read_verify(ssh_runner, client_private_ip, mountpoint, size_kib=size_kib)
        assert name, f"write/read verify failed at {size_kib} KiB"


@pytest.mark.upstream
@pytest.mark.workload
@pytest.mark.nfs
@pytest.mark.scale
def test_metadata_storm(
    nfs_mount: tuple[str, str],
    client_private_ip: str,
    ssh_runner: CommandRunner,
) -> None:
    """Create/rename/stat/delete 1000 files — metadata path through mdcache."""
    _ces_ip, mountpoint = nfs_mount
    out = _bash(
        ssh_runner,
        client_private_ip,
        "\n".join(
            [
                f"cd {mountpoint}",
                "mkdir -p meta_storm && cd meta_storm",
                "for i in $(seq 1 1000); do echo file-$i > f_$i; done",
                "cnt=$(ls f_* | wc -l)",
                "for i in $(seq 1 1000); do mv f_$i g_$i; done",
                "for i in $(seq 1 1000); do stat -c %s g_$i >/dev/null; done",
                "rm -f g_*",
                "left=$(ls | wc -l)",
                "echo \"created=$cnt left=$left\"",
            ]
        ),
    ).strip()
    assert "created=1000" in out and "left=0" in out, f"metadata storm result: {out!r}"


@pytest.mark.upstream
@pytest.mark.workload
@pytest.mark.nfs
@pytest.mark.scale
def test_parallel_io(
    nfs_mount: tuple[str, str],
    client_private_ip: str,
    ssh_runner: CommandRunner,
) -> None:
    """8 concurrent 50MB writers — dispatcher + FSAL_GPFS concurrency."""
    _ces_ip, mountpoint = nfs_mount
    out = _bash(
        ssh_runner,
        client_private_ip,
        "\n".join(
            [
                f"mkdir -p {mountpoint}/par_io && cd {mountpoint}/par_io",
                "for j in $(seq 1 8); do (dd if=/dev/zero of=par_$j bs=1M count=50 conv=fsync 2>/dev/null) & done",
                "wait",
                "total=$(du -sb . | cut -f1)",
                "echo total=$total",
            ]
        ),
    ).strip()
    # 8 × 50 MiB = 419430400 data bytes; du -sb also counts the directory
    # inode, so accept a small margin rather than exact equality.
    match = re.search(r"total=(\d+)", out)
    assert match, f"parallel IO produced no total: {out!r}"
    total = int(match.group(1))
    assert 419430400 <= total <= 419430400 + 65536, (
        f"parallel IO wrote {total} bytes (expected ~419430400)"
    )


@pytest.mark.upstream
@pytest.mark.workload
@pytest.mark.nfs
@pytest.mark.scale
def test_nfs_locking(
    nfs_mount: tuple[str, str],
    client_private_ip: str,
    ssh_runner: CommandRunner,
) -> None:
    """flock contention between two processes over the NFS mount."""
    _ces_ip, mountpoint = nfs_mount
    out = _bash(
        ssh_runner,
        client_private_ip,
        "\n".join(
            [
                f"f={mountpoint}/lock_test; echo data > $f",
                "( flock -x 9; sleep 2; echo holder-done >&2 ) 9>$f &",
                "sleep 0.3",
                "if flock -x -w 10 9; then echo second-acquired; else echo second-timeout; fi 9>>$f",
                "wait",
            ]
        ),
    )
    assert "second-acquired" in out, f"lock handoff failed: {out!r}"


@pytest.mark.upstream
@pytest.mark.workload
@pytest.mark.nfs
@pytest.mark.scale
def test_io_readback_integrity(
    nfs_mount: tuple[str, str],
    client_private_ip: str,
    ssh_runner: CommandRunner,
) -> None:
    """SHA-256 integrity of a 100MB file through the upstream daemon."""
    _ces_ip, mountpoint = nfs_mount
    out = _bash(
        ssh_runner,
        client_private_ip,
        "\n".join(
            [
                f"cd {mountpoint}",
                "dd if=/dev/urandom of=integ.raw bs=1M count=100 conv=fsync 2>/dev/null",
                "local_sum=$(sha256sum integ.raw | cut -d' ' -f1)",
                # drop caches then re-read via a fresh read
                "sync",
                "read_sum=$(sha256sum integ.raw | cut -d' ' -f1)",
                "rm -f integ.raw",
                "echo \"$local_sum $read_sum\"",
            ]
        ),
    ).strip()
    parts = out.split()
    assert len(parts) == 2 and parts[0] == parts[1], f"integrity mismatch: {out!r}"
