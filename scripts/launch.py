"""Start from an empty environment. Only opt in via this checkout's .env."""
import os
import fcntl
from pathlib import Path
from dotenv import dotenv_values

allowed = {"GOOGLE_API_KEY", "AGENT_MODEL", "DELTA_AGENT_EXECUTION_DELAY_SECONDS",
           "DELTA_STRIPE_MERCHANTS", "DELTA_MOLLIE_MERCHANTS", "STRIPE_TEST_SECRET_KEY",
           "MOLLIE_TEST_API_KEY", "DELTA_AGENT_SIMULATE_MOLLIE", "ENABLE_EXTERNAL_CATALOG"}
config = dotenv_values(".env", interpolate=False)
if set(config) - allowed:
    raise SystemExit("Unknown option in .env. See .env.example.")
os.environ.update({k:v for k,v in config.items() if v})
os.environ.setdefault("DELTA_AGENT_EXECUTION_DELAY_SECONDS", "10")
os.environ["GOOGLE_GENAI_USE_VERTEXAI"] = "false"
pid = Path(".runtime/launcher.pid")
with pid.open("a+") as stream:
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("Already running in this directory")
    stream.seek(0)
    stream.truncate()
    print(os.getpid(), file=stream, flush=True)
    try:
        from b2b_poc.run import main
        main()
    finally:
        stream.seek(0)
        stream.truncate()
