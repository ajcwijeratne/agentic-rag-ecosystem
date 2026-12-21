"""Person and project cards (Phase C, second brain).

Every test points the records store, project memory and ledger at a temporary
folder, so nothing can read or write live data.
"""

from __future__ import annotations

import importlib

import pytest

PA = "person.a@example.org"
PB = "person.b@example.net"


@pytest.fixture()
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDIA_DB_PATH", str(tmp_path / "media.db"))
    from orchestrator import operating, records
    importlib.reload(operating)
    monkeypatch.setattr(records, "DB_PATH", tmp_path / "records.db")
    from orchestrator import cards
    importlib.reload(cards)

    records.touch_person(PA, "Person A", seen_at="2026-11-20T00:00:00+00:00", data_class="personal")
    records.touch_person(PA, "Person A", seen_at="2026-11-22T00:00:00+00:00", data_class="personal")
    records.touch_person(PB, "Person B", seen_at="2026-11-21T00:00:00+00:00", data_class="personal")
    records.upsert_record("commitment", "c1", title="Send the workshop agenda", data_class="personal",
                          owner="me", counterparty="Person A", due_at="2026-11-27")
    records.upsert_record("commitment", "c2", title="Revised proposal", data_class="personal",
                          owner="other", counterparty="Person A")
    records.upsert_record("commitment", "c3", title="Signed contract", data_class="personal",
                          owner="other", counterparty="Person B")
    records.upsert_record("decision", "d1", title="Workshop moves to February", data_class="personal",
                          counterparty="Person A")
    records.upsert_record("meeting", "m1", title="Board prep", data_class="personal",
                          start_at="2026-11-23T15:00:00+11:00", meta={"attendees": ["Person A"]})
    records.upsert_record("meeting", "m2", title="Cancelled coffee", data_class="personal",
                          start_at="2026-11-24T15:00:00+11:00", status="cancelled",
                          meta={"attendees": ["Person A"]})
    operating.add_project_memory("general", "Person A prefers agendas two days ahead", source="aaron",
                                 meta={"kind": "stated"})
    operating.add_project_memory("general", "Person A has agreed to a five year exclusive contract",
                                 source="agent-extraction",
                                 meta={"kind": operating.CANDIDATE_KIND, "verified": False})
    operating.create_plan("Deakin review sprint", project="Deakin review", goal="Finish the audit",
                          tasks=[{"title": "Draft the audit summary", "type": "manual"}])
    operating.add_project_memory("Deakin review", "The Deakin review runs to March", source="aaron",
                                 meta={"kind": "stated"})
    return {"cards": cards, "operating": operating, "records": records, "root": tmp_path}


def test_person_card_gathers_everything_about_one_person(world):
    c = world["cards"].person_card("Person A")
    assert c["name"] == "Person A" and c["email"] == PA and c["contacts"] == 2
    assert [r["title"] for r in c["aaron_owes"]] == ["Send the workshop agenda"]
    assert [r["title"] for r in c["owes_aaron"]] == ["Revised proposal"]
    assert [r["title"] for r in c["decisions"]] == ["Workshop moves to February"]
    assert [r["title"] for r in c["meetings"]] == ["Board prep"]  # not the cancelled one
    assert c["data_classes"] == ["personal"]


def test_a_card_finds_a_person_by_email_or_part_of_a_name(world):
    cards = world["cards"]
    assert cards.person_card(PA)["name"] == "Person A"
    assert cards.person_card("person a")["name"] == "Person A"
    assert cards.person_card("Person B")["owes_aaron"][0]["title"] == "Signed contract"
    assert cards.person_card("Somebody Else") is None


def test_a_card_holds_only_what_aaron_told_apex(world):
    c = world["cards"].person_card("Person A")
    assert c["facts"] == ["Person A prefers agendas two days ahead"]
    assert "five year" not in " ".join(c["facts"])  # agent claim, never on a card


def test_a_forgotten_fact_leaves_the_card(world):
    op = world["operating"]
    fact = op.find_project_memory("Person A prefers agendas")[0]
    op.forget_project_memory(fact["memory_id"], channel="test")
    assert world["cards"].person_card("Person A")["facts"] == []


def test_project_card_has_plans_tasks_and_facts(world):
    c = world["cards"].project_card("deakin review")
    assert c["name"] == "Deakin review"
    assert [p["title"] for p in c["plans"]] == ["Deakin review sprint"]
    assert [t["title"] for t in c["open_tasks"]] == ["Draft the audit summary"]
    assert c["facts"] == ["The Deakin review runs to March"]
    assert world["cards"].project_card("general") is None  # not a project


def test_card_prefers_a_person_then_a_project(world):
    assert world["cards"].card("Person A")["kind"] == "person"
    assert world["cards"].card("Deakin review")["kind"] == "project"
    assert world["cards"].card("The Moon") is None


def test_speech_is_short_plain_sentences(world):
    cards = world["cards"]
    said = cards.to_speech(cards.person_card("Person A"))
    assert said.startswith("Person A, last in touch Sunday 22 November.")
    assert "You owe them: Send the workshop agenda." in said
    assert "They owe you: Revised proposal." in said
    assert "Meetings: Board prep, Monday 23 November at 3:00 pm." in said
    assert "agendas two days ahead" in said
    for banned in ("#", "*", "- ", "http"):
        assert banned not in said


def test_markdown_note_lists_each_section(world):
    cards = world["cards"]
    md = cards.to_markdown(cards.person_card("Person A"))
    assert md.startswith("# Person A") and "## Aaron owes" in md and "## Owes Aaron" in md
    assert "- Send the workshop agenda" in md or "Aaron owes Person A: Send the workshop agenda" in md


def test_vault_notes_are_written_for_regular_contacts_and_projects(world, tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    out = world["cards"].write_cards_to_vault(vault)
    base = vault / "13_Command Centre" / "Cards"
    assert out["people"] == 2 and out["projects"] == 1  # Person B owes something, so has a note
    note = (base / "People" / "Person A.md").read_text(encoding="utf-8")
    assert note.startswith("> Read-only card") and "Send the workshop agenda" in note
    assert (base / "Projects" / "Deakin review.md").is_file()
    assert world["cards"].write_cards_to_vault(vault) == {"people": 0, "projects": 0}  # unchanged


def test_a_person_seen_once_with_nothing_owed_gets_no_note(world, tmp_path):
    world["records"].touch_person("once@example.com", "Once Only", data_class="personal")
    vault = tmp_path / "vault"
    vault.mkdir()
    world["cards"].write_cards_to_vault(vault)
    assert not (vault / "13_Command Centre" / "Cards" / "People" / "Once Only.md").exists()


def test_no_vault_means_no_cards_and_no_error(world, tmp_path):
    assert world["cards"].write_cards_to_vault(tmp_path / "missing") == {"people": 0, "projects": 0}


async def test_voice_tells_you_about_a_person_without_a_model(world):
    from orchestrator.voice import _direct_answer

    out = await _direct_answer("Apex, tell me about Person A", "t-card")
    assert out["route"] == "memory" and out["model"] == "" and out["cost_usd"] == 0.0
    assert "You owe them: Send the workshop agenda." in out["answer"]
    out = await _direct_answer("what do I know about the Deakin review?", "t-card")
    assert "Draft the audit summary" in out["answer"]


async def test_voice_questions_with_no_card_fall_through(world):
    from orchestrator.voice import _direct_answer, memory_command

    assert await memory_command("who is the Vice-Chancellor of Deakin", "t-x") is None
    assert await _direct_answer("tell me about agentic RAG", "t-y") is None


def test_the_cards_job_is_in_the_schedule(world):
    from orchestrator import schedule_registry as reg

    assert any(j[1] == "cards_written_date" for j in reg._DAEMON_JOBS)
