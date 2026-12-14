# Agentic Commerce – B2B Proof of Concept

**Exploring how AP2 and UCP can work with European Business Wallets and European Digital Identity (EUDI) Wallets in autonomous B2B commerce.**

**FIDES Labs** developed this proof of concept as part of the *Verkenning Agentic Commerce* (Agentic Commerce Exploration), conducted for the **Netherlands Tax Administration (Belastingdienst)**.

In the demo, Sophie asks a shopping agent to buy two office chairs for Delta Works. An authorised employee approves the purchase conditions and payment in advance. The agent can then compare eligible offers, place the order and initiate a simulated payment without asking again. This is the **Human Not Present (HNP)** part of the transaction.

## How the four components fit together

| Component | Role in the purchase | What you can inspect |
| --- | --- | --- |
| **European Digital Identity Wallet (EUDI Wallet)** | An employee could use a personal wallet to demonstrate their authority and approve specific terms. | Experimental wallet code binds a presentation to transaction data. The guided demo uses simulated employee approval. |
| **European Business Wallet** | The organisation delegates authority to the agent. | The experimental Business Wallet records internal approvals and uses an organisation key to seal the mandates. |
| **Agent Payments Protocol (AP2)** | The agent carries verifiable evidence of what it may buy and pay. | Checkout and payment mandates, spending limits and delegation evidence. |
| **Universal Commerce Protocol (UCP)** | The agent interacts with merchants to carry out the purchase. | Product discovery, checkout, delivery options and order records from two local shops. |

The distinction between personal approval and organisational authority matters. An employee’s approval belongs to the internal audit trail. The organisation’s key signs the AP2 mandates presented by the agent. The resulting evidence lets a reviewer compare the order with the authority originally granted.

FIDES Labs designed the experiment to explore interoperability across providers. The local scenario requires no particular commercial wallet, AI provider or payment service. The wallet components model European wallet use cases. Integration with independent wallet providers and qualified trust services remains to be tested. See [protocol coverage and known deviations](docs/standards-and-protocols.md).

**Start with the two-chair example.** It runs without a Google account, payment provider, personal wallet or API key. Use fictional information only. The local interfaces include Dutch and English text.

## Quick start

Use macOS or Linux with Bash, curl, [uv](https://docs.astral.sh/uv/) and Python 3.11 (uv can install it). Node.js 22 is needed for the JavaScript tests.

```bash
./scripts/setup.sh
./scripts/start.sh
```

Open [Shopping Agent](http://localhost:5180) and [Business Wallet](http://localhost:5190) in the same browser. Follow the [demo guide](docs/demo-guide.md). Run `./scripts/check.sh` in another terminal. Use Ctrl+C or `./scripts/stop.sh` to stop this checkout.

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
    Wallet-->>Agent: AP2 mandates sealed by Delta Works
    Agent->>Shops: Check eligible offers and delivery via UCP
    Agent->>Shops: Submit selected order within mandate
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

## Project status and attribution

This research prototype is not an official product of the Netherlands Tax Administration. FIDES Labs provides it for experimentation and knowledge sharing, without a commitment to ongoing support or maintenance. See [NOTICE](NOTICE) and [third-party terms](THIRD_PARTY_NOTICES.md).

**Run locally on loopback only.** Demo users can be selected without proving identity. Never expose the services to a network or use real financial or personal data.
