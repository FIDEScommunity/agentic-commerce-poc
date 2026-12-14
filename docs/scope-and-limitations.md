# What this experiment establishes

| Area | Demonstrated locally | Open question or limitation |
| --- | --- | --- |
| Delegation | Separate approval of checkout and payment, followed by constrained execution | No evidence that independent production systems will recognise this authority |
| Buying | Two local shops, comparison, delivery constraints and order state | Inventory, pricing rules and physical delivery are fictional |
| Business Wallet | Experimental signing, approvals and verification implemented in code | No official European Business Wallet implementation or provider interoperability test |
| Personal wallet | Experimental protocol code and simulated interaction | No public tunnel, provisioned personal wallet or real identity verification included |
| Cards | Fictional Canal Bank credentials. Reconstructed claims and display data are validated against the two bundled EMVCo DPC v1.0 Draft 2 schemas. | Schema validation does not establish certification, real card provisioning or compliance with a final specification. |
| Payments | Simulation by default. Optional Stripe and Mollie test adapters | No live settlement, bank authorisation, card network execution or provider validation of AP2 established |
| Tax | Evidence may help reconstruct a purchase | No tax determination, filing, collection, verified fiscal reporting or product passport integration |
| AI | Guided flow works without an API key. Optional model assistance can interpret free text. | The deterministic path alone does not demonstrate autonomous reasoning by a model |

## Suggested next experiments

Repeat with independent wallet and merchant implementations. Check trust anchors and revocation across organisational boundaries. Test PSP acceptance in a controlled sandbox. Reconcile order, invoice and payment evidence before drawing conclusions about automated fiscal checks.

## Privacy and safety

Use only synthetic data. Optional model calls, payment providers, external product images, links and catalogue tools may contact third parties. Use network isolation if outbound communication must be prevented. Keeping the repository private does not secure an exposed running instance. Demo roles are selectable without genuine authentication.
