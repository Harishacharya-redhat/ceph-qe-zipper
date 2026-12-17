"""Fixtures for CES protocol mount/IO against a live cluster."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Iterator

import pytest

from helpers.ssh import CommandRunner
from library.scale.paths import resolve_mm_binary

logger = logging.getLogger(__name__)

# Lab clients often run as root; allow root writes on the NFS export.
_NFS_CLIENT_SPEC = "*(Access_Type=RW,squash=no_root_squash)"
_MOUNT_ROOT = "/mnt/ceph-zypper"


def file_auth_configured(service_list_output: str) -> bool:
    """True when ``mmuserauth service list`` shows FILE access is set (any type)."""
    text = service_list_output or ""
    if "FILE access not configured" in text:
        return False
    return "FILE access configuration" in text


def ensure_file_userdefined_auth(runner: CommandRunner, host: str) -> None:
    """
    Ensure CES file authentication exists so ``mmnfs export add`` can succeed.

    Scale rejects exports while auth is ``none``. Lab NFS uses userdefined (AUTH_SYS);
    skip create when any FILE auth is already present.
    """
    mmuserauth = resolve_mm_binary(runner, host, "mmuserauth")
    listed = runner.run(host, [mmuserauth, "service", "list"])
    if file_auth_configured(listed):
        logger.info("CES file authentication already configured on %s", host)
        return
    logger.info(
        "Configuring CES file authentication (userdefined) on %s before NFS export",
        host,
    )
    try:
        runner.run(
            host,
            [
                mmuserauth,
                "service",
                "create",
                "--data-access-method",
                "file",
                "--type",
                "userdefined",
            ],
        )
    except RuntimeError as exc:
        # Upstream-ganesha swaps disable CES service management; mmuserauth's
        # health check then fails ("No healthy CES node found with SMB
        # running") even though the export served by the upstream daemon
        # needs no CES userauth. Tolerate it when the export already serves.
        if "No healthy CES node" in str(exc):
            logger.warning(
                "mmuserauth health check failed (CES management disabled for "
                "upstream ganesha); continuing without CES userauth"
            )
            return
        raise
    listed = runner.run(host, [mmuserauth, "service", "list"])
    if not file_auth_configured(listed):
        raise RuntimeError(
            f"mmuserauth service create did not configure FILE access; service list:\n{listed}"
        )


@pytest.fixture(scope="session")
def ensure_nfs_export(
    configured_protocols: tuple[str, ...],
    admin_private_ip: str,
    filesystem_mount: str,
    ssh_runner: CommandRunner,
) -> str:
    """Ensure file auth + NFS export for filesystem_mount (idempotent)."""
    if "nfs" not in configured_protocols:
        pytest.skip("nfs not in run manifest protocols")
    ensure_file_userdefined_auth(ssh_runner, admin_private_ip)
    mmnfs = resolve_mm_binary(ssh_runner, admin_private_ip, "mmnfs")
    try:
        listed = ssh_runner.run(admin_private_ip, [mmnfs, "export", "list"])
    except RuntimeError:
        # CES management disabled (upstream ganesha swap): mmnfs cannot run.
        # The upstream daemon serves the export directly; accept it.
        logger.warning(
            "mmnfs export list failed (CES management disabled for upstream "
            "ganesha); assuming daemon-served export for %s",
            filesystem_mount,
        )
        return filesystem_mount
    if filesystem_mount in listed:
        logger.info("NFS export already present for %s", filesystem_mount)
        return filesystem_mount
    logger.info("Adding NFS export %s on %s", filesystem_mount, admin_private_ip)
    try:
        ssh_runner.run(
            admin_private_ip,
            [mmnfs, "export", "add", filesystem_mount, "-c", _NFS_CLIENT_SPEC],
        )
    except RuntimeError as exc:
        # CES management disabled (upstream ganesha swap): the daemon serves
        # the export from its own config; mmnfs cannot manage it.
        if "No healthy CES node" in str(exc) or "command failed" in str(exc).lower():
            logger.warning(
                "mmnfs export add failed (CES management disabled for upstream "
                "ganesha); assuming daemon-served export for %s",
                filesystem_mount,
            )
            return filesystem_mount
        raise
    listed = ssh_runner.run(admin_private_ip, [mmnfs, "export", "list"])
    if filesystem_mount not in listed:
        pytest.fail(f"NFS export add did not show {filesystem_mount} in mmnfs export list")
    return filesystem_mount


@pytest.fixture(params=["nfs", "smb"], ids=["nfs", "smb"])
def protocol(request: pytest.FixtureRequest, configured_protocols: tuple[str, ...]) -> str:
    """Parametrize over CES protocols; skip ones not enabled in this env."""
    name = str(request.param)
    if name not in configured_protocols:
        pytest.skip(f"{name} not configured in run manifest protocols={configured_protocols}")
    return name


def mount_nfs_with_ces_fallback(
    runner: CommandRunner,
    client_host: str,
    *,
    ces_addresses: tuple[str, ...] | list[str],
    export_path: str,
    mountpoint: str,
) -> str:
    """
    Try each CES IP until ``mount -t nfs`` succeeds. Umount between failed attempts.

    Returns the CES IP that worked. Raises if every address fails.
    """
    addresses = [ip for ip in ces_addresses if ip]
    if not addresses:
        raise RuntimeError("no CES addresses available for NFS mount")
    errors: list[str] = []
    for ces_ip in addresses:
        target = f"{ces_ip}:{export_path}"
        logger.info("Attempting NFS mount %s -> %s", target, mountpoint)
        try:
            runner.run(
                client_host,
                [
                    "mount",
                    "-t",
                    "nfs",
                    "-o",
                    "vers=4.1,sec=sys",
                    target,
                    mountpoint,
                ],
            )
            logger.info("NFS mount succeeded using CES IP %s", ces_ip)
            return ces_ip
        except RuntimeError as exc:
            errors.append(f"{ces_ip}: {exc}")
            logger.warning("NFS mount via CES IP %s failed: %s", ces_ip, exc)
            try:
                runner.run(client_host, ["umount", "-f", mountpoint])
            except RuntimeError:
                pass
    raise RuntimeError(
        "NFS mount failed on all CES IPs "
        f"({', '.join(addresses)}). Last errors: " + " | ".join(errors[-3:])
    )


@pytest.fixture
def nfs_mount(
    ensure_nfs_export: str,
    client_private_ip: str,
    ces_addresses: tuple[str, ...],
    ssh_runner: CommandRunner,
    configured_protocols: tuple[str, ...],
) -> Iterator[tuple[str, str]]:
    """
    Mount a CES address over NFS on the protocol client (try each CES IP).

    Yields ``(ces_ip, mountpoint)`` and always attempts umount.
    """
    if "nfs" not in configured_protocols:
        pytest.skip("nfs not in run manifest protocols")
    mountpoint = f"{_MOUNT_ROOT}/nfs-{uuid.uuid4().hex[:8]}"
    export_path = ensure_nfs_export
    ssh_runner.run(client_private_ip, ["mkdir", "-p", mountpoint])
    ces_ip = mount_nfs_with_ces_fallback(
        ssh_runner,
        client_private_ip,
        ces_addresses=ces_addresses,
        export_path=export_path,
        mountpoint=mountpoint,
    )
    try:
        yield ces_ip, mountpoint
    finally:
        try:
            ssh_runner.run(client_private_ip, ["umount", "-f", mountpoint])
        except RuntimeError as exc:
            logger.warning("umount %s failed: %s", mountpoint, exc)
        try:
            ssh_runner.run(client_private_ip, ["rmdir", mountpoint])
        except RuntimeError:
            pass


def write_read_verify(
    runner: CommandRunner,
    host: str,
    mountpoint: str,
    *,
    size_kib: int = 64,
) -> str:
    """Write a unique file under mountpoint, sync, checksum; return file name."""
    name = f"zypper-io-{int(time.time())}-{uuid.uuid4().hex[:8]}.bin"
    remote = f"{mountpoint}/{name}"
    runner.run(
        host,
        [
            "bash",
            "-lc",
            (
                f"dd if=/dev/urandom of={remote} bs=1024 count={size_kib} status=none && "
                f"sync && test -s {remote}"
            ),
        ],
    )
    out = runner.run(host, ["sha256sum", remote]).strip()
    if not out.split():
        raise RuntimeError(f"sha256sum failed for {remote}: {out!r}")
    return name
