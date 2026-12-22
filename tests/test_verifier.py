"""False-positive filtering: the part of the tool that must not regress."""

import pytest

from osintpeek.models import Confidence, Response, Status
from osintpeek.sites import Site
from osintpeek.verifier import apply_control, extract_metadata, verify

URL = "https://example.com/{username}"
PROFILE = "<html><title>alice | Example</title><h1>alice</h1><p>Hello there</p></html>"


def site(**kw):
    return Site(name="Example", url=kw.pop("url", URL), **kw)


def reply(text="", status=200, url="https://example.com/alice",
          requested="https://example.com/alice", **headers):
    return Response(status, url, requested, text, headers)


def check(response, username="alice", **kw):
    return verify(site(**kw), username, response)


def test_status_200_alone_is_never_reported_as_found():
    assert check(reply("<html><title>Example</title></html>")).status is Status.UNCERTAIN


@pytest.mark.parametrize("status", [404, 410])
def test_missing_page(status):
    assert check(reply(status=status)).status is Status.NOT_FOUND


def test_soft_404_marker_beats_status_200():
    result = check(reply("<title>alice</title>No such user."), absent_text=["no such user"])
    assert (result.status, result.reasons) == (Status.NOT_FOUND, ["absent_text"])


@pytest.mark.parametrize("title", ["Page not found", "404 - Example", "User does not exist",
                                   "الصفحة غير موجودة"])
def test_generic_soft_404_heading_lowers_score(title):
    result = check(reply(f"<title>{title}</title><h1>alice</h1>"))
    assert result.status is Status.UNCERTAIN
    assert "soft_404_heading" in result.reasons


def test_absent_body_matches_only_the_whole_body():
    rules = {"absent_body": ["[]"], "present_text": ['"username":']}
    assert check(reply("[]\n"), **rules).status is Status.NOT_FOUND
    assert check(reply('[{"username": "alice", "x": []}]'), **rules).status is Status.FOUND


def test_conflicting_markers_are_not_confirmed():
    result = check(reply("alice not here"), present_text=["alice"], absent_text=["not here"])
    assert result.status is Status.UNCERTAIN


# Redirects

@pytest.mark.parametrize("url,expected", [
    ("https://example.com/", Status.NOT_FOUND),
    ("https://www.example.com/en", Status.NOT_FOUND),
    ("https://example.com/login?next=/alice", Status.BLOCKED),
    ("https://accounts.example.com/signin", Status.BLOCKED),
    ("https://example.com/search", Status.UNCERTAIN),
])
def test_redirects(url, expected):
    assert check(reply("<title>Example</title>", url=url)).status is expected


@pytest.mark.parametrize("url", ["https://www.example.com/alice/", "https://alice.example.com/"])
def test_harmless_redirects_are_ignored(url):
    assert "redirect_elsewhere" not in check(reply(PROFILE, url=url)).reasons


def test_subdomain_sites():
    def visit(final):
        return check(reply("<title>x</title>", url=final, requested="https://alice.example.com"),
                     url="https://{username}.example.com")
    assert visit("https://alice.example.com/").status is Status.UNCERTAIN
    assert visit("https://example.com/").reasons == ["redirect_home"]
    assert "custom_domain" in visit("https://alice-blog.net/").reasons


def test_unfollowed_redirect_uses_location_header():
    result = check(reply(status=302, location="/login"), follow_redirects=False)
    assert result.reasons == ["login_wall"]


# Blocking must never look like "not found"

@pytest.mark.parametrize("status", [401, 403, 406, 429, 503, 999])
def test_block_status(status):
    assert check(reply(status=status)).status is Status.BLOCKED


@pytest.mark.parametrize("response", [
    reply("<title>Just a moment...</title>", status=403),
    reply("<title>Client Challenge</title>"),
    reply("", status=403, **{"cf-mitigated": "challenge"}),
    reply("", status=202, **{"x-amzn-waf-action": "challenge"}),
    reply("<title>Just a moment...</title>", status=404),
])
def test_challenge_pages(response):
    assert check(response).reasons == ["challenge_page"]


def test_real_page_with_recaptcha_is_not_a_challenge():
    page = PROFILE + '<script src="https://www.google.com/recaptcha/api.js"></script>'
    assert check(reply(page)).status is not Status.BLOCKED


def test_absent_status_that_doubles_as_a_block_needs_its_marker():
    rules = {"absent_status": [403], "absent_text": ["unknown user"]}
    assert check(reply("Forbidden", status=403), **rules).status is Status.BLOCKED
    assert check(reply("Unknown user", status=403), **rules).status is Status.NOT_FOUND


# Control comparison

def control(first, second, **kw):
    s = site(**kw)
    second.requested_url = "https://example.com/qzx123"
    return apply_control(s, verify(s, "alice", first), first, "qzx123", second)


def test_control_absent_confirms():
    result = control(reply(PROFILE), reply(status=404, url="https://example.com/qzx123"))
    assert (result.status, result.confidence) == (Status.FOUND, Confidence.CONFIRMED)
    assert "control_absent" in result.reasons


def test_control_cannot_replace_a_missing_present_marker():
    result = control(reply(PROFILE), reply(status=404), present_text=["user-description"],
                     absent_text=["not_found_text"])
    assert result.confidence is Confidence.REVIEW


def test_site_that_finds_everybody_is_downgraded():
    result = control(reply(PROFILE),
                     reply(PROFILE.replace("alice", "qzx123").replace("Hello there", "Other text " * 9),
                           url="https://example.com/qzx123"), present_text=["example"])
    assert result.confidence is Confidence.REVIEW
    assert "control_also_matched" in result.reasons


def test_identical_page_is_downgraded():
    text = "<title>{0}</title><p>" + "Welcome to Example. " * 40 + "</p>"
    result = control(reply(text.format("alice")),
                     reply(text.format("qzx123"), url="https://example.com/qzx123"))
    assert "same_as_control" in result.reasons
    assert result.status is Status.ERROR and result.confidence is None  # nothing to review
    assert result.score <= 10


def test_empty_javascript_shell_needs_a_browser():
    shell = "<title>App</title><div id=root></div><script src=a.js></script>"
    result = control(reply(shell), reply(shell, url="https://example.com/qzx123"))
    assert result.status is Status.NEEDS_BROWSER
    assert "javascript_required" in result.reasons


def test_blocked_control_does_not_raise_the_score():
    before = check(reply(PROFILE)).score
    assert control(reply(PROFILE), reply(status=429)).score == before


def test_metadata_shared_with_the_control_is_dropped():
    head = '<meta property="og:image" content="/logo.png">'
    result = control(reply(head + PROFILE), reply(head, status=404))
    assert "avatar" not in result.metadata
    assert result.metadata["title"] == "alice | Example"


# Metadata

def test_html_metadata():
    data = extract_metadata(reply(
        '<title> A &amp;\n B </title><meta name="description" content="Bio">'
        '<meta property="og:image" content="/a.png"><svg><title>icon</title></svg>'))
    assert data == {"title": "A & B", "description": "Bio", "avatar": "https://example.com/a.png"}


def test_json_metadata():
    data = extract_metadata(reply('{"data": [{"name": "Alice", "bio": "Hi", "avatar_url": "https://x.y/a"}]}'))
    assert data == {"name": "Alice", "description": "Hi", "avatar": "https://x.y/a"}


def test_script_url_is_not_accepted_as_avatar():
    assert "avatar" not in extract_metadata(
        reply('<meta property="og:image" content="javascript:alert(1)">'))


def test_name_match():
    page = reply("<title>alice (Alice Smith)</title>")
    assert verify(site(), "alice", page, "Alice Smith").name_match is True
    assert verify(site(), "alice", page, "Alice Jones").name_match is False
    assert verify(site(), "alice", page).name_match is None
