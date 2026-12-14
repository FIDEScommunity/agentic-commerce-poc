# Handover checks

Snapshot tested on macOS ARM64 with CPython 3.11.17, uv 0.13.1 and Node 22.22.0.

| Check | Result |
| --- | --- |
| Python tests | 190 passed, plus 6 subtests. Warnings included dependency deprecations. |
| JavaScript tests | 9 passed |
| Isolated install | New environment populated from pinned dependencies using the local package cache |
| Service startup | All seven services started and ten HTTP probes returned the expected status codes |
| Purchase | Two chairs, CHR-E100-BK, EUR 1,500 limit, Tulip Office Store only. Two demo approvals followed by a completed order and simulated payment. |
| Shutdown | The stop script terminated the isolated supervisor |
| Repository review | Selected files and initial commit checked for private keys, common token patterns, personal account references, machine paths and runtime state |

The integration run used a disposable copy with loopback ports remapped to 15180, 15190 and 18090–18094 to avoid an existing installation. It called the shopping agent in Python and approved through the local wallet HTTP API. The browser flow was not tested end to end. No external model, payment provider, qualified trust service, commercial wallet or physical delivery was exercised. The checks do not certify absence of all sensitive data, security or interoperability. Other operating systems remain untested.

## DPC restoration

After restoring the two Draft 2 schemas, the full Python and JavaScript suites were rerun. A regression test checks rejection of a non-string credential ID and missing card artwork. An isolated wallet API check confirmed that the administrator receives the bundled card schema. The service and purchase checks above refer to the initial handover run.
