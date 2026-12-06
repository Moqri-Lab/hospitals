import pytest

from hpthub.guard import check_not_smaller, count_rows


@pytest.fixture(autouse=True)
def no_override(monkeypatch):
    monkeypatch.delenv("HPTHUB_ALLOW_SHRINK", raising=False)


def write(path, n):
    path.write_text("a,b\n" + "".join(f"{i},x\n" for i in range(n)))


def test_a_missing_file_is_always_fine(tmp_path):
    check_not_smaller(tmp_path / "new.csv", 0)


def test_a_similar_or_larger_result_is_fine(tmp_path):
    p = tmp_path / "d.csv"
    write(p, 100)
    check_not_smaller(p, 100)
    check_not_smaller(p, 80)
    check_not_smaller(p, 250)


def test_an_empty_result_does_not_replace_a_dataset(tmp_path):
    p = tmp_path / "d.csv"
    write(p, 100)
    with pytest.raises(SystemExit, match="d.csv"):
        check_not_smaller(p, 0)


def test_a_result_below_the_limit_is_refused(tmp_path):
    p = tmp_path / "d.csv"
    write(p, 100)
    with pytest.raises(SystemExit):
        check_not_smaller(p, 79)


def test_the_override_allows_a_smaller_result(tmp_path, monkeypatch):
    p = tmp_path / "d.csv"
    write(p, 100)
    monkeypatch.setenv("HPTHUB_ALLOW_SHRINK", "1")
    check_not_smaller(p, 10)


def test_rows_are_counted_by_a_csv_reader_not_by_lines(tmp_path):
    p = tmp_path / "d.csv"
    p.write_text('a,b\n1,"two\nlines"\n2,x\n')
    assert count_rows(p) == 2


def test_a_header_only_file_has_no_rows(tmp_path):
    p = tmp_path / "d.csv"
    p.write_text("a,b\n")
    assert count_rows(p) == 0
    check_not_smaller(p, 0)


@pytest.mark.parametrize("value", ["0", "false", "", "no"])
def test_only_1_switches_the_protection_off(tmp_path, monkeypatch, value):
    p = tmp_path / "d.csv"
    write(p, 100)
    monkeypatch.setenv("HPTHUB_ALLOW_SHRINK", value)
    with pytest.raises(SystemExit):
        check_not_smaller(p, 0)
