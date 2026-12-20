"""Proof for the three rules that were enforced but untested after Phase B.

* data.personal-google-cloud: everything the Google link brings in is labelled
  personal, and personal content may go to a cloud model.
* data.drive-one-folder: Drive sync reads the WijerCo folder and nothing else.
* conduct.writing-style: Aaron's writing style file is in every department prompt.
"""

from __future__ import annotations

import base64
import inspect
from datetime import datetime, timezone

import pytest

OWNER = "owner@example.com"
PA = "person.a@example.org"


@pytest.fixture
def rec(tmp_path, monkeypatch):
    import orchestrator.records as records
    monkeypatch.setattr(records, "DB_PATH", tmp_path / "records.db")
    monkeypatch.delenv("GOOGLE_ACCOUNT_EMAIL", raising=False)
    return records


class _Call:
    def __init__(self, fn):
        self._fn = fn

    def execute(self):
        return self._fn()


# ---------------------------------------------------------------------------
# data.personal-google-cloud
# ---------------------------------------------------------------------------

class _Calendar:
    def __init__(self, items):
        self.items = items

    def events(self):
        outer = self

        class E:
            def list(self, **kw):
                return _Call(lambda: {"items": outer.items})
        return E()


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def _msg(mid, frm, to, subject, body, labels=("INBOX",)):
    headers = [{"name": "From", "value": frm}, {"name": "To", "value": to},
               {"name": "Subject", "value": subject},
               {"name": "Date", "value": "Mon, 23 Nov 2026 09:00:00 +1100"}]
    return {"id": mid, "threadId": "t-" + mid, "labelIds": list(labels), "snippet": body[:50],
            "payload": {"mimeType": "text/plain", "headers": headers, "body": {"data": _b64(body)}}}


class _Gmail:
    def __init__(self, msgs):
        self.msgs = {m["id"]: m for m in msgs}

    def users(self):
        outer = self

        class Messages:
            def list(self, **kw):
                return _Call(lambda: {"messages": [{"id": i} for i in outer.msgs]})

            def get(self, userId, id, format):
                return _Call(lambda: outer.msgs[id])

        class U:
            def getProfile(self, userId):
                return _Call(lambda: {"emailAddress": OWNER})

            def messages(self):
                return Messages()
        return U()


def test_google_link_labels_every_item_and_record_personal(rec):
    from orchestrator import google_link, google_sync
    assert google_link.DATA_CLASS == "personal"
    google_sync.sync_calendar(_Calendar([
        {"id": "e1", "summary": "Board prep", "status": "confirmed",
         "start": {"dateTime": "2026-11-23T15:00:00+11:00"}, "end": {"dateTime": "2026-11-23T16:00:00+11:00"},
         "attendees": [{"email": OWNER, "self": True}, {"email": PA, "displayName": "Person A"}]},
    ]), now=datetime(2026, 11, 23, tzinfo=timezone.utc))
    google_sync.sync_gmail(_Gmail([
        _msg("m1", f"Person A <{PA}>", OWNER, "Workshop", "Can you send the agenda by Friday?"),
        _msg("m2", f"Owner <{OWNER}>", f"Person A <{PA}>", "Re: Workshop", "Will do.", labels=("SENT",)),
    ]))
    # An extracted commitment inherits its email's label.
    google_sync.apply_extraction(rec.get_item("gmail:m1"),
                                 {"commitments": [{"what": "Send the agenda", "owner": "me", "due": "2026-11-27"}]})
    items = rec.list_items(limit=100)
    records = rec.list_records(limit=100)
    assert {i["source"] for i in items} == {"gcal", "gmail"}
    assert {r["kind"] for r in records} >= {"meeting", "person", "commitment"}
    assert {i["data_class"] for i in items} == {"personal"}
    assert {r["data_class"] for r in records} == {"personal"}


def test_personal_google_content_may_use_a_cloud_model(rec):
    from orchestrator import guard
    google_chunk = {"data_class": "personal", "origin": "gmail", "text": "Can you send the agenda?"}
    drive_chunk = {"path": "drive/WijerCo/Services.md", "text": "We run diagnostic sprints."}
    with guard.scope("test"):
        guard.note_context([google_chunk, drive_chunk])
        assert guard.requires_local() is False
    # The same check does switch to local for work content, so the pass above means something.
    with guard.scope("test"):
        guard.note_context([google_chunk, {"data_class": "work", "origin": "outlook", "text": "x"}])
        assert guard.requires_local() is True


# ---------------------------------------------------------------------------
# data.drive-one-folder
# ---------------------------------------------------------------------------

FOLDER_MIME = "application/vnd.google-apps.folder"
DOC = "application/vnd.google-apps.document"


class _Drive:
    def __init__(self, files):
        self.files_, self.listed_parents, self.read = files, [], []

    def files(self):
        outer = self

        class F:
            def get(self, fileId, fields=None):
                if fileId == "root":
                    return _Call(lambda: {"id": "root"})
                return _Call(lambda: {"id": fileId, **outer.files_[fileId]})

            def list(self, q, fields=None, pageSize=None, pageToken=None, spaces=None):
                def run():
                    if q.startswith("name = "):
                        name = q.split("'")[1]
                        return {"files": [{"id": i, **f} for i, f in outer.files_.items()
                                          if f["name"] == name and f["mimeType"] == FOLDER_MIME]}
                    parent = q.split("'")[1]
                    outer.listed_parents.append(parent)
                    return {"files": [{"id": i, **f} for i, f in outer.files_.items()
                                      if parent in f.get("parents", [])]}
                return _Call(run)

            def export(self, fileId, mimeType):
                def run():
                    outer.read.append(fileId)
                    return outer.files_[fileId]["body"].encode()
                return _Call(run)

            def get_media(self, fileId):
                def run():
                    outer.read.append(fileId)
                    return outer.files_[fileId]["body"].encode()
                return _Call(run)
        return F()


def _my_drive():
    return {
        "top": {"name": "WijerCo", "mimeType": FOLDER_MIME, "parents": ["root"], "modifiedTime": "t0"},
        "sub": {"name": "Clients", "mimeType": FOLDER_MIME, "parents": ["top"], "modifiedTime": "t0"},
        "in1": {"name": "Services", "mimeType": DOC, "parents": ["top"], "modifiedTime": "t1", "body": "Services."},
        "in2": {"name": "Brief", "mimeType": DOC, "parents": ["sub"], "modifiedTime": "t1", "body": "Brief."},
        # Everything below sits outside the WijerCo folder and must never be read.
        "fam": {"name": "Family", "mimeType": FOLDER_MIME, "parents": ["root"], "modifiedTime": "t0"},
        "out1": {"name": "Tax return", "mimeType": DOC, "parents": ["fam"], "modifiedTime": "t1", "body": "Private."},
        "out2": {"name": "Loose note", "mimeType": DOC, "parents": ["root"], "modifiedTime": "t1", "body": "Loose."},
        "old": {"name": "WijerCo", "mimeType": FOLDER_MIME, "parents": ["archive"], "modifiedTime": "t0"},
        "out3": {"name": "Old copy", "mimeType": DOC, "parents": ["old"], "modifiedTime": "t1", "body": "Old."},
    }


def test_drive_sync_defaults_to_the_wijerco_folder(monkeypatch):
    from orchestrator import google_drive
    assert inspect.signature(google_drive.sync_drive).parameters["folder"].default == google_drive.FOLDER
    assert inspect.signature(google_drive.find_folder).parameters["name_or_id"].default == google_drive.FOLDER
    if not __import__("os").getenv("GOOGLE_DRIVE_FOLDER"):
        assert google_drive.FOLDER == "WijerCo"


def test_drive_sync_reads_only_inside_the_one_folder(tmp_path, monkeypatch):
    import orchestrator.records as records
    monkeypatch.setattr(records, "DB_PATH", tmp_path / "records.db")
    from orchestrator import google_drive
    svc = _Drive(_my_drive())
    mirror = tmp_path / "mirror"
    out = google_drive.sync_drive(svc, folder="WijerCo", mirror=mirror)
    assert out["written"] == 2 and out.get("errors", 0) == 0
    assert set(svc.listed_parents) == {"top", "sub"}
    assert sorted(svc.read) == ["in1", "in2"]
    copied = sorted(p.relative_to(mirror).as_posix() for p in mirror.rglob("*.md"))
    assert copied == ["WijerCo/Clients/Brief.md", "WijerCo/Services.md"]
    text = " ".join(p.read_text(encoding="utf-8") for p in mirror.rglob("*.md"))
    assert "Private." not in text and "Loose." not in text and "Old." not in text


# ---------------------------------------------------------------------------
# conduct.writing-style
# ---------------------------------------------------------------------------

STYLE = "STYLE-MARKER: plain words, no filler, no em dashes."


@pytest.fixture
def wijerco_root(tmp_path, monkeypatch):
    from orchestrator import wijerco_agent
    root = tmp_path / "WijerCo"
    (root / "ABOUT ME").mkdir(parents=True)
    (root / "ABOUT ME" / "about-me.md").write_text("About Aaron.", encoding="utf-8")
    (root / "ABOUT ME" / "anti-ai-writing-style.md").write_text(STYLE, encoding="utf-8")
    (root / "ABOUT ME" / "my-company.md").write_text("WijerCo.", encoding="utf-8")
    monkeypatch.setattr(wijerco_agent, "WIJERCO_PATH", root)
    skills = tmp_path / "skills"
    skills.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(wijerco_agent, "SKILLS_BASE", skills)
    return wijerco_agent


def _departments(wa) -> list[str]:
    names = set(wa._DEPT_FILE) | {"orchestrator", "content_studio", "a_department_not_yet_named"}
    try:
        from orchestrator.wijerco_roster import get_roster
        roster = get_roster()
        for d in (roster.get("departments") if isinstance(roster, dict) else None) or []:
            slug = d.get("id") or d.get("slug") if isinstance(d, dict) else None
            if slug:
                names.add(str(slug).replace("-", "_"))
    except Exception:
        pass
    return sorted(names)


def test_writing_style_is_in_every_department_prompt(wijerco_root):
    wa = wijerco_root
    depts = _departments(wa)
    assert len(depts) >= 10
    for dept in depts:
        prompt = wa._build_system_prompt(dept)
        assert STYLE in prompt, f"{dept}: writing style missing from the prompt"


def test_writing_style_comes_before_the_department_file(wijerco_root):
    prompt = wijerco_root._build_system_prompt("marketing_sales", subagent=None)
    assert prompt.index("About Aaron.") < prompt.index(STYLE) < prompt.index("WijerCo.")


def test_writing_style_is_in_voice_persona(wijerco_root):
    from orchestrator import voice
    prompt = voice.voice_system_prompt()
    assert STYLE in prompt

