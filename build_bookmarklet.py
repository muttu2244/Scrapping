"""Inline profile.json into autofill.js and emit a bookmarklet URL + console snippet.

    python build_bookmarklet.py

Writes:
    bookmarklet.txt        one line: javascript:...  (paste as a bookmark URL)
    bookmarklet_console.js the same script, for pasting into DevTools console
"""
import json
import pathlib
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent
PROFILE = ROOT / "profile.json"
SCRIPT = ROOT / "autofill.js"

PLACEHOLDER_KEYS = ["firstName", "lastName", "email", "phone"]


def main() -> int:
    profile = json.loads(PROFILE.read_text(encoding="utf-8"))
    body = SCRIPT.read_text(encoding="utf-8")

    missing = [k for k in PLACEHOLDER_KEYS if not str(profile.get(k, "")).strip()]
    if missing:
        print("! profile.json still empty: " + ", ".join(missing) + " - the script will skip these.")

    payload = json.dumps(profile, separators=(",", ":"), ensure_ascii=False)
    source = "window.__ATS_PROFILE__=" + payload + ";\n" + body

    (ROOT / "bookmarklet_console.js").write_text(source, encoding="utf-8")

    url = "javascript:" + urllib.parse.quote(source, safe="")
    (ROOT / "bookmarklet.txt").write_text(url, encoding="utf-8")

    print(f"profile bytes : {len(payload)}")
    print(f"script bytes  : {len(source)}")
    print(f"bookmarklet   : {len(url)} chars (Chrome accepts roughly 64k)")
    print("wrote bookmarklet.txt and bookmarklet_console.js")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
