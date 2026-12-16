# 🚀 Testing Tomorrow's NFS Today: How We Built a Robot That Tests IBM's Next File Server

### A complete guide for absolutely anyone — no technical background needed

---

## 📖 The Story (read this first — it's 2 minutes)

**Imagine you work at a car company.** Your team builds the engines. Before a new engine can go into customers' cars, another team — yours — has to test it on a test track: drive it hard, check the brakes, measure everything.

**That's exactly what we did — but for software.**

IBM has a product called **IBM Storage Scale** (a giant, super-fast digital filing cabinet used by banks, hospitals, and scientists). Computers connect to it over a network using a language called **NFS** (Network File System — think of it as a universal plug that lets any computer read and write to the shared cabinet).

The part of Storage Scale that "speaks NFS" is a piece of software called **NFS-Ganesha**.

Here's the interesting part: **there are TWO versions of NFS-Ganesha:**

1. **The IBM version** — the safe, tested one shipped to customers today
2. **The "upstream" version** — the newest code being written *right now* by the open-source community, with tomorrow's features and fixes

Our job: **test the brand-new version against IBM Storage Scale BEFORE it ships to customers** — so that when IBM says "this is ready," they know it's true.

Until now, that testing was done by one person (our colleague Arun) using a private, complicated setup that:
- ❌ Only he could run
- ❌ Was 3,500+ updates behind the main project (like having an old map for a new city)
- ❌ Was tangled together with a completely different product's testing tools

**What we did:** we rebuilt the whole thing on a modern, shared foundation — and proved it works, end to end, on real machines.

---

## 🎬 What Actually Happened (the short version)

1. We took an open-source testing framework called **ceph-qe-zipper** (think: a well-organized workshop where tests live)
2. We taught it a brand-new skill: **"swap in tomorrow's NFS-Ganesha and test it"**
3. We ran it on **6 real computers** in IBM's lab
4. **All 9 tests passed** ✅

Along the way we found and fixed **10 real problems** — each one a puzzle that would have stopped a less stubborn team.

---

## 🏗️ The Architecture (with pictures — no jargon)

### The old world (before)

```
                    ┌──────────────────────────────┐
                    │   Arun's private copy of     │
                    │   old testing tools          │
                    │                              │
                    │  • Only Arun can run it      │
                    │  • 3,500 versions behind     │
                    │  • Mixed with Ceph tools     │
                    └──────────────────────────────┘
                       "Does anyone else know
                        how to run this?"
                                  │
                                  ▼
                        (many manual steps,
                         lots of tribal knowledge)
```

### The new world (after)

```
   Anyone on the team                    The shared framework
   (or a scheduled robot)                    (ceph-qe-zipper)
        │                                          │
        │   ONE simple command                     │
        └────────────► ceph-zypper deploy ────────►│
                       ceph-zypper run-tests       │
                       ceph-zypper teardown        │
                                                  │
                    ┌─────────────────────────────┴─────────┐
                    │                                       │
                    ▼                                       ▼
        ┌─────────────────────┐              ┌──────────────────────────┐
        │  BUILD PHASE        │              │  TEST PHASE              │
        │                     │              │                          │
        │  1. Create 6 fresh  │              │  Check the new version   │
        │    computers in the │    hands     │  is actually running     │
        │    IBM lab          │   off to ──► │  ✓ it answers correctly  │
        │  2. Install IBM     │              │  ✓ old version evicted   │
        │    Storage Scale    │              │  ✓ no errors in logs     │
        │  3. Build TOMORROW'S│              │                          │
        │    NFS-Ganesha from │              │  Hammer it with real     │
        │    source code      │              │  work:                   │
        │  4. Swap it in,     │              │  ✓ write & read files    │
        │    replacing IBM's  │              │  ✓ 1000-file storm       │
        │    version          │              │  ✓ 8 parallel writers    │
        │                     │              │  ✓ file locking          │
        │                     │              │  ✓ data integrity        │
        └─────────────────────┘              └──────────────────────────┘
```

### What "upstream" means (the key concept)

```
   ┌─────────────────────┐         ┌─────────────────────┐
   │   THE COMMUNITY     │ writes  │   IBM's PRODUCT     │
   │                     │ ──────► │                     │
   │   nfs-ganesha       │  new    │  Storage Scale      │
   │   "next" branch     │  code   │  ships a tested     │
   │                     │  daily  │  version to         │
   │   FREE, OPEN,       │         │  customers          │
   │   EVERYONE'S        │         │                     │
   │   TOMORROW          │         │   TODAY             │
   └─────────────────────┘         └─────────────────────┘

              OUR JOB: test the arrow.
        "Will tomorrow's code work
         inside today's IBM product?"
```

---

## 🔧 The 10 Problems We Solved (a debugging story)

Every great project is really a story of things going wrong and getting fixed. Here are ours — translated to plain English:

| # | What broke | Why it happened | How we fixed it |
|---|-----------|-----------------|-----------------|
| 1 | Access denied to the lab's computers | Our security pass only worked on one floor of the building | Got access to the right floor (namespace) |
| 2 | One computer didn't get its startup instructions | A race condition — two processes tripping over each other | Created the instructions beforehand |
| 3 | The fresh computers had no software catalog | They ship empty on purpose (security) | Copied the catalog (entitlement certificates) onto all 6 machines |
| 4 | Package builder wrote files to a folder literally named `$PWD` | A quote-mark typo meant the computer took the name literally instead of "this folder" | Fixed the quoting; now it expands correctly |
| 5 | A "stop everything" command killed ITSELF | The stop-command searched for processes by name — and its own name matched! | Changed the name search so it can't match itself |
| 6 | The service refused to start with a mysterious error 238 | IBM links a folder to a shared location; the service manager couldn't handle the link | Told the service manager to skip that folder |
| 7 | Installing the new version wiped the settings file | Software installers overwrite "foreign" configs with examples | Restore the real settings right after every install |
| 8 | The new version couldn't save its recovery notes | Permission problem — the recovery folder was owned by someone else | Gave the new version's user ownership of the folder |
| 9 | One of our 3 "fake addresses" belonged to ANOTHER team's computer | The lab is shared; we picked an address already in use | Found a free address and used it instead |
| 10 | The re-test wouldn't run because IBM's installer saw the new version and objected | IBM's installer only expects IBM's packages — ours are "foreign" | Taught the test setup to accept a directly-served configuration |

**Every single fix is saved as a small, well-explained change (a "commit") in our shared code** — so nobody ever hits these problems again.

---

## 📦 What We Actually Delivered

On a public branch anyone can use:

```
Our branch: "ganesha-upstream-poc"
├── 🏗️ The swap automation (the new skill we taught the framework)
│     builds tomorrow's NFS-Ganesha, installs it, fixes all the
│     integration quirks, starts it — on every server, automatically
│
├── 🧪 9 live tests
│     4 check the swap itself (right version? old one gone? healthy?)
│     5 hammer it with real work (reads, writes, storms, locks, integrity)
│
├── 🧪 13 safety-net tests for our own automation
│     (so our tooling can't silently break — 175 checks total, all green)
│
├── 📋 A ready-made blueprint
│     one YAML file that describes the whole lab setup — 3 servers,
│     1 admin box, 2 test clients — anyone can deploy it with one command
│
└── 📖 Documentation (this file + dashboards + guides)
```

**The proof it all works:**

```
✅ 9/9 live tests PASSED    (11 minutes 25 seconds)
✅ 175/175 safety checks green
✅ Ran on 6 real machines in IBM's lab (RDU3)
✅ Every fix documented and saved forever
```

---

## 🌍 Why This Matters (the business view)

| Before | After |
|---|---|
| Only one person could run these tests | Anyone on the team — or a scheduled robot — runs them with **one command** |
| Testing setup was 3,500 versions behind | Always current — it *lives* in the shared framework |
| Knowledge was tribal ("ask Arun") | Knowledge is **code** — self-explaining, versioned, permanent |
| Found problems AFTER customers might see them | Find problems the day the community writes them |
| Fixing issues took days of debugging | Every past issue is now prevented automatically |

**In one sentence:** we turned a fragile, person-dependent test into a **permanent, community-owned capability** — and proved it by running it on real hardware with perfect results.

---

## 🗺️ Where This Lives (for the technically curious)

- **Our contribution:** `github.com/Harishacharya-redhat/ceph-qe-zipper` → branch `ganesha-upstream-poc`
- **The framework we built on:** `github.com/ibmstorage/ceph-qe-zipper` (IBM's official, community-maintained testing framework — our changes will be contributed back via pull request)
- **The thing we test:** `github.com/nfs-ganesha/nfs-ganesha` (the "next" branch — tomorrow's NFS)
- **The product it protects:** IBM Storage Scale 6.0.1

### The 6 machines we ran on (IBM's RDU3 lab)

| Machine | Job |
|---------|-----|
| n1, n2, n3 | The servers — they run Storage Scale AND tomorrow's NFS-Ganesha |
| n4 | The admin — coordinates everything, runs the web dashboard |
| client-1 | The customer stand-in — connects over the network like a real user |
| gpfs-client-1 | A second customer stand-in — connects a different way (direct) |

---

## 🔮 What Comes Next

1. **Share it with the world** — submit our changes to IBM's official framework (the "pull request")
2. **Add the heavy-duty tests** — industry-standard torture tests (Connectathon, pynfs) that certification requires
3. **Make it automatic** — schedule it to run every night, so tomorrow's code gets tested *every day*, forever
4. **Grow the team** — this design is deliberately simple so new colleagues can add tests in a day, not a month

---

## 🙏 Credits & Timeline

**What:** Upstream NFS-Ganesha testing for IBM Storage Scale — Proof of Concept
**When:** December 2026
**Where:** IBM RDU3 lab (OpenShift Virtualization), 6 virtual machines
**Who:** Harish Achar (QE, NFS & CephFS CI) — built on Arun Ravindranath's original work and the ceph-qe-zipper framework by Pragadeeswaran Sathyanarayanan

**Result:** ✅ Complete — all tests passing, all findings fixed, all knowledge saved.

---

*For deep technical details: `UPSTREAM-GANESHA-GUIDE.md` (17-error build guide) · `ZIPPER-INTEGRATION-PLAN.html` (architecture) · `POC-STATUS.html` (final dashboard)*
