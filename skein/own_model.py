"""Your own model: Qwen, made into Skein's model and trained on the replies you liked.

    skein model                 what you have so far, and what to do next
    skein model make            make "loom" in Ollama from Qwen, with Skein's settings built in
    skein model export          write the training examples to ~/.skein/training/examples.jsonl
    skein model train           train Qwen on them and install the result in Ollama as "loom"
    skein model use [NAME]      make Skein use that model (default: loom)

Training runs on your own computer. It sets up its own Python environment in
~/.skein/training/env (PyTorch, Hugging Face transformers and peft, about 5 GB to download the
first time), downloads the Qwen model from Hugging Face, trains a LoRA adapter on your examples
(see train_script.py), folds it into the model, converts it to a GGUF file with llama.cpp's
converter, and adds it to Ollama. Qwen is released under the Apache 2.0 licence, which allows this.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .config import Config
from .training import export, training_dir

# Hugging Face model -> the matching model in Ollama (its chat template is reused).
BASES = {
    "Qwen/Qwen3-0.6B": "qwen3:0.6b",
    "Qwen/Qwen3-1.7B": "qwen3:1.7b",
    "Qwen/Qwen3-4B": "qwen3:4b",
    "Qwen/Qwen3-8B": "qwen3:8b",
    "Qwen/Qwen3-14B": "qwen3:14b",
}
# Qwen's recommended settings for answers that think first.
PARAMETERS = {"temperature": 0.6, "top_p": 0.95, "top_k": 20}
MIN_EXAMPLES = 20
LLAMA_CPP_TAG = "b13151"  # llama.cpp release whose converter turns the model into a GGUF file
LLAMA_CPP_ZIP = f"https://codeload.github.com/ggml-org/llama.cpp/zip/refs/tags/{LLAMA_CPP_TAG}"
TORCH_CUDA_INDEX = "https://download.pytorch.org/whl/cu128"
TORCH_CPU_INDEX = "https://download.pytorch.org/whl/cpu"
PACKAGES = ["transformers>=4.51", "peft>=0.15", "accelerate", "safetensors", "sentencepiece", "numpy", "protobuf"]
# Size of each model's download (16-bit weights), in GB. The merged copy is the same size again,
# and the file for Ollama (8-bit) about half, kept twice (once here, once in Ollama).
MODEL_GB = {"Qwen/Qwen3-0.6B": 1.5, "Qwen/Qwen3-1.7B": 4, "Qwen/Qwen3-4B": 8, "Qwen/Qwen3-8B": 16.5, "Qwen/Qwen3-14B": 30}
ENV_GB = 6       # the training environment (PyTorch and friends)
TEST_BASE = "Qwen/Qwen3-0.6B"
# What your own model is called in Ollama. Models made before it was named Loom are called "skein".
MODEL_NAME = "loom"
OLD_NAMES = ("skein",)
# The one made-up lesson a test run trains on: it only shows that every step works.
TEST_EXAMPLE = {
    "prompt": [{"role": "system", "content": "You are a helpful assistant."}, {"role": "user", "content": "Say hello."}],
    "completion": [{"role": "assistant", "content": "Hello!"}],
}

Say = Callable[[str], None]


class ModelError(Exception):
    pass


# -- the computer ------------------------------------------------------------------------


@dataclass
class Hardware:
    kind: str          # "nvidia", "apple" or "cpu"
    name: str
    memory_gb: float   # graphics memory (or, on a Mac, all memory)


def detect_hardware() -> Hardware:
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            out = subprocess.run([smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=10).stdout.strip().splitlines()
            if out:
                name, mem = [x.strip() for x in out[0].split(",")[:2]]
                return Hardware("nvidia", name, round(float(mem) / 1024, 1))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    if sys.platform == "darwin" and platform.machine() == "arm64":
        try:
            mem = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5).stdout)
            return Hardware("apple", "Apple silicon", round(mem / 2**30))
        except (OSError, ValueError, subprocess.SubprocessError):
            return Hardware("apple", "Apple silicon", 8)
    return Hardware("cpu", platform.processor() or "CPU", 0)


def suggest_base(hw: Hardware) -> str:
    """The biggest Qwen that trains comfortably on this computer."""
    if hw.kind == "nvidia":
        if hw.memory_gb >= 22:
            return "Qwen/Qwen3-14B"
        if hw.memory_gb >= 11:
            return "Qwen/Qwen3-8B"
        if hw.memory_gb >= 7:
            return "Qwen/Qwen3-4B"
        return "Qwen/Qwen3-1.7B"
    if hw.kind == "apple":
        return "Qwen/Qwen3-4B" if hw.memory_gb >= 24 else "Qwen/Qwen3-1.7B" if hw.memory_gb >= 12 else "Qwen/Qwen3-0.6B"
    return "Qwen/Qwen3-0.6B"


def _nvidia_driver() -> str:
    smi = shutil.which("nvidia-smi")
    if not smi:
        return ""
    try:
        out = subprocess.run([smi, "--query-gpu=driver_version", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=10).stdout.strip().splitlines()
        return out[0].strip() if out else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _ram_gb() -> float:
    """The computer's memory, in GB (0 if it can't be told)."""
    try:
        if os.name == "nt":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

            st = Status()
            st.dwLength = ctypes.sizeof(Status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return round(st.ullTotalPhys / 2**30, 1)
            return 0
        if sys.platform == "darwin":
            return round(int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True,
                                             timeout=5).stdout) / 2**30, 1)
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30, 1)
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return 0


def _hf_cache() -> Path:
    if os.environ.get("HF_HUB_CACHE"):
        return Path(os.environ["HF_HUB_CACHE"])
    return Path(os.environ.get("HF_HOME") or Path.home() / ".cache" / "huggingface") / "hub"


def downloaded_gb(base: str) -> float:
    """GB of the model's weights already in the Hugging Face cache (from an earlier run)."""
    folder = _hf_cache() / ("models--" + base.replace("/", "--"))
    # Where links work, snapshots point into blobs; on Windows without them the files sit in snapshots.
    for part in ("blobs", "snapshots"):
        total = 0
        for f in (folder / part).rglob("*") if (folder / part).is_dir() else ():
            try:
                st = f.lstat()
            except OSError:
                continue
            if f.is_file() and not f.is_symlink():
                total += st.st_size
        if total:
            return total / 2**30
    return 0.0


def space_needed(config: Config, base: str) -> float:
    """GB of free disk a training run needs on this computer."""
    gb = MODEL_GB.get(base, 16.5)
    env = 0 if (env_dir(config) / ".ready").exists() else ENV_GB
    # The download (unless an earlier run already made it), a merged copy and two 8-bit files.
    copies = 2.2 if downloaded_gb(base) >= gb * 0.85 else 3.2
    return round(env + gb * copies, 1)


def readiness(config: Config, base: str = "", network: bool = False) -> list:
    """What would stop training on this computer, checked before anything is downloaded."""
    from .doctor import FAIL, INFO, OK, WARN, Check, _https

    hw = detect_hardware()
    base = base or suggest_base(hw)
    gb = MODEL_GB.get(base, 16.5)
    checks: list = []
    if hw.kind == "nvidia":
        need_vram = gb * 0.45 if gb >= 6 else gb * 1.6  # big models load in 4-bit
        checks.append(Check("Graphics card", OK if hw.memory_gb >= need_vram else WARN, describe_hardware(hw),
                            "" if hw.memory_gb >= need_vram else "Pick a smaller model, or it may run out of memory."))
        driver = _nvidia_driver()
        try:
            major = int(driver.split(".")[0])
        except ValueError:
            major = 0
        if major and major < 570:
            checks.append(Check("Graphics driver", FAIL if major < 525 else WARN, f"Version {driver}.",
                                "Update it with the NVIDIA app (or from nvidia.com/drivers): training needs "
                                "version 570 or newer."))
        elif driver:
            checks.append(Check("Graphics driver", OK, f"Version {driver}."))
    elif hw.kind == "apple":
        checks.append(Check("Graphics card", WARN, describe_hardware(hw),
                            "Training works on a Mac, but slowly. A PC with an NVIDIA card is much faster."))
    else:
        checks.append(Check("Graphics card", WARN, "No supported graphics card found.",
                            "Training without one is very slow. It works best on a PC with an NVIDIA card."))
    v = sys.version_info
    if v >= (3, 15):
        checks.append(Check("Python", WARN, f"Python {v.major}.{v.minor}.",
                            "PyTorch may not support this Python yet. Python 3.12 or 3.13 is safest."))
    need = space_needed(config, base)
    training_dir(config).mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(training_dir(config)).free / 2**30
    checks.append(Check("Disk space", OK if free >= need else FAIL, f"{free:.0f} GB free; training {base.replace('Qwen/', '')} needs about {need:.0f} GB.",
                        "" if free >= need else "Free up some space, or pick a smaller model."))
    ram = _ram_gb()
    if ram:
        checks.append(Check("Memory", OK if ram >= gb * 1.2 else WARN, f"{ram:g} GB.",
                            "" if ram >= gb * 1.2 else "The last step (folding the training into the model) may be very slow."))
    try:
        with urllib.request.urlopen(config.ollama_host.rstrip("/") + "/api/tags", timeout=5):
            pass
        checks.append(Check("Ollama", OK, "Running."))
    except (urllib.error.URLError, OSError, ValueError):
        checks.append(Check("Ollama", FAIL, f"Not running at {config.ollama_host}.",
                            "Start Ollama: the trained model is added to it at the end."))
    if network:
        checks.append(_https("https://huggingface.co/api/models/" + base, "Hugging Face (to download Qwen)"))
        checks.append(_https("https://pypi.org/simple/peft/", "PyPI (for the training tools)"))
    from .training import collect

    n = len(collect(config).examples)
    checks.append(Check("Lessons", OK if n >= MIN_EXAMPLES else INFO,
                        f"{n} of the {MIN_EXAMPLES} needed." if n < MIN_EXAMPLES else f"{n} saved.",
                        "" if n >= MIN_EXAMPLES else "Give 👍 to good replies from your local model."))
    return checks


def describe_hardware(hw: Hardware) -> str:
    if hw.kind == "nvidia":
        return f"{hw.name} ({hw.memory_gb:g} GB)"
    if hw.kind == "apple":
        return f"{hw.name} Mac ({hw.memory_gb:g} GB)"
    return "no supported graphics card (training would be very slow)"


# -- Ollama -------------------------------------------------------------------------------


def _ollama(config: Config, path: str, body: dict | None = None, data: bytes | io.BufferedReader | None = None,
            headers: dict | None = None, timeout: float = 600, on_line: Callable[[dict], None] | None = None) -> dict:
    url = config.ollama_host.rstrip("/") + path
    raw = json.dumps(body).encode() if body is not None else data
    req = urllib.request.Request(url, data=raw, method="POST",
                                 headers={"Content-Type": "application/json", **(headers or {})})
    last: dict = {}
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            for line in r:
                line = line.strip()
                if not line:
                    continue
                try:
                    last = json.loads(line)
                except ValueError:
                    continue
                if last.get("error"):
                    raise ModelError(f"Ollama: {last['error']}")
                if on_line:
                    on_line(last)
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("error") or e.reason
        except ValueError:
            detail = e.reason
        raise ModelError(f"Ollama said: {detail}") from None
    except (urllib.error.URLError, OSError) as e:
        raise ModelError(f"Couldn't reach Ollama at {config.ollama_host} ({e}). Is it running?") from None
    return last


def _ollama_params(text: str) -> dict:
    """Ollama's `show` lists parameters as lines ("stop "<|im_end|>""); create wants a dict."""
    out: dict = {}
    for line in (text or "").splitlines():
        key, _, value = line.strip().partition(" ")
        value = value.strip()
        if not key or not value:
            continue
        if value.startswith('"') and value.endswith('"'):
            value = value[1:-1]
        else:
            try:
                value = json.loads(value)
            except ValueError:
                pass
        if key in out:
            out[key] = (out[key] if isinstance(out[key], list) else [out[key]]) + [value]
        elif key == "stop":
            out[key] = [value]
        else:
            out[key] = value
    return out


def make_basic(config: Config, base: str = "", name: str = MODEL_NAME, say: Say = print) -> str:
    """Level one: Qwen with Skein's settings, under Skein's name."""
    base = base or config.ollama_model or "qwen3:8b"
    say(f"Making “{name}” from {base}…")
    params = {"num_ctx": int(config.ollama_num_ctx), **PARAMETERS}
    _ollama(config, "/api/create", {"model": name, "from": base, "parameters": params, "stream": True},
            on_line=lambda d: d.get("status") and say("  " + d["status"]))
    say(f"Done. “{name}” is in Ollama.")
    return name


def show(config: Config, model: str) -> dict:
    return _ollama(config, "/api/show", {"model": model}, timeout=30)


def install_gguf(config: Config, gguf: Path, base_tag: str, name: str = MODEL_NAME, say: Say = print) -> str:
    """Add a GGUF file to Ollama, with the chat template of the Qwen it was trained from."""
    try:
        info = show(config, base_tag)
    except ModelError as e:
        raise ModelError(f"{e}\nSkein copies the chat format from {base_tag}: run `ollama pull {base_tag}` first.") from None
    say("Adding your model to Ollama…")
    digest = hashlib.sha256()
    with gguf.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    sha = "sha256:" + digest.hexdigest()
    size = gguf.stat().st_size
    with gguf.open("rb") as f:
        url = config.ollama_host.rstrip("/") + f"/api/blobs/{sha}"
        req = urllib.request.Request(url, data=f, method="POST",
                                     headers={"Content-Length": str(size), "Content-Type": "application/octet-stream"})
        try:
            with urllib.request.urlopen(req, timeout=3600):
                pass
        except urllib.error.HTTPError as e:
            raise ModelError(f"Ollama didn't take the file: HTTP {e.code}") from None
        except (urllib.error.URLError, OSError) as e:
            raise ModelError(f"Couldn't reach Ollama at {config.ollama_host} ({e}).") from None
    body: dict = {"model": name, "files": {gguf.name: sha}, "stream": True,
                  "parameters": {**_ollama_params(info.get("parameters", "")), "num_ctx": int(config.ollama_num_ctx), **PARAMETERS}}
    for key in ("template", "renderer", "parser"):
        if info.get(key):
            body[key] = info[key]
    _ollama(config, "/api/create", body, on_line=lambda d: d.get("status") and say("  " + d["status"]))
    say(f"Done. Your model is in Ollama as “{name}”.")
    return name


def use(config: Config, name: str) -> None:
    config.save_overrides({"provider": "ollama", "ollama_model": name})


# -- the training environment --------------------------------------------------------------


def env_dir(config: Config) -> Path:
    return training_dir(config) / "env"


def env_python(config: Config) -> Path:
    d = env_dir(config)
    return d / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _run(cmd: list, say: Say, cwd: Path | None = None, on_progress: Callable[[dict], None] | None = None) -> None:
    proc = subprocess.Popen([str(c) for c in cmd], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace", bufsize=1,
                            env=dict(os.environ, PYTHONUNBUFFERED="1", PIP_DISABLE_PIP_VERSION_CHECK="1"))
    tail: list[str] = []
    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.rstrip()
        if line.startswith("@@ "):
            try:
                data = json.loads(line[3:])
            except ValueError:
                continue
            if on_progress:
                on_progress(data)
            if data.get("message"):
                say(data["message"])
            continue
        tail = (tail + [line])[-25:]
    if proc.wait() != 0:
        raise ModelError("A step failed. The last lines it printed:\n" + "\n".join(tail))


def setup_env(config: Config, hw: Hardware, say: Say = print) -> Path:
    """Create the training environment (once) and fetch llama.cpp's converter."""
    py = env_python(config)
    marker = env_dir(config) / ".ready"
    if not marker.exists():
        say("Setting up the training environment (once; downloads about 5 GB)…")
        if not py.exists():
            _run([sys.executable, "-m", "venv", env_dir(config)], say)
        pip = [py, "-m", "pip", "install", "--quiet"]
        _run(pip + ["--upgrade", "pip"], say)
        if hw.kind == "nvidia":
            _run(pip + ["torch", "--index-url", TORCH_CUDA_INDEX], say)
            _run(pip + PACKAGES + ["bitsandbytes"], say)
        elif sys.platform.startswith("linux"):  # PyPI's Linux build carries GPU libraries it can't use here
            _run(pip + ["torch", "--index-url", TORCH_CPU_INDEX], say)
            _run(pip + PACKAGES, say)
        else:
            _run(pip + ["torch"], say)
            _run(pip + PACKAGES, say)
        marker.write_text(time.strftime("%Y-%m-%d %H:%M"), encoding="utf-8")
    converter_dir(config)
    return py


def converter_dir(config: Config, say: Say = print) -> Path:
    """llama.cpp's Python converter (convert_hf_to_gguf.py and its gguf-py library)."""
    dest = training_dir(config) / f"llama.cpp-{LLAMA_CPP_TAG}"
    if (dest / "convert_hf_to_gguf.py").exists():
        return dest
    say("Downloading llama.cpp's converter…")
    try:
        with urllib.request.urlopen(LLAMA_CPP_ZIP, timeout=300) as r:
            blob = r.read()
    except (urllib.error.URLError, OSError) as e:
        raise ModelError(f"Couldn't download llama.cpp ({e}).") from None
    tmp = dest.with_suffix(".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        for member in z.namelist():
            rel = member.split("/", 1)[1] if "/" in member else ""
            if not rel or ".." in Path(rel).parts:
                continue
            if rel == "convert_hf_to_gguf.py" or rel.startswith(("gguf-py/", "conversion/")):
                target = tmp / rel
                if member.endswith("/"):
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(z.read(member))
    if not (tmp / "convert_hf_to_gguf.py").exists():
        raise ModelError("The llama.cpp download didn't contain its converter.")
    shutil.rmtree(dest, ignore_errors=True)
    tmp.rename(dest)
    return dest


# -- training --------------------------------------------------------------------------------


@dataclass
class TrainOptions:
    base: str = ""
    name: str = MODEL_NAME
    epochs: float = 2
    steps: int = 0
    accum: int = 8
    max_len: int = 8192
    force: bool = False
    quant: str = "q8_0"
    test: bool = False   # a quick run on the smallest model, to show every step works; installs nothing


def train(config: Config, opts: TrainOptions, say: Say = print,
          on_progress: Callable[[dict], None] | None = None) -> str:
    hw = detect_hardware()
    base = opts.base or (TEST_BASE if opts.test else suggest_base(hw))
    if base not in BASES:
        raise ModelError(f"Pick one of: {', '.join(BASES)}")
    if opts.test:
        data = training_dir(config) / "test-example.jsonl"
        data.parent.mkdir(parents=True, exist_ok=True)
        data.write_text(json.dumps(TEST_EXAMPLE) + "\n", encoding="utf-8")
        count = 1
    else:
        data, got = export(config)
        count = len(got.examples)
        if count < MIN_EXAMPLES and not opts.force:
            raise ModelError(
                f"You have {count} good examples; training needs at least {MIN_EXAMPLES} "
                "(a few hundred is better). Give 👍 to good answers from your local model in the app."
            )
    # Stop before downloading gigabytes if something would stop it later.
    blockers = [c for c in readiness(config, base) if c.status == "fail" and not (opts.test and c.name == "Ollama")]
    if blockers:
        raise ModelError("Can't train yet:\n" + "\n".join(f"- {c.name}: {c.detail} {c.fix}".rstrip() for c in blockers))
    if opts.test:
        say(f"Test run: training {base} for 2 steps, using {describe_hardware(hw)}. Nothing is installed.")
    else:
        say(f"Training {base} on {count} examples, using {describe_hardware(hw)}.")
    py = setup_env(config, hw, say)
    run = training_dir(config) / "runs" / time.strftime("%Y%m%d-%H%M%S")
    run.mkdir(parents=True, exist_ok=True)
    script = training_dir(config) / "train_script.py"
    shutil.copyfile(Path(__file__).with_name("train_script.py"), script)
    common = ["--base", base, "--out", run]
    steps, accum = (2, 1) if opts.test else (opts.steps, opts.accum)
    _run([py, script, "train", "--data", data, "--epochs", opts.epochs, "--steps", steps,
          "--accum", accum, "--max-len", opts.max_len, *common], say, on_progress=on_progress)
    _run([py, script, "merge", *common], say, on_progress=on_progress)
    say("Converting it to a file Ollama can load…")
    conv = converter_dir(config, say)
    gguf = run / f"{opts.name}.gguf"
    _run([py, conv / "convert_hf_to_gguf.py", run / "merged", "--outtype", opts.quant, "--outfile", gguf], say)
    shutil.rmtree(run / "merged", ignore_errors=True)  # many GB; the GGUF and the adapter are kept
    if opts.test:
        ok = gguf.exists() and gguf.stat().st_size > 1_000_000
        shutil.rmtree(run, ignore_errors=True)
        if not ok:
            raise ModelError("The test run finished, but the model file it made looks wrong.")
        say("Test passed: every step works on this computer. Nothing was installed.")
        return ""
    install_gguf(config, gguf, BASES[base], opts.name, say)
    (run / "info.json").write_text(json.dumps({
        "base": base, "examples": len(got.examples), "name": opts.name, "finished": time.strftime("%Y-%m-%d %H:%M"),
    }), encoding="utf-8")
    return opts.name


def runs(config: Config) -> list[dict]:
    out = []
    for info in sorted((training_dir(config) / "runs").glob("*/info.json"), reverse=True):
        try:
            out.append(json.loads(info.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


# -- command line -----------------------------------------------------------------------------


def status(config: Config) -> dict:
    from .training import collect

    got = collect(config)
    hw = detect_hardware()
    from .doctor import as_dicts

    return {"examples": got.summary(), "min_examples": MIN_EXAMPLES, "name": MODEL_NAME, "old_names": list(OLD_NAMES), "hardware": describe_hardware(hw),
            "checks": as_dicts(readiness(config)),
            "hardware_kind": hw.kind, "suggested_base": suggest_base(hw), "bases": list(BASES),
            "runs": runs(config)[:5], "using": config.ollama_model if config.provider == "ollama" else ""}


def main(argv: list[str]) -> int:
    import argparse

    p = argparse.ArgumentParser(prog="skein model", description="Make and train your own model.")
    sub = p.add_subparsers(dest="cmd")
    m = sub.add_parser("make", help=f"Make '{MODEL_NAME}' in Ollama from a Qwen model, with Skein's settings.")
    m.add_argument("--from", dest="base", default="", help="Ollama model to start from (default: the one you use).")
    m.add_argument("--name", default=MODEL_NAME)
    sub.add_parser("export", help="Write the training examples to a file.")
    t = sub.add_parser("train", help="Train Qwen on the replies you liked and add it to Ollama.")
    t.add_argument("--base", default="", choices=["", *BASES], help="Qwen model to train (default: picked for your computer).")
    t.add_argument("--name", default=MODEL_NAME)
    t.add_argument("--epochs", type=float, default=2)
    t.add_argument("--steps", type=int, default=0, help=argparse.SUPPRESS)
    t.add_argument("--max-len", type=int, default=8192, help=argparse.SUPPRESS)
    t.add_argument("--force", action="store_true", help="Train even with very few examples.")
    t.add_argument("--test", action="store_true",
                   help="A quick run on the smallest model, to check every step works here. Installs nothing.")
    k = sub.add_parser("teach", help="Let a bigger local model answer questions; its best answers become lessons.")
    k.add_argument("--teacher", default="", help="Ollama model that answers (default: your biggest one).")
    k.add_argument("--judge", default="", help="Ollama model that scores the answers (default: the teacher).")
    k.add_argument("--count", type=int, default=200, help="Stop after this many new lessons (default 200).")
    k.add_argument("--min-score", type=int, default=8, help="Lowest score out of 10 that's kept (default 8).")
    k.add_argument("--from", dest="sources", choices=["all", "chats", "open"], default="all",
                   help="Questions from your chats, from OpenAssistant, or both (default).")
    k.add_argument("--skip-chat", action="append", default=[], metavar="CHAT_ID",
                   help="Leave out a chat's question (for chats you didn't type yourself).")
    c = sub.add_parser("check", help="Check this computer is ready to train, before anything is downloaded.")
    c.add_argument("--base", default="", choices=["", *BASES], help="Qwen model you plan to train.")
    u = sub.add_parser("use", help="Make Skein use a model from Ollama.")
    u.add_argument("name", nargs="?", default=MODEL_NAME)
    args = p.parse_args(argv)
    config = Config.load()
    try:
        if args.cmd == "make":
            name = make_basic(config, args.base, args.name)
            print(f"Run `skein model use {name}` to switch to it.")
        elif args.cmd == "export":
            path, got = export(config)
            print(f"Wrote {len(got.examples)} examples to {path}."
                  + (f" {got.from_claude} liked replies came from Claude and were left out." if got.from_claude else ""))
        elif args.cmd == "train":
            name = train(config, TrainOptions(base=args.base, name=args.name, epochs=args.epochs, steps=args.steps,
                                              max_len=args.max_len, force=args.force, test=args.test))
            if name:
                print(f"Run `skein model use {name}` to switch to it.")
        elif args.cmd == "teach":
            from .ollama import OllamaError
            from .teach import TeachError, teach

            try:
                r = teach(config, args.teacher, args.judge, args.count, args.min_score, args.sources,
                          tuple(args.skip_chat), exclude=(MODEL_NAME, *OLD_NAMES), say=lambda s: print(s, flush=True))
            except (TeachError, OllamaError) as e:
                print(str(e), file=sys.stderr)
                return 1
            print(f"\n{r.kept} new lessons from {r.tried} questions. {r.total} lessons from a teacher in all; "
                  f"{r.left} questions not tried yet. Train with `skein model train`.")
        elif args.cmd == "check":
            from .doctor import MARK

            checks = readiness(config, args.base, network=True)
            for ch in checks:
                print(f"{MARK.get(ch.status, ' ')} {ch.name}: {ch.detail}" + (f"\n    {ch.fix}" if ch.fix else ""))
            failed = [ch for ch in checks if ch.status == "fail"]
            print("\n" + ("Fix the ✗ lines first." if failed else "Ready. Try `skein model train --test` for a quick test run."))
            return 1 if failed else 0
        elif args.cmd == "use":
            use(config, args.name)
            print(f"Skein now uses {args.name} through Ollama.")
        else:
            s = status(config)
            e = s["examples"]
            print(f"Good examples saved: {e['examples']} (training needs {MIN_EXAMPLES}, a few hundred is better)")
            if e.get("taught"):
                print(f"  {e['examples'] - e['taught']} from your 👍, {e['taught']} from a teacher (skein model teach)")
            if e["from_claude"]:
                print(f"  {e['from_claude']} liked replies came from Claude: Anthropic's terms don't allow using them for training.")
            print(f"This computer: {s['hardware']}. Suggested model to train: {s['suggested_base']}")
            for r in s["runs"]:
                print(f"Trained {r['name']} from {r['base']} on {r['examples']} examples ({r['finished']})")
            print("\nskein model check    check this computer is ready to train\n"
                  f"skein model make     make '{MODEL_NAME}' from Qwen with Skein's settings\n"
                  "skein model teach    let a bigger local model make lessons for it\n"
                  "skein model train    train it on the replies you liked\n"
                  "skein model use      switch Skein to it")
    except ModelError as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0


