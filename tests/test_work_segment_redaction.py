"""Project segmented public text before bounding it, with stable source identity."""
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agent_learning.event_capture import business_evidence_digest
from agent_learning.runtime import Runtime, digest


class WorkSegmentRedactionTests(unittest.TestCase):
    def setUp(self):
        sandbox = TemporaryDirectory(prefix="alp-work-segment-redaction-")
        self.addCleanup(sandbox.cleanup)
        self.workspace = Path(sandbox.name) / "workspace"
        self.workspace.mkdir()
        self.runtime = Runtime(Path(sandbox.name) / "home", config={})
        self.addCleanup(self.runtime.close)
        self.project = self.runtime.project(self.workspace)
        self.source = self.runtime.record_event(self.project, "chat", "Stop", {"synthetic": True})

    def capture(self, text):
        with self.runtime.transaction():
            self.runtime._work_capture_public_segments(self.project, self.source, self.workspace, text,
                "public_summary", "fixture", "complete", {}, {})

    def segments(self):
        with closing(self.runtime.db.execute(
            "SELECT id,created,payload,capture_digest,business_digest FROM events "
            "WHERE type='PublicMessageSegment' ORDER BY rowid"
        )) as rows:
            return [dict(row) for row in rows]

    def test_masks_split_values_at_segment_and_capture_limit_preserving_event_identity(self):
        handle = "abc0918273645def7890123456789abc"
        final_handle = "0987654321abcdeffedcba1234567890"
        checksum = "1111f0ec2a5330af0225c819a1004949"
        label = " context_handle="
        first = "p" * (1200 - len(label) - 9) + label + handle + " tail"
        text = (first + " filler " + "q" * (65536 - len(first) - len(" filler ") - len(label) - 11)
                + label + final_handle + " unseen tail")
        text = text[:1200 + 45] + checksum + text[1200 + 45 + len(checksum):]
        self.capture(text)
        rows = self.segments()
        chunks = [json.loads(row["payload"])["text"] for row in rows]
        combined = "".join(chunks)
        self.assertIn(" tail", combined)
        self.assertIn(checksum, combined)
        indexed = "\n".join(row[0] for row in self.runtime.db.execute("SELECT body FROM work_memories"))
        for part in (handle[:9], handle[9:], final_handle[:11]):
            self.assertNotIn(part, combined)
            self.assertNotIn(part, indexed)
        self.assertIn("[REDACTED]", combined)

        visible = text[:65536]
        count = (len(visible) + 1199) // 1200
        self.assertEqual(len(rows), count)
        for index, row in enumerate(rows):
            body = json.loads(row["payload"])
            original = {**body, "text": visible[index * 1200:(index + 1) * 1200]}
            self.assertEqual(row["id"],
                digest([self.project, ["public-message", self.source["id"], digest(visible), index]]))
            self.assertEqual(row["capture_digest"], digest(original))
            self.assertEqual(row["business_digest"], business_evidence_digest(original))
            self.assertEqual(row["created"], self.source["created"])
        self.capture(text)
        self.assertEqual(self.segments(), rows)

    def test_legacy_segment_rows_replay_without_replacement_or_duplication(self):
        label = " context_handle="
        text = ("p" * (1200 - len(label) - 9) + label + "abc0918273645def7890123456789abc" + " tail " * 70)
        with patch("agent_learning.work_memory.context_handle_value_spans", return_value=iter(())):
            self.capture(text)
        old_rows = self.segments()
        self.assertGreater(len(old_rows), 1)
        self.assertIn("abc091827", json.loads(old_rows[0]["payload"])["text"])
        self.capture(text)
        self.assertEqual(self.segments(), old_rows)


if __name__ == "__main__":
    unittest.main()
