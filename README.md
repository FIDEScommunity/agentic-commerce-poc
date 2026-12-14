# Agentic Commerce – B2B Proof of Concept

**Exploring how AP2 and UCP can work with European Business Wallets and European Digital Identity (EUDI) Wallets in autonomous B2B commerce.**

**FIDES Labs** developed this proof of concept as part of the *Verkenning Agentic Commerce* (Agentic Commerce Exploration), conducted for the **Netherlands Tax Administration (Belastingdienst)**.

In the demo, Sophie asks a shopping agent to buy two office chairs for Delta Works. An authorised employee approves the purchase conditions and payment in advance. The Business Wallet then uses Delta Works’ **electronic company seal** to sign two open AP2 mandates. The shopping agent compares eligible offers and uses **its own signing key** to sign the corresponding closed mandates for the selected order and payment. It can then place the order and initiate a simulated payment without asking again. This is the **Human Not Present (HNP)** part of the transaction.

## How the four components fit together

| Component | Role in the purchase | What you can inspect |
| --- | --- | --- |
| **European Digital Identity Wallet (EUDI Wallet)** | An employee could use a personal wallet to demonstrate their authority and approve specific terms. | Experimental wallet code binds a presentation to transaction data. The guided demo uses simulated employee approval. |
| **European Business Wallet** | The organisation delegates authority to the agent. | The experimental Business Wallet records internal approvals and seals the Open Checkout Mandate and Open Payment Mandate. |
| **Agent Payments Protocol (AP2)** | The agent carries verifiable evidence of what it may buy and pay. | Two linked mandate chains show the limits set by Delta Works and the specific transaction signed by its agent. |
| **Universal Commerce Protocol (UCP)** | The agent interacts with merchants to carry out the purchase. | Product discovery, checkout, delivery options and order records from two local shops. |

## Wallet integration and interoperability

The primary objective of this initial exploration was to assess the potential impact of agentic commerce on taxation, tax compliance, revenue collection and supervision by the Netherlands Tax Administration.

A technical proof of concept was developed to support this exploration, facilitate discussions and gain practical insights into the opportunities and challenges associated with autonomous commercial transactions.

For this purpose, experimental Business Wallet functionality was implemented using available specifications and open-source components. Integration and interoperability testing with independently developed Business Wallets and personal wallets were outside the primary scope of this exploration.

A natural next step would be to explore integration and interoperability with different European Business Wallet and EUDI Wallet implementations, in collaboration with wallet providers and other ecosystem participants.

## Who signs what?

The employee approves the terms internally. The Business Wallet and the shopping agent then use separate keys to create two verifiable chains of authority.

| Purpose | Open mandate · sealed by Delta Works | Closed mandate · signed by the shopping agent |
| --- | --- | --- |
| Checkout | **Open Checkout Mandate** specifies eligible merchants, products and quantities. | **Closed Checkout Mandate** identifies the exact checkout selected by the agent. |
| Payment | **Open Payment Mandate** sets the spending limit, allowed payees and payment instruments. | **Closed Payment Mandate** specifies the payee, amount and instrument for that checkout. |

Each open mandate includes the agent’s public key. A verifier can use it to check the agent’s signature and compare the selected transaction with the company’s original limits. The demo uses a local test seal. See [how the signatures are verified](docs/trust-and-verification.md).

FIDES Labs designed the experiment to explore interoperability across providers. The local scenario requires no particular commercial wallet, AI provider or payment service. The wallet components model European wallet use cases. Integration with independent wallet providers and qualified trust services remains to be tested. See [protocol coverage and known deviations](docs/standards-and-protocols.md).

**Start with the two-chair example.** It runs without a Google account, payment provider, personal wallet or API key. Use fictional information only. The local interfaces include Dutch and English text.

## Quick start

Use macOS or Linux with Bash, curl, [uv](https://docs.astral.sh/uv/) and Python 3.11 (uv can install it). Node.js 22 is needed for the JavaScript tests.

```bash
./scripts/setup.sh
./scripts/start.sh
```

Open [Shopping Agent](http://localhost:5180) and [Business Wallet](http://localhost:5190) in the same browser. Follow the [demo guide](docs/demo-guide.md). Run `./scripts/check.sh` in another terminal. Use Ctrl+C or `./scripts/stop.sh` to stop this checkout.

## Demo screenshots

| 1. Compare chair models | 2. Set the total spending limit |
| --- | --- |
| [![Shopping Agent showing chair models and specifications](docs/images/chairs.png)](docs/images/chairs.png) | [![Shopping Agent requesting the budget for two chairs](docs/images/brief.png)](docs/images/brief.png) |
| **3. Inspect the agent’s role in the Business Wallet** | **4. Check who issues each mandate** |
| [![Business Wallet showing the active shopping agent and its owner](docs/images/admin-agents.png)](docs/images/admin-agents.png) | [![Credential types showing open mandates issued by the Business Wallet and closed mandates issued by the Shopping Agent](docs/images/admin-types.png)](docs/images/admin-types.png) |

Select a screenshot to view it at full size. The names and accounts shown are fictional.

## What happens during a purchase

```mermaid
sequenceDiagram
    participant Buyer as Sophie at Delta Works
    participant Agent as Shopping Agent
    participant Wallet as Business Wallet
    participant Staff as Authorised employee
    participant Shops as Two office stores
    participant Pay as Payment simulator
    Buyer->>Agent: Requirements, spending limit and eligible shops
    Agent->>Wallet: Request approval
    Staff->>Wallet: Approve purchase and payment separately
    Wallet->>Wallet: Apply company seal to both open AP2 mandates
    Wallet-->>Agent: Open Checkout Mandate and Open Payment Mandate
    Agent->>Shops: Check eligible offers and delivery via UCP
    Shops-->>Agent: Checkout offers
    Agent->>Agent: Sign closed checkout and payment mandates with agent key
    Agent->>Shops: Submit selected order with both mandate chains
    Shops->>Pay: Request simulated payment
    Shops-->>Agent: Order and receipt evidence
```

The default path simulates payment and delivery. A hosted payment with an external provider may still require human approval.

## Documentation

| Guide | What to look for |
| --- | --- |
| [Installation](docs/installation.md) | Configuration, isolated storage, troubleshooting and tests |
| [Demo](docs/demo-guide.md) | Expected outcomes and a negative test |
| [Architecture](docs/architecture.md) | Services, ports, code and data flows |
| [Standards](docs/standards-and-protocols.md) | Protocol scope and interoperability limits |
| [Trust](docs/trust-and-verification.md) | Mandates, keys, verification and evidence |
| [Limitations](docs/scope-and-limitations.md) | Boundaries of the experiment and possible next tests |
| [Verification](docs/verification.md) | Test results and conditions |
| [Third-party notices](THIRD_PARTY_NOTICES.md) | Included components and terms |

## Future research

- **Independent wallets and qualified seals.** Repeat the same approval with different EUDI Wallet and European Business Wallet providers. Verify the organisation’s qualified electronic seal across trust providers.
- **Payments.** Test whether an independent payment provider and a payment network can verify the agent’s delegated authority and return evidence that matches the checkout.
- **Electronic invoicing.** Reconcile the approved mandate, order, structured invoice and payment receipt. Identify which discrepancies an accounting system could flag automatically.
- **Digital product passports.** Give the agent a purchasing requirement such as a verified material origin. Check whether it can evaluate the evidence before ordering and retain the evidence for review.

## Contact & Collaboration

For more information, joint research or interoperability testing with FIDES Labs, email [info@fides.community](mailto:info@fides.community) or visit [fides.community](https://fides.community).

## License

Copyright © 2026 FIDES Labs. The original source code developed by FIDES Labs is licensed under the [Apache License, Version 2.0](LICENSE). Third-party materials, including the EMVCo draft schemas, remain subject to their own [terms](THIRD_PARTY_NOTICES.md).

## Project status and attribution

This research prototype is not an official product of the Netherlands Tax Administration. FIDES Labs provides it for experimentation and knowledge sharing, without a commitment to ongoing support or maintenance. See [NOTICE](NOTICE) and [third-party terms](THIRD_PARTY_NOTICES.md).

**Run locally on loopback only.** Demo users can be selected without proving identity. Never expose the services to a network or use real financial or personal data.
