# Internal API of the historic mail-archive server

This is the contract between `mailarchive/api_server.py` (on Paul's Ubuntu box
at home) and its one caller, calmcp (on the Vultr box). Version: `v1`.

## Transport

- `https://<box LAN address>:8770` with a self-signed certificate that the
  caller pins, or `http://` when both ends are on loopback (tests).
- The path from the Vultr box is the OpenVPN tunnel to the home router, then
  the home LAN.
- One request per call; no sessions, no cookies, no redirects.

## Who may call

Both conditions hold for every route, `ping` included:

1. The TCP peer address is in the server's `allowed_clients`. Otherwise `403`
   with an empty body. `X-Forwarded-For` and similar headers are ignored.
2. `Authorization: Bearer <secret>` matches the server's `api.secret`.
   Otherwise `401` with an empty body.

Ten bad secrets within 15 minutes lock the API (`429`, empty body) until the
window passes, for every caller.

## Calls

`POST /v1/<tool>` with `Content-Type: application/json` and a JSON object of
arguments (an empty body means no arguments). At most 64 KB.

| Status | Body | Meaning |
|--|--|--|
| 200 | `{"result": ...}` | done; see each tool |
| 200 | the file's bytes | `mail_get_attachment`, `mail_export_eml` |
| 400 | `{"error": "bad_arguments", "message": ...}` | unknown, missing or wrongly typed argument, or a bad value |
| 404 | `{"error": "not_found", "message": ...}` | no such message or attachment (also for messages in excluded folders) |
| 404 | `{"error": "unknown_tool", ...}` | no such tool |
| 413 | `{"error": "too_large", "size", "limit", "filename", "mime_type", "message"}` | the file is over the limit for this request |
| 500 | `{"error": "internal", "message": ...}` | the message names the exception type only |

`message` texts are safe to show to Claude. Types are strict: an integer
argument must be a JSON number, not a string.

### `ping`

No arguments. `{"ok": true, "set": "<set name>", "version": "...", "tools": [...]}`.

### `mail_search`

| Argument | Type | Default | |
|--|--|--|--|
| `query` | string or null | null | words, `"exact phrases"`, `AND` / `OR` / `NOT`, `prefix*`; null lists by filters only |
| `account` | string or null | null | one label from `mail_list_accounts` |
| `folder` | string or null | null | part of a folder path |
| `date_from`, `date_to` | string or null | null | `YYYY-MM-DD`, inclusive |
| `sender`, `recipient` | string or null | null | part of a name or address |
| `has_attachment` | boolean or null | null | |
| `scope` | string | `"subject,body,attachment"` | comma list of those three |
| `sort` | string | `"relevance"` | or `"date"` (newest first) |
| `limit` | integer | 20 | |
| `offset` | integer | 0 | |

Result: `{"hits": [...], "has_more": bool}`, one hit per message. A hit has
`mail_id`, `date`, `from`, `to`, `subject`, `account`, `folder`, `matched`
(where the match was), `snippet` (the match between `«` and `»`), and
`attachment_name` / `attachment_id` when the match was inside an attachment.

### `mail_get_message`

`mail_id` (integer, required), `part` (`"text"`, `"html"`, `"headers"` or
`"all"`; default `"text"`), `max_chars` (integer, default 20000). The result
has the headers or body asked for, `truncated`, and `attachments` (as below).

### `mail_list_attachments`

`mail_id`. A list of `{"attachment_id", "filename", "mime_type", "size",
"text_status"}`; `text_status` is `ok` or the reason there is no searchable
text (for example `needs-ocr`).

### `mail_get_attachment_text`

`mail_id`, `attachment_id`, `max_chars` (default 20000). The text this server
extracted when it built the index: `{"text", "status", "truncated", "filename",
"mime_type", ...}`.

### `mail_get_attachment` (bytes)

`mail_id`, `attachment_id`, and optionally `max_bytes` (integer): the caller's
own limit for this request, on top of the server's `max_attachment_bytes`.

Response: the file's bytes, with

- `Content-Type`: the type recorded in the message, or `application/octet-stream`;
- `X-Mail-Filename`: the file name, UTF-8, percent-encoded;
- `X-Mail-Sha256`: hex SHA-256 of the body;
- `Content-Length`.

Over the limit: `413` as above, which carries the size and name, so a caller
can ask with `max_bytes: 0` to learn them without transferring the file.

The file name and type come from an old email and are untrusted.

### `mail_export_eml` (bytes)

`mail_id`, optional `max_bytes`. The whole message rebuilt as RFC 822, with
`Content-Type: message/rfc822` and the same headers; the name is
`mail_<id>.eml`.

### `mail_list_accounts`, `mail_list_folders`, `mail_stats`

`mail_list_folders` takes `account` (string or null). The others take nothing.
Counts, date ranges and folder paths; `mail_stats` also has the date of the
last archive run.

## What the server logs

One line per call: tool, outcome, time taken, ids, hit count or byte count.
One line per refusal with the peer address. Never arguments, search text,
content or the secret.
