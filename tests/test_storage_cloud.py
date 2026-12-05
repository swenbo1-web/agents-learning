"""Isolated checks for encrypted project artifacts and explicit cloud delivery."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import ssl
import subprocess
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent_learning import storage_cloud
from agent_learning.runtime import ContractError


CIPHERTEXT = (b"age-encryption.org/v1\n-> X25519 example\nrecipient-data\n--- "
              + b"A" * 43 + b"\n" + b"encrypted-fixture" * 3)
PLAINTEXT = b"synthetic project body"
RECIPIENT = "age1pq1" + "q" * 40
IDENTITY = b"AGE-SECRET-KEY-PQ-1" + b"A" * 40 + b"\n"
URL = "https://objects.example.test/a%20project?X-Signature=secret-fixture"


class StorageCloudTests(unittest.TestCase):
    def setUp(self):
        area = Path(__file__).resolve().parents[1] / "build" / "local" / "storage-cloud"
        area.mkdir(parents=True, exist_ok=True)
        temporary = TemporaryDirectory(dir=area)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "project.alp-project.gz"
        self.source.write_bytes(PLAINTEXT)
        self.cipher = self.root / "project.age"
        self.identity = self.root / "identity.txt"
        self.identity.write_bytes(b"# synthetic test identity\n" + IDENTITY)
        self.recovery = self.root / "recovery.alp-project.gz"

    def binary(self, call):
        return patch.multiple(storage_cloud, _age_binary=lambda: "synthetic-age",
                              subprocess=SimpleNamespace(run=call, DEVNULL=subprocess.DEVNULL,
                                                         TimeoutExpired=subprocess.TimeoutExpired))

    def test_seal_and_verified_unseal_pin_plaintext_and_never_pass_private_args(self):
        calls = []

        def age(args, **options):
            self.assertEqual(options["stderr"], subprocess.DEVNULL)
            self.assertGreater(options["timeout"], 0)
            if "--encrypt" in args:
                self.assertEqual(args, ["synthetic-age", "--encrypt", "--recipient", RECIPIENT])
                self.assertEqual(options["stdin"].read(), PLAINTEXT)
                self.assertEqual(calls, ["verify"])
                options["stdout"].write(CIPHERTEXT)
            else:
                self.assertEqual(args[1:4], ["--decrypt", "--identity", "-"])
                self.assertEqual(Path(args[4]), self.cipher)
                self.assertNotIn(IDENTITY.decode("ascii").strip(), str(args))
                self.assertNotIn(str(self.identity), str(args))
                self.assertEqual(options["input"], IDENTITY)
                options["stdout"].write(PLAINTEXT)
            calls.append("age")
            return SimpleNamespace(returncode=0)

        def verify(path):
            self.assertEqual(path.read_bytes(), PLAINTEXT)
            self.assertFalse(self.recovery.exists())
            calls.append("verify")

        with self.binary(age):
            sealed = storage_cloud.seal_archive(self.source, self.cipher, RECIPIENT, verify=verify)
            recovered = storage_cloud.unseal_archive(self.cipher, self.recovery, self.identity, verify=verify)
        self.assertEqual(calls, ["verify", "age", "age", "verify"])
        self.assertEqual(sealed["status"], "sealed")
        self.assertEqual(sealed["sha256"], hashlib.sha256(CIPHERTEXT).hexdigest())
        self.assertEqual(recovered["status"], "unsealed")
        self.assertEqual(self.recovery.read_bytes(), PLAINTEXT)
        if os.name != "nt":
            self.assertEqual(self.recovery.stat().st_mode & 0o777, 0o600)
        self.assertEqual(list(self.root.glob(".alp-age-*")), [])

    def test_failed_verification_and_concurrent_destination_preserve_files(self):
        self.cipher.write_bytes(CIPHERTEXT)

        def age(args, **options):
            options["stdout"].write(PLAINTEXT)
            return SimpleNamespace(returncode=0)

        def reject(path):
            raise ContractError("not a project archive")

        with self.binary(age), self.assertRaisesRegex(ContractError, "not a project archive"):
            storage_cloud.unseal_archive(self.cipher, self.recovery, self.identity, verify=reject)
        self.assertFalse(self.recovery.exists())

        def destination_race(path):
            self.recovery.write_bytes(b"existing owner data")

        with self.binary(age), self.assertRaisesRegex(ContractError, "already exists"):
            storage_cloud.unseal_archive(self.cipher, self.recovery, self.identity, verify=destination_race)
        self.assertEqual(self.recovery.read_bytes(), b"existing owner data")
        self.assertEqual(list(self.root.glob(".alp-age-*")), [])

    def test_rejects_plugin_keys_without_running_age(self):
        self.cipher.write_bytes(CIPHERTEXT)
        self.identity.write_bytes(b"AGE-PLUGIN-UNTRUSTED-1EXAMPLE")
        with patch.object(storage_cloud, "_age_binary") as executable:
            with self.assertRaisesRegex(ContractError, "native age public recipient"):
                storage_cloud.seal_archive(self.source, self.recovery, "age1plugin1" + "q" * 40)
            with self.assertRaisesRegex(ContractError, "native age identity file"):
                storage_cloud.unseal_archive(self.cipher, self.recovery, self.identity)
        executable.assert_not_called()
        self.assertFalse(self.recovery.exists())

    def test_timeout_is_redacted_and_leaves_no_partial_output(self):
        def age(args, **options):
            options["stdout"].write(b"partial fixture")
            raise subprocess.TimeoutExpired(["private identity in error"], 1)

        with self.binary(age), self.assertRaisesRegex(ContractError, "time limit") as failure:
            storage_cloud.seal_archive(self.source, self.cipher, RECIPIENT)
        self.assertNotIn("private identity", str(failure.exception))
        self.assertFalse(self.cipher.exists())
        self.assertEqual(list(self.root.glob(".alp-age-*")), [])

    def test_signed_tls_upload_sends_exact_ciphertext_once(self):
        self.cipher.write_bytes(CIPHERTEXT)
        digest = hashlib.sha256(CIPHERTEXT).hexdigest()
        with patch.object(storage_cloud.http.client, "HTTPSConnection") as factory:
            connection = factory.return_value
            connection.getresponse.return_value.status = 201
            result = storage_cloud.upload_archive(self.cipher, URL, confirm=True, expected_sha256=digest)
        context = factory.call_args.kwargs["context"]
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertEqual(factory.call_args.args, ("objects.example.test", None))
        connection.putrequest.assert_called_once_with(
            "PUT", "/a%20project?X-Signature=secret-fixture", skip_accept_encoding=True)
        connection.putheader.assert_called_once_with("Content-Length", str(len(CIPHERTEXT)))
        connection.send.assert_called_once_with(CIPHERTEXT)
        connection.close.assert_called_once()
        self.assertEqual(result, {"status": "uploaded", "http_status": 201,
                                  "bytes": len(CIPHERTEXT), "sha256": digest})

    def test_rejects_plaintext_unapproved_targets_and_changed_artifacts_before_connection(self):
        self.cipher.write_bytes(CIPHERTEXT)
        self.source.write_bytes(b"age-encryption.org/v1\nplain fixture")
        with patch.object(storage_cloud.http.client, "HTTPSConnection") as factory:
            for url in (URL.replace("https:", "http:"), URL.replace("objects", "private@objects"),
                        URL.split("?")[0], URL + "#fragment", URL + "\r\nHeader: value"):
                with self.subTest(url_kind=url.split(":", 1)[0]), self.assertRaises(ContractError):
                    storage_cloud.upload_archive(self.cipher, url, confirm=True)
            with self.assertRaisesRegex(ContractError, "--confirm"):
                storage_cloud.upload_archive(self.cipher, URL, confirm=False)
            with self.assertRaisesRegex(ContractError, "age ciphertext"):
                storage_cloud.upload_archive(self.source, URL, confirm=True)
            with self.assertRaisesRegex(ContractError, "changed before upload"):
                storage_cloud.upload_archive(self.cipher, URL, confirm=True, expected_sha256="0" * 64)
        factory.assert_not_called()

    def test_errors_report_delivery_uncertainty_without_redirect_retry_or_secret(self):
        self.cipher.write_bytes(CIPHERTEXT)
        for status, expected in ((307, "unknown"), (408, "unknown"), (503, "unknown"),
                                 (202, "unknown"), (403, "not_uploaded")):
            with self.subTest(status=status), patch.object(storage_cloud.http.client, "HTTPSConnection") as tls:
                connection = tls.return_value
                connection.getresponse.return_value.status = status
                result = storage_cloud.upload_archive(self.cipher, URL, confirm=True)
                self.assertEqual(result["status"], expected)
                self.assertNotIn("secret-fixture", str(result))
                tls.assert_called_once()
                connection.putrequest.assert_called_once()
        with patch.object(storage_cloud.http.client, "HTTPSConnection") as tls:
            tls.return_value.connect.side_effect = TimeoutError("secret-fixture")
            result = storage_cloud.upload_archive(self.cipher, URL, confirm=True)
            self.assertEqual(result["status"], "not_uploaded")
            tls.return_value.putrequest.assert_not_called()
        with patch.object(storage_cloud.http.client, "HTTPSConnection") as tls:
            tls.return_value.getresponse.side_effect = TimeoutError("secret-fixture")
            result = storage_cloud.upload_archive(self.cipher, URL, confirm=True)
            self.assertEqual(result["status"], "unknown")
            self.assertNotIn("secret-fixture", str(result))
            tls.assert_called_once()

    def test_upload_deadline_interrupts_a_slow_response_without_retry(self):
        self.cipher.write_bytes(CIPHERTEXT)
        interrupted = Event()

        def wait_for_response():
            self.assertTrue(interrupted.wait(2))
            raise TimeoutError("simulated stalled response")

        with (patch.object(storage_cloud, "_UPLOAD_SECONDS", 0.25),
              patch.object(storage_cloud.http.client, "HTTPSConnection") as tls):
            connection = tls.return_value
            connection.sock.shutdown.side_effect = lambda *_: interrupted.set()
            connection.getresponse.side_effect = wait_for_response
            result = storage_cloud.upload_archive(self.cipher, URL, confirm=True)

        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "response_unavailable")
        connection.sock.shutdown.assert_called_once()
        connection.putrequest.assert_called_once()
        tls.assert_called_once()


if __name__ == "__main__":
    unittest.main()
