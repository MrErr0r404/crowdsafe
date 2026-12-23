import pytest

from app.blueprints import MAX_BYTES, check_blueprint
from engine.monitor import CommandError

SVG = b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:x="http://www.w3.org/1999/xlink">%s</svg>'


def clean(inner: bytes) -> str:
    return check_blueprint(SVG % inner)[1].decode()


def test_the_type_comes_from_the_content():
    assert check_blueprint(b"\xff\xd8\xff\xe0rest")[0] == "jpg" and check_blueprint(b"\x89PNG\r\n\x1a\n")[0] == "png"
    for data in (b"", b"GIF89a", b"%PDF-1.7", b"<html></html>"):
        with pytest.raises(CommandError) as e:
            check_blueprint(data)
        assert e.value.http == 415


def test_the_size_limit_is_exact():
    png = b"\x89PNG\r\n\x1a\n"
    assert check_blueprint(png + b"0" * (MAX_BYTES - 8))[0] == "png"
    with pytest.raises(CommandError):
        check_blueprint(png + b"0" * (MAX_BYTES - 7))


@pytest.mark.parametrize("bad", [
    b"<script>a()</script>", b'<a href="javascript:a()"><rect/></a>', b"<foreignObject><b/></foreignObject>", b"<style>@import 'x'</style>",
    b'<rect onclick="a()"/>', b'<rect ONLOAD="a()"/>', b'<rect style="fill:url(http://e.com/a)"/>', b'<rect style="fill:url( \'//e.com/a\')"/>',
    b'<use x:href="http://e.com/#a"/>', b'<image x:href="http://e.com/p.png"/>', b'<rect xmlns="http://evil" fill="red"/>'])
def test_nothing_that_runs_or_loads_survives(bad):
    out = clean(bad).lower()
    for word in ("script", "onclick", "onload", "e.com", "import", "foreignobject", "evil"):
        assert word not in out


def test_harmless_drawing_is_kept():
    out = clean(b'<defs><linearGradient id="g"/></defs><g><use x:href="#a"/><rect style="fill:url(#g)" width="5"/><text>Gate</text></g>')
    assert all(x in out for x in ('#a"', "url(#g)", "Gate", 'width="5"'))


@pytest.mark.parametrize("data", [b"<svg", b"<html><svg/></html>", b'<!DOCTYPE svg [<!ENTITY a "b">]><svg xmlns="http://www.w3.org/2000/svg">&a;</svg>'])
def test_broken_or_disguised_files_are_refused(data):
    with pytest.raises(CommandError) as e:
        check_blueprint(data)
    assert e.value.code == "INVALID_SVG"
