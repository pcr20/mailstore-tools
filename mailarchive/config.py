"""Archive-set configuration.

One archive set is a directory holding ``config.toml`` and ``index.sqlite``.
The config names the archive's Data folder and maps folders to accounts.

    name = "historic"
    data_dir = "/mnt/archive/Mailstore/Data"
    # key_file = ".../MailStoreFileGroup.key"     (default: inside data_dir)
    # index = "index.sqlite"                       (default: beside this file)
    exclude_folders = ["Sync Issues", "Sync Issues/*"]
    # serve_accounts = ["paul", "cmr"]             (default: every account)

    [[account]]
    label = "paul"
    top = '^someone@example\\.com$'

Folder names are ``default/<top>/<path>``. ``top`` is a regular expression
matched (whole string, case-insensitive) against ``<top>``. ``exclude_folders``
are glob patterns matched (case-insensitive) against ``<path>``. A folder whose
``<top>`` matches no account is reported and left out.
"""
import fnmatch
import os
import re

try:
    import tomllib
except ImportError:  # pragma: no cover - Python < 3.11
    import tomli as tomllib

_SPLIT = re.compile(r"(?<!\\)/")


def split_folder(name):
    """'default/<top>/<a>/<b>' -> (top, 'a/b'). A '/' inside a folder name is
    stored as '\\/' and is kept that way in the returned path."""
    parts = _SPLIT.split(name or "")
    if parts and parts[0].lower() == "default":
        parts = parts[1:]
    return (parts[0] if parts else ""), "/".join(parts[1:])


class Config:
    def __init__(self, d, base_dir="."):
        self.name = d.get("name", "archive")
        self.base_dir = os.path.abspath(base_dir)
        self.data_dir = d["data_dir"]
        self.key_file = d.get("key_file") or os.path.join(self.data_dir, "MailStoreFileGroup.key")
        self.fdb_file = d.get("fdb_file") or os.path.join(self.data_dir, "MailStoreFileGroup.fdb")
        self.index = os.path.join(self.base_dir, d.get("index", "index.sqlite"))
        self.accounts = [(a["label"], re.compile(a["top"], re.I)) for a in d.get("account", [])]
        self.exclude_folders = [p.lower() for p in d.get("exclude_folders", [])]
        self.serve_accounts = d.get("serve_accounts")
        self.limits = dict(max_file_bytes=64 << 20, max_text_chars=2_000_000,
                           max_body_chars=1_000_000, timeout=60, zip_depth=3,
                           zip_members=500, zip_total_bytes=200 << 20)
        self.limits.update(d.get("limits", {}))
        self.raw = d

    @classmethod
    def load(cls, path):
        if os.path.isdir(path):
            path = os.path.join(path, "config.toml")
        with open(path, "rb") as fh:
            return cls(tomllib.load(fh), os.path.dirname(os.path.abspath(path)))

    def classify(self, folder_name):
        """-> (top, path, account or None, included bool)."""
        top, path = split_folder(folder_name)
        account = None
        for label, rx in self.accounts:
            if rx.fullmatch(top):
                account = label
                break
        included = account is not None
        if included and any(fnmatch.fnmatchcase(path.lower(), pat) for pat in self.exclude_folders):
            included = False
        return top, path, account, included
