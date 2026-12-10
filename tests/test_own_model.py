"""Making Qwen your own: Ollama model creation, GGUF import, the converter download and the
training script's choice of what to train on. No real training here: it needs a graphics card."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import re
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from skein import own_model


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch):
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "127.0.0.1,localhost")


class FakeOllamaAdmin:
    """Ollama's create, show and blob endpoints."""

    def __init__(self):
        self.creates: list[dict] = []
        self.blobs: dict[str, bytes] = {}
        self.models = {"qwen3:8b": {"template": "{{ .Prompt }}", "renderer": "qwen3-coder", "parser": "qwen3",
                                    "parameters": 'stop "<|im_end|>"\nstop "<|im_start|>"\ntemperature 0.6\nrepeat_penalty 1'}}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if self.path.startswith("/api/blobs/"):
                    digest = self.path.rsplit("/", 1)[1]
                    if digest != "sha256:" + hashlib.sha256(raw).hexdigest():
                        return self._send(400, {"error": "digest mismatch"})
                    outer.blobs[digest] = raw
                    return self._send(201, None)
                body = json.loads(raw)
                if self.path == "/api/show":
                    if body["model"] not in outer.models:
                        return self._send(404, {"error": f"model '{body['model']}' not found"})
                    return self._send(200, outer.models[body["model"]])
                if self.path == "/api/create":
                    outer.creates.append(body)
                    if body.get("from") and body["from"] not in outer.models:
                        return self._lines([{"error": f"pull model manifest: file does not exist"}])
                    return self._lines([{"status": "creating new layer"}, {"status": "success"}])
                self._send(404, {"error": "no"})

            def _send(self, code, data):
                out = b"" if data is None else json.dumps(data).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def _lines(self, items):
                out = "".join(json.dumps(i) + "\n" for i in items).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def ollama(config):
    fake = FakeOllamaAdmin()
    config.ollama_host = fake.url
    yield fake
    fake.close()


def test_parameters_from_show():
    assert own_model._ollama_params('stop "<|im_end|>"\nstop "<|im_start|>"\ntemperature 0.6\nnum_ctx 8192\n\nbad') == {
        "stop": ["<|im_end|>", "<|im_start|>"], "temperature": 0.6, "num_ctx": 8192}


def test_make_basic(config, ollama):
    said = []
    config.ollama_model, config.ollama_num_ctx = "qwen3:8b", 16384
    assert own_model.make_basic(config, say=said.append) == "loom"
    (body,) = ollama.creates
    assert body["model"] == "loom" and body["from"] == "qwen3:8b"
    assert body["parameters"] == {"num_ctx": 16384, **own_model.PARAMETERS}
    assert "  success" in said
    with pytest.raises(own_model.ModelError, match="does not exist"):
        own_model.make_basic(config, "qwen3:999b", say=said.append)


def test_install_gguf_copies_the_chat_format(config, ollama, tmp_path):
    gguf = tmp_path / "skein.gguf"
    gguf.write_bytes(b"GGUF" + bytes(range(256)) * 50)
    assert own_model.install_gguf(config, gguf, "qwen3:8b", "skein", say=lambda _l: None) == "skein"
    sha = "sha256:" + hashlib.sha256(gguf.read_bytes()).hexdigest()
    assert ollama.blobs[sha] == gguf.read_bytes()
    (body,) = ollama.creates
    assert body["files"] == {"skein.gguf": sha}
    assert body["template"] == "{{ .Prompt }}" and body["renderer"] == "qwen3-coder" and body["parser"] == "qwen3"
    p = body["parameters"]
    assert p["stop"] == ["<|im_end|>", "<|im_start|>"] and p["repeat_penalty"] == 1 and p["temperature"] == 0.6
    with pytest.raises(own_model.ModelError, match="ollama pull qwen3:4b"):
        own_model.install_gguf(config, gguf, "qwen3:4b", say=lambda _l: None)


def test_unreachable_ollama_is_explained(config):
    config.ollama_host = "http://127.0.0.1:9"
    with pytest.raises(own_model.ModelError, match="Is it running"):
        own_model.make_basic(config, "qwen3:8b", say=lambda _l: None)


def test_use_switches_to_the_model(config):
    own_model.use(config, "skein")
    from skein.config import Config

    fresh = Config.load()
    assert fresh.provider == "ollama" and fresh.ollama_model == "skein"


def test_converter_is_unpacked_safely(config, monkeypatch):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("llama.cpp-b1/convert_hf_to_gguf.py", "print('convert')")
        z.writestr("llama.cpp-b1/gguf-py/gguf/__init__.py", "")
        z.writestr("llama.cpp-b1/conversion/qwen.py", "")
        z.writestr("llama.cpp-b1/src/llama.cpp", "not needed")
        z.writestr("llama.cpp-b1/gguf-py/../../escape.py", "nope")
    blob = buf.getvalue()
    calls = []

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(own_model.urllib.request, "urlopen", lambda url, timeout: calls.append(url) or Response(blob))
    dest = own_model.converter_dir(config, say=lambda _l: None)
    assert calls == [own_model.LLAMA_CPP_ZIP]
    assert (dest / "convert_hf_to_gguf.py").read_text() == "print('convert')"
    assert (dest / "gguf-py" / "gguf" / "__init__.py").exists() and (dest / "conversion" / "qwen.py").exists()
    assert not (dest / "src").exists()
    assert not any(p.name == "escape.py" for p in Path(config.home).rglob("*"))
    assert own_model.converter_dir(config) == dest and len(calls) == 1  # downloaded once


def test_a_base_is_suggested_for_the_computer():
    H = own_model.Hardware
    assert own_model.suggest_base(H("nvidia", "NVIDIA GeForce RTX 4080", 16)) == "Qwen/Qwen3-8B"
    assert own_model.suggest_base(H("nvidia", "RTX 4090", 24)) == "Qwen/Qwen3-14B"
    assert own_model.suggest_base(H("apple", "Apple M1", 8)) in own_model.BASES
    assert "RTX 4080" in own_model.describe_hardware(H("nvidia", "NVIDIA GeForce RTX 4080", 16))


def test_training_needs_examples(config):
    with pytest.raises(own_model.ModelError, match="at least 20"):
        own_model.train(config, own_model.TrainOptions(base="Qwen/Qwen3-0.6B"), say=lambda _l: None)


# -- what the training script learns from ---------------------------------------------------


def _script():
    spec = importlib.util.spec_from_file_location("skein_train_script", Path(own_model.__file__).with_name("train_script.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class CharTokenizer:
    """One token per character, with a Qwen-style chat template."""

    def apply_chat_template(self, messages, tools=None, add_generation_prompt=False, tokenize=False):
        out = ""
        for m in messages:
            body = m.get("content") or ""
            for c in m.get("tool_calls") or []:
                body += f"<tool_call>{json.dumps(c['function'])}</tool_call>"
            role = "user" if m["role"] == "tool" else m["role"]
            out += f"<|im_start|>{role}\n{body}<|im_end|>\n"
        if add_generation_prompt:
            out += "<|im_start|>assistant\n"
        return out

    def __call__(self, text, return_offsets_mapping=False, add_special_tokens=False):
        return {"input_ids": [ord(c) for c in text], "offset_mapping": [(i, i + 1) for i in range(len(text))]}


def test_only_the_models_own_turns_are_trained():
    script = _script()
    ex = {"prompt": [{"role": "system", "content": "sys"}, {"role": "user", "content": "what python?"}],
          "completion": [{"role": "assistant", "content": "Let me check.",
                          "tool_calls": [{"function": {"name": "run_shell", "arguments": {"command": "python -V"}}}]},
                         {"role": "tool", "content": "Python 3.12"},
                         {"role": "assistant", "content": "Python 3.12."}]}
    ids, labels = script.encode(CharTokenizer(), ex, 10_000)
    trained = "".join(chr(i) if l != -100 else "·" for i, l in zip(ids, labels))
    pieces = [p for p in re.split("·+", trained) if p]
    assert pieces[0].startswith("Let me check.<tool_call>") and pieces[0].endswith("<|im_end|>")
    assert pieces[1] == "Python 3.12.<|im_end|>"
    assert len(pieces) == 2  # not the system prompt, the question or the tool's output
    assert script.encode(CharTokenizer(), ex, 50) is None  # too long


# -- before training: the readiness check and the test run --------------------------------------


def _disk(free_gb):
    from collections import namedtuple

    usage = namedtuple("usage", "total used free")
    return lambda _p: usage(free_gb * 2**30 * 2, free_gb * 2**30, free_gb * 2**30)


def test_readiness_flags_what_would_stop_training(config, monkeypatch):
    config.ollama_host = "http://127.0.0.1:9"  # nothing listens there
    monkeypatch.setattr(own_model, "detect_hardware", lambda: own_model.Hardware("nvidia", "RTX 4080", 16))
    monkeypatch.setattr(own_model, "_nvidia_driver", lambda: "560.94")
    monkeypatch.setattr(own_model.shutil, "disk_usage", _disk(20))
    monkeypatch.setattr(own_model, "_ram_gb", lambda: 32)
    checks = {c.name: c for c in own_model.readiness(config)}
    assert checks["Graphics card"].status == "ok" and "RTX 4080" in checks["Graphics card"].detail
    assert checks["Graphics driver"].status == "warn" and "570" in checks["Graphics driver"].fix
    assert checks["Disk space"].status == "fail" and "Qwen3-8B" in checks["Disk space"].detail  # 8B suits 16 GB
    assert checks["Memory"].status == "ok"
    assert checks["Ollama"].status == "fail"
    assert checks["Lessons"].status == "info" and "0 of the 20" in checks["Lessons"].detail
    # Plenty of room and a new driver: nothing in the way but Ollama.
    monkeypatch.setattr(own_model, "_nvidia_driver", lambda: "591.44")
    monkeypatch.setattr(own_model.shutil, "disk_usage", _disk(400))
    assert [c.name for c in own_model.readiness(config) if c.status in ("fail", "warn")] == ["Ollama"]


def test_space_needed_counts_every_copy(config, monkeypatch, tmp_path):
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hf"))
    # Download, merged copy and two 8-bit files, plus the training tools the first time.
    assert own_model.space_needed(config, "Qwen/Qwen3-8B") == round(own_model.ENV_GB + 16.5 * 3.2, 1)
    own_model.env_dir(config).mkdir(parents=True)
    (own_model.env_dir(config) / ".ready").write_text("x")
    assert own_model.space_needed(config, "Qwen/Qwen3-8B") == round(16.5 * 3.2, 1)
    # Already downloaded by an earlier run: that copy is on disk already.
    monkeypatch.setattr(own_model, "downloaded_gb", lambda base: 15.3)
    assert own_model.space_needed(config, "Qwen/Qwen3-8B") == round(16.5 * 2.2, 1)


def test_downloaded_weights_are_found_in_the_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    assert own_model.downloaded_gb("Qwen/Qwen3-8B") == 0
    snap = tmp_path / "models--Qwen--Qwen3-8B" / "snapshots" / "abc"
    snap.mkdir(parents=True)
    (snap / "model-00001.safetensors").write_bytes(b"x" * 2048)
    assert own_model.downloaded_gb("Qwen/Qwen3-8B") == 2048 / 2**30


def test_training_stops_before_downloading_when_something_is_in_the_way(config, monkeypatch):
    monkeypatch.setattr(own_model.shutil, "disk_usage", _disk(1))
    monkeypatch.setattr(own_model, "setup_env", lambda *a, **k: pytest.fail("nothing should be downloaded"))
    with pytest.raises(own_model.ModelError, match="Can't train yet") as e:
        own_model.train(config, own_model.TrainOptions(test=True), say=lambda _l: None)
    assert "Disk space" in str(e.value)


def test_test_run_trains_the_smallest_model_briefly_and_installs_nothing(config, monkeypatch, tmp_path):
    config.ollama_host = "http://127.0.0.1:9"  # a test run doesn't need Ollama
    monkeypatch.setattr(own_model.shutil, "disk_usage", _disk(400))
    monkeypatch.setattr(own_model, "setup_env", lambda *a, **k: Path("python"))
    monkeypatch.setattr(own_model, "converter_dir", lambda *a, **k: tmp_path)
    monkeypatch.setattr(own_model, "install_gguf", lambda *a, **k: pytest.fail("a test run installs nothing"))
    commands = []

    def run(cmd, say, cwd=None, on_progress=None):
        commands.append([str(c) for c in cmd])
        if "--outfile" in cmd:
            Path(cmd[cmd.index("--outfile") + 1]).write_bytes(b"\0" * 2_000_000)

    monkeypatch.setattr(own_model, "_run", run)
    lines = []
    assert own_model.train(config, own_model.TrainOptions(test=True), say=lines.append) == ""
    train_cmd = next(c for c in commands if "train" in c[2:3])
    assert train_cmd[train_cmd.index("--base") + 1] == "Qwen/Qwen3-0.6B"
    assert train_cmd[train_cmd.index("--steps") + 1] == "2"
    data = Path(train_cmd[train_cmd.index("--data") + 1])
    assert json.loads(data.read_text()) == own_model.TEST_EXAMPLE
    assert not list((own_model.training_dir(config) / "runs").iterdir())  # cleaned up
    assert "Test passed" in lines[-1]
