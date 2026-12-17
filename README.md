# AccuKnox DevOps Trainee Assessment — Problem Statement 2

Two Python command-line utilities for practical DevOps work: directory backup to Amazon S3 and analysis of web access logs. Both use the Python standard library and can be run on Linux or WSL.

## Selected objectives

| Objective | Implementation |
| --- | --- |
| 2. Automated Backup Solution | `backup.py` — compressed, timestamped backups to S3 with integrity verification and success/failure reporting. |
| 3. Log File Analyzer | `log_analyzer.py` — status-code counts, frequently requested endpoints and most active client addresses. |

## 1. Automated S3 backup

### Prerequisites

- Python 3.9 or later (tested on Ubuntu under WSL).
- AWS CLI v2 and an authenticated AWS profile or other supported CLI credentials.
- A general-purpose S3 bucket with public access blocked. Enable versioning and default encryption. For an operational deployment, use a dedicated identity with access limited to the backup prefix, rather than full account permissions.

No AWS credentials are stored in this repository. Replace the example bucket and profile names with your own values.

### Run a backup

```bash
mkdir -p ~/backup-demo-data/config
printf 'Example data\n' > ~/backup-demo-data/README.txt
printf 'environment=development\n' > ~/backup-demo-data/config/app.conf

aws sts get-caller-identity --profile cloud-lab

python3 backup.py ~/backup-demo-data \
  --bucket YOUR-BUCKET-NAME \
  --profile cloud-lab \
  --region ap-southeast-2
```

Use `python3 backup.py --help` to view options. The S3 prefix defaults to `backups/` and can be changed with `--prefix`.

### Backup workflow

1. Validate the source directory and AWS CLI availability.
2. Create a gzip-compressed tar archive in a temporary directory. The UTC timestamp and random suffix prevent normal filename collisions.
3. Calculate its SHA-256 hash and upload the archive using S3 server-side encryption (SSE-S3) and the AWS CLI checksum option.
4. Download the archive and compare SHA-256 hashes.
5. Upload a separate checksum file only after verification succeeds.
6. Report the outcome, return a nonzero exit status on failure and clean up temporary files.

An archive without its checksum sidecar should be considered incomplete. A failed run may leave an unverified archive on S3; it should be investigated rather than used for recovery.

### Restore and verify

Choose an archive with a matching checksum sidecar from the S3 listing.

```bash
BUCKET=YOUR-BUCKET-NAME
aws s3 ls "s3://$BUCKET/backups/" --profile cloud-lab
```

Set `ARCHIVE` to a filename from the listing, then run the following in a new shell or subshell. Extract only archives from your trusted backup source, into an empty temporary directory.

```bash
(
  set -e
  BUCKET=YOUR-BUCKET-NAME
  ARCHIVE=YOUR-ARCHIVE.tar.gz
  RESTORE_DIR=$(mktemp -d)
  cd "$RESTORE_DIR"

  aws s3 cp "s3://$BUCKET/backups/$ARCHIVE" . --profile cloud-lab
  aws s3 cp "s3://$BUCKET/backups/$ARCHIVE.sha256" . --profile cloud-lab

  sha256sum -c "$ARCHIVE.sha256"
  tar -tzf "$ARCHIVE"
  tar -xzf "$ARCHIVE"
  diff -r "$HOME/backup-demo-data" "$RESTORE_DIR/backup-demo-data"
  echo "SUCCESS: Restored files match the source."
)
```

### Scheduling

For example, add the following to the Linux user's crontab with `crontab -e` after replacing paths and the bucket name. The job uses `flock` to avoid overlapping runs.

```cron
PATH=/usr/local/bin:/usr/bin:/bin
0 2 * * * /usr/bin/flock -n "$HOME/backup.lock" /usr/bin/python3 "$HOME/projects/accuknox-devops-scripts/backup.py" "$HOME/backup-demo-data" --bucket YOUR-BUCKET-NAME --profile cloud-lab --region ap-southeast-2 >> "$HOME/backup-cron.log" 2>&1
```

Cron uses the host's timezone. Confirm the service is running and monitor its log. On WSL, jobs require the distro and scheduler to be running; interactive AWS login sessions can expire. For dependable unattended backups, use a continuously available host with managed, renewable credentials (for example an EC2 instance role), log monitoring and a retention policy. Do not copy access keys into the crontab.

### Validation

| Scenario | Observed result in the development environment |
| --- | --- |
| Directory compression and upload to AWS S3 | Success |
| Download and SHA-256 comparison | Integrity verification passed |
| Full directory restore | Recursive diff matched the original |
| Nonexistent source directory | Failure, exit code 1 |
| Invalid AWS profile | Failure, exit code 1 |

The offline unit tests also simulate successful transfers, corrupted downloads and upload failures. They do not use cloud credentials or create billable resources.

### Scope

This utility performs full directory backups, not incremental or transaction-consistent database snapshots. Back up quiescent application data or use application-aware snapshots where consistency is required. Downloading a copy for verification requires extra bandwidth and disk space. Configure lifecycle/retention and consider separately protected copies for production disaster recovery; a checksum alone does not establish authenticity or protect against malicious replacement.

## 2. Web access log analyzer

Supports the common and combined Apache/Nginx access-log formats, including gzip-compressed log files. It reads one line at a time and retains frequency counters for statuses, endpoints and client addresses.

### Run

```bash
python3 log_analyzer.py samples/access.log --top 5
python3 log_analyzer.py samples/access.log --top 5 --format json
```

The sample fixture uses synthetic requests and documentation IP addresses. The report includes total/valid/malformed line counts, 404 errors, 4xx/5xx totals, server error rate, status histogram and top endpoints/clients. Query strings are excluded from endpoint grouping. Requests missing a usable endpoint still contribute to the status counts.

### Reproduce the live Nginx test

Docker is required only for this optional integration demonstration.

```bash
docker run --rm -d \
  --name accuknox-log-demo \
  -p 127.0.0.1:8082:80 \
  -v "$PWD/samples/nginx-demo.conf:/etc/nginx/conf.d/default.conf:ro" \
  --entrypoint nginx nginx:alpine -g 'daemon off;'

# Wait until Nginx is responding.
curl -sS -o /dev/null http://localhost:8082/
for path in "/" "/api/items?page=1" "/api/items?page=2" "/missing" "/missing" "/failure" "/old"; do
  curl -sS -o /dev/null -w "$path: HTTP %{http_code}\n" "http://localhost:8082$path"
done

docker logs accuknox-log-demo > /tmp/accuknox-nginx-access.log 2>/dev/null
python3 log_analyzer.py /tmp/accuknox-nginx-access.log --top 5
docker stop accuknox-log-demo
```

Observed integration-test results (8 controlled requests):

| Metric | Result |
| --- | ---: |
| Valid requests | 8 |
| Malformed lines | 0 |
| HTTP 200 | 4 |
| HTTP 301 | 1 |
| HTTP 404 | 2 |
| HTTP 503 | 1 |
| Server error rate | 12.50% |

The two requests to `/api/items` have different query strings but are grouped under one endpoint.

The analyzer is intended for standard access logs, not custom JSON formats or distributed log aggregation. Memory usage grows with the number of distinct clients/endpoints. Client addresses may represent a proxy rather than individual users. Use only sanitized sample logs for a public repository; production logs can contain sensitive data.

## Run the tests

```bash
python3 -m unittest discover -s tests -v
```

GitHub Actions runs Python syntax checks, offline unit tests and the sample report on pushes to main and pull requests. The CI workflow does not require AWS credentials.

## Repository layout

```text
.
├── backup.py
├── log_analyzer.py
├── samples/
│   ├── access.log
│   └── nginx-demo.conf
├── tests/
│   ├── test_backup.py
│   └── test_log_analyzer.py
└── .github/workflows/tests.yaml
```

## Related project

[Problem Statement 1 — Wisecow containerization and Kubernetes GitOps deployment](https://github.com/bhuvanexplore/accuknox-devops-assessment)

## AWS security verification

| Security control | Observed configuration |
| --- | --- |
| S3 Block Public Access | All four settings enabled |
| Bucket versioning | Enabled |
| Default encryption | SSE-S3 (AES-256) |
| Backup integrity | SHA-256 verification |
| Credential storage | External AWS CLI profile |

A reusable [IAM policy template](iam/backup-policy.example.json)
is provided for a dedicated backup identity. It restricts
access to the backup prefix without granting object deletion
permissions.

Replace the bucket placeholder before attaching the policy.
This is a recommended deployment configuration. Integration
tests used an existing authenticated AWS profile, not this
dedicated policy.
