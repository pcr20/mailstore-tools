# Command line: searching and reading an archive set

`python -m mailarchive <set> <command>` works on one archive set: a directory
holding `config.toml` and `index.sqlite` (see [indexing.md](indexing.md)). Every
command here is read-only. It opens the index read-only and the `.dat`
containers read-only, and never needs Firebird or MailStore.

```
python -m mailarchive <set> search "<query>" [options]
python -m mailarchive <set> text <mailid>
python -m mailarchive <set> eml <mailid> [out.eml]
python -m mailarchive <set> message <mailid> [--part text|html|headers|all] [--max-chars N]
python -m mailarchive <set> attachments <mailid>
python -m mailarchive <set> attachment <mailid> <attachment_id> [out-file]
python -m mailarchive <set> attachment-text <mailid> <attachment_id>
python -m mailarchive <set> accounts | folders | stats | failures
```

Put `--json` before the command for JSON output.

## Search

| Option | Meaning |
|--|--|
| `--account A` | one account label from `accounts` |
| `--folder TEXT` | part of a folder path |
| `--since YYYY-MM-DD`, `--until YYYY-MM-DD` | message date range, inclusive |
| `--from TEXT`, `--to TEXT` | part of a sender / recipient name or address |
| `--has-attachment` | only messages with attachments |
| `--scope subject,body,attachment` | where to look (default: all three) |
| `--sort relevance\|date` | default relevance; `date` is newest first |
| `--limit N`, `--offset N` | paging (default 20) |

The query uses SQLite FTS5 syntax: words (all must match), `"exact phrase"`,
`AND` / `OR` / `NOT`, `prefix*`. Text that is not valid FTS5, such as an email
address, is searched as plain words. Matching ignores case and accents.

With all three scopes, sender and recipient names and addresses are searched
too. One hit is returned per message, saying where it matched (`subject`,
`body`, `address`, `attachment`) with a snippet; the match is between « ».

Two limits to know:

- Words must all be in the message (subject, addresses, body) or all in one
  attachment. A query with one word in the body and another in an attachment
  does not match; search for each separately.
- Attachment text exists for PDFs with a text layer, Office documents
  (`docx/xlsx/pptx`, `doc/xls/ppt`, OpenDocument, RTF), text and HTML files,
  and the contents of zip files, attached emails and `winmail.dat`. Scanned
  PDFs and images have none (`failures` lists them as `needs-ocr`).

## Reading

- `text` prints the plain body (the HTML body converted to text if there is no
  plain one). `message --part all` adds the headers and the attachment list.
- `attachments` lists `attachment_id`, size, type, text status and file name.
- `attachment` writes the file; `attachment-text` prints its extracted text.
- `eml` writes the message as an `.eml` file, rebuilt from the stored parts.
  Parts that MailStore stored decoded are re-encoded as their headers say, so
  the result opens in any mail program, but it is not guaranteed to be
  byte-identical to the original.

## From Python

```python
from mailarchive.query import ArchiveSet
arc = ArchiveSet("/path/to/set")
res = arc.search("invoice", account="paul", date_from="2020-01-01", limit=5)
msg = arc.get_message(res["hits"][0]["mail_id"], part="all")
```

The same functions back both MCP front ends (`mailarchive/tools.py`).
