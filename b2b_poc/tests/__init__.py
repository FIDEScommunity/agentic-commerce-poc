"""Tests always use disposable storage, never the running demo's databases."""
import atexit
import os
from pathlib import Path
import sys
import tempfile

# Changing environment variables after these imports cannot isolate their constants.
if 'b2b_poc.protocol' in sys.modules:
    raise RuntimeError('Run tests in a fresh Python process: demo modules were already loaded')
_test_storage=tempfile.TemporaryDirectory(prefix='delta-works-tests-')
atexit.register(_test_storage.cleanup)
_test_root=Path(_test_storage.name)
os.environ['DELTA_STATE_DIR']=str(_test_root/'commerce')
os.environ['DELTA_WALLET_STATE']=str(_test_root/'wallet')
os.environ['DELTA_PAYMENT_STATE']=str(_test_root/'payments')

# Keep tests immediate unless a test explicitly enables the demo delay.
os.environ['DELTA_AGENT_EXECUTION_DELAY_SECONDS']='0'
