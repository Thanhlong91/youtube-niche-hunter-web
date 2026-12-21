"""Test package: points the app's data dir at a fresh temp dir for the whole suite.

`config.py` freezes DATA_DIR/DB_PATH at import time and unittest discovery
imports every test module before running any test, so the override MUST be set
here — before any project module is imported. The real `data/` directory stays
untouched. Cleanup runs at process exit.
"""

import atexit
import os
import shutil
import tempfile

_TEST_DATA_DIR = tempfile.mkdtemp(prefix="ynh-tests-")
os.environ["YOUTUBE_NICHE_DATA_DIR"] = _TEST_DATA_DIR
atexit.register(shutil.rmtree, _TEST_DATA_DIR, True)
