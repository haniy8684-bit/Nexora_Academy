"""Run pip-audit --local --strict against existing version-specific PyPI cache records."""

import argparse
import os
import sys
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from cachecontrol.caches import FileCache
from cachecontrol.serialize import Serializer
from packaging.utils import canonicalize_name
from pip_audit._cli import audit
from requests import Session
from requests.adapters import HTTPAdapter


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    args = parser.parse_args()
    cache = FileCache(str(args.cache))
    dates = set()

    def cached(session, request, **kwargs):
        url = urlsplit(request.url)
        parts = url.path.strip("/").split("/")
        if (
            request.method != "GET"
            or url.netloc != "pypi.org"
            or len(parts) != 4
            or parts[0] != "pypi"
            or parts[3] != "json"
        ):
            raise ValueError("Unexpected advisory request")
        entry = cache.get(request.url)
        raw = Serializer().loads(request, entry)
        if raw is None:
            # CPython 3.13 and 3.14 advertise different compression capabilities.
            # Replay the same representation using the common gzip/deflate variant.
            request.headers["Accept-Encoding"] = "gzip, deflate"
            raw = Serializer().loads(request, entry)
        if raw is None or raw.status != 200:
            raise ValueError(f"Missing advisory snapshot for {parts[1]} {parts[2]}")
        response = HTTPAdapter().build_response(request, raw)
        data = response.json()
        if (
            canonicalize_name(data["info"]["name"]) != parts[1]
            or data["info"]["version"] != parts[2]
            or not isinstance(data["vulnerabilities"], list)
        ):
            raise ValueError("Mismatched or incomplete advisory snapshot")
        dates.add(response.headers["Date"])
        return response

    os.environ.update(PIP_NO_INDEX="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    sys.argv = [
        "pip-audit",
        "--local",
        "--strict",
        "--format",
        "json",
        "--cache-dir",
        str(args.cache),
    ]
    try:
        # Supply the original cached HTTP bytes, leaving collection and vulnerability matching to pip-audit.
        with patch.object(Session, "send", cached):
            audit()
    finally:
        if dates:
            print("Cached HTTP response dates:", sorted(dates), file=sys.stderr)


if __name__ == "__main__":
    main()
