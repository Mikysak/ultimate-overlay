from ultimate_overlay.closedset import ClosedSections


def test_closed_bookkeeping():
    c = ClosedSections()
    assert not c and c.to_show(["a", "b"]) == ["a", "b"] and not c.all_closed(["a"])
    c.add("a")
    assert c and "a" in c and "b" not in c
    assert c.to_show(["a", "b"]) == ["b"] and not c.all_closed(["a", "b"])
    c.add("b")
    assert c.all_closed(["a", "b"])
    c.clear()
    assert not c and c.to_show(["a", "b"]) == ["a", "b"]


def test_closed_ignores_unknown_and_empty():
    c = ClosedSections()
    c.add("gone")  # a section disabled in the meantime
    assert c.to_show(["a"]) == ["a"]
    assert c.all_closed([])
