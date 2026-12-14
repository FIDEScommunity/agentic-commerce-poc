# Installation and operation

Clone the private repository using your own authorised GitHub account or unpack a source archive. Work in its root. Use a fresh directory, a normal user account and a private browser profile. Windows users can try WSL2. Native Windows has not been tested.

1. Install uv and curl. Allow access to Python package registries for setup. No developer-specific tools or global Python packages are needed.
2. Run `./scripts/setup.sh`. This synchronises the dedicated .venv to requirements.txt. Do not reuse a shared environment. Direct dependencies are in requirements.in.
3. Run `./scripts/start.sh` and leave the terminal open. The supervisor checks all seven ports before starting. If one is occupied, identify the application and choose another host or stop your own conflicting instance first.
4. In a second terminal run `./scripts/check.sh`. Expected HTTP 406 for an ordinary GET at an MCP endpoint and 401 for unauthenticated payment probes mean the services reject these requests as expected. These checks do not buy anything.
5. Stop with Ctrl+C or `./scripts/stop.sh`. A restart preserves state. For a fresh demo use a fresh checkout and browser profile. After stopping, archive .runtime privately if you need evidence. Never share it.

## Optional integrations

Leave .env absent for the local scenario. To opt in, copy .env.example to .env, restrict it with `chmod 600 .env`, edit it locally and restart. The launcher clears inherited credentials, uses a dedicated home directory and reads only listed settings. Use separate test projects. Never enter production credentials.

| Option | Effect |
| --- | --- |
| DELTA_AGENT_EXECUTION_DELAY_SECONDS | Waiting time before automatic execution, default 10 seconds |
| GOOGLE_API_KEY and AGENT_MODEL | Optional Gemini interpretation of free text. Prompts and context can leave the machine. Choose a model available to your account. |
| ENABLE_EXTERNAL_CATALOG=1 | Enables the external Truewerk catalogue query via Shopify. External links can also open third-party sites in the browser. |
| DELTA_STRIPE_MERCHANTS and STRIPE_TEST_SECRET_KEY | Route selected shops to your Stripe test account |
| DELTA_MOLLIE_MERCHANTS and MOLLIE_TEST_API_KEY | Route selected shops to your Mollie test account. DELTA_AGENT_SIMULATE_MOLLIE=1 keeps applicable agent payments simulated. |

Merchant IDs are dutch_office_store and tulip_office_store. Use comma-separated lists with no merchant in both. Provider test sessions may send order data, require interaction and create provider-side records. A test account alone does not establish support for autonomous payments. Do not enable external options for a local-only demonstration.

## Tests and troubleshooting

With Node.js 22 installed, run `./scripts/test.sh`. Backend tests use temporary storage. The full-flow test uses in-process services and simulated payment responses. For a manual integration check follow the demo guide with all services running.

If startup fails, inspect the service logs in .runtime/delta-works locally. Do not attach raw logs to issues. If a browser refers to an old session, start a new workspace. Keep the same hostname across visits. If a credential or signing key is lost, use a fresh checkout for a new scenario rather than mixing old records and new keys.
