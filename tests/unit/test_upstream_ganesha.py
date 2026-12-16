"""Unit tests for the upstream-ganesha library (no cloud, no SSH).

Locks the swap sequence argv and the integration-fix scripts the same way
``test_scale_verbs.py`` locks spectrumscale verbs.
"""

from __future__ import annotations

import pytest

from helpers.ssh import RecordingRunner
from library.scale.upstream_ganesha import UpstreamGanesha, UpstreamGaneshaError


class StubRunner(RecordingRunner):
    """RecordingRunner that returns canned stdout per call."""

    def __init__(self) -> None:
        super().__init__()
        self.responses: list[str] = []

    def run(self, host: str, argv: list[str], *, secret: bool = False, action: str = "") -> str:
        if (
            not isinstance(argv, list)
            or not argv
            or not all(isinstance(part, str) and part for part in argv)
        ):
            raise TypeError("commands must be a non-empty argv list")
        with self._lock:
            self.calls.append((host, list(argv)))
        if self.responses:
            return self.responses.pop(0)
        return ""

    @property
    def commands(self) -> list[str]:
        return [" ".join(argv) for _host, argv in self.calls]


@pytest.fixture()
def runner() -> StubRunner:
    return StubRunner()


@pytest.fixture()
def ganesha(runner: StubRunner) -> UpstreamGanesha:
    return UpstreamGanesha(runner, "10.0.0.1")


def test_version_parses_release(runner: StubRunner, ganesha: UpstreamGanesha) -> None:
    runner.responses.append("NFS-Ganesha Release = V15.14\ncompiled on Dec 8 2026")
    assert ganesha.version() == "V15.14"


def test_version_rejects_unparseable(runner: StubRunner, ganesha: UpstreamGanesha) -> None:
    runner.responses.append("some unexpected output")
    with pytest.raises(UpstreamGaneshaError):
        ganesha.version()


def test_clone_includes_submodule_sync(runner: StubRunner, ganesha: UpstreamGanesha) -> None:
    ganesha.clone_source()
    joined = "\n".join(runner.commands)
    assert "git submodule update --init --recursive" in joined
    assert "git fetch --depth=1" in joined


def test_build_uses_fsal_gpfs_and_dbus(runner: StubRunner, ganesha: UpstreamGanesha) -> None:
    ganesha.build()
    joined = "\n".join(runner.commands)
    assert "-DUSE_FSAL_GPFS=ON" in joined
    assert "-DUSE_DBUS=ON" in joined
    assert "libfsalgpfs.so" in joined


def test_package_checks_both_rpm_trees(runner: StubRunner, ganesha: UpstreamGanesha) -> None:
    ganesha.package_rpms()
    joined = "\n".join(runner.commands)
    assert "x86_64/*.rpm noarch/*.rpm" in joined


def test_unit_fix_adds_pidfile_drops_runtimedir(
    runner: StubRunner, ganesha: UpstreamGanesha
) -> None:
    ganesha.fix_systemd_unit()
    joined = "\n".join(runner.commands)
    assert "/^RuntimeDirectory=/d" in joined
    assert "PIDFile=/run/ganesha/ganesha.pid" in joined
    # StateDirectory must be commented: CES symlinks it into the shared root
    # and systemd fails with 238/STATE_DIRECTORY otherwise.
    assert "s/^StateDirectory=nfs/ganesha/#StateDirectory=nfs/ganesha/" in joined


def test_install_restores_ces_config(runner: StubRunner, ganesha: UpstreamGanesha) -> None:
    ganesha.install_upstream_rpms()
    joined = "\n".join(runner.commands)
    assert "restored-CES-config" in joined
    assert "ganesha.conf.rpmsave" in joined


def test_pid_dir_uses_tmpfiles_d(runner: StubRunner, ganesha: UpstreamGanesha) -> None:
    ganesha.ensure_pid_dir()
    joined = "\n".join(runner.commands)
    assert "/etc/tmpfiles.d/ganesha.conf" in joined


def test_evict_targets_ibm_rpms_only(runner: StubRunner, ganesha: UpstreamGanesha) -> None:
    ganesha.evict_ibm_rpms()
    joined = "\n".join(runner.commands)
    for rpm in ("gpfs.nfs-ganesha", "gpfs.nfs-ganesha-gpfs", "gpfs.nfs-ganesha-utils"):
        assert rpm in joined
    assert "--nodeps" in joined


def test_install_requires_upstream_binary(runner: StubRunner, ganesha: UpstreamGanesha) -> None:
    ganesha.install_upstream_rpms()
    joined = "\n".join(runner.commands)
    assert "test -x /usr/bin/ganesha.nfsd" in joined


def test_start_verifies_port_and_active(runner: StubRunner, ganesha: UpstreamGanesha) -> None:
    ganesha.start_and_verify()
    joined = "\n".join(runner.commands)
    assert "systemctl is-active nfs-ganesha" in joined
    assert ":2049" in joined


def test_build_and_swap_full_sequence(runner: StubRunner, ganesha: UpstreamGanesha) -> None:
    # 11 executed steps pop responses; version() (12th call) reads the release
    runner.responses = [""] * 11 + ["NFS-Ganesha Release = V15.14"]
    version = ganesha.build_and_swap()
    assert version == "V15.14"
    commands = runner.commands
    # ordering guarantees: evict before install, unit fix before start
    evict_idx = next(i for i, c in enumerate(commands) if "rpm -e --nodeps" in c)
    install_idx = next(i for i, c in enumerate(commands) if "dnf install -y x86_64" in c)
    unit_idx = next(i for i, c in enumerate(commands) if "PIDFile=" in c)
    start_idx = next(i for i, c in enumerate(commands) if "systemctl start nfs-ganesha" in c)
    assert evict_idx == 5 and install_idx == 6 and unit_idx == 9 and start_idx == 10
    assert evict_idx < install_idx < unit_idx < start_idx


def test_cfg_mig_patch_is_idempotent(runner: StubRunner, ganesha: UpstreamGanesha) -> None:
    ganesha.patch_cfg_mig()
    joined = "\n".join(runner.commands)
    assert "nfs-ganesha-gpfs-15" in joined
    # exit 0 guard when already patched
    assert "grep -q 'nfs-ganesha-gpfs-15' \"$F\" && exit 0" in joined
