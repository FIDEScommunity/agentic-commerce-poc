# Trust and verification

## Who grants authority?

Sophie prepares the request. An employee with a suitable spending limit approves the checkout and payment steps internally. The review hash binds approval to a particular version. Any personal-wallet interaction belongs to the internal approval trail. The employee's personal signature is not the organisation's AP2 signature.

The experimental Business Wallet uses a local organisation key to seal the delegation. A local test certificate chain supports verification against a pinned demo root. No qualified seal, qualified signature, commercial Business Wallet or government trust list is involved.

## How to inspect an order

1. In the wallet, select the demo administrator Thomas Visser to inspect the available evidence. Identify the request, permitted sellers, maximum amount and validity window.
2. Compare the approved review with the mandate chain and the final merchant, items, amount and payment status. Check which key issued the evidence.
3. Compare the records with the wallet verification result. A cryptographic check covers signed content under the configured trust assumptions. It cannot prove a physical delivery, external settlement, legal authority or fiscal correctness.
4. To reproduce rejection cases, run the tests in tests/test_flow.py under b2b_poc. They cover changed terms, budget limits, revoked authority and tampering.

## Key handling

Every fresh installation creates local key material as needed. Never import development keys or install the demo root in a system trust store. Keep .runtime private. In a real deployment each party would need its own protected keys, trusted issuer discovery, status and revocation handling, and an agreed legal framework.
