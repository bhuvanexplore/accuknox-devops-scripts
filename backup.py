#!/usr/bin/env python3
"""Create a compressed directory backup, upload to S3 and verify its integrity."""

import argparse
import hashlib
import logging
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def s3_copy(source, destination, profile=None, region=None, upload=False):
    command = ["aws", "s3", "cp", str(source), str(destination),
               "--only-show-errors", "--no-cli-pager"]
    if profile:
        command += ["--profile", profile]
    if region:
        command += ["--region", region]
    if upload:
        command += ["--sse", "AES256", "--checksum-algorithm", "SHA256"]
    else:
        command += ["--checksum-mode", "ENABLED"]

    env = os.environ.copy()
    env["AWS_CLI_AUTO_PROMPT"] = "off"
    env.setdefault("AWS_RETRY_MODE", "standard")
    env.setdefault("AWS_MAX_ATTEMPTS", "3")
    subprocess.run(command, env=env, check=True, timeout=3600,
                   capture_output=True, text=True)


def backup(args):
    source = Path(args.source).expanduser().resolve(strict=True)
    if not source.is_dir():
        raise ValueError("Source must be a directory.")
    if not shutil.which("aws"):
        raise RuntimeError("AWS CLI is not installed or not on PATH.")
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", args.bucket):
        raise ValueError("Provide a bucket name, not an S3 URI.")

    name = re.sub(r"[^a-zA-Z0-9._-]", "_", source.name) or "directory"
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive_name = f"{name}-{timestamp}-{uuid4().hex[:12]}.tar.gz"
    key = "/".join(part for part in (args.prefix.strip("/"), archive_name) if part)
    destination = f"s3://{args.bucket}/{key}"

    with tempfile.TemporaryDirectory(prefix="s3-backup-") as temp_dir:
        work = Path(temp_dir).resolve()
        if work.is_relative_to(source):
            raise ValueError("Source cannot contain the temporary backup directory.")
        archive = work / archive_name
        restored = work / "downloaded.tar.gz"
        checksum_file = work / f"{archive_name}.sha256"

        logging.info("Backing up %s", source)
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(source, arcname=name)

        checksum = sha256(archive)
        logging.info("Archive: %s (%d bytes)", archive_name, archive.stat().st_size)
        logging.info("SHA-256: %s", checksum)
        logging.info("Uploading to %s", destination)
        s3_copy(archive, destination, args.profile, args.region, upload=True)

        logging.info("Downloading archive for integrity verification")
        s3_copy(destination, restored, args.profile, args.region)
        if sha256(restored) != checksum:
            raise RuntimeError("Checksum mismatch; remote backup is not verified.")

        checksum_file.write_text(f"{checksum}  {archive_name}\n", encoding="ascii")
        s3_copy(checksum_file, destination + ".sha256",
                args.profile, args.region, upload=True)
        logging.info("Integrity verification passed.")
        logging.info("SUCCESS: %s", destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", help="Directory to back up")
    parser.add_argument("--bucket", required=True, help="Destination S3 bucket name")
    parser.add_argument("--prefix", default="backups", help="S3 key prefix")
    parser.add_argument("--profile", help="AWS CLI named profile (optional)")
    parser.add_argument("--region", help="AWS region (optional)")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s | %(levelname)s | %(message)s",
                        datefmt="%Y-%m-%d %H:%M:%S")
    try:
        backup(args)
    except subprocess.CalledProcessError as error:
        logging.error("FAILURE: AWS CLI exited %d: %s",
                      error.returncode, (error.stderr or "").strip())
        return 1
    except (OSError, ValueError, RuntimeError, tarfile.TarError,
            subprocess.TimeoutExpired) as error:
        logging.error("FAILURE: %s", error)
        return 1
    except KeyboardInterrupt:
        logging.error("FAILURE: Backup interrupted.")
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
