"""The pinned model download with range requests, resume, checksums and progress (setup step 2)."""

import re
import unittest

from model_server import CONTENTS, ModelCase

from session_recall.vector import model


class DownloadTest(ModelCase):
    def test_files_land_in_the_hugging_face_cache_layout(self):
        snapshot = self.download()
        self.assertEqual(snapshot, model.repo_dir() / "snapshots" / model.REVISION)
        self.assertEqual((model.repo_dir() / "refs" / "main").read_text(), model.REVISION)
        for name, body in CONTENTS.items():
            self.assertEqual((snapshot / name).read_bytes(), body)
            self.assertEqual(self.blob(name).read_bytes(), body)
        self.assertEqual(list((model.repo_dir() / "blobs").glob("*.incomplete")), [])

    def test_it_prints_source_files_size_and_destination_before_the_first_request(self):
        before = []
        self.server.on_request = lambda: before.append(list(self.lines))
        self.download()
        text = "\n".join(before[0])
        for want in (
            model.REPO,
            model.REVISION,
            "onnx/model.onnx",
            "tokenizer.json",
            "config.json",
            "%.0f MB" % (sum(len(b) for b in CONTENTS.values()) / 1e6),
            str(model.cache_dir()),
        ):
            self.assertIn(want, text)

    def test_progress_every_5_percent_and_the_checksum_result_per_file(self):
        self.download()
        progress = [line for line in self.lines if "%" in line]
        self.assertEqual([int(re.search(r" (\d+)% · ", line).group(1)) for line in progress], list(range(5, 101, 5)))
        self.assertRegex(progress[0], r"^━*╸─* 5% · \d+/\d+ MB · completes in about \d+[ms]")
        self.assertRegex(progress[-1], r"^━{29}╸ 100% · (\d+)/\1 MB · completes in about 0s$")
        for name in CONTENTS:
            final = model.repo_dir() / "snapshots" / model.REVISION / name
            self.assertTrue(any("sha256 ok" in line and str(final) in line for line in self.lines), name)

    def test_a_cut_connection_resumes_with_a_range_request(self):
        self.server.cut_once.add("onnx/model.onnx")
        self.download()
        requests = [r for r in self.server.requests if r[0] == "onnx/model.onnx"]
        self.assertEqual(len(requests), 2)
        self.assertIsNone(requests[0][1])
        self.assertRegex(requests[1][1], r"^bytes=\d+-$")
        self.assertEqual(self.blob("onnx/model.onnx").read_bytes(), CONTENTS["onnx/model.onnx"])

    def test_a_partial_file_from_an_earlier_run_resumes(self):
        body = CONTENTS["onnx/model.onnx"]
        blobs = model.repo_dir() / "blobs"
        blobs.mkdir(parents=True)
        (blobs / (self.files[0]["sha256"] + ".incomplete")).write_bytes(body[:300000])
        self.download()
        self.assertEqual(self.server.requests[0], ("onnx/model.onnx", "bytes=300000-"))
        self.assertEqual(self.blob("onnx/model.onnx").read_bytes(), body)
        self.assertEqual(
            [int(re.search(r" (\d+)% · ", line).group(1)) for line in self.lines if "% · " in line][-1], 100
        )

    def test_a_server_that_ignores_the_range_starts_the_file_over(self):
        self.server.ignore_range = True
        blobs = model.repo_dir() / "blobs"
        blobs.mkdir(parents=True)
        (blobs / (self.files[0]["sha256"] + ".incomplete")).write_bytes(CONTENTS["onnx/model.onnx"][:1000])
        self.download()
        self.assertEqual(self.blob("onnx/model.onnx").read_bytes(), CONTENTS["onnx/model.onnx"])

    def test_a_blob_damaged_since_the_last_run_is_downloaded_again(self):
        self.download()
        self.blob("tokenizer.json").write_bytes(b"x" * len(CONTENTS["tokenizer.json"]))
        self.lines.clear()
        self.download()
        self.assertEqual(self.blob("tokenizer.json").read_bytes(), CONTENTS["tokenizer.json"])
        self.assertEqual([r[0] for r in self.server.requests].count("tokenizer.json"), 2)

    def test_a_rerun_downloads_nothing(self):
        self.download()
        count = len(self.server.requests)
        self.lines.clear()
        self.download()
        self.assertEqual(len(self.server.requests), count)
        self.assertTrue(any("already in place" in line for line in self.lines))

    def test_a_corrupted_small_file_is_rejected_and_never_moved_into_place(self):
        self.server.files["config.json"] = b'{"a": 2}'
        with self.assertRaises(model.ModelError) as caught:
            self.download()
        self.assertIn("config.json", str(caught.exception))
        self.assertIn("sha256", str(caught.exception))
        self.assertFalse(self.blob("config.json").exists())
        self.assertFalse((model.repo_dir() / "snapshots" / model.REVISION / "config.json").exists())
        self.assertEqual(list((model.repo_dir() / "blobs").glob("*.incomplete")), [])
        self.assertFalse((model.repo_dir() / "refs" / "main").exists())

    def test_a_wrong_checksum_on_the_large_file_is_rejected_too(self):
        self.server.files["onnx/model.onnx"] = CONTENTS["onnx/model.onnx"][::-1]
        with self.assertRaises(model.ModelError):
            self.download()
        self.assertFalse(self.blob("onnx/model.onnx").exists())

    def test_an_unreachable_server_fails_after_retries(self):
        self.server.close()
        with self.assertRaises(model.ModelError):
            self.download()


if __name__ == "__main__":
    unittest.main()
