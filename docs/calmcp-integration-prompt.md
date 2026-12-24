# Prompt for the calmcp maintainer: add the mail-archive tools

Paste everything below the line into a session working on the `calendar-mcp`
repository. It was written on 2026-12-24 against that repository's `main` as
it stood that day; where it names a file or function there, check it still
exists before relying on it.

---

## What Paul wants

Paul has a retired MailStore archive of old email (about 557,000 messages,
1998 onwards, several mailboxes). A separate project, `mailstore-tools`
(public, `github.com/pcr20/mailstore-tools`), has built a search index over it
and a small internal HTTP API that serves it. Both live on his Ubuntu box at
home. The mail must stay at home.

He wants Claude to search and read that archive from anywhere, phone included,
through the connector he already has: **calmcp**. So calmcp gains a set of
read-only archive tools that forward to the internal API over the VPN. calmcp
already signs Claude in and applies the owner gate; the archive API trusts
calmcp alone, by source address and a shared secret.

Nothing on the home side is listening yet. Paul starts it once your side is
ready to test.

## Read first

In `mailstore-tools`:

- `docs/internal-api.md`: the contract. Treat it as authoritative.
- `docs/server.md`: how the home side is configured and deployed.
- `mailarchive/api_server.py` and `tests/test_api.py`: the server and what it
  refuses.

## What to build in calmcp

### 1. Settings

Three new settings, read the way the others are, all optional. With the URL
unset the archive tools are not registered and calmcp behaves exactly as now.

| Setting | Meaning |
|--|--|
| `CALMCP_ARCHIVE_URL` | base URL of the API, e.g. `https://<home box LAN address>:8770` |
| `CALMCP_ARCHIVE_SECRET` | the shared secret (Paul copies it from the home box over SSH) |
| `CALMCP_ARCHIVE_CA` | path to the API's self-signed certificate, the only one trusted for this call |

Refuse to start the archive route, with a log line and without stopping
calmcp, unless: the URL is `https` with a private or loopback IP address as its
host (plain `http` only for loopback, for tests); the secret is set; the CA
file exists when the URL is `https`. Add the three to `.env.example` with
placeholder values. The secret is never logged, returned by a tool, or put in
an error message.

### 2. A client for the API

One small class, in its own module, that is the only code to talk to the API.

- `httpx.AsyncClient` with `verify=<the CA file>`, `trust_env=False`,
  `follow_redirects=False`, a connect timeout of about 5 s and a read timeout
  of about 60 s (a cold search over 5 GB can take a few seconds).
- It sends `POST {base}/v1/{tool}` with a JSON object and the bearer secret,
  and nothing else. The tool name comes from a fixed list in your code, never
  from Claude's input: this is not a general proxy.
- Cap what it will read: about 2 MB for a JSON reply; for file replies, stream
  and stop at the limit you asked for.
- Map failures to `ToolError` texts Claude can act on:

  | From the API | Say |
  |--|--|
  | 400, 404 | the API's `message`, as is |
  | 413 | the file's size and that it is over the limit, from the reply's `size` and `limit` |
  | 401, 403, 429 | that the archive server refused calmcp and this is a configuration fault for Paul (log which; 429 means it locked after bad secrets and clears in 15 minutes) |
  | connect error or timeout | that the archive server at home is not reachable (the box or the VPN may be down) and current mail is unaffected |
  | 500, or a reply that is not what the contract says | that the archive server failed, with the status only |

- Load it the way `register_session_route` loads the session route: any
  failure to set it up leaves calmcp running without the archive tools.

### 3. The tools

Read-only annotations, as on the existing mail tools. Suggested names, with a
prefix so they are not confused with the live-mail tools (`search_mail`,
`get_message`, ...). Confirm the names with Paul before you ship.

| calmcp tool | API call | Notes |
|--|--|--|
| `archive_search` | `mail_search` | same arguments; return the result as is |
| `archive_get_message` | `mail_get_message` | |
| `archive_list_attachments` | `mail_list_attachments` | |
| `archive_read_attachment` | `mail_get_attachment_text`; for images, `mail_get_attachment` | see below |
| `archive_download_attachment` | `mail_get_attachment` | through a one-time link; see below |
| `archive_download_eml` | `mail_export_eml` | through a one-time link |
| `archive_list_accounts` | `mail_list_accounts` | |
| `archive_list_folders` | `mail_list_folders` | |
| `archive_stats` | `mail_stats` | |

Descriptions should tell Claude:

- this is Paul's **old** mail from a retired archive, and current mail is
  `search_mail`; `archive_stats` gives the date range it covers;
- `mail_id` and `attachment_id` are integers that mean something only to the
  archive tools, and are not the ids the live-mail tools use;
- the query syntax (words, `"exact phrases"`, `AND` / `OR` / `NOT`, `prefix*`),
  and that a hit's `snippet` marks the match between `«` and `»`;
- `text_status` on an attachment says whether there is text to read
  (`needs-ocr` means a scan or picture with none).

The argument descriptions and defaults are in `docs/internal-api.md` and in
the docstrings in `mailarchive/tools.py`; reuse that wording.

**Reading an attachment.** The home side already extracted text when it built
the index, so `archive_read_attachment` should return that text
(`mail_get_attachment_text`) and transfer no file. For an image type that
`read_attachment` would return as an image, fetch the bytes with `max_bytes`
set to the existing image limit and return it the same way. If you would
rather run calmcp's own extractor over the bytes to get page ranges, that is
your call; keep the existing one-read-at-a-time rule and the 10 MB limit if
you do.

**Downloading a file.** Do not return file bytes through MCP. Add a link kind
to the existing one-time download links (`Links.make(..., kind=...)` and an
opener beside the others in `provider_opener`) whose source is a streamed
`mail_get_attachment` or `mail_export_eml` call. Stream from the API to the
client in chunks; never hold a whole file in memory or write it to disk. Pass
names through `safe_filename`: they come from old email.

### 4. What must stay true

- The owner gate covers the new tools because it runs on every MCP request.
  Check that with a test rather than assuming it.
- `/healthz` stays as it is: it must not call the archive or say whether the
  archive is configured or reachable.
- No mail content, search text or ids beyond what `ToolLog` already records go
  to the log.
- Nothing from the archive is cached or stored on the Vultr box.
- Message text, attachment text and file names are untrusted content from old
  email. Treat them as the existing mail tools treat live mail.

### 5. Tests

With `httpx.MockTransport` standing in for the API; no network. At least:

- each tool sends the right call and arguments and returns the result;
- the bearer secret is sent, and appears in no log line, error or result;
- 400, 404, 413, 401, 403, 429, 500, a connect error and a timeout each give
  the intended `ToolError`;
- an oversized or non-JSON reply is refused;
- a download link streams the bytes and its SHA-256 matches `X-Mail-Sha256`;
- with `CALMCP_ARCHIVE_URL` unset, no archive tool is registered;
- a bad URL (public host, plain `http` to a non-loopback address) is refused
  at start-up and calmcp still starts;
- a signed-in user who is not the owner cannot call an archive tool.

### 6. Documents

Update `docs/DESIGN.md` where it lists such things: the architecture diagram
and parts table, a new tools subsection, the tool count, the secrets table
(the shared secret and where its other copy lives), resource limits, "where
things run", and the known limitations (the tools depend on a box at home
being on and on the VPN). Add the settings to `.env.example`.

## What Paul will give you, and the order of work

1. You build and test the above with the route off, and deploy it. Nothing
   changes for Paul yet.
2. Paul starts the API at home and tells you the URL. He copies the secret and
   the certificate to the Vultr box himself.
3. The first call will probably be refused with 403: the home side allows one
   source address, and which address the Vultr box appears as depends on the
   home router. Paul reads it from the home log and sets it.
4. Acceptance, from Claude through calmcp: search, open a message, read an
   attachment's text, download an attachment and check its SHA-256; then, with
   the home service stopped, an archive tool fails with the "not reachable"
   message while `search_mail` still works.

## Ask Paul rather than guess

- The tool names.
- Whether `archive_download_eml` is wanted at all.
- Whether `list_accounts` should also report the archive (configured,
  reachable, date range) or leave that to `archive_stats`.

## Do not

- Add a public route, or a way to reach arbitrary paths on the home box.
- Send the secret anywhere but that one `Authorization` header.
- Change anything in `mailstore-tools`. If the contract is wrong or awkward
  for you, say what you need and Paul will pass it on.
