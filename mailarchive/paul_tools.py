"""Adapter that adds the live mail tools to the paul-tools MCP server (Windows).

DRAFT, NOT FINALISED: paul-tools' registration convention is not known yet
(docs/windows-checklist.md, W4). `register` takes a callback so only this thin
layer changes once it is.

    from mailarchive.paul_tools import register
    register(lambda fn, name, description: server.add_tool(fn, name=name, description=description),
             r"C:\\path\\to\\live-set")

Search/read tools have the same names and shapes as the historic server.
"""
import os
import re

from . import live
from .config import Config
from .query import ArchiveSet
from .tools import make_tools


def live_tools(set_dir):
    cfg = Config.load(set_dir)
    s = live.live_settings(cfg)
    arc = ArchiveSet(cfg)
    tools = make_tools(arc)
    raw_get, raw_eml = tools["mail_get_attachment"], tools["mail_export_eml"]

    def _save(name, data):
        folder = s["download_dir"] or os.path.join(os.path.expanduser("~"), "Downloads")
        os.makedirs(folder, exist_ok=True)
        safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", os.path.basename(name.replace("\\", "/"))) or "attachment"
        stem, ext = os.path.splitext(safe)
        path, n = os.path.join(folder, safe), 1
        while os.path.exists(path):
            n += 1
            path = os.path.join(folder, "%s (%d)%s" % (stem, n, ext))
        with open(path, "xb") as fh:
            fh.write(data)
        return path

    def mail_get_attachment(mail_id: int, attachment_id: int) -> dict:
        """Save one attachment to the download folder on this PC and return its path."""
        r = raw_get(mail_id, attachment_id)
        return dict(filename=r["filename"], mime_type=r["mime_type"], size=len(r["data"]),
                    saved_to=_save(r["filename"], r["data"]))

    def mail_export_eml(mail_id: int) -> dict:
        """Save the whole message as an .eml file in the download folder and return its path."""
        data = raw_eml(mail_id)
        return dict(size=len(data), saved_to=_save("mail_%d.eml" % mail_id, data))

    def mail_archive_profiles() -> list:
        """List the live MailStore instance's archiving profiles with their ids."""
        return live.profiles(cfg, s)

    def mail_archive_run(profile: str, timeout: int = 0) -> dict:
        """Run one archiving profile (id or name) in the live MailStore instance and wait
        for it, then index the new mail. Refuses if MailStore is already open."""
        out = live.archive_run(cfg, profile, timeout or None, s)
        if out.get("outcome") == "completed":
            out["index"] = live.refresh_index(cfg, s)
        return out

    def mail_archive_refresh() -> dict:
        """Index any mail archived since the last refresh (no archiving run)."""
        return live.refresh_index(cfg, s)

    tools.update(mail_get_attachment=mail_get_attachment, mail_export_eml=mail_export_eml,
                 mail_archive_profiles=mail_archive_profiles, mail_archive_run=mail_archive_run,
                 mail_archive_refresh=mail_archive_refresh)
    return tools


def register(add_tool, set_dir):
    """Call add_tool(fn, name, description) for every live tool."""
    for name, fn in live_tools(set_dir).items():
        add_tool(fn, name, fn.__doc__)
