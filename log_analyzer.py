#!/usr/bin/env python3
"""Summarize Apache/Nginx common or combined HTTP access logs."""

import argparse
import gzip
import json
import re
import sys
from collections import Counter
from pathlib import Path

# Common and combined log formats share the same fields through bytes sent.
# The trailing combined fields (referrer and user agent) are not needed.
ACCESS_LINE = re.compile(
    r'^(?P<client>\S+)\s+\S+\s+\S+\s+\[[^\]]+\]\s+'
    r'"(?P<request>(?:[^"\\]|\\.)*)"\s+'
    r'(?P<status>[1-5][0-9]{2})\s+(?:[0-9]+|-)(?:\s+.*)?$'
)


def top_entries(counter, limit):
    return [
        {"value": value, "requests": count}
        for value, count in sorted(counter.items(), key=lambda item: (-item[1], item[0]))[:limit]
    ]


def analyze(lines, limit=10):
    status_codes = Counter()
    clients = Counter()
    endpoints = Counter()
    total_lines = malformed = missing_endpoint = 0

    for line in lines:
        total_lines += 1
        match = ACCESS_LINE.fullmatch(line.rstrip("\r\n"))
        if not match:
            malformed += 1
            continue

        status = int(match["status"])
        status_codes[status] += 1
        clients[match["client"]] += 1

        request = match["request"].split()
        if len(request) in (2, 3) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", request[0]):
            # Group query-string variants under the same endpoint.
            endpoint = request[1].split("?", 1)[0]
            endpoints[endpoint] += 1
        else:
            # A log entry can have a valid status even if the request is incomplete.
            missing_endpoint += 1

    total_requests = sum(status_codes.values())
    client_errors = sum(n for code, n in status_codes.items() if 400 <= code < 500)
    server_errors = sum(n for code, n in status_codes.items() if 500 <= code < 600)

    return {
        "total_lines": total_lines,
        "valid_requests": total_requests,
        "malformed_lines": malformed,
        "requests_without_endpoint": missing_endpoint,
        "unique_clients": len(clients),
        "status_codes": {str(code): status_codes[code] for code in sorted(status_codes)},
        "not_found_404": status_codes[404],
        "client_errors_4xx": client_errors,
        "server_errors_5xx": server_errors,
        "server_error_rate_percent": round(100 * server_errors / total_requests, 2)
        if total_requests else 0.0,
        "top_endpoints": top_entries(endpoints, limit),
        "top_clients": top_entries(clients, limit),
    }


def text_report(report):
    lines = [
        "WEB ACCESS LOG REPORT",
        "---------------------",
        f"Lines processed:           {report['total_lines']}",
        f"Valid requests:            {report['valid_requests']}",
        f"Malformed lines:           {report['malformed_lines']}",
        f"Requests without endpoint: {report['requests_without_endpoint']}",
        f"Unique client addresses:   {report['unique_clients']}",
        f"404 errors:                {report['not_found_404']}",
        f"4xx client errors:         {report['client_errors_4xx']}",
        f"5xx server errors:         {report['server_errors_5xx']}",
        f"Server error rate:         {report['server_error_rate_percent']:.2f}%",
        "",
        "HTTP STATUS COUNTS",
    ]
    lines.extend(f"  {code}: {count}" for code, count in report["status_codes"].items())
    if not report["status_codes"]:
        lines.append("  (none)")
    for heading, key in (
        ("MOST REQUESTED ENDPOINTS", "top_endpoints"),
        ("MOST ACTIVE CLIENT ADDRESSES", "top_clients"),
    ):
        lines.extend(["", heading])
        for row in report[key]:
            # Escape control characters from untrusted log content.
            label = json.dumps(row["value"], ensure_ascii=True)
            lines.append(f"  {row['requests']:>6}  {label}")
        if not report[key]:
            lines.append("  (none)")
    return "\n".join(lines)


def positive_integer(value):
    try:
        number = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a positive integer") from error
    if number <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logfile", type=Path, help="Access log file (plain text or .gz)")
    parser.add_argument("--top", type=positive_integer, default=10, help="Number of top results")
    parser.add_argument("--format", choices=("text", "json"), default="text", help="Report format")
    args = parser.parse_args()

    opener = gzip.open if args.logfile.suffix == ".gz" else open
    try:
        with opener(args.logfile, "rt", encoding="utf-8", errors="replace") as file:
            report = analyze(file, args.top)
    except (OSError, EOFError) as error:
        print(f"ERROR: Unable to read {args.logfile}: {error}", file=sys.stderr)
        return 1

    print(json.dumps(report, indent=2) if args.format == "json" else text_report(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
