"""Unit tests for vault chunking and section capture."""

from __future__ import annotations

from rag.indexer import chunk_text, chunk_with_sections


def test_chunk_text_window_and_overlap():
    words = " ".join(str(i) for i in range(1000))
    chunks = chunk_text(words, chunk_size=400, overlap=50)
    # step = 350, so starts at 0, 350, 700 -> 3 chunks
    assert len(chunks) == 3
    assert chunks[0].split()[0] == "0"
    assert chunks[1].split()[0] == "350"


def test_chunk_with_sections_captures_heading():
    md = (
        "intro text before any heading\n"
        "# First Heading\n"
        "alpha beta gamma\n"
        "## Second Heading\n"
        "delta epsilon\n"
    )
    pairs = chunk_with_sections(md, chunk_size=400, overlap=50)
    sections = {s for _, s in pairs}
    assert "First Heading" in sections
    assert "Second Heading" in sections
    # Pre-heading text keeps an empty section.
    assert any(sec == "" and "intro text" in txt for txt, sec in pairs)


def test_chunk_with_sections_empty_input():
    assert chunk_with_sections("") == []
    assert chunk_with_sections("   \n  \n") == []


def test_chunk_with_sections_no_headings():
    pairs = chunk_with_sections("just some words with no heading at all")
    assert len(pairs) == 1
    assert pairs[0][1] == ""


def test_chunk_with_sections_preserves_markdown_newlines_tables_and_lists():
    md = (
        "# Pricing Table\n\n"
        "| Service | Price | Duration |\n"
        "| --- | --- | --- |\n"
        "| Sprint | AU$4,000 | 2 weeks |\n\n"
        "- Bullet one with detail\n"
        "- Bullet two with detail\n"
    )
    pairs = chunk_with_sections(md, chunk_size=400, overlap=50)
    assert len(pairs) == 1
    chunk_str, section = pairs[0]
    assert section == "Pricing Table"
    # Table rows and bullet list newlines must be preserved, not flattened!
    assert "| Service | Price | Duration |\n| --- | --- | --- |" in chunk_str
    assert "- Bullet one with detail\n- Bullet two with detail" in chunk_str


def test_chunk_with_sections_avoids_tiny_25_word_micro_chunks_and_keeps_overlap():
    p1 = " ".join(f"alpha{i}" for i in range(35))
    p2 = " ".join(f"beta{i}" for i in range(35))
    p3 = " ".join(f"gamma{i}" for i in range(35))
    md = f"# Section\n\n{p1}\n\n{p2}\n\n{p3}\n"
    # 105 words total < chunk_size=400: packed into 1 coherent chunk instead of 3 tiny 35-word fragments
    pairs = chunk_with_sections(md, chunk_size=400, overlap=50)
    assert len(pairs) == 1
    assert "alpha0" in pairs[0][0] and "gamma34" in pairs[0][0]

    # When exceeding chunk_size, overlap words carry across chunks
    big = "# Long\n\n" + "\n\n".join(" ".join(f"w{p}_{i}" for i in range(60)) for p in range(4))
    split_pairs = chunk_with_sections(big, chunk_size=130, overlap=25, min_chunk_words=80)
    assert len(split_pairs) >= 2
    first_words = set(split_pairs[0][0].split())
    second_words = set(split_pairs[1][0].split())
    assert len((first_words & second_words) - {"Long"}) >= 15
