# Upstream NFS-Ganesha Testing for IBM Storage Scale
## Project README — what we built, how it works, and why it matters

*Written so anyone on the team — technical or not — can understand the project.*

---

## 📖 The Story (2 minutes)

**IBM Storage Scale** is IBM's flagship parallel file system — the high-performance "digital filing cabinet" used by banks, hospitals, and research labs worldwide. Computers connect to it over the network using **NFS** (Network File System), and the component inside Storage Scale that speaks NFS is **NFS-Ganesha**.

There are two versions of NFS-Ganesha that matter to us:

1. **The IBM-shipped version** (`gpfs.nfs-ganesha`) — the tested, supported build that ships inside IBM Storage Scale's CES (Cluster Export Services) today.
2. **The upstream version** (`nfs-ganesha` `next` branch) — the newest code, updated daily by the upstream project. IBM's future releases are built from this lineage, so *problems found here early are problems customers never see*.

**Our job:** validate tomorrow's NFS-Ganesha against IBM Storage Scale **before** it's integrated and shipped.

Until now, this testing lived in a private cephci fork with real limitations:

- ❌ Only one person could run it
- ❌ The fork was ~3,500 commits behind its base framework
- ❌ Scale testing was tangled into a different product's tooling

**This project** moved that capability into **ceph-qe-zipper** — the internal, pytest-native deploy-and-test framework for Storage Scale — as a first-class feature, and proved it end-to-end on a live cluster in the RDU3 lab.

---

## 🎬 What We Delivered (the short version)

1. A new **deploy-time workflow** in ceph-qe-zipper: on any Storage Scale deployment, it builds upstream NFS-Ganesha from source and swaps it in for IBM's build — with all known integration fixes applied automatically.
2. **9 live tests** that verify the swap and exercise real NFS workloads against it.
3. **13 unit tests** that lock our own automation's behavior (175 unit checks total, all green).
4. A ready-made **deployment context** (one YAML file) describing the full lab topology.
5. **10 integration issues found and fixed live** — each preserved as a small, well-explained commit so nobody hits them again.

**Proof it works:**

```
✅ 9/9 live tests PASSED (11 min 25 s)
✅ 175/175 unit tests green
✅ Ran on 6 live VMs in the RDU3 OpenShift-Virt lab
✅ Upstream V15.14 (next branch) serving on all 3 protocol nodes
```

---

## 🏗️ How It Works

### Before this project

```
   Private cephci fork (nfs_upstream_onecloud branch)
   ├── Scale deploy + upstream build/swap scripts
   ├── 14 suite YAMLs
   └── Only runnable by its owner; far behind its base
```

### After this project

```
   ceph-qe-zipper
   │
   ├── ceph-zypper deploy
   │     1. Provision VMs (OCP-Virt or IBM Cloud VPC)
   │     2. Install IBM Storage Scale (spectrumscale toolkit)
   │     3. NEW: build upstream nfs-ganesha from source,
   │        swap it in on every protocol node, apply
   │        integration fixes, start it
   │     4. Write run.yaml manifest (records ganesha versions)
   │
   ├── ceph-zypper run-tests --suite tests/upstream
   │     Swap verification ×4 + NFS workloads ×5
   │
   └── ceph-zypper teardown
```

### The key concept: testing the upstream lineage

```
   ┌─────────────────────┐            ┌─────────────────────┐
   │   UPSTREAM          │  new code  │   IBM STORAGE SCALE │
   │   nfs-ganesha       │ ─────────► │   ships a tested    │
   │   "next" branch     │  daily     │   build via CES     │
   └─────────────────────┘            └─────────────────────┘
              ▲
              │  THIS PROJECT tests this side:
              │  "Will tomorrow's code work inside
              │   today's Storage Scale?"
```

### Enabling it in a deployment

One block in the deployment context YAML turns it on; nothing changes for
deployments that don't include it:

```yaml
services:
  ces:
    profile: ces-default
    protocols: [nfs]
    address_count: 3
  ganesha:
    upstream:
      enabled: true
      branch: refs/heads/next
      repo: https://github.com/nfs-ganesha/nfs-ganesha.git
```

---

## ▶️ How to Run It

### One-time setup (jump VM)

```bash
# 1. Clone the branch and install
git clone -b upstream-ganesha https://github.com/Harishacharya-redhat/ceph-qe-zipper.git
cd ceph-qe-zipper
python3 -m venv .venv
.venv/bin/pip install --upgrade pip "setuptools<71" wheel
.venv/bin/pip install -e . pytest

# 2. Provide configs/credentials.yaml:
#    ocpvirt: {token, certificate_authority_data}   # from the osp-cred file
#    ssh_private_key: ~/.ssh/scaleci_ed25519

# 3. Sanity check (no cluster needed)
.venv/bin/python -m pytest tests/unit -q        # expect: 175 passed
```

### The full lifecycle — three commands

```bash
# ① DEPLOY — provision 6 VMs, install Scale, build + swap upstream Ganesha
.venv/bin/python -m cli.main deploy \
  --context deployments/infra/scale/scale-ocpvirt-ces-upstream.yaml \
  --env-name my-run \
  --installer-export /path/to/Storage_Scale_6.0.1-install

# (optional) plan first without touching the cloud:
#   ... deploy ... --dry-run

# ② TEST — run the 9 live tests against the running cluster
.venv/bin/python -m cli.main run-tests \
  --context deployments/infra/scale/scale-ocpvirt-ces-upstream.yaml \
  --env-name my-run \
  --suite tests/upstream -m "upstream"

# ③ TEARDOWN — delete everything created for this env
.venv/bin/python -m cli.main teardown \
  --context deployments/infra/scale/scale-ocpvirt-ces-upstream.yaml \
  --env-name my-run --level all
```

### What each stage does

| Stage | What happens | Duration | Expected result |
|-------|-------------|----------|------------------|
| `deploy` | Provision VMs → install Storage Scale → build upstream nfs-ganesha from source → swap it in on all protocol nodes → write the run manifest | ~45–60 min | `Deploy finished ... rc=0` |
| `run-tests` | pytest reads `run.yaml`; the `upstream_ganesha` section activates the `@pytest.mark.upstream` suites (auto-skip when absent) — 4 swap-verification tests, then 5 NFS workload tests | ~11 min | `9 passed` |
| `teardown` | Deletes every resource whose name starts with the env-name — clean lab, no leftovers | ~2 min | `Teardown complete` |

**The whole flow in one sentence:** one command builds a fresh Storage Scale
cluster with tomorrow's NFS-Ganesha swapped in; one command runs nine tests
against it; one command cleans up.

### Operational notes

- Fresh RHEL cloud images ship without dnf repos — the deploy expects
  entitlement certificates/repo files on the nodes (push them during
  bootstrap or pre-stage them).
- In shared lab namespaces, verify the `ces_ip_start` range is not already
  in use by another team's VMs before deploying.
- With CES management disabled after the swap, CES VIPs are assigned
  manually (`mmces` cannot manage upstream-swapped nodes) — tracked as a
  follow-up in the commit message.

---

## 🔧 The 10 Integration Issues We Found and Fixed

| # | Issue | Root cause | Fix |
|---|-------|-----------|-----|
| 1 | 403 provisioning the wrong namespace | SA token scoped to one lab namespace | New tenant profile pointing at the correct namespace |
| 2 | One node's cloud-init secret missing | Race in parallel provision silently skipped a create | Pre-create secrets before deploy |
| 3 | No dnf repos on fresh cloud images | Cloud image ships without subscriptions | Push entitlement certs + repo file to all nodes |
| 4 | rpmbuild wrote to a literal `$PWD` directory | Single-quoted `--define` prevented shell expansion | Shell-expand `$(pwd)` before rpmbuild |
| 5 | Stop-step killed its own SSH session | `pkill -f` pattern matched the wrapper's own cmdline | Bracket the pattern (`ganesha[.]nfsd`) |
| 6 | systemd error 238/STATE_DIRECTORY | CES symlinks `/var/lib/nfs/ganesha` into the shared root | Comment `StateDirectory=` in the unit |
| 7 | RPM install clobbered the CES ganesha.conf | Upstream RPM replaces foreign configs with an example | Restore the `%include` config from rpmsave after install |
| 8 | Recovery-dir permission denied at startup | CES shared-root dirs not owned by the ganesha user | chown the shared-root ganesha dirs |
| 9 | CES VIP collision with another team's VM | `ces_ip_start` range overlapped a live VM in the shared lab | Move to a free address; pick ranges carefully in shared namespaces |
| 10 | Toolkit precheck refuses re-runs after swap | spectrumscale precheck rejects upstream package names | Fixtures tolerate daemon-served exports when CES management is off |

Every fix is a separate, documented commit on the branch.

---

## 📦 What's on the Branch

```
ganesha-upstream-poc
├── library/scale/upstream_ganesha.py      # build + swap library (all fixes baked in)
├── workflows/scale/upstream_ganesha.py    # deploy-time step (no-op when disabled)
├── framework/fixtures/upstream_io.py      # run.yaml fixtures; auto-skip when no swap
├── framework/fixtures/protocol_io.py      # CES-tolerant auth/export fixtures
├── framework/context/{models,loader}.py   # GaneshaUpstreamSpec context support
├── framework/context/run_manifest.py      # patch_run_manifest for deploy-time records
├── tests/upstream/                        # 9 live tests + README
├── tests/unit/test_upstream_ganesha.py    # 13 argv/order-locking unit tests
└── deployments/infra/scale/scale-ocpvirt-ces-upstream.yaml
```

### The lab topology we validated on (RDU3, OpenShift-Virt)

| Node | Role |
|------|------|
| n1, n2, n3 | Storage Scale + CES protocol nodes; run upstream Ganesha |
| n4 | Admin/GUI node (spectrumscale toolkit admin) |
| client-1 | NFS protocol client (mounts via CES VIPs) |
| gpfs-client-1 | Native Scale client (POSIX IO) |

---

## 🌍 Why This Matters

| Before | After |
|--------|-------|
| One-person, fork-bound test flow | Anyone on the team runs it with one command |
| ~3,500 commits behind its base framework | Lives in the current framework by construction |
| Tribal knowledge ("ask the owner") | Fixes and procedures are version-controlled code |
| Issues discovered late, debugged ad hoc | Known issues prevented automatically; new ones unit-tested |

---

## 🔮 Next Steps

1. **Submit the branch** to the `ibmstorage/ceph-qe-zipper` maintainers for merge.
2. **Port the heavier suites** (Connectathon, pynfs, pjdfs) into `tests/workloads/`.
3. **Schedule it** — run against `next` nightly via Jenkins so upstream changes are caught daily.
4. **Follow-up polish** — make deploy resume past the toolkit when an upstream swap already exists (issue #10's clean fix).

---

## 🙏 Credits & Timeline

**Project:** Upstream NFS-Ganesha validation for IBM Storage Scale — proof of concept
**When:** December 2026
**Where:** IBM RDU3 lab (OpenShift Virtualization), 6 VMs, Storage Scale 6.0.1
**Who:** Harish Achar (NFS & CephFS QE) — building on Arun Ravindranath's downstream CI work and the ceph-qe-zipper framework by Pragadeeswaran Sathyanarayanan.

**Result:** ✅ Complete — 9/9 live tests passing, 10 integration issues fixed, all work documented on the branch.

---

*Deep technical references: `UPSTREAM-GANESHA-GUIDE.md` (17-error build guide) · `tests/upstream/README.md` (suite run instructions) · `POC-STATUS.html` (final dashboard).*
