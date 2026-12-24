# Historic server: how Claude reaches the retired archive

Claude reaches the retired archive through **calmcp**, Paul's existing
calendar-and-mail connector on the Vultr box. calmcp signs Claude in (Entra,
owner only) and forwards each archive tool call over the VPN to a small
internal API on the Ubuntu box at home, which holds the index and reads the
archive. The mail never leaves home except as answers to those calls.

```
Claude (web, phone, desktop)
  -> https://calmcp...            Apache + calmcp on the Vultr box: sign-in, owner gate
  -> VPN -> home router -> LAN
  -> mailarchive.api_server       Ubuntu box: shared secret, one allowed caller
  -> index.sqlite (local) and the archive containers (NAS, read-only)
```

This replaces the plan in the specification for a stand-alone MCP server with
its own OAuth (decision D5, settled 2026-12-24): no new public endpoint, no
second sign-in, and the tools appear in the connector Paul already uses,
including on his phone.

Status: the API and its tests are in place and have been run in-process only.
**Nothing is listening.** Starting it on the LAN, the firewall rule, the
read-only mount and the systemd unit need Paul's go-ahead and `sudo`. The
calmcp side is described in [calmcp-integration-prompt.md](calmcp-integration-prompt.md)
and is not built yet.

The contract between the two ends is [internal-api.md](internal-api.md).

## Configuration

Add a `[server]` table to the set's `config.toml` (nothing in it is secret):

```toml
[server]
host = "192.168.x.y"                 # this box's LAN address; default 127.0.0.1
port = 8770
allowed_clients = ["10.x.y.z"]       # the Vultr box, as this box sees it
certfile = "/var/lib/mailarchive/historic/tls/cert.pem"
keyfile  = "/var/lib/mailarchive/historic/tls/key.pem"
max_attachment_bytes = 104857600
```

- `host` must be a loopback or private address. `0.0.0.0` and public
  addresses are refused, so it cannot be opened to the internet by a typo.
- `allowed_clients` must be private addresses or networks. Keep it to the one
  address calmcp calls from. Check what that is with the first refused request
  in the log (`refused: source ...`), since it depends on the router.
- Port 8765 is already in use on this box, so the default here is 8770.

`python -m mailarchive.api_server check <set>` prints the settings and whether
the secret and index are in place. It never prints the secret.

## The shared secret

```
python -m mailarchive.api_server new-secret <set>
```

writes 64 random characters to `<set>/api.secret`, mode 0600, and prints only
the path. The server refuses to start if that file is readable by anyone but
its owner. Copy the contents to calmcp's settings on the Vultr box (the
integration prompt says where) over SSH, not through a chat or a document.
`--replace` makes a new one; calmcp then needs the new value.

## TLS between the two boxes

The last hop, home router to this box, is the home LAN in clear unless the API
serves TLS. A self-signed certificate that calmcp pins is enough:

```
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 3650 \
  -subj "/CN=mailarchive" -addext "subjectAltName=IP:192.168.x.y" \
  -keyout key.pem -out cert.pem
chmod 600 key.pem
```

Give calmcp `cert.pem` (it is not secret) as the only certificate it trusts
for this call.

## Who may call, and what they get

- A request from any address not in `allowed_clients` gets 403, whatever it
  carries.
- A request without the secret gets 401. That includes `ping`: there is no
  open health check.
- Ten bad secrets in 15 minutes lock the API for the rest of the window.
- All tools are read-only. Nothing in the API writes to the index or the
  archive.

## Log

To stdout (the journal under systemd): one line per call with the tool name,
outcome, ids, hit or byte count and time taken; one line per refusal with the
peer address. Never search text, message content or the secret.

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
   sudo -u mailarchive /opt/mailstore-tools/.venv/bin/python -m mailarchive.api_server new-secret /var/lib/mailarchive/historic
   ```
3. **Certificate**, as above, in `/var/lib/mailarchive/historic/tls/`, owned by
   the service user.
4. **Unit.** `deploy/mail-archive-historic.service` (sandboxed: unprivileged
   user, read-only file system apart from the set directory, no capabilities).
5. **Firewall.** Allow the port from the Vultr box's address only, for example
   `sudo ufw allow from <that address> to any port 8770 proto tcp`.
6. **calmcp.** Apply [calmcp-integration-prompt.md](calmcp-integration-prompt.md)
   and give it the address, the secret and the certificate.

## Who can read what

| Thing | Where | Who can read it |
|--|--|--|
| `.dat` containers and the `.key` file (together: every message) | Paul's NAS, `O:` | NAS accounts with access to that share; the service through its read-only mount |
| `index.sqlite` (message text, attachment text, addresses) | Ubuntu box, local disk | the service user (file mode 0600) and root |
| `api.secret` (lets its holder call the API from an allowed address) | Ubuntu box beside the index; a copy in calmcp's settings on the Vultr box | the service user and root here; the `calmcp` user and root there |
| Temporary `.fdb` copy | Ubuntu box, during an index build only | the user running the build; deleted when it ends |

The index alone is enough to read message text, so treat the box's disk as
holding mail. The key file never leaves the NAS.

What changes with this route: the Vultr box can now ask for any message. Its
compromise would expose the archive for as long as the secret stands, though
the data itself stays at home. Stopping the service here, or replacing the
secret, cuts it off.

## Acceptance checks still to run (after go-ahead)

- From Claude, through calmcp: search, open a message, read an attachment's
  text and fetch an attachment.
- A request without the secret gets 401, and one from another LAN or VPN
  address gets 403 (covered in-process by the test suite; repeat on the wire).
- The port does not answer from the internet, and calmcp's public endpoint
  returns nothing from the archive without Paul's sign-in.
- With this box off, the archive tools fail with a clear message and the rest
  of calmcp carries on.
