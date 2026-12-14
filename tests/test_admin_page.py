"""Tests for the admin page parser. Run with: python3 tests/test_admin_page.py"""

from __future__ import annotations

import importlib.util
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "admin_page", ROOT / "custom_components" / "svenskalag" / "admin_page.py"
)
ap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ap)

SMS_TEXT = '<p class="m-0 font-bold">158 gratis-SMS från Comviq kvar i november + 0 köpta SMS</p>'
DATA = (
    "<script>kit.start(app, element, {data:[null,null,"
    '{type:"data",data:{userInfo:{isAuthenticated:true,isAdmin:true},'
    'siteData:{myPagesMenu:{children:[{firstName:"X"}],expiredInvoices:0,pendingInvites:5,visibility:{}}}}},'
    '{type:"data",data:{systemNavigationCounters:{likelyDuplicatesCount:0,newApplicationCount:7,'
    "criminalRecordsCount:103}}}]})</script>"
)


def test_all_numbers_are_read():
    # pendingInvites on this page is ignored; it comes from the Kallelser page.
    assert ap.parse_admin_page(SMS_TEXT + DATA) == {
        "sms_free": 158,
        "sms_bought": 0,
    }


def test_logged_out_page_returns_none():
    page = SMS_TEXT + DATA.replace("isAuthenticated:true", "isAuthenticated:false")
    assert ap.parse_admin_page(page) is None


def test_missing_sms_text_gives_none():
    assert ap.parse_admin_page(DATA) is None


def test_html_entities_in_sms_text_are_handled():
    page = SMS_TEXT.replace("köpta", "k&#246;pta").replace("från", "fr&#229;n") + DATA
    assert ap.parse_admin_page(page)["sms_free"] == 158


def test_bought_sms_are_read():
    page = SMS_TEXT.replace("+ 0 köpta", "+ 40 köpta") + DATA
    assert ap.parse_admin_page(page)["sms_bought"] == 40


def test_authenticated_page_without_any_numbers_returns_none():
    assert (
        ap.parse_admin_page("<script>{userInfo:{isAuthenticated:true}}</script>")
        is None
    )


# --- Mina sidor > Kallelser (invented names and ids) ------------------------

INVITES_PAGE = """
<div class="cp-head"><p>Kallelser</p><span>Till mig</span></div>
<div class="cp">
    <div class="cp-submenu">
            <a href="/lag/minasidor/kallelser?userid=111" class=active>Till mig (1)</a>
            <a href="/lag/minasidor/kallelser?userid=222" class=>Alva (0)</a>
            <a href="/lag/minasidor/kallelser?userid=333" class=>Bo (3)</a>
    </div>
    <table class="cp-table"><tr><td>Tr&#228;ning (OBS! Ny hall)</td></tr></table>
</div>
"""


def test_invitations_are_summed_over_everyone_on_the_account():
    assert ap.parse_invitations_page(INVITES_PAGE) == 4


def test_parentheses_outside_the_submenu_are_ignored():
    page = INVITES_PAGE.replace("Till mig (1)", "Till mig (0)").replace(
        "Bo (3)", "Bo (0)"
    )
    assert ap.parse_invitations_page(page + "<p>Match (5)</a></p>") == 0


def test_single_person_account():
    page = '<div class="cp-submenu"><a href="?userid=1" class=active>Till mig (2)</a></div>'
    assert ap.parse_invitations_page(page) == 2


def test_invitations_per_person_keep_the_names_as_shown():
    assert ap.parse_invitations_by_person(INVITES_PAGE) == {
        "Till mig": 1,
        "Alva": 0,
        "Bo": 3,
    }


def test_invitation_names_are_unescaped():
    page = '<div class="cp-submenu"><a href="?userid=4">Bj&#246;rn (2)</a></div>'
    assert ap.parse_invitations_by_person(page) == {"Björn": 2}


def test_page_without_submenu_gives_none():
    assert ap.parse_invitations_page("<html><body>Logga in</body></html>") is None
    assert ap.parse_invitations_by_person("<html><body>Logga in</body></html>") is None


if __name__ == "__main__":
    failures = 0
    tests = [
        (n, f)
        for n, f in sorted(globals().items())
        if n.startswith("test_") and callable(f)
    ]
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except AssertionError as err:
            failures += 1
            print(f"FAIL {name}: {err!r}")
    print(f"\n{len(tests) - failures}/{len(tests)} passed")
    sys.exit(1 if failures else 0)
