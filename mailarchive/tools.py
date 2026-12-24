"""The tool set both front ends expose, as plain functions over a query API.

`make_tools(arc)` returns {name: function}. Each function has typed arguments
and a docstring (the tool description) and returns JSON-ready data, except
`mail_get_attachment`, which returns the query API's dict with raw bytes so
each front end can deliver it its own way (a file on disk on Windows, a
size-capped download over HTTP).

The names and shapes are the same for the historic server and the live
paul-tools tools, so Claude can use either.
"""
from typing import Optional

READ_ONLY = True


def make_tools(arc):
    def mail_search(query: Optional[str] = None, account: Optional[str] = None,
                    folder: Optional[str] = None, date_from: Optional[str] = None,
                    date_to: Optional[str] = None, sender: Optional[str] = None,
                    recipient: Optional[str] = None, has_attachment: Optional[bool] = None,
                    scope: str = "subject,body,attachment", sort: str = "relevance",
                    limit: int = 20, offset: int = 0) -> dict:
        """Search the mail archive (message text and attachment text).

        query: words, "exact phrases", AND / OR / NOT, prefix*. Omit it to list by filters only.
        account: one label from mail_list_accounts. folder: part of a folder path.
        date_from / date_to: YYYY-MM-DD, inclusive. sender / recipient: part of a name or address.
        scope: comma list of subject, body, attachment. sort: relevance or date (newest first).
        Each hit has mail_id, date, from, to, subject, account, folder, matched (where the
        match was), a snippet with the match between « », and attachment_name/attachment_id
        when the match was inside an attachment. Use mail_get_message with the mail_id to read one."""
        return arc.search(query, account=account, folder=folder, date_from=date_from,
                          date_to=date_to, sender=sender, recipient=recipient,
                          has_attachment=has_attachment, scope=scope, sort=sort,
                          limit=limit, offset=offset)

    def mail_get_message(mail_id: int, part: str = "text", max_chars: int = 20000) -> dict:
        """Read one archived message. part: text (plain body), html, headers, or all
        (headers and text). The reply lists the message's attachments with their ids.
        Long bodies are cut at max_chars and marked truncated."""
        return arc.get_message(mail_id, part, max_chars)

    def mail_list_attachments(mail_id: int) -> list:
        """List a message's attachments: attachment_id, filename, mime_type, size, and
        text_status (ok, or why there is no searchable text, e.g. needs-ocr)."""
        return arc.list_attachments(mail_id)

    def mail_get_attachment(mail_id: int, attachment_id: int) -> dict:
        """Fetch one attachment's file content."""
        return arc.get_attachment(mail_id, attachment_id)

    def mail_get_attachment_text(mail_id: int, attachment_id: int, max_chars: int = 20000) -> dict:
        """The text extracted from an attachment (PDF text layer, Office documents, text,
        zip and attached-email contents). status says why when there is none."""
        return arc.get_attachment_text(mail_id, attachment_id, max_chars)

    def mail_export_eml(mail_id: int) -> bytes:
        """The whole message as an .eml file (RFC 822), rebuilt from the archive."""
        return arc.export_eml(mail_id)

    def mail_list_accounts() -> list:
        """The accounts in this archive with message counts and date ranges."""
        return arc.list_accounts()

    def mail_list_folders(account: Optional[str] = None) -> list:
        """Folders with message counts, optionally for one account."""
        return arc.list_folders(account)

    def mail_stats() -> dict:
        """Size and coverage of this archive: messages, attachments, how many have
        searchable text, date range, date of the last archive run."""
        return arc.stats()

    return {f.__name__: f for f in (mail_search, mail_get_message, mail_list_attachments,
                                    mail_get_attachment, mail_get_attachment_text,
                                    mail_export_eml, mail_list_accounts, mail_list_folders,
                                    mail_stats)}
