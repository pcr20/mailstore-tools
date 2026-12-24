import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import synth  # noqa: E402
from mailarchive.config import Config  # noqa: E402
from mailarchive import indexer  # noqa: E402


@pytest.fixture(scope="session")
def built(tmp_path_factory):
    """(archive, ids, config) with the index built once for the session."""
    root = tmp_path_factory.mktemp("arch")
    a, ids = synth.build_sample(str(root))
    setdir = tmp_path_factory.mktemp("set")
    with open(os.path.join(str(setdir), "config.toml"), "w") as fh:
        fh.write('name = "synthetic"\ndata_dir = %s\nexclude_folders = ["Sync Issues", "Sync Issues/*"]\n'
                 '[[account]]\nlabel = "alice"\ntop = \'^alice@example\\.org$\'\n'
                 '[[account]]\nlabel = "work"\ntop = \'^archive20\\d\\dwork$\'\n' % json.dumps(a.data_dir))
    cfg = Config.load(str(setdir))
    v = indexer.build(cfg, source=a.source(), workers=2)
    assert v["ok"], v
    return a, ids, cfg
