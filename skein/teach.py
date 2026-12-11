"""Teach your own model faster: a bigger local model answers questions, and the good answers become lessons.

A 👍 makes one lesson at a time. Here a teacher (a bigger model in Ollama, such as gpt-oss:20b)
answers many questions on its own, a judge model scores each answer, and the answers that score
well are saved as lessons next to your 👍 ones. `skein model train` then learns from both.

The questions are all written by people:
- your own chats: the first thing you typed in each chat in the app, Telegram or Discord;
- OpenAssistant (oasst2): about 5,400 English questions that volunteers wrote and reviewed for an
  open dataset (Apache 2.0). It's downloaded once (52 MB) and only the questions are kept.

Only models in Ollama answer and judge, so nothing Claude wrote goes into training (Anthropic's
terms don't allow using Claude's answers to train other AI models). Lessons are saved as they're
made: stop at any time, and the next run carries on where this one stopped.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import random
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .memory import MemoryStore
from .ollama import OllamaError, list_models, normalize_host, tool_definitions
from .prompt import build_system_prompt
from .session import Session, user_text
from .skills import SkillStore
from .tools import build_registry
from .training import training_dir

Say = Callable[[str], None]

OASST_URL = ("https://huggingface.co/datasets/OpenAssistant/oasst2/resolve/main/"
             "2023-11-05_oasst2_ready.messages.jsonl.gz")
MIN_SCORE = 8
# Training leaves out examples longer than 8,192 tokens; at about 3.5 characters a token, longer
# lessons would be made for nothing.
MAX_CHARS = 27_000
# Most good answers (with their reasoning) fit in this; a model that rambles on stops here instead
# of holding up the run for minutes.
ANSWER_TOKENS = 3500
JUDGE_TOKENS = 1500
MAX_FAILURES = 3
# Chats that start on their own (scheduled tasks) weren't typed by the user.
TYPED_SOURCES = ("", "telegram", "discord")
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)
_REFUSAL = re.compile(r"^\s*(i'?m sorry|sorry,|i can(?:no|')t help|i can(?:no|')t assist)", re.IGNORECASE)

JUDGE_PROMPT = """You grade answers written by an AI assistant for a person who asked it something.

Score the answer from 1 to 10:
- 10: correct, complete, clear, and the right length for the question.
- 7: good, with small flaws (a little long, a minor omission).
- 4: partly wrong, padded, vague, or hard to follow.
- 1: wrong, unsafe, nonsense, or doesn't answer the question.

Be strict about facts: an answer with a factual error scores 4 or less. An answer that asks a
sensible clarifying question, or politely declines something harmful, can still score well.

Reply with JSON only: {"score": <1-10>, "reason": "<one short sentence>"}"""


class TeachError(Exception):
    pass


def lessons_file(config: Config) -> Path:
    return training_dir(config) / "teacher.jsonl"


def tried_file(config: Config) -> Path:
    """Every question already tried (kept or not), so a later run doesn't ask it again."""
    return training_dir(config) / "teacher-tried.jsonl"


def load_lessons(config: Config) -> list[dict]:
    """The lessons a teacher made, in the same form as the 👍 ones."""
    path = lessons_file(config)
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            ex = json.loads(line)
        except ValueError:
            continue  # a line cut short when a run was stopped
        if isinstance(ex, dict) and ex.get("prompt") and ex.get("completion"):
            out.append(ex)
    return out


def _tried(config: Config) -> set[str]:
    path = tried_file(config)
    if not path.exists():
        return set()
    ids = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            ids.add(json.loads(line)["id"])
        except (ValueError, KeyError, TypeError):
            continue
    return ids


def _append(path: Path, item: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")


# -- questions ------------------------------------------------------------------------------------


def _key(text: str) -> str:
    return hashlib.sha1(" ".join(text.lower().split()).encode("utf-8")).hexdigest()[:16]


def own_questions(config: Config, skip: set[str] | frozenset[str] = frozenset()) -> list[tuple[str, str]]:
    """(id, question): the first thing the user typed in each chat."""
    out, seen = [], set()
    for sid in sorted(Session.list_ids(config)):
        if sid in skip:
            continue
        try:
            s = Session.load(config, sid)
        except (OSError, ValueError, KeyError):
            continue
        if s.source not in TYPED_SOURCES:
            continue
        for m in s.messages:
            if m.get("role") != "user":
                continue
            text = (user_text(m.get("content")) or "").strip()
            if text:
                if 10 <= len(text) <= 4000 and _key(text) not in seen:
                    seen.add(_key(text))
                    out.append((f"chat:{sid}", text))
                break
    return out


def _open_file(config: Config) -> Path:
    return training_dir(config) / "sources" / "oasst2-en.jsonl"


def open_questions(config: Config, say: Say = print, url: str = OASST_URL) -> list[tuple[str, str]]:
    """(id, question): English questions from OpenAssistant, downloaded the first time."""
    path = _open_file(config)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = path.with_suffix(".download")
        say("Downloading OpenAssistant's questions (52 MB, once)…")
        try:
            with urllib.request.urlopen(url, timeout=120) as r, raw.open("wb") as f:
                while chunk := r.read(1 << 20):
                    f.write(chunk)
        except (urllib.error.URLError, OSError) as e:
            raw.unlink(missing_ok=True)
            raise TeachError(f"Couldn't download OpenAssistant's questions: {e}") from None
        kept = []
        try:
            with gzip.open(raw, "rt", encoding="utf-8") as f:
                for line in f:
                    m = json.loads(line)
                    if (m.get("role") != "prompter" or m.get("parent_id") is not None or m.get("lang") != "en"
                            or m.get("deleted") or m.get("synthetic") or m.get("review_result") is not True):
                        continue
                    if ((m.get("detoxify") or {}).get("toxicity") or 0) > 0.2:
                        continue
                    text = (m.get("text") or "").strip()
                    if 15 <= len(text) <= 2000:
                        kept.append({"id": m.get("message_id") or _key(text), "text": text})
        except (OSError, ValueError, EOFError) as e:
            raise TeachError(f"OpenAssistant's file didn't unpack: {e}") from None
        finally:
            raw.unlink(missing_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(k, ensure_ascii=False) + "\n" for k in kept), encoding="utf-8")
        tmp.replace(path)
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            k = json.loads(line)
            out.append((f"oasst2:{k['id']}", k["text"]))
        except (ValueError, KeyError, TypeError):
            continue
    return out


# -- talking to Ollama ----------------------------------------------------------------------------


def _post(config: Config, path: str, body: dict, timeout: float = 600) -> dict:
    req = urllib.request.Request(normalize_host(config.ollama_host) + path, data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode("utf-8", "replace")).get("error", "")
        except (ValueError, AttributeError):
            detail = ""
        raise OllamaError(f"Ollama returned an error ({e.code}): {detail or 'no details'}") from None
    except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
        raise OllamaError(f"Can't reach Ollama: {e}") from None


def _chat(config: Config, model: str, messages: list[dict], num_predict: int = 0, **extra) -> dict:
    """The model's message, plus "done_reason" ("length" when it was cut off at num_predict)."""
    options: dict = {"num_ctx": config.ollama_num_ctx}
    if num_predict:
        options["num_predict"] = num_predict
    data = _post(config, "/api/chat", {"model": model, "messages": messages, "stream": False,
                                       "options": options, **extra})
    msg = data.get("message") or {}
    msg["done_reason"] = data.get("done_reason") or ""
    return msg


def _family(config: Config, model: str) -> str:
    try:
        return ((_post(config, "/api/show", {"model": model}, timeout=30).get("details") or {}).get("family") or "").lower()
    except OllamaError:
        return ""


def pick_teacher(config: Config, exclude: tuple[str, ...] = ()) -> str:
    """The biggest model in Ollama that isn't the one being taught."""
    models = [m for m in list_models(config.ollama_host, timeout=5)
              if m["name"].split(":")[0] not in exclude and not m["name"].endswith(":cloud")]
    if not models:
        raise TeachError("There's no model in Ollama to teach with. Download a bigger one first, for "
                         "example `ollama pull gpt-oss:20b`.")
    return max(models, key=lambda m: m["size"])["name"]


def system_prompt(config: Config) -> str:
    """The instructions a new chat in the app starts with, so lessons look like real chats."""
    from . import team

    return build_system_prompt(
        MemoryStore(config), SkillStore(config), Path.home(), web=False,
        team_section=team.prompt_section(config) if config.tool_enabled("team") else "",
        surface="app", personality=config.personality, soul=config.soul(),
        recall=config.tool_enabled("recall"), schedule=config.tool_enabled("schedule"),
    )


def answer(config: Config, model: str, system: str, tools: list[dict], question: str) -> tuple[str, str] | None:
    """(reply, reasoning), or None when the teacher wanted to use a tool (those aren't run here)."""
    msg = _chat(config, model, [{"role": "system", "content": system}, {"role": "user", "content": question}],
                num_predict=ANSWER_TOKENS, tools=tools)
    if msg.get("tool_calls"):
        return None
    if msg.get("done_reason") == "length":
        return "", ""  # rambled past the limit: not something to learn from
    raw = msg.get("content") or ""
    thinking = (msg.get("thinking") or "").strip()
    if not thinking:
        thinking = "\n".join(t.strip() for t in re.findall(r"<think>(.*?)</think>", raw, re.DOTALL))
    return _THINK.sub("", raw).strip(), thinking


def judge(config: Config, model: str, question: str, reply: str, family: str = "") -> tuple[int, str]:
    """A score from 1 to 10 and the reason for it."""
    schema = {"type": "object", "properties": {"score": {"type": "integer"}, "reason": {"type": "string"}},
              "required": ["score", "reason"]}
    think: str | bool = "low" if "gpt" in family else False
    msg = _chat(config, model, [
        {"role": "system", "content": JUDGE_PROMPT},
        {"role": "user", "content": f"Question:\n{question}\n\nAnswer:\n{reply}"},
    ], num_predict=JUDGE_TOKENS, format=schema, think=think)
    try:
        data = json.loads(_THINK.sub("", msg.get("content") or "").strip())
        return max(1, min(10, int(data.get("score", 1)))), str(data.get("reason", ""))[:300]
    except (ValueError, TypeError, AttributeError):
        return 1, "the judge's reply wasn't readable"


# -- the run --------------------------------------------------------------------------------------


@dataclass
class TeachResult:
    teacher: str
    judge: str
    tried: int = 0
    kept: int = 0
    total: int = 0       # every lesson a teacher has made so far
    left: int = 0        # questions not tried yet


def teach(config: Config, teacher: str = "", judge_model: str = "", count: int = 200, min_score: int = MIN_SCORE,
          sources: str = "all", skip_chats: tuple[str, ...] = (), exclude: tuple[str, ...] = (),
          say: Say = print, seed: int = 0) -> TeachResult:
    teacher = teacher or pick_teacher(config, exclude)
    judge_model = judge_model or teacher
    installed = {m["name"] for m in list_models(config.ollama_host, timeout=5)}
    for name in {teacher, judge_model}:
        if name not in installed and f"{name}:latest" not in installed:
            raise TeachError(f"'{name}' isn't in Ollama. Run `ollama pull {name}` first.")

    questions: list[tuple[str, str]] = []
    if sources in ("all", "chats"):
        questions += own_questions(config, set(skip_chats))
    if sources in ("all", "open"):
        extra = open_questions(config, say)
        random.Random(seed).shuffle(extra)
        questions += extra
    done = _tried(config)
    queue = [(qid, q) for qid, q in questions if qid not in done]
    result = TeachResult(teacher=teacher, judge=judge_model, left=len(queue))
    if not queue:
        result.total = len(load_lessons(config))
        say("Every question has been tried already. Chat more, and your new questions will be used next time.")
        return result

    registry = build_registry(MemoryStore(config), SkillStore(config), config.disabled_tools)
    tools = tool_definitions(registry.definitions())
    system = system_prompt(config)
    family = _family(config, judge_model)
    say(f"{teacher} answers, {judge_model} scores; answers scoring {min_score}+ become lessons. "
        "Stop with Ctrl+C at any time.")
    failures = 0
    try:
        for qid, question in queue:
            if result.kept >= count:
                break
            result.tried += 1
            result.left -= 1
            try:
                got = answer(config, teacher, system, tools, question)
            except OllamaError as e:
                # Busy or briefly gone: leave this question for the next run, give up after a few in a row.
                failures += 1
                say(f"! {e}")
                if failures >= MAX_FAILURES:
                    raise TeachError(f"Stopped: Ollama failed {failures} times in a row ({e}). Everything so far "
                                     "is saved; run it again to carry on.") from None
                continue
            failures = 0
            if got is None:
                _append(tried_file(config), {"id": qid, "kept": False, "why": "wanted a tool"})
                continue
            reply, thinking = got
            if len(reply) < 2 or (_REFUSAL.match(reply) and len(reply) < 300):
                _append(tried_file(config), {"id": qid, "kept": False, "why": "empty, cut off or refused"})
                continue
            if len(system) + len(json.dumps(tools)) + len(question) + len(reply) + len(thinking) > MAX_CHARS:
                _append(tried_file(config), {"id": qid, "kept": False, "why": "too long to train on"})
                continue
            try:
                score, reason = judge(config, judge_model, question, reply, family)
            except OllamaError as e:
                say(f"! {e}")
                continue
            keep = score >= min_score
            if keep:
                completion = {"role": "assistant", "content": reply}
                if thinking:
                    completion["thinking"] = thinking
                _append(lessons_file(config), {
                    "id": f"teach:{qid}",
                    "prompt": [{"role": "system", "content": system}, {"role": "user", "content": question}],
                    "completion": [completion],
                    "tools": tools,
                    "model": teacher,
                    "source": qid.split(":", 1)[0],
                    "score": score,
                })
                result.kept += 1
            _append(tried_file(config), {"id": qid, "kept": keep, "score": score, "why": reason})
            say(f"{'✓' if keep else '·'} {score}/10  {result.kept} kept of {result.tried}  "
                f"{question[:60].replace(chr(10), ' ')}")
    except KeyboardInterrupt:
        say("Stopped. Everything so far is saved; run it again to carry on.")
    result.total = len(load_lessons(config))
    return result
