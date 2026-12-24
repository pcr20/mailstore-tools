# Historic server: MCP over HTTP on the Ubuntu box

`mailarchive/mcp_server.py` serves one archive set as an MCP server over
streamable HTTP. All its tools are read-only. Every MCP request needs an OAuth
bearer token.

Status: the code and its tests are in place and have been run in-process only.
**It has not been started on a network address.** Doing that, the read-only
mount and the systemd unit all need Paul's go-ahead (spec sections 7 and 10) and
`sudo`.

## Tools

| Tool | Does |
|--|--|
| `mail_search` | full-text search with account, folder, date, sender, recipient and attachment filters |
| `mail_get_message` | one message: text, HTML, headers or all, plus its attachment list |
| `mail_list_attachments` | a message's attachments and whether each has searchable text |
| `mail_get_attachment_text` | the text extracted from an attachment |
| `mail_get_attachment` | the file itself, inline up to `max_attachment_bytes` (images as images) |
| `mail_export_eml` | the whole message as an `.eml`, up to the same size cap |
| `mail_list_accounts`, `mail_list_folders`, `mail_stats` | what the archive holds |

The live tools planned for `paul-tools` use the same names and shapes.

## Configuration

Add a `[server]` table to the set's `config.toml`:

```toml
[server]
host = "127.0.0.1"                   # address to listen on; default is loopback only
port = 8765
public_url = "https://mail-archive.example.lan:8765"   # the URL clients use
certfile = "/etc/mailarchive/tls/fullchain.pem"        # when serving https directly
keyfile  = "/etc/mailarchive/tls/key.pem"
allowed_hosts = []                   # extra Host header values to accept
allowed_origins = []                 # extra browser Origins to accept
max_attachment_bytes = 5000000
```

- `public_url` must be `https://` unless it is a loopback address: the MCP SDK
  refuses a plain-http OAuth issuer anywhere else. So a server reached over the
  VPN needs a certificate the client trusts, or a TLS-terminating proxy in
  front of it. Which one depends on decision D5.
- Requests whose `Host` header is not the public URL's host, the listen
  address or an entry in `allowed_hosts` are refused (DNS-rebinding guard).
- With no `[server]` table it listens on `127.0.0.1:8765` only.

## Sign-in (OAuth 2.1, one user)

The server is its own authorization server, built on the MCP SDK's handlers:
dynamic client registration, authorization code with PKCE, refresh tokens that
rotate on use, revocation.

- Set the password once, on the box (it is prompted for and never echoed):

  ```
  python -m mailarchive.mcp_server set-password /var/lib/mailarchive/historic
  ```

  Setting it again ends every existing sign-in.
- When a client connects, the browser opens the server's `/login` page, which
  names the client and where it will return to, and asks for the password.
- Five wrong passwords lock sign-in for 15 minutes.
- A client may only register redirect URIs under `https://claude.ai/`,
  `https://claude.com/` or a loopback address (`redirect_prefixes` to change).
- Access tokens last 1 hour, refresh tokens 60 days.
- `auth.json` beside the index holds the password as an scrypt hash, the
  registered clients and SHA-256 hashes of the tokens. It is mode 0600. No
  password or token is stored or logged in clear.

Open routes, none of which returns archive data: the two `/.well-known/`
metadata documents, `/register`, `/authorize`, `/token`, `/revoke`, `/login`.
There is no health-check route. Anything else without a valid token gets 401
(or 404 for an unknown path).

## Log

To stdout (the journal under systemd): one line per HTTP request with method,
path and status, and one per tool call with the tool name, ids, hit count and
time taken. Never search text, message content, passwords or tokens.

## Deployment steps (need sudo; not done yet)

1. **Read-only mount.** The box's existing mount of the NAS share is read-write
   for the desktop user. Give the service its own read-only mount of just the
   archive, for example in `/etc/fstab`:

   ```
   //NAS/Documents/<path>/Mailstore  /mnt/mailarchive  cifs  ro,credentials=/etc/mailarchive/nas.cred,uid=mailarchive,gid=mailarchive,file_mode=0440,dir_mode=0550,vers=3.0,_netdev,x-systemd.automount  0 0
   ```

   Better still, use a NAS account that has read-only rights on that folder.
2. **Service user and files.**

   ```
   sudo useradd --system --home /var/lib/mailarchive --shell /usr/sbin/nologin mailarchive
   sudo install -d -o mailarchive -g mailarchive -m 700 /var/lib/mailarchive/historic
   # copy index.sqlite and config.toml there; point data_dir at /mnt/mailarchive/Data
   sudo -u mailarchive /opt/mailstore-tools/.venv/bin/python -m mailarchive.mcp_server set-password /var/lib/mailarchive/historic
   ```
3. **Unit.** `deploy/mail-archive-historic.service` (sandboxed: unprivileged
   user, read-only file system apart from the set directory, no capabilities).
4. **Firewall.** Allow the port from the LAN/VPN ranges only.

## Who can read what

| Thing | Where | Who can read it |
|--|--|--|
| `.dat` containers and the `.key` file (together: every message) | Paul's NAS, `O:` | NAS accounts with access to that share; the service through its read-only mount |
| `index.sqlite` (message text, attachment text, addresses) | Ubuntu box, local disk | the service user (file mode 0600) and root |
| `auth.json` (password hash, token hashes) | Ubuntu box, beside the index | the service user and root |
| Temporary `.fdb` copy | Ubuntu box, during an index build only | the user running the build; deleted when it ends |

The index alone is enough to read message text, so treat the box's disk as
holding mail. The key file never leaves the NAS; the server reads it over the
mount each time it starts.

## Acceptance checks still to run (after go-ahead)

- Claude reaches the endpoint by the D5 route, searches, opens a message and
  retrieves an attachment.
- An unauthenticated request gets 401 (covered by the test suite in-process).
- The endpoint does not answer from outside the VPN.
