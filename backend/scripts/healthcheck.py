"""Container readiness probe; uses only the Python standard library."""

import argparse
import sys
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:5000/api/v1/health/ready")
    parser.add_argument("--timeout", type=float, default=3)
    args = parser.parse_args()
    try:
        with urlopen(args.url, timeout=args.timeout) as response:  # noqa: S310 -- operator-supplied health URL, not request input
            return 0 if response.status == 200 else 1
    except (HTTPError, URLError, TimeoutError) as error:
        print(f"Readiness check failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
