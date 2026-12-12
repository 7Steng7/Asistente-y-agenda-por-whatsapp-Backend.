from app.modules.knowledge.chunking import split_text


def test_short_text_is_one_chunk():
    assert split_text("Atendemos de lunes a viernes.") == ["Atendemos de lunes a viernes."]


def test_paragraphs_are_grouped_up_to_the_limit():
    text = "\n\n".join(["a" * 400, "b" * 400, "c" * 400])
    assert split_text(text, max_chars=900) == ["a" * 400 + "\n\n" + "b" * 400, "c" * 400]


def test_long_paragraph_is_cut_at_sentences():
    sentence = "Esta es una oración de prueba. "
    chunks = split_text(sentence * 100, max_chars=300)
    assert all(len(chunk) <= 300 for chunk in chunks)
    assert all(chunk.endswith(".") for chunk in chunks)
    assert "".join(chunks).replace(" ", "") == (sentence * 100).replace(" ", "")


def test_a_single_huge_word_is_still_cut():
    chunks = split_text("x" * 1000, max_chars=300)
    assert [len(c) for c in chunks] == [300, 300, 300, 100]


def test_blank_text_has_no_chunks():
    assert split_text("  \n\n  ") == []
