"""Uploaded cookies must load in yt-dlp's own parser, which asserts that the subdomain flag matches the leading dot."""
import json
import sys
from pathlib import Path

import pytest
from yt_dlp.cookies import YoutubeDLCookieJar

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.importer import _normalize_cookies_bytes  # noqa: E402


def load(raw: str, tmp_path):
    out, _ = _normalize_cookies_bytes(raw.encode())
    path = tmp_path / "cookies.txt"
    path.write_bytes(out)
    jar = YoutubeDLCookieJar(str(path))
    jar.load(ignore_discard=True, ignore_expires=True)
    return {c.name: c for c in jar}


@pytest.mark.parametrize("host_only", [True, False, None])
@pytest.mark.parametrize("domain", [".youtube.com", "www.youtube.com"])
def test_json_export_loads(domain, host_only, tmp_path):
    cookie = {"domain": domain, "name": "SID", "value": "a%3D", "path": "/", "secure": True, "hostOnly": host_only}
    jar = load(json.dumps([cookie]), tmp_path)
    assert jar["SID"].value == "a%3D"
    assert jar["SID"].domain == domain


def test_netscape_export_with_wrong_flags_loads(tmp_path):
    raw = (
        "# Netscape HTTP Cookie File\r\n"
        ".youtube.com\tFALSE\t/\tTRUE\t0\tA\t1\r\n"
        "www.youtube.com\tTRUE\t/\tTRUE\t1999999999\tB\t2\r\n"
        "#HttpOnly_.youtube.com\tFALSE\t/\tTRUE\t1999999999\tC\t3\r\n"
    )
    jar = load(raw, tmp_path)
    assert {n: c.value for n, c in jar.items()} == {"A": "1", "B": "2", "C": "3"}
