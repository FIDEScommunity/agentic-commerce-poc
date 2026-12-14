# Architecture and data flow

All seven processes bind to loopback. The supervisor in b2b_poc/run.py starts them together and stops its own children. The layout preserves the Python import paths used by the experiment. No external AP2 checkout is needed.

| Endpoint | Component | Entry point under b2b_poc |
| --- | --- | --- |
| 5180 | Shopping UI, session API, storefront pages and execution monitoring | web.py, agent.py, monitor.py |
| 5190 | Business Wallet, staff approvals, organisation keys and evidence | wallet_web.py, wallet_core.py |
| 8090 | Shopping tools | mcp_server.py |
| 8091 | Dutch Office Store tools | merchant.py |
| 8092 | Tulip Office Store tools | merchant.py |
| 8093 | Local payment credentials | payment_demo.py, provider role |
| 8094 | Local simulated processing | payment_demo.py, processor role |

## Trace a purchase in the code

1. The guided interface collects product requirements. The agent turns them into a scope with constraints. Local catalogues and delivery rules control which offers are feasible.
2. The wallet receives a review request through wallet_client.py. It records internal approvals for checkout and payment against the review hash.
3. The wallet builds organisation-signed evidence. The agent presents the relevant delegation when executing the purchase. Merchant code checks conditions against the checkout.
4. The selected shop uses payment_psp.py to determine the payment route. The default local route uses synthetic credentials and payment evidence. The shop records an order and exposes its status.
5. Inspect audit.py, ap2_receipts.py and ucp_order.py for reconstruction and evidence handling. Start with tests/test_flow.py for an executable example.

## Storage boundary

Keys, test certificates, local service secrets, logs and SQLite state are created under .runtime on the host. Browser state is separate. The services share a machine and filesystem for convenience. This setup cannot establish operational separation between independent organisations.
