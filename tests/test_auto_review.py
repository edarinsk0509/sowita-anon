"""Synthetic regressions for unattended review and rescanning vault labels."""

from types import SimpleNamespace

import pytest

from anon import cli, detect, lang, table, webreview
from anon.model import Kind, Merged
from anon.review import Collector, Item, REVIEW_FILE, read_csv, write_csv
from anon.vault import Vault


@pytest.mark.parametrize("agent", [False, True])
def test_auto_review_preserves_decisions_without_ui_or_values(
    tmp_path, monkeypatch, capsys, agent
):
    monkeypatch.setenv("ANON_AGENT", "1" if agent else "0")
    monkeypatch.setenv("ANON_LANG", "en")
    monkeypatch.setenv("ANON_SHOW_VALUES", "1" if not agent else "0")

    def forbidden(*args, **kwargs):
        pytest.fail("unattended review opened a user interface")

    monkeypatch.setattr(cli, "interactive", forbidden)
    monkeypatch.setattr(webreview, "serve", forbidden)
    # Exercise the real dictionary policy; no statistical model is loaded.
    items = [
        Item(Kind.PERSON, "Synthetic Private Person", context="private-context"),
        Item(Kind.EMAIL, "private@example.invalid"),
        Item(Kind.ORG, "Synthetic Public Brand", keep=False, sources={"keep"}),
        Item(Kind.PERSON, "Previously Ignored Person", keep=False),
        Item(Kind.PERSON, "по"),
        Item(Kind.PERSON, "по", sources={"user"}),
    ]
    write_csv(items, tmp_path / REVIEW_FILE)

    cli.main(["--project", str(tmp_path), "review", "--auto"])

    saved = read_csv(tmp_path / REVIEW_FILE)
    assert [item.keep for item in saved] == [True, True, False, False, False, True]
    assert saved[2].sources == {"keep"}
    assert "word" in saved[4].sources
    assert saved[5].sources == {"user"}
    captured = capsys.readouterr()
    assert "Hiding 3, skipping 3" in captured.out
    for item in items:
        assert item.text not in captured.out + captured.err
    assert "private-context" not in captured.out + captured.err


@pytest.mark.parametrize("flags", [["--web", "--auto"], ["--auto", "--web"]])
def test_web_and_auto_are_mutually_exclusive(tmp_path, capsys, flags):
    review = tmp_path / REVIEW_FILE
    write_csv([Item(Kind.EMAIL, "private@example.invalid")], review)
    before = review.read_bytes()
    with pytest.raises(SystemExit) as error:
        cli.main(["--project", str(tmp_path), "review", *flags])
    assert error.value.code == 2
    assert review.read_bytes() == before
    assert "private@example.invalid" not in capsys.readouterr().err


@pytest.mark.parametrize("label", ["[PERSON_1]", "[person_1]", "[ИМЯ_1]"])
def test_text_rescan_ignores_only_spans_inside_known_labels(
    tmp_path, monkeypatch, label
):
    vault = Vault()
    vault.get_or_create(Kind.PERSON, "Synthetic Private Person")
    text = f"{label} private@example.invalid [PERSON_99]"
    path = tmp_path / "synthetic.anon.txt"
    path.write_text(text, encoding="utf-8")
    ranges = [(1, len(label) - 1, Kind.PERSON)]
    for value, kind in [("private@example.invalid", Kind.EMAIL), ("PERSON_99", Kind.PERSON)]:
        start = text.index(value)
        ranges.append((start, start + len(value), kind))
    monkeypatch.setattr(detect, "find_all", lambda _: [
        Merged(start, end, text[start:end], kind, ["synthetic"])
        for start, end, kind in ranges
    ])
    monkeypatch.setattr(lang, "languages", lambda _: ["en"])
    collector = Collector()

    assert cli._scan_text(path, collector, vault) == 2
    assert {item.text for item in collector.items()} == {
        "private@example.invalid", "PERSON_99"
    }


def test_table_rescan_skips_known_labels_but_keeps_outside_values(tmp_path, monkeypatch):
    vault = Vault()
    vault.get_or_create(Kind.PERSON, "Synthetic Private Person")
    values = ["[PERSON_1]", " person_1 ", "[имя_1]", "[PERSON_99]",
              "private@example.invalid", "[PERSON_1] private@example.invalid"]
    records = [SimpleNamespace(kind=Kind.PERSON, text=value) for value in values]
    monkeypatch.setattr(table, "scan_table", lambda _: SimpleNamespace(items=lambda: records))
    collector = Collector()

    assert cli._scan_table(tmp_path / "synthetic.csv", collector, vault) == 3
    assert {item.text for item in collector.items()} == set(values[3:])
