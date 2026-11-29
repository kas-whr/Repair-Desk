"""Measure the Repair Desk API version split through the Gateway."""

import argparse
from collections import Counter
from contextlib import closing
import csv
from datetime import datetime, timezone
import http.client
import json
from pathlib import Path
from urllib.parse import urlsplit

VERSIONS = ("v1.0.0", "v2.0.0")
EXPECTED = (90, 10)
ENDPOINT = "/api/v1/version"
DEFAULT_OUTPUT = Path(__file__).resolve().parents[2] / "logs" / "balancing"


def request_version(connection_type, host, port):
    status, header_version, body_version, pod = "", "", "", ""
    try:
        with closing(connection_type(host, port, timeout=5)) as connection:
            connection.request("GET", ENDPOINT)
            with connection.getresponse() as response:
                status = response.status
                header_version = response.getheader("X-App-Version", "")
                if status != 200:
                    return status, header_version, "", "", "http_error"
                body = json.load(response)
                if isinstance(body, dict):
                    body_version = body.get("version", "")
                    pod = body.get("pod", "")
    except (OSError, http.client.HTTPException):
        return status, header_version, body_version, pod, "transport_error"
    except ValueError:
        return status, header_version, body_version, pod, "invalid_json"

    if body_version not in VERSIONS or body_version != header_version:
        return status, header_version, body_version, pod, "unexpected_response"
    return status, header_version, body_version, pod, "ok"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8899", help="Envoy base URL")
    parser.add_argument("--count", type=int, default=200)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    if not 100 <= args.count <= 200:
        parser.error("--count must be between 100 and 200")

    try:
        base_url = urlsplit(args.url)
        port = base_url.port
    except ValueError as error:
        parser.error(str(error))

    connections = {"http": http.client.HTTPConnection, "https": http.client.HTTPSConnection}
    if (
        base_url.scheme not in connections
        or not base_url.hostname
        or base_url.username is not None
        or base_url.path not in ("", "/")
        or base_url.query
        or base_url.fragment
    ):
        parser.error("--url must be an HTTP or HTTPS base URL without a path")

    url = f"{base_url.scheme}://{base_url.netloc}{ENDPOINT}"
    connection_type = connections[base_url.scheme]
    args.output.mkdir(parents=True, exist_ok=True)
    counts = Counter()
    errors = Counter()
    started = datetime.now(timezone.utc)

    with (args.output / "traffic.tsv").open("w", encoding="utf-8", newline="") as file:
        log = csv.writer(file, delimiter="\t", lineterminator="\n")
        log.writerow(("request", "http_status", "header_version", "body_version", "pod", "result"))
        for number in range(1, args.count + 1):
            status, header, version, pod, result = request_version(connection_type, base_url.hostname, port)
            log.writerow((number, status, header, version, pod, result))
            if result == "ok":
                counts[version] += 1
            else:
                errors[result] += 1

    finished = datetime.now(timezone.utc)
    valid = sum(counts.values())
    lines = [
        f"Started (UTC): {started.isoformat(timespec='seconds')}",
        f"Finished (UTC): {finished.isoformat(timespec='seconds')}",
        f"URL: {url}",
        f"Requests: {args.count}",
        f"Valid HTTP 200 responses: {valid}",
    ]
    for version, expected in zip(VERSIONS, EXPECTED):
        if valid:
            percentage = counts[version] / valid * 100
            share = f"{percentage:.2f}% (target {expected}%, {percentage - expected:+.2f} pp)"
        else:
            share = f"n/a (target {expected}%)"
        lines.append(f"{version}: {counts[version]} / {valid} = {share}")
    lines.append(f"Errors: {sum(errors.values())}")
    lines.extend(f"  {error}: {count}" for error, count in sorted(errors.items()))

    summary = "\n".join(lines) + "\n"
    (args.output / "summary.txt").write_text(summary, encoding="utf-8")
    print(summary, end="")
    return int(bool(errors) or any(counts[version] == 0 for version in VERSIONS))


if __name__ == "__main__":
    raise SystemExit(main())
