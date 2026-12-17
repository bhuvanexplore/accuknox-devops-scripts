"""Offline tests: simulate S3 transfers without credentials or network access."""

import argparse
import hashlib
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import backup


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "demo"
        (self.source / "config").mkdir(parents=True)
        (self.source / "README.txt").write_text("backup test\n")
        (self.source / "config/app.conf").write_text("enabled=true\n")
        self.remote = {}
        self.args = argparse.Namespace(
            source=str(self.source), bucket="test-bucket", prefix="backups",
            profile="test-profile", region="ap-southeast-2",
        )
        self.aws = patch("backup.shutil.which", return_value="/usr/bin/aws")
        self.aws.start()
        self.addCleanup(self.aws.stop)

    def copy_to_fake_s3(self, source, destination, profile, region, upload=False):
        self.assertEqual(profile, self.args.profile)
        self.assertEqual(region, self.args.region)
        if upload:
            self.remote[destination] = Path(source).read_bytes()
        else:
            Path(destination).write_bytes(self.remote[source])

    def test_backup_archive_contains_original_files_and_checksum(self):
        with patch("backup.s3_copy", side_effect=self.copy_to_fake_s3) as copy:
            backup.backup(self.args)
        self.assertEqual(copy.call_count, 3)
        key, = [key for key in self.remote if key.endswith(".tar.gz")]
        self.assertTrue(key.startswith("s3://test-bucket/backups/demo-"))
        archive = self.root / "saved.tar.gz"
        archive.write_bytes(self.remote[key])
        expected = hashlib.sha256(archive.read_bytes()).hexdigest()
        self.assertEqual(self.remote[key + ".sha256"].decode(),
                         f"{expected}  {key.rsplit('/', 1)[-1]}\n")
        with tarfile.open(archive) as tar:
            self.assertEqual(tar.extractfile("demo/README.txt").read(), b"backup test\n")
            self.assertEqual(tar.extractfile("demo/config/app.conf").read(),
                             b"enabled=true\n")
        uploaded_path = Path(copy.call_args_list[0].args[0])
        self.assertFalse(uploaded_path.parent.exists())

    def test_corrupt_download_does_not_publish_checksum(self):
        def corrupt(source, destination, profile, region, upload=False):
            self.copy_to_fake_s3(source, destination, profile, region, upload)
            if not upload:
                Path(destination).write_bytes(b"damaged")
        with patch("backup.s3_copy", side_effect=corrupt):
            with self.assertRaisesRegex(RuntimeError, "Checksum mismatch"):
                backup.backup(self.args)
        self.assertEqual(len(self.remote), 1)
        self.assertFalse(any(key.endswith(".sha256") for key in self.remote))

    def test_upload_failure_propagates_and_cleans_temp_directory(self):
        error = subprocess.CalledProcessError(1, ["aws"], stderr="Access denied")
        with patch("backup.s3_copy", side_effect=error) as copy:
            with self.assertRaises(subprocess.CalledProcessError):
                backup.backup(self.args)
        self.assertEqual(copy.call_count, 1)
        self.assertFalse(Path(copy.call_args.args[0]).parent.exists())

    def test_missing_directory_is_rejected_before_upload(self):
        self.args.source = str(self.root / "missing")
        with patch("backup.s3_copy") as copy:
            with self.assertRaises(FileNotFoundError):
                backup.backup(self.args)
            copy.assert_not_called()

    def test_invalid_bucket_and_file_source(self):
        with patch("backup.s3_copy") as copy:
            self.args.bucket = "s3://test-bucket"
            with self.assertRaisesRegex(ValueError, "bucket name"):
                backup.backup(self.args)
            self.args.bucket = "test-bucket"
            self.args.source = str(self.source / "README.txt")
            with self.assertRaisesRegex(ValueError, "directory"):
                backup.backup(self.args)
            copy.assert_not_called()

    def test_missing_aws_cli_is_rejected(self):
        with patch("backup.shutil.which", return_value=None):
            with patch("backup.s3_copy") as copy:
                with self.assertRaisesRegex(RuntimeError, "AWS CLI"):
                    backup.backup(self.args)
                copy.assert_not_called()

    def test_aws_upload_requests_encryption_checksum_and_timeout(self):
        with patch("backup.subprocess.run") as run:
            backup.s3_copy("archive.tar.gz", "s3://test-bucket/archive.tar.gz",
                           "test-profile", "ap-southeast-2", upload=True)
        command = run.call_args.args[0]
        self.assertEqual(command[:3], ["aws", "s3", "cp"])
        self.assertEqual(command[command.index("--sse") + 1], "AES256")
        self.assertEqual(command[command.index("--checksum-algorithm") + 1], "SHA256")
        self.assertTrue(run.call_args.kwargs["check"])
        self.assertGreater(run.call_args.kwargs["timeout"], 0)

    def test_main_returns_failure_on_aws_error(self):
        error = subprocess.CalledProcessError(255, ["aws"], stderr="Invalid profile")
        argv = ["backup.py", str(self.source), "--bucket", "test-bucket"]
        with patch("sys.argv", argv), patch("backup.backup", side_effect=error):
            with self.assertLogs(level="ERROR") as logs:
                self.assertEqual(backup.main(), 1)
        self.assertIn("FAILURE", logs.output[0])
        self.assertIn("Invalid profile", logs.output[0])


if __name__ == "__main__":
    unittest.main()
