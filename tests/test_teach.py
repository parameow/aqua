"""skein model teach: a bigger local model answers questions; good answers become lessons."""

from __future__ import annotations

import gzip
import json

import pytest

from skein import teach, training
from skein.session import Session


@pytest.fixture
def fake_ollama(monkeypatch):
    """Answers and scores without a real Ollama. Set .replies / .scores per question text."""

    class Fake:
        replies: dict = {}
        scores: dict = {}
        asked: list = []
        models = [{"name": "spindle:latest", "size": 13}, {"name": "loom:latest", "size": 5},
                  {"name": "small:latest", "size": 2}]

    fake = Fake()

    def chat(config, model, messages, **extra):
        user = messages[-1]["content"]
        if "format" in extra:  # the judge
            question = user.split("Question:\n", 1)[1].split("\n\nAnswer:", 1)[0]
            return {"content": json.dumps({"score": fake.scores.get(question, 9), "reason": "fine"})}
        fake.asked.append((model, user))
        reply = fake.replies.get(user, f"An answer to: {user}")
        if reply is None:
            return {"content": "", "tool_calls": [{"function": {"name": "run_shell", "arguments": {}}}]}
        if reply == "CUT":
            assert extra["num_predict"] == teach.ANSWER_TOKENS
            return {"content": "and so on and so on", "done_reason": "length"}
        return {"content": reply, "thinking": "Let me think."}

    monkeypatch.setattr(teach, "_chat", chat)
    monkeypatch.setattr(teach, "_family", lambda config, model: "gptoss")
    monkeypatch.setattr(teach, "list_models", lambda host, timeout=2: fake.models)
    return fake


def _chat(config, text, source="", sid=None):
    s = Session(config, sid)
    s.source = source
    s.messages = [{"role": "user", "content": text}, {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}]
    s.save()
    return s.id


def test_questions_come_from_chats_the_user_typed(config):
    a = _chat(config, "How do I make a good cup of coffee?", sid="20260101-000001-aaaaaa")
    _chat(config, "Summarise the news since the last digest", source="schedule", sid="20260101-000002-aaaaaa")
    skipped = _chat(config, "A question someone else wrote for testing", sid="20260101-000003-aaaaaa")
    _chat(config, "how do i make a GOOD cup of coffee?", sid="20260101-000004-aaaaaa")  # the same question again
    _chat(config, "hi", sid="20260101-000005-aaaaaa")  # too short to teach anything
    got = teach.own_questions(config, skip={skipped})
    assert got == [(f"chat:{a}", "How do I make a good cup of coffee?")]


def test_open_questions_keep_reviewed_english_first_messages(config, tmp_path):
    rows = [
        {"message_id": "a", "parent_id": None, "role": "prompter", "lang": "en", "review_result": True,
         "deleted": False, "synthetic": False, "detoxify": {"toxicity": 0.01}, "text": "Why is the sky blue at noon?"},
        {"message_id": "b", "parent_id": "a", "role": "assistant", "lang": "en", "review_result": True, "text": "x" * 40},
        {"message_id": "c", "parent_id": None, "role": "prompter", "lang": "es", "review_result": True,
         "text": "¿Por qué el cielo es azul al mediodía?"},
        {"message_id": "d", "parent_id": None, "role": "prompter", "lang": "en", "review_result": False,
         "text": "An unreviewed question here"},
        {"message_id": "e", "parent_id": None, "role": "prompter", "lang": "en", "review_result": True,
         "detoxify": {"toxicity": 0.9}, "text": "A rude question written here"},
    ]
    src = tmp_path / "msgs.jsonl.gz"
    with gzip.open(src, "wt", encoding="utf-8") as f:
        f.writelines(json.dumps(r) + "\n" for r in rows)
    got = teach.open_questions(config, say=lambda _s: None, url=src.as_uri())
    assert got == [("oasst2:a", "Why is the sky blue at noon?")]
    # Kept small after the first time: the download is gone, only the questions stay.
    assert not list(teach._open_file(config).parent.glob("*.download"))
    assert teach.open_questions(config, url="http://127.0.0.1:9/never") == got


def test_good_answers_become_lessons_and_bad_ones_dont(config, fake_ollama):
    _chat(config, "What's a good name for a cat?")
    _chat(config, "List the files in my Downloads folder")
    _chat(config, "Explain compound interest simply")
    _chat(config, "Tell me a story that never ends")
    fake_ollama.replies = {"List the files in my Downloads folder": None,  # wants a tool
                           "Tell me a story that never ends": "CUT"}  # rambled until it was stopped
    fake_ollama.scores = {"Explain compound interest simply": 3}
    r = teach.teach(config, sources="chats", say=lambda _s: None)
    assert r.teacher == "spindle:latest"  # the biggest model that isn't loom
    assert (r.tried, r.kept, r.total) == (4, 1, 1)
    [lesson] = teach.load_lessons(config)
    assert lesson["id"].startswith("teach:chat:")
    assert lesson["prompt"][0]["role"] == "system" and lesson["prompt"][1]["content"] == "What's a good name for a cat?"
    assert lesson["completion"] == [{"role": "assistant", "content": "An answer to: What's a good name for a cat?",
                                     "thinking": "Let me think."}]
    assert lesson["tools"] and lesson["model"] == "spindle:latest" and lesson["score"] == 9


def test_a_second_run_carries_on_instead_of_asking_again(config, fake_ollama):
    for i, q in enumerate(("First question about bread", "Second question about bread", "Third question about bread")):
        _chat(config, q, sid=f"20260101-00000{i}-abcdef")
    teach.teach(config, sources="chats", count=1, say=lambda _s: None)
    assert len(fake_ollama.asked) == 1
    r = teach.teach(config, sources="chats", say=lambda _s: None)
    assert [q for _m, q in fake_ollama.asked] == ["First question about bread", "Second question about bread",
                                                  "Third question about bread"]
    assert (r.kept, r.total, r.left) == (2, 3, 0)


def test_a_busy_ollama_skips_a_question_and_gives_up_after_a_few(config, fake_ollama, monkeypatch):
    for i, q in enumerate(("Question one about tea", "Question two about tea", "Question three about tea",
                           "Question four about tea", "Question five about tea")):
        _chat(config, q, sid=f"20260101-00000{i}-abcdef")
    real = teach._chat
    calls = {"n": 0}

    def flaky(config, model, messages, **extra):
        calls["n"] += 1
        if calls["n"] == 1 or calls["n"] >= 4:
            raise teach.OllamaError("Can't reach Ollama: timed out")
        return real(config, model, messages, **extra)

    monkeypatch.setattr(teach, "_chat", flaky)
    with pytest.raises(teach.TeachError, match="3 times in a row"):
        teach.teach(config, sources="chats", say=lambda _s: None)
    # The one that got through is kept; the failed questions weren't marked as tried.
    assert [ex["prompt"][1]["content"] for ex in teach.load_lessons(config)] == ["Question two about tea"]
    assert teach._tried(config) == {"chat:20260101-000001-abcdef"}


def test_the_teacher_must_be_installed(config, fake_ollama):
    with pytest.raises(teach.TeachError, match="isn't in Ollama"):
        teach.teach(config, teacher="gpt-oss:120b", sources="chats", say=lambda _s: None)


def test_lessons_are_counted_and_yours_weigh_more_in_training(config, fake_ollama):
    sid = _chat(config, "What should I cook tonight?")
    s = Session.load(config, sid)
    s.authors = {"1": "ollama:loom"}
    s.ratings = {"1": 1}
    s.save()
    _chat(config, "Another question to teach with")
    teach.teach(config, sources="chats", say=lambda _s: None)
    got = training.collect(config)
    assert (len(got.examples), got.taught) == (3, 2)
    path, _ = training.export(config)
    lines = [json.loads(line)["id"] for line in path.read_text(encoding="utf-8").splitlines()]
    assert lines.count(f"{sid}:1") == training.LIKED_WEIGHT
    assert sum(1 for i in lines if i.startswith("teach:")) == 2


def test_a_cut_off_line_is_ignored(config):
    path = teach.lessons_file(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    good = {"id": "teach:x", "prompt": [{"role": "user", "content": "q"}], "completion": [{"role": "assistant", "content": "a"}]}
    path.write_text(json.dumps(good) + "\n" + '{"id": "teach:y", "prom', encoding="utf-8")
    assert [ex["id"] for ex in teach.load_lessons(config)] == ["teach:x"]
