# Agentic Commerce – B2B Proof of Concept

Can a company delegate a purchase to a shopping agent and check afterwards that the order respected its instructions? This local research demo follows one purchase from a buyer’s brief to a verifiable set of mandates and a simulated receipt.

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
    Wallet-->>Agent: Organisation-signed mandates
    Agent->>Shops: Check eligible offers and delivery
    Agent->>Shops: Submit selected order within mandate
    Shops->>Pay: Request simulated payment
    Shops-->>Agent: Order and receipt evidence
```

The employee acts before execution. The experiment explores what the agent can do afterwards without further approval. An external hosted payment may still require a human.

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

Private research material. Keep on loopback. Demo users can be selected without proving identity. Never expose the services to a network or use real financial or personal data.
