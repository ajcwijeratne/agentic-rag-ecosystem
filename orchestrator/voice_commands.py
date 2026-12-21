"""
Voice control of the Command Centre
===================================
Lets the conversation drive the whole cockpit, not just the chat box: move
between pages, hear what is on them, and run the operations that already have
buttons.

Matching is deterministic and local — a table of phrasings, no model call. That
is a deliberate latency choice: "show me deliverables" has to feel like pressing
the button, and a three-second round trip to an LLM to decide which page you
meant would make voice navigation worse than the mouse. Anything this table does
not recognise falls straight through to the normal agent, so nothing is lost by
keeping the table small and certain.

Three kinds of command:

  navigate  switch page. Free, instant, nothing else happens.
  readout   fetch what is on a page and say it in a sentence or two.
  action    run something. Anything that spends money or changes state needs
            confirmation first — the assistant says what it is about to do and
            waits for "yes".
  voice     the voice console: exact phrases, said on their own, that change how
            Apex listens and speaks ("go hands free", "push to talk mode", "use
            the natural voice"). Applied by the browser, never sent to a model.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

import httpx

SELF_URL: str = os.getenv("SELF_URL", "http://localhost:8000")
READOUT_TIMEOUT: float = float(os.getenv("VOICE_READOUT_TIMEOUT_S", "20"))


def _headers() -> dict:
    key = os.getenv("API_KEY", "").strip()
    return {"X-API-Key": key} if key else {}


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

# Page key -> what someone might call it out loud. Keys match the UI's NAV.
PAGES: dict = {
    "overview":     ["overview", "home", "dashboard", "apex", "the front page"],
    "chat":         ["chat", "conversation", "the chat"],
    "productivity": ["productivity", "my tasks", "tasks", "to do", "todo"],
    "admin":        ["usage", "spend", "costs", "cost", "billing", "admin"],
    "quality":      ["quality", "evals", "evaluation"],
    "library":      ["deliverables", "library", "documents", "the library"],
    "content":      ["content", "content pipeline", "pipeline", "posts"],
    "production":   ["production"],
    "media":        ["media", "media library", "assets"],
    "engagements":  ["engagements", "clients", "projects"],
    "kb":           ["knowledge base", "knowledge", "the kb", "vault"],
    "intel":        ["sector intel", "intel", "sector intelligence", "news"],
    "n8n":          ["automations", "automation", "workflows", "n8n"],
    "operating":    ["operating", "operating layer"],
    "schedule":     ["scheduled", "schedule", "scheduled runs", "cron"],
    "trace":        ["routing", "routing inspector", "traces", "trace"],
    "harness":      ["self improve", "self-improve", "harness", "improvements"],
}

_NAV_VERB = re.compile(
    r"\b(show|open|go\s+to|take\s+me\s+to|switch\s+to|bring\s+up|display|jump\s+to|"
    r"pull\s+up|navigate\s+to|let'?s\s+see)\b",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Read-outs: page -> endpoint + how to say it
# ---------------------------------------------------------------------------

# Endpoints in this codebase name the human-readable field differently per
# source: title, head, name, t, q, text. Guessing one and hard-coding it is how
# read-outs ended up saying "untitled" four times, so try them in order instead.
_NAME_KEYS = ("title", "name", "head", "t", "text", "q", "label")


def _name_of(item, prefer: str = "") -> str:
    if not isinstance(item, dict):
        return str(item)
    for key in ((prefer,) if prefer else ()) + _NAME_KEYS:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "untitled"


def _say_items(label: str, items: list, name_key: str = "", limit: int = 4) -> str:
    if not items:
        return f"There is nothing in {label} right now."
    names = [_name_of(it, name_key) for it in items[:limit]]
    more = f", and {len(items) - limit} more" if len(items) > limit else ""
    return f"{len(items)} in {label}. " + "; ".join(names) + more + "."


def _say_productivity(d) -> str:
    """
    The productivity page is several sections, not one list, so summarise the
    counts that matter rather than reading one arbitrary section aloud.
    """
    if not isinstance(d, dict):
        return _say_items("productivity", _items(d))
    parts = []
    for key, noun in (("tasks", "task"), ("inbox", "inbox item"), ("goals", "goal")):
        section = d.get(key)
        if isinstance(section, list) and section:
            parts.append(f"{len(section)} {noun}{'s' if len(section) != 1 else ''}")
    if not parts:
        return "Nothing in productivity right now."
    first = next((s for s in (d.get("tasks"), d.get("inbox")) if isinstance(s, list) and s), None)
    lead = f" First up: {_name_of(first[0])}." if first else ""
    return "You have " + ", ".join(parts) + "." + lead


def _say_cost(d: dict) -> str:
    total = d.get("total_cost_usd", d.get("total", 0)) or 0
    calls = d.get("total_calls", d.get("calls", 0)) or 0
    return f"Spend so far is {total:.2f} US dollars across {calls} calls."


def _say_pipeline(d) -> str:
    """
    Summarise the content board by stage.

    The endpoint returns a flat mapping of column name to its items —
    {"Ideas": [...], "Drafts": [...]} — with no "columns" key to look under.
    Reading for that key reported a board of 22 pieces as empty. The wrapped
    shapes are still accepted in case the endpoint changes.
    """
    cols: dict = {}
    if isinstance(d, dict):
        inner = d.get("columns") or d.get("cols")
        source = inner if isinstance(inner, dict) else d
        cols = {k: v for k, v in source.items() if isinstance(v, list)}
    elif isinstance(d, list) and d and isinstance(d[0], dict):
        cols = {c.get("title", c.get("col", "items")): c.get("items", []) for c in d}

    cols = {k: v for k, v in cols.items() if v}
    if not cols:
        return "The content pipeline is empty."

    total = sum(len(v) for v in cols.values())
    parts = [f"{len(v)} in {str(k).lower()}" for k, v in cols.items()]
    return f"{total} pieces in the content pipeline: " + ", ".join(parts) + "."


READOUTS: dict = {
    "library":      ("/deliverables", lambda d: _say_items("deliverables", _items(d))),
    "content":      ("/content/pipeline", _say_pipeline),
    "engagements":  ("/engagements", lambda d: _say_items("engagements", _items(d))),
    "intel":        ("/intel/feed", lambda d: _say_items("sector intel", _items(d), "head")),
    "schedule":     ("/schedule/list", lambda d: _say_items("scheduled runs", _items(d), "name")),
    "admin":        ("/cost", _say_cost),
    "trace":        ("/trace/recent", lambda d: _say_items("recent routing", _items(d), "q")),
    "productivity": ("/productivity/overview", _say_productivity),
}


def _items(d) -> list:
    """Endpoints return either a bare list or {items: [...]} — accept both."""
    if isinstance(d, list):
        return d
    if isinstance(d, dict):
        for key in ("items", "rows", "groups", "metrics"):
            if isinstance(d.get(key), list):
                return d[key]
    return []


_READ_VERB = re.compile(
    r"\b(what'?s?\s+(in|on|my)|read( me)?|tell me( about)?|summari[sz]e|catch me up|"
    r"how many|what do i have|run\s+through|brief\s+me)\b",
    re.IGNORECASE,
)

# Spend *we* incurred, as opposed to the price of something in the business.
_OWN_SPEND = re.compile(
    r"\b(my|our|today'?s|this month'?s)\s+(spend|spending|costs?|budget|bill)\b"
    r"|\b(what|how much)\b[^.?]*\b(i|we|this|it|you)\b[^.?]*\b(spend|spent|spending|cost|costing)\b"
    r"|\bhow much (have|has|did|do)\b",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------

@dataclass
class Action:
    key:      str
    phrases:  list
    method:   str
    path:     str
    body:     dict = field(default_factory=dict)
    confirm:  bool = True          # anything that costs or mutates
    describe: str = ""


ACTIONS: list = [
    Action("reindex", ["reindex the vault", "re index the vault", "index the vault",
                       "refresh the knowledge base", "reindex"],
           "POST", "/index/vault", confirm=True,
           describe="re-index the Obsidian vault"),
    Action("harness", ["run the harness", "run self improve", "start self improvement",
                       "improve yourself"],
           "POST", "/harness/run", body={}, confirm=True,
           describe="run the self-improvement harness"),
    Action("new_chat", ["new chat", "start a new chat", "new conversation",
                        "clear the conversation"],
           "POST", "/sessions", confirm=False,
           describe="start a new conversation"),
]


# ---------------------------------------------------------------------------
# Voice console
# ---------------------------------------------------------------------------

# Exact phrases only, matched against the WHOLE utterance after normalising, so
# "should I go hands free in lectures" is a question for the agent while "go
# hands free" on its own flips the microphone. Each entry: the settings the
# browser applies, and what Apex says back. Nothing here reaches a model.
VOICE_CONSOLE: dict = {
    "mic_open": (
        ["go hands free", "hands free", "hands free mode", "hands free listening",
         "open mic", "open the mic", "always listen"],
        {"mic_mode": "open"},
        "Hands-free listening is on. I will hear anything said in the room, so say "
        "push to talk mode when you want the key back.",
    ),
    "mic_ptt": (
        ["push to talk", "push to talk mode", "back to push to talk", "use the talk key"],
        {"mic_mode": "ptt"},
        "Push to talk. Hold your talk key while you speak; the mic stays closed otherwise.",
    ),
    "voice_natural": (
        ["use the natural voice", "natural voice", "use eleven labs", "use elevenlabs",
         "switch to the natural voice"],
        {"tts_engine": "elevenlabs"},
        "Switching to the natural voice.",
    ),
    "voice_local": (
        ["use the local voice", "local voice", "use kokoro", "switch to the local voice"],
        {"tts_engine": "kokoro"},
        "Local voice. Free, and nothing leaves this machine.",
    ),
    "voice_browser": (
        ["use the browser voice", "browser voice", "use the windows voice", "use the basic voice"],
        {"tts_engine": "browser"},
        "Browser voice.",
    ),
    "speed_up": (
        ["speak faster", "talk faster", "speed up", "a bit faster"],
        {"tts_speed": "faster"},
        "A little faster.",
    ),
    "slow_down": (
        ["speak slower", "talk slower", "slow down", "a bit slower"],
        {"tts_speed": "slower"},
        "A little slower.",
    ),
    "stage_open": (
        ["show your face", "show yourself", "open the stage", "full screen mode"],
        {"stage": "open"},
        "Here I am.",
    ),
    "stage_close": (
        ["hide your face", "close the stage", "hide yourself"],
        {"stage": "close"},
        "Stepping back.",
    ),
}

_CONSOLE_FILLER = re.compile(r"^(?:(?:hey|ok|okay)\s+)?(?:apex\s+)?|\s+(?:please|now|apex)$")

# Spoken remember and forget commands (Article 5: memory.aaron-word)
_REMEMBER_RE = re.compile(
    r"^\s*(?:(?:hey|ok|okay)\s+)?(?:apex[,:]?\s+)?remember(?:\s+that\b|\s*:|\s+)\s*(?P<fact>\S.*)$",
    re.IGNORECASE | re.DOTALL,
)
_FORGET_RE = re.compile(
    r"^\s*(?:(?:hey|ok|okay)\s+)?(?:apex[,:]?\s+)?forget(?:\s+that\b|\s*:|\s+about\b|\s+)\s*(?P<fact>\S.*)$",
    re.IGNORECASE | re.DOTALL,
)


def delete_spoken_memory(query: str, project: str | None = None) -> int:
    """Delete matching project memories for spoken forget commands."""
    from . import operating
    clauses = ["content LIKE ?"]
    params = [f"%{query}%"]
    if project:
        clauses.append("project = ?")
        params.append(project)
    where = " AND ".join(clauses)
    try:
        with operating._db() as conn:
            cur = conn.execute(f"DELETE FROM project_memories WHERE {where}", params)
            return cur.rowcount
    except Exception:
        return 0


def _console_norm(text: str) -> str:
    t = re.sub(r"[^a-z ]+", " ", (text or "").lower().replace("-", " "))
    t = " ".join(t.split())
    for _ in range(2):
        t = _CONSOLE_FILLER.sub("", t).strip()
    return t


def match_voice_console(text: str) -> str | None:
    """The console verb this whole utterance is, or None."""
    norm = _console_norm(text)
    if not norm:
        return None
    for key, (phrases, _settings, _say) in VOICE_CONSOLE.items():
        if norm in phrases:
            return key
    return None


# ---------------------------------------------------------------------------
# Interpretation
# ---------------------------------------------------------------------------

@dataclass
class Command:
    kind:    str            # navigate | readout | action | voice | forget
    target:  str
    spoken:  str = ""
    events:  list = field(default_factory=list)
    confirm: str = ""       # non-empty means: ask before doing it


def _match_page(text: str) -> str | None:
    """Longest alias first, so "sector intel" beats "intel"."""
    lowered = f" {re.sub(r'[^a-z0-9 ]+', ' ', text.lower())} "
    best, best_len = None, 0
    for page, aliases in PAGES.items():
        for alias in aliases:
            if f" {alias} " in lowered and len(alias) > best_len:
                best, best_len = page, len(alias)
    return best


def interpret(text: str) -> Command | None:
    """
    Map an utterance to a Command, or None to let the normal agent handle it.

    Order matters: a read verb wins over a navigation verb, because "what's in
    my deliverables" should answer rather than merely open the page.
    """
    if not text or not text.strip():
        return None
    clean = text.strip()

    # Spoken remember / forget commands: Aaron's word becomes knowledge or is removed
    rem_match = _REMEMBER_RE.match(clean)
    if rem_match:
        return Command(kind="remember", target=rem_match.group("fact").strip())

    forget_match = _FORGET_RE.match(clean)
    if forget_match:
        return Command(kind="forget", target=forget_match.group("fact").strip())

    verb = match_voice_console(clean)
    if verb:
        return Command(kind="voice", target=verb)

    for action in ACTIONS:
        if any(p in clean.lower() for p in action.phrases):
            return Command(
                kind="action", target=action.key,
                confirm=(f"Do you want me to {action.describe}?" if action.confirm else ""),
            )

    page = _match_page(clean)
    if page:
        if _READ_VERB.search(clean) and page in READOUTS:
            return Command(kind="readout", target=page)
        if _NAV_VERB.search(clean):
            return Command(kind="navigate", target=page)

    # Money questions name no page but mean the usage one. Matched separately
    # because they are phrased too many ways for the read-verb table ("what did
    # I spend", "how much has this cost me").
    #
    # Scoped to *our own* spend on purpose. A bare mention of "cost" would drag
    # in business questions like "what is the cost of a diagnostic sprint
    # engagement", which belongs to the knowledge base, not the usage page.
    if _OWN_SPEND.search(clean):
        return Command(kind="readout", target="admin")
    return None


# ---------------------------------------------------------------------------
# Confirmation
# ---------------------------------------------------------------------------

# Commands awaiting a yes, per session. A confirmation is only meaningful for
# the turn straight after the question, so this is deliberately not persisted:
# a "yes" said ten minutes later should not fire a re-index.
_pending: dict = {}

_YES = re.compile(r"^\s*(yes|yeah|yep|yup|go ahead|do it|confirm|please do|ok|okay|sure)\b", re.I)
_NO = re.compile(r"^\s*(no|nope|cancel|stop|don'?t|never ?mind|forget it)\b", re.I)


def set_pending(session_id: str, cmd: "Command") -> None:
    _pending[session_id] = cmd


def resolve_pending(session_id: str, text: str):
    """
    Interpret an utterance as an answer to a pending confirmation.

    Returns (command_to_run, spoken_reply). Either may be None: a command means
    go ahead, a reply alone means it was declined or was not an answer at all.
    """
    cmd = _pending.get(session_id)
    if cmd is None:
        return None, None
    if _YES.search(text or ""):
        _pending.pop(session_id, None)
        return cmd, None
    if _NO.search(text or ""):
        _pending.pop(session_id, None)
        return None, "Cancelled."
    # Anything else: they moved on. Drop it rather than leaving it armed.
    _pending.pop(session_id, None)
    return None, None


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------

def _page_label(page: str) -> str:
    return PAGES.get(page, [page])[0]


async def execute(cmd: Command) -> dict:
    """Run a command and return an answer payload shaped like the others."""
    if cmd.kind == "remember":
        from . import operating, guard
        fact = cmd.target
        memory_id = operating.add_project_memory(
            "general", fact, source="aaron",
            meta={"kind": "stated", "channel": "voice", "origin": "voice"},
        )
        semantic = False
        try:
            from memory.memory_store import store
            await store.add("general", fact, source="aaron")
            semantic = True
        except Exception:
            pass
        guard.record("memory_write", "general", "knowledge", rule="memory.aaron-word",
                     route="voice", actor="aaron", detail={"text": fact, "memory_id": memory_id})
        return {
            "answer": f"Remembered: {fact}",
            "route": "voice",
            "model": "",
            "cost_usd": 0.0,
            "ui": {"remember": fact, "tier": "knowledge", "memory_id": memory_id, "semantic": semantic},
        }

    if cmd.kind == "forget":
        # Confirmed soft-forget by memory_id (from orchestrator.voice.memory_command)
        # or direct spoken query forget (from voice_commands.interpret).
        from . import operating, guard
        from .inbox import forget_semantic

        row = operating.forget_project_memory(cmd.target, actor="aaron", channel="voice")
        if row is not None:
            await forget_semantic(row)
            return {"answer": f"Forgotten: {row.get('content')}", "route": "memory",
                    "model": "", "cost_usd": 0.0, "memory": {"forgotten": cmd.target}}

        deleted = delete_spoken_memory(cmd.target)
        if deleted > 0:
            guard.record("memory_forget", "general", "deleted",
                         rule="memory.aaron-word", route="voice", actor="aaron",
                         detail={"query": cmd.target, "deleted": deleted})
            return {
                "answer": f"Forgotten: {cmd.target}.",
                "route": "voice",
                "model": "",
                "cost_usd": 0.0,
                "ui": {"forget": cmd.target, "deleted": deleted},
            }
        return {"answer": "That fact is no longer in memory.", "route": "memory",
                "model": "", "cost_usd": 0.0, "ui": {"forget": cmd.target, "deleted": 0}}

    if cmd.kind == "voice":
        _phrases, settings, say = VOICE_CONSOLE[cmd.target]
        return {
            "answer": say, "route": "ui", "model": "", "cost_usd": 0.0,
            # The browser owns the mic and the speaker, so it applies these.
            "ui": {"voice": dict(settings), "console": cmd.target},
        }

    if cmd.kind == "navigate":
        return {
            "answer": f"Opening {_page_label(cmd.target)}.",
            "route":  "ui",
            "model":  "", "cost_usd": 0.0,
            "ui":     {"navigate": cmd.target},
        }

    if cmd.kind == "readout":
        path, say = READOUTS[cmd.target]
        try:
            async with httpx.AsyncClient(timeout=READOUT_TIMEOUT) as client:
                r = await client.get(f"{SELF_URL}{path}", headers=_headers())
                r.raise_for_status()
                spoken = say(r.json())
        except Exception as exc:  # noqa: BLE001
            spoken = f"I could not read {_page_label(cmd.target)}. {type(exc).__name__}."
        return {
            "answer": spoken, "route": "ui", "model": "", "cost_usd": 0.0,
            # Show the page being talked about, so the screen follows the voice.
            "ui": {"navigate": cmd.target},
        }

    action = next((a for a in ACTIONS if a.key == cmd.target), None)
    if action is None:
        return {"answer": "I do not know that command.", "route": "ui",
                "model": "", "cost_usd": 0.0}

    try:
        async with httpx.AsyncClient(timeout=READOUT_TIMEOUT) as client:
            r = await client.request(
                action.method, f"{SELF_URL}{action.path}",
                json=action.body or None, headers=_headers(),
            )
        ok = r.status_code < 400
        spoken = (f"Done. I started {action.describe}." if ok
                  else f"That failed with status {r.status_code}.")
    except Exception as exc:  # noqa: BLE001
        spoken = f"I could not {action.describe}. {type(exc).__name__}."
    return {"answer": spoken, "route": "ui", "model": "", "cost_usd": 0.0,
            "ui": {"action": action.key}}
