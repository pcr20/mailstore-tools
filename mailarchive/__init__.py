"""Search and read MailStore Home archives without the MailStore application.

See docs/SPEC-mail-archive-mcp.md. Firebird is used at index-build time only;
queries need the SQLite index, the .dat containers, the key file and Python.
"""
__version__ = "0.2.0"
