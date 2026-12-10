"""Ask the user a question and wait for the answer, with choices shown as buttons.

Modelled on the clarify tool in Nous Research's Hermes Agent (MIT licence).
"""

from __future__ import annotations

from .base import Tool, ToolContext, ToolError

MAX_CHOICES = 4


def _ask(args: dict, ctx: ToolContext) -> str:
    question = str(args["question"]).strip()
    if not question:
        raise ToolError("the question is empty")
    raw = args.get("choices") or []
    if not isinstance(raw, list):
        raise ToolError("choices must be a list of short strings")
    choices = []
    for c in raw:
        c = " ".join(str(c).split())[:200]
        if c and c not in choices:
            choices.append(c)
    choices = choices[:MAX_CHOICES]
    if ctx.ask is None:
        return ("The user can't answer right now (nobody is watching this chat). Decide yourself, "
                "choosing the safest reasonable option, and say what you assumed.")
    answer = ctx.ask(question, choices)
    if answer is None:
        return "The user didn't answer. Decide yourself, choosing the safest reasonable option, and say what you assumed."
    return f"The user answered: {answer}"


ask_tool = Tool(
    name="ask_user",
    description=(
        "Ask the user a question and wait for the answer. Use it when you need a decision only they "
        "can make, or a detail you can't find out yourself, before doing something you can't easily "
        "undo. Offer up to 4 short choices when the answer is one of a few options (put the one you "
        "recommend first); they're shown as buttons, and the user can still type something else. "
        "Leave out choices for an open question. One question per call. Don't use it for small "
        "decisions you can sensibly make yourself, or to ask permission to run a command (the app "
        "already asks for that)."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "question": {"type": "string", "description": "The question, in plain words."},
            "choices": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Up to 4 short answers to pick from, recommended first. Optional.",
            },
        },
        "required": ["question"],
    },
    handler=_ask,
)
