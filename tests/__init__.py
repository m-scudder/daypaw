"""Test safety net: every test run points DayPaw at a throwaway folder, so the
real activity database, config and logs are never opened. HOME is moved too,
so nothing (repository discovery, ~ in paths, git's global config) can reach
the real home folder."""

import atexit
import os
import shutil
import tempfile

_SANDBOX = tempfile.mkdtemp(prefix="daypaw-tests-")
os.environ["DAYPAW_DATA_DIR"] = os.path.join(_SANDBOX, "data")
os.environ["HOME"] = os.path.join(_SANDBOX, "home")
os.environ["GIT_CONFIG_GLOBAL"] = os.path.join(_SANDBOX, "home", ".gitconfig")
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
os.makedirs(os.environ["DAYPAW_DATA_DIR"])
os.makedirs(os.environ["HOME"])
atexit.register(shutil.rmtree, _SANDBOX, ignore_errors=True)
