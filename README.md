# ceph-qe-zypper

Pytest-native framework to **deploy**, **test**, and **tear down** an IBM Storage Scale cluster on **IBM Cloud VPC** or **OpenShift Virtualization (KubeVirt)**, then exercise CES protocols (NFS and SMB in the first live suites).

```bash
# Dry-run (FakeCloudProvider + RecordingRunner — no IBM Cloud or SSH)
ceph-zypper deploy \
  --context deployments/infra/scale/scale-ibm-vpc-ces.yaml \
  --env-name my-run \
  --dry-run \
  --installer-export nfs.lab.example:/export/scale

# Live deploy from an installer already on this machine.
# --ssh-public-key (repeatable) installs local .pub keys on every VSI
# so your laptop can SSH even when that key is not in IBM Cloud.
ceph-zypper deploy \
  --context deployments/infra/scale/scale-ibm-vpc-ces.yaml \
  --env-name my-run \
  --installer-export /path/to/Storage_Scale_Advanced-6.0.1.2-x86_64-Linux-install \
  --ssh-public-key /path/to/keys/ssh/sunnagar.pub

# Or a folder. Pass --installer-filename when the folder holds more than one installer.
ceph-zypper deploy \
  --context deployments/infra/scale/scale-ibm-vpc-ces.yaml \
  --env-name my-run \
  --installer-source local \
  --installer-export /path/to/scale-installers \
  --installer-filename Storage_Scale_Advanced-6.0.1.2-x86_64-Linux-install

ceph-zypper run-tests \
  --context deployments/infra/scale/scale-ibm-vpc-ces.yaml \
  --env-name my-run \
  -m sanity

ceph-zypper teardown \
  --env-name my-run \
  --level all

# Progress: plan + preflight, parallel VSI create, status/SSH wait logs
# Default reuses matching VSI/IP names (continue). --fresh tears down then recreates.
# --log-file always DEBUG; --ssh-log summary (announce + 30s Still running + response) | full (live stdout/stderr)
ceph-zypper deploy ... --log-file work/context/my-run/deploy.log
ceph-zypper deploy ... --fresh
```

Live deploy: plan/preflight → create tagged VSIs in parallel (or reuse existing names) → inject local SSH pubs → OS prereqs → copy the installer onto the admin node → silent install → `spectrumscale` toolkit → write `work/context/<env>/run.yaml`. `--fresh` deletes `{env}-*` first. Teardown `--level all` deletes resources whose names start with the env prefix.

## Install

Python 3.12. Two paths — see [docs/getting-started.md](docs/getting-started.md).

**Operator** (run `ceph-zypper` only — no lint toolchain):

```bash
python3.12 -m venv .venv
source .venv/bin/activate
make install
```

**Developer** (edit the repo, commit, match CI):

```bash
python3.12 -m venv .venv
source .venv/bin/activate
make install-dev
make test-unit
make check
```

`make check` runs pre-commit on the whole tree: YAML and JSON hygiene, black, isort, ruff, mypy, bandit, unit tests, and a load of every file under `deployments/`. Bandit failures fail the run. CI (`.github/workflows/ci.yml`) runs the same tools on pull requests. Operators do not need `make check`.

Documentation updates are required in the same change as the code. See [CONTRIBUTING.md](CONTRIBUTING.md#documentation-priority).

## What a context describes

One cluster spec drives install. High availability is data on that spec, not a second code path.

| Field | Role |
|-------|------|
| `nodes[].roles` | `quorum`, `manager`, `admin`, `nsd`, `protocol`, `gui` |
| `nodes[].failure_group` | NSD failure group. Replica 2 needs two groups. |
| `filesystem.nsd_access` | `local` (default, shared-nothing / VPC) or `shared` (dual-attach LUNs → NSD `-s`). |
| `filesystem.data_replicas` | `1` or `2`. Applied after `spectrumscale deploy` via `mmchfs`/`mmrestripefs`. Replica 2 needs ≥2 failure groups. |
| `services.ces.protocols` | `nfs`, `smb`, `s3` |
| `services.ces.address_count` | Must equal the number of protocol nodes |

Shipped examples:

- [`deployments/infra/scale/scale-ibm-vpc-ces.yaml`](deployments/infra/scale/scale-ibm-vpc-ces.yaml) — four nodes, three protocol nodes, GUI on `n4`, replicas 2 (IBM Cloud)
- [`deployments/infra/scale/scale-ibm-vpc.yaml`](deployments/infra/scale/scale-ibm-vpc.yaml) — one protocol node, replica 1 (IBM Cloud)
- [`deployments/infra/scale/scale-ocpvirt-ces.yaml`](deployments/infra/scale/scale-ocpvirt-ces.yaml) — same HA layout on OCP Virtualization (KubeVirt)

Profiles live in [`configs/configuration.yaml`](configs/configuration.yaml); shared OCP Virt defaults in [`configs/infra.yaml`](configs/infra.yaml). Copy [`configs/credentials.yaml.example`](configs/credentials.yaml.example) to `configs/credentials.yaml`.

**IBM Cloud:** set `accounts.ibm_qe.ibmcloud.api_key` from the ceph-qe-interop credentials file. Lab VPC settings are already `qe_eu`. Deploy SSHs with the private key that matches the VPC key `ci-user-rsa-fips` (`ssh_private_key` or `--ssh-private-key`).

**OCP Virt:** set `ocpvirt.token` (+ CA). Run from the OCP jump host. Use the `scale-ocpvirt-ces.yaml` context. Lab profile: `credentials.yaml` → `ocpvirt.namespace`, or CLI `--ocpvirt-namespace`, else context `infra_profile`. Teardown with the same `--context` / profile or `--infra ocpvirt`.

Put the Scale self-extracting installer on this machine and pass that file or its folder as `--installer-export`. An NFS share (`scale_installer.nfs_server`) or an HTTP URL still works when `--installer-source` is `nfs` or `http`. Extra operator keys go in `ssh_authorized_keys` or `--ssh-public-key`; those `.pub` lines are appended on every Scale and client host after create.

The shipped contexts install the pinned Developer Edition package (`scale-6.0-toolkit`). A dev or nightly build uses the same topology and a different profile:

```bash
ceph-zypper deploy \
  --context deployments/infra/scale/scale-ibm-vpc-ces.yaml \
  --env-name my-dev \
  --scale-profile scale-6.0-dev \
  --installer-export nfs.lab.example:/export/scale-dev \
  --installer-filename Storage_Scale_Developer-6.0.2.0-dev.install
```

What Storage Scale is, which editions exist, and how clients consume a cluster is in [docs/storage-scale.md](docs/storage-scale.md).

## Layout

See [MODULES.md](MODULES.md) for import rules. Scale commands are methods on `library/scale`. An unknown verb raises `UnsupportedScaleCommand` before any SSH call. Workflows pass an argv list and never a shell string.

How the pieces connect (Mermaid flow diagrams): [docs/high-level-architecture.md](docs/high-level-architecture.md).

Further reading: [docs/getting-started.md](docs/getting-started.md), [docs/storage-scale.md](docs/storage-scale.md), [docs/scale-install.md](docs/scale-install.md), [docs/inventory-and-teardown.md](docs/inventory-and-teardown.md), [docs/ces-protocols.md](docs/ces-protocols.md), [CONTRIBUTING.md](CONTRIBUTING.md).
