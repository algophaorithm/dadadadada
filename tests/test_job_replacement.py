import threading
import time
import unittest
from unittest import mock

import server


class JobReplacementTests(unittest.TestCase):
    def tearDown(self):
        with server.JOB_LOCK:
            job = server.CURRENT_JOB
            if job and job.status == "running":
                job.cancel()
            server.CURRENT_JOB = None

    def test_starting_second_job_cancels_first(self):
        started = threading.Event()

        def fake_process_video(_request, _progress, _log, **kwargs):
            started.set()
            cancel_event = kwargs["cancel_event"]
            while not cancel_event.wait(0.02):
                pass
            raise server.pipeline.JobCancelled()

        with mock.patch("server.pipeline.process_video", side_effect=fake_process_video):
            first = server.start_job({"source": "first.mp4"})
            self.assertTrue(started.wait(1))
            second = server.start_job({"source": "second.mp4"})
            self.assertTrue(first.cancel_event.is_set())

            deadline = time.monotonic() + 1
            while first.status == "running" and time.monotonic() < deadline:
                time.sleep(0.01)

            self.assertEqual(first.status, "cancelled")
            self.assertIsNot(second, first)


if __name__ == "__main__":
    unittest.main()
