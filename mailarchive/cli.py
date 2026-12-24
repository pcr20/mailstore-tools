"""Command line for an archive set.

  python -m mailarchive <set> search "<query>" [--account A] [--from S] [--to R] ...
  python -m mailarchive <set> text <mailid>            body text
  python -m mailarchive <set> eml <mailid> [out.eml]   export one message
  python -m mailarchive <set> message <mailid> [--part text|html|headers|all]
  python -m mailarchive <set> attachments <mailid>
  python -m mailarchive <set> attachment <mailid> <attachment_id> [out]
  python -m mailarchive <set> attachment-text <mailid> <attachment_id>
  python -m mailarchive <set> accounts | folders | stats | failures
  python -m mailarchive <set> build [--fbclient PATH] [--tmp DIR] [--workers N]

<set> is the archive-set directory (holding config.toml and index.sqlite).
All commands except `build` are read-only; `build` writes only the index.
"""
import argparse
import json
import os
import sys

from .query import ArchiveSet, NotFound


def _print_hits(res):
    for h in res["hits"]:
        print("[%s] %s  %s/%s  %s" % (h["mail_id"], (h["date"] or "")[:16], h["account"], h["folder"],
                                      "+".join(h["matched"])))
        print("      from: %s" % h["from"])
        print("   subject: %s" % h["subject"])
        if h.get("attachment_name"):
            print("      file: %s (attachment %s)" % (h["attachment_name"], h["attachment_id"]))
        if h.get("snippet"):
            print("           %s" % " ".join(h["snippet"].split()))
    if res["has_more"]:
        print("(more results: raise --limit or use --offset)")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) >= 2 and argv[1] == "build":
        from .indexer import main as build_main
        return build_main([argv[0]] + argv[2:])
    ap = argparse.ArgumentParser(prog="mailarchive", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("set")
    ap.add_argument("--json", action="store_true", help="print JSON")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search")
    s.add_argument("query", nargs="?")
    s.add_argument("limit_pos", nargs="?", type=int, help=argparse.SUPPRESS)
    s.add_argument("--account")
    s.add_argument("--folder")
    s.add_argument("--since", dest="date_from")
    s.add_argument("--until", dest="date_to")
    s.add_argument("--from", dest="sender")
    s.add_argument("--to", dest="recipient")
    s.add_argument("--has-attachment", action="store_true", default=None)
    s.add_argument("--scope", default="subject,body,attachment")
    s.add_argument("--sort", choices=("relevance", "date"), default="relevance")
    s.add_argument("--limit", type=int, default=20)
    s.add_argument("--offset", type=int, default=0)
    for name in ("text", "attachments"):
        x = sub.add_parser(name)
        x.add_argument("mailid", type=int)
    x = sub.add_parser("message")
    x.add_argument("mailid", type=int)
    x.add_argument("--part", default="all", choices=("text", "html", "headers", "all"))
    x.add_argument("--max-chars", type=int, default=None)
    x = sub.add_parser("eml")
    x.add_argument("mailid", type=int)
    x.add_argument("out", nargs="?")
    x = sub.add_parser("attachment")
    x.add_argument("mailid", type=int)
    x.add_argument("attachment_id", type=int)
    x.add_argument("out", nargs="?")
    x = sub.add_parser("attachment-text")
    x.add_argument("mailid", type=int)
    x.add_argument("attachment_id", type=int)
    x.add_argument("--max-chars", type=int, default=None)
    for name in ("accounts", "folders", "stats", "failures"):
        sub.add_parser(name)
    a = ap.parse_args(argv)
    arc = ArchiveSet(a.set)

    def dump(obj):
        print(json.dumps(obj, indent=1, ensure_ascii=False))

    try:
        if a.cmd == "search":
            res = arc.search(a.query, account=a.account, folder=a.folder, date_from=a.date_from,
                             date_to=a.date_to, sender=a.sender, recipient=a.recipient,
                             has_attachment=a.has_attachment, scope=a.scope,
                             limit=a.limit_pos or a.limit, offset=a.offset, sort=a.sort)
            dump(res) if a.json else _print_hits(res)
        elif a.cmd == "text":
            m = arc.get_message(a.mailid, "text", None)
            if a.json:
                dump(m)
            else:
                print("Subject:", m["subject"])
                print("From   :", m["from"])
                print("To     :", m["to"])
                print("Date   :", m["date"])
                print()
                print(m["text"])
        elif a.cmd == "message":
            m = arc.get_message(a.mailid, a.part, a.max_chars)
            if a.json:
                dump(m)
            else:
                for k in ("headers", "text", "html"):
                    if m.get(k):
                        print(m[k])
                        print()
                for att in m["attachments"]:
                    print("attachment %(attachment_id)s: %(filename)s (%(mime_type)s, %(size)s bytes, "
                          "text: %(text_status)s)" % att)
        elif a.cmd == "eml":
            raw = arc.export_eml(a.mailid)
            out = a.out or "mail_%d.eml" % a.mailid
            with open(out, "wb") as fh:
                fh.write(raw)
            print("wrote %s (%d bytes)" % (out, len(raw)))
        elif a.cmd == "attachments":
            atts = arc.list_attachments(a.mailid)
            if a.json:
                dump(atts)
            else:
                for att in atts:
                    print("%(attachment_id)s\t%(size)s\t%(mime_type)s\t%(text_status)s\t%(filename)s" % att)
        elif a.cmd == "attachment":
            att = arc.get_attachment(a.mailid, a.attachment_id)
            out = a.out or os.path.basename(att["filename"].replace("\\", "/")) or "attachment.bin"
            with open(out, "wb") as fh:
                fh.write(att["data"])
            print("wrote %s (%d bytes, %s)" % (out, len(att["data"]), att["mime_type"]))
        elif a.cmd == "attachment-text":
            t = arc.get_attachment_text(a.mailid, a.attachment_id, a.max_chars)
            dump(t) if a.json else print(t["text"] if t["status"] == "ok" else "(no text: %s)" % t["status"])
        elif a.cmd == "accounts":
            rows = arc.list_accounts()
            if a.json:
                dump(rows)
            else:
                for r in rows:
                    print("%(account)-10s %(messages)8d messages  %(folders)4d folders  %(date_from)s to %(date_to)s" % r)
        elif a.cmd == "folders":
            rows = arc.list_folders()
            if a.json:
                dump(rows)
            else:
                for r in rows:
                    print("%(messages)8d  %(account)s  %(group)s/%(folder)s" % r)
        elif a.cmd == "stats":
            dump(arc.stats())
        elif a.cmd == "failures":
            rows = arc.failures()
            if a.json:
                dump(rows)
            else:
                for r in rows:
                    print("%(files)8d  %(reason)-18s %(ext)s" % r)
    except NotFound as ex:
        print("not found:", ex, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
