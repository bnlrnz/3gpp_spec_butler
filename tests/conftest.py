import os

# Do not start the production directory watcher when importing spec_butler in
# the test process.  Individual tests construct isolated app instances.
os.environ.setdefault("SPEC_BUTLER_NO_WATCHER", "1")
os.environ.setdefault("SPEC_BUTLER_LOG", "")
