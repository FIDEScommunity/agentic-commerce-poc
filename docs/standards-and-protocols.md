# Protocol coverage

| Reference | Use in this experiment | Boundary |
| --- | --- | --- |
| [Agent Payments Protocol](https://github.com/google-agentic-commerce/AP2) | Mandates, delegation and receipt evidence using a bundled SDK subset | No third-party acceptance or conformance certification |
| [Universal Commerce Protocol](https://ucp.dev/2026-04-08/) | Profiles, catalogues, checkout, fulfilment and order data | Local subset with the schema deviation described below |
| [Model Context Protocol](https://modelcontextprotocol.io/) | Shopping and merchant tools | Local endpoints only |
| [Agent2Agent](https://a2a-protocol.org/) | Agent card and basic text discovery through message/send | Returns information about services. It does not negotiate or buy via A2A. |
| [OpenID for Verifiable Presentations](https://openid.net/specs/openid-4-verifiable-presentations-1_0.html) | Experimental wallet interaction and transaction binding | No independent personal wallet is required or certified here |
| [European Digital Identity Wallet specifications](https://github.com/eu-digital-identity-wallet/eudi-doc-standards-and-technical-specifications) | Reference for payment approval experiments in ts12.py | No production identity or payment scheme integration |

## Digital Payment Credentials

The fictional Canal Bank example uses [EMVCo DPC Schema Framework v1.0 Draft 2](../b2b_poc/schemas/EMVCO-DPC-SOURCE.md). During issuance and verification, dpc.py validates the [card claims](../b2b_poc/schemas/emvco-dpc-card-draft2.json) and [display data](../b2b_poc/schemas/emvco-dpc-display-draft2.json) separately. Cryptographic verification is a separate step. The schemas are loaded locally without a provider account.

## AP2 and UCP compatibility

The SDK delegation presentation did not fit the published UCP AP2 extension token pattern in the tested flow. The source schemas are preserved. Local request validation skips two opaque token/signature patterns, including the merchant pattern. The implementation checks signatures, delegation and business limits separately. This is a material deviation from strict schema validation. An independent shop may reject the same evidence.

See the [extension schema](https://ucp.dev/2026-04-08/schemas/shopping/ap2_mandate.json) and [bundled schema inventory](../b2b_poc/schemas/ucp/2026-04-08/SOURCES.json). A useful next test is to exchange the same evidence with an independent merchant and report schema acceptance separately from cryptographic checks.
