"""wr setup-tts: Piper voice URLs and the resumable, stall-proof downloader.
A local HTTP server plays the part of Hugging Face, including stalls and dropped connections."""

from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from wroom import tts_setup

BODY = bytes(range(256)) * 400  # 100 KiB


class Server:
    """Serves BODY at any path. `script` is a list of behaviours, one per request:
    "ok", "stall" (send half, then hang), "drop" (send half, then close), "norange" (ignore Range), "404"."""

    def __init__(self):
        self.script: list[str] = []
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                mode = outer.script.pop(0) if outer.script else "ok"
                rng = self.headers.get("Range")
                outer.requests.append({"path": self.path, "range": rng, "mode": mode})
                if mode == "404":
                    self.send_error(404)
                    return
                start = int(rng.split("=")[1].rstrip("-")) if rng and mode != "norange" else 0
                if start >= len(BODY):
                    self.send_error(416)
                    return
                data = BODY[start:]
                self.send_response(206 if start else 200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if mode in ("stall", "drop"):
                    self.wfile.write(data[: len(data) // 2])
                    self.wfile.flush()
                    if mode == "stall":
                        time.sleep(1.5)
                    return
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def server():
    s = Server()
    yield s
    s.close()


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(tts_setup.time, "sleep", lambda s: None)  # no pause between resumes


def test_voice_url():
    assert tts_setup.voice_url("en_US-lessac-medium") == (
        "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium")
    assert tts_setup.voice_url("tr_TR-dfki-medium", "http://x").endswith("/tr/tr_TR/dfki/medium/tr_TR-dfki-medium")
    with pytest.raises(tts_setup.DownloadError):
        tts_setup.voice_url("nonsense")


def test_plain_download_goes_through_a_part_file(server, tmp_path):
    dest = tmp_path / "v.onnx"
    tts_setup.download(server.url + "/v.onnx", dest)
    assert dest.read_bytes() == BODY and not (tmp_path / "v.onnx.part").exists()


def test_a_stalled_connection_is_resumed_with_range(server, tmp_path):
    server.script = ["stall"]
    dest = tmp_path / "v.onnx"
    tts_setup.download(server.url + "/v.onnx", dest, stall_timeout=0.5)
    assert dest.read_bytes() == BODY
    first, second = server.requests
    assert first["range"] is None and second["range"] == f"bytes={len(BODY) // 2}-"


def test_a_dropped_connection_is_resumed(server, tmp_path):
    server.script = ["drop", "drop"]
    dest = tmp_path / "v.onnx"
    tts_setup.download(server.url + "/v.onnx", dest, stall_timeout=2)
    assert dest.read_bytes() == BODY and len(server.requests) == 3


def test_a_server_that_ignores_range_starts_over(server, tmp_path):
    server.script = ["drop", "norange"]
    dest = tmp_path / "v.onnx"
    tts_setup.download(server.url + "/v.onnx", dest, stall_timeout=2)
    assert dest.read_bytes() == BODY


def test_gives_up_after_five_resumes(server, tmp_path):
    server.script = ["drop"] * 10
    dest = tmp_path / "v.onnx"
    with pytest.raises(tts_setup.DownloadError, match="gave up after 5 resumes"):
        tts_setup.download(server.url + "/v.onnx", dest, stall_timeout=2)
    assert len(server.requests) == 6 and not dest.exists()
    assert (tmp_path / "v.onnx.part").exists()  # kept, so the next run resumes


def test_a_complete_part_file_is_finished(server, tmp_path):
    dest = tmp_path / "v.onnx"
    (tmp_path / "v.onnx.part").write_bytes(BODY)  # e.g. interrupted just before the rename
    tts_setup.download(server.url + "/v.onnx", dest)
    assert dest.read_bytes() == BODY


def test_http_errors_are_not_retried(server, tmp_path):
    server.script = ["404"]
    with pytest.raises(tts_setup.DownloadError, match="HTTP 404"):
        tts_setup.download(server.url + "/v.onnx", tmp_path / "v.onnx")
    assert len(server.requests) == 1


def test_download_voice_fetches_both_files_once(server, config, capsys):
    assert tts_setup.download_voice(config, "tr_TR-dfki-medium", base_url=server.url)
    assert [r["path"] for r in server.requests] == ["/tr/tr_TR/dfki/medium/tr_TR-dfki-medium.onnx.json",
                                                    "/tr/tr_TR/dfki/medium/tr_TR-dfki-medium.onnx"]
    assert (config.piper_voices / "tr_TR-dfki-medium.onnx").read_bytes() == BODY
    assert tts_setup.download_voice(config, "tr_TR-dfki-medium", base_url=server.url)
    assert len(server.requests) == 2 and "already downloaded" in capsys.readouterr().out


def test_download_voice_reports_failure(server, config, capsys):
    server.script = ["404"]
    assert not tts_setup.download_voice(config, "tr_TR-dfki-medium", base_url=server.url)
    assert "run `wr setup-tts` again" in capsys.readouterr().out
