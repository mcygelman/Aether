# Memory Fabric reliability · v0.2.1

This patch applies the December 2 fixes to the public v0.2.0 baseline.
The [illustrated 30-day demo](docs/memory-fabric/README.md) shows how notes and
links age independently. The agent chooses what to retain and what to load.

## Changes

- Graph recall uses the strongest eligible route within the hop limit, while
  preserving shorter routes that can still reach another note.
- Closing writers acquire the SQLite write lock before reading the session count. This prevents two closes from leaving a stale open session.
- The last writer allows a short grace period for peers to disconnect before leaving write-ahead logging mode. A reader that remains active can still keep the cartridge in use.
- Reformation validates roles and IDs before changing storage, preventing silent
  loss of malformed working-context entries.
- Cartridges reject persistent SQLite views and triggers before reading metadata
  or initializing writable state. Ordinary content-integrity reports retain their
  existing contract; this is not a claim that every altered database is refused.
- Backups reserve a new destination exclusively. Failure cleanup removes only the
  partial file owned by that attempt, preserving a competing creator's file.
- Owner-bound opens validate the owner on the actual writable connection before
  initialization, including a path substitution after the host's read-only check.
- The validation simulator rejects empty or malformed scenarios and reports
  substantive assertion counts and close failures.

The database schema and decay defaults are unchanged. New checks exercise
preservation, concurrency, independent decay/graph oracles and owner-open races.
Only synthetic fixtures are used.

## Qualification

The December 2 source snapshot passed **1185 tests, with 13 explicit skips**, on
Python 3.10.8 / pytest 8.3.4 / SQLite 3.37.2 on Windows. There were no failures
or errors. Synthetic fixture cleanup and source-byte preservation passed.
The skips cover 11 unexported historical fixtures, one excluded development
generator and one Windows symbolic-link privilege check. They are not
passing tests. See
[the receipt](MEMORY_QUALIFICATION.json) and
[public test log](evidence/2026-12-02-memory-reliability/public-tests.txt).
Run the declared offline suite with Python 3.10 and the pinned requirements:

```powershell
python -m pip install -r requirements-dev.txt
python tools/run_public_tests.py
```

Earlier development qualification passed 414 core and 83 selected host checks on
Python 3.13.2 / SQLite 3.45.3 and Python 3.10.8 / SQLite 3.37.2 on one Windows
machine. These repeat the named suites; they are not 994 distinct tests. Gemini
Neon's independent review found the six shared fixes and owner adapter clean;
that review did not rerun those full suites. The public source is checked
separately, against the exported public code and declared dependencies.

## Limits and release gates

- The December 2 source receipt covers no Windows install, upgrade or live provider session.
- Atomic deliberate-archive intent is a separate design, not implemented here.
  The experimental controller's fail-closed sidecar mitigation is not an atomic
  database solution and is excluded from this patch.
- A saved small local-model pilot's 60/60 required-fact result describes its older
  controller. Seven responses from that work are rejected by later preflight
  corrections. There is no fresh model pilot for those corrections.
- The planned broader comparison with curated Markdown, hybrid vector retrieval
  and a graph-disabled control is awaiting charter revision and preregistration.
  No superiority, intelligence threshold or general usefulness claim is made.
- The corrected controller still awaits independent confirmation. The proposed
  host-integration trial additionally requires durable atomic archive intent and
  its recovery/migration checks. Neither is silently completed by this patch.
- Wider platform, long-history restoration and actual power-loss behavior remain
  unqualified. A content fingerprint is not a security signature.

For the v0.2.1 checks and artifact hashes, see the [release receipt and checksums](https://github.com/mcygelman/Aether/releases/tag/v0.2.1).
