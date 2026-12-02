import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import desktop_prompt


class DesktopReplyTests(unittest.TestCase):
    def test_simultaneous_answers_have_exactly_one_winner(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            (base / "pending").mkdir()
            (base / "answers").mkdir()
            (base / "config.json").write_text(json.dumps({"official_bot": {"recipient_openid": "OWNER"}}))
            request = base / "pending" / "A1B2C3D4.json"
            request.write_text(json.dumps({"id": "A1B2C3D4", "deadline": time.time() + 60}))
            barrier = threading.Barrier(2)
            results = []
            def answer(text):
                barrier.wait(timeout=3)
                results.append((text, desktop_prompt.claim_answer(request, "answer", text)))
            with patch.object(desktop_prompt, "ROOT", base):
                workers = [threading.Thread(target=answer, args=(text,)) for text in ("first channel", "other channel")]
                for worker in workers:
                    worker.start()
                for worker in workers:
                    worker.join(timeout=5)
            self.assertEqual(sum(accepted for _, accepted in results), 1)
            saved = json.loads((base / "answers" / request.name).read_text())
            self.assertEqual(saved["text"], next(text for text, accepted in results if accepted))

    def test_first_reply_wins_and_resolved_requests_cannot_be_answered(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            (base / "pending").mkdir()
            (base / "answers").mkdir()
            (base / "config.json").write_text(json.dumps({"official_bot": {"recipient_openid": "OWNER"}}))
            request = base / "pending" / "A1B2C3D4.json"
            request.write_text(json.dumps({"id": "A1B2C3D4", "deadline": time.time() + 60}))
            target = base / "answers" / request.name
            with patch.object(desktop_prompt, "ROOT", base):
                self.assertTrue(desktop_prompt.claim_answer(request, "answer", "desktop first"))
                self.assertFalse(desktop_prompt.claim_answer(request, "answer", "second answer"))
                self.assertEqual(json.loads(target.read_text())["text"], "desktop first")
                target.unlink()
                target.write_text(json.dumps({"source": "qq", "text": "QQ first"}))
                self.assertFalse(desktop_prompt.claim_answer(request, "answer", "desktop second"))
                self.assertEqual(json.loads(target.read_text())["text"], "QQ first")
                request.unlink()
                self.assertFalse(desktop_prompt.claim_answer(request, "answer", "late answer"))


if __name__ == "__main__":
    unittest.main()
