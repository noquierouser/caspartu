import unittest

from caspartu import rules


class NewWindowRules(unittest.TestCase):
    def test_dialog_is_always_popup(self):
        self.assertEqual(rules.classify_new_window("about:blank", True), rules.POPUP)
        self.assertEqual(rules.classify_new_window("https://example.com/", True), rules.POPUP)

    def test_oauth_and_canva_auth_are_popups(self):
        for url in (
            "https://accounts.google.com/v3/signin/identifier",
            "https://accounts.google.cl/accounts/SetSID",
            "https://www.facebook.com/login.php",
            "https://appleid.apple.com/auth/authorize",
            "https://login.microsoftonline.com/common/oauth2",
            "https://www.canva.com/oauth/authorized/google",
            "https://www.canva.com/login",
        ):
            self.assertEqual(rules.classify_new_window(url, False), rules.POPUP, url)

    def test_canva_pages_are_tabs(self):
        for url in (
            "https://www.canva.com/design/DAHXPnY4EzU/VPgTMNtxXmJdWcyWUfP5lg/edit",
            "https://www.canva.com/design/editor/shell",
            "https://www.canva.com/templates",
            "about:blank",
            "",
        ):
            self.assertEqual(rules.classify_new_window(url, False), rules.TAB, url)

    def test_other_sites_go_external_or_are_blocked(self):
        self.assertEqual(rules.classify_new_window("https://example.com/x", False), rules.EXTERNAL)
        self.assertEqual(rules.classify_new_window("http://canva.com.evil.test/", False), rules.EXTERNAL)
        self.assertEqual(rules.classify_new_window("javascript:alert(1)", False), rules.BLOCK)
        self.assertEqual(rules.classify_new_window("file:///etc/passwd", False), rules.BLOCK)


class NavigationRules(unittest.TestCase):
    def test_canva_and_login_providers_stay_inside(self):
        for url in ("https://www.canva.com/projects", "https://accounts.google.com/x", "about:blank", "blob:https://www.canva.com/1"):
            self.assertEqual(rules.classify_navigation(url, link_click=True, fresh=True), rules.ALLOW, url)

    def test_link_clicks_and_fresh_tabs_leave(self):
        self.assertEqual(rules.classify_navigation("https://example.com/", link_click=True, fresh=False), rules.EXTERNAL)
        self.assertEqual(rules.classify_navigation("https://example.com/", link_click=False, fresh=True), rules.EXTERNAL)
        self.assertEqual(rules.classify_navigation("mailto:a@example.com", link_click=True, fresh=False), rules.EXTERNAL)

    def test_redirects_to_other_sites_are_allowed(self):
        self.assertEqual(rules.classify_navigation("https://pay.example.com/3ds", link_click=False, fresh=False), rules.ALLOW)

    def test_unknown_schemes_are_blocked(self):
        self.assertEqual(rules.classify_navigation("file:///etc/passwd", link_click=True, fresh=False), rules.BLOCK)
        self.assertEqual(rules.classify_navigation("canva://url/design", link_click=True, fresh=False), rules.BLOCK)


class Helpers(unittest.TestCase):
    def test_is_canva(self):
        self.assertTrue(rules.is_canva("https://www.canva.com/"))
        self.assertTrue(rules.is_canva("https://canva.com/"))
        self.assertFalse(rules.is_canva("http://www.canva.com/"))
        self.assertFalse(rules.is_canva("https://notcanva.com/"))
        self.assertFalse(rules.is_canva("https://canva.com.evil.test/"))

    def test_design_id(self):
        self.assertEqual(rules.design_id("https://www.canva.com/design/DAHXPnY4EzU/VPgTMN/edit?x=1"), "DAHXPnY4EzU")
        self.assertEqual(rules.design_id("https://www.canva.com/design/DAFrM7qUnpo"), "DAFrM7qUnpo")
        self.assertIsNone(rules.design_id("https://www.canva.com/design/editor/shell"))
        self.assertIsNone(rules.design_id("https://www.canva.com/templates"))
        self.assertIsNone(rules.design_id("https://example.com/design/DAHXPnY4EzU/edit"))

    def test_continue_in_browser(self):
        self.assertEqual(
            rules.continue_in_browser("https://www.canva.com/?a=1"),
            "https://www.canva.com/?a=1&continue_in_browser=true",
        )
        self.assertEqual(rules.continue_in_browser("https://www.canva.com/design/x"), "https://www.canva.com/design/x?continue_in_browser=true")
        self.assertIsNone(rules.continue_in_browser("https://www.canva.com/?continue_in_browser=true"))
        self.assertIsNone(rules.continue_in_browser("https://example.com/"))

    def test_resolve_link_accepts_official_routes(self):
        cases = {
            "canva://url/design/DAHXPnY4EzU/VPgTMN/edit?x=1": "https://www.canva.com/design/DAHXPnY4EzU/VPgTMN/edit?x=1",
            "canva://url/design/DAHXPnY4EzU/view": "https://www.canva.com/design/DAHXPnY4EzU/view",
            "canva://url/": "https://www.canva.com/",
            "canva://url/folder/abc/def": "https://www.canva.com/folder/abc/def",
            "canva://url/templates": "https://www.canva.com/templates",
            "canva://url/login/switch": "https://www.canva.com/login/switch",
            "https://www.canva.com/projects": "https://www.canva.com/projects",
        }
        for link, expected in cases.items():
            self.assertEqual(rules.resolve_link(link), expected, link)

    def test_resolve_link_rejects_everything_else(self):
        for link in (
            None,
            "",
            "canva://oauth/callback?code=1",
            "canva://notification?x=1",
            "canva://url/login",
            "canva://url/design/a/b/c/d/edit",
            "canva://url/folder/../oauth",
            "canva://url/folder/%2e%2e/oauth",
            "canva://url//evil.test/x",
            "canva://url/unknown/path",
            "https://example.com/",
            "file:///etc/passwd",
            "--version",
        ):
            self.assertIsNone(rules.resolve_link(link), link)

    def test_dedupe_id_only_exempts_remix_links(self):
        base = "https://www.canva.com/design/DAFrM7qUnpo"
        self.assertEqual(rules.dedupe_id(base + "/abc/edit"), "DAFrM7qUnpo")
        self.assertEqual(rules.dedupe_id(base), "DAFrM7qUnpo")
        for tail in ("/abc/view", "/abc/view?utm=x", "/abc/watch"):
            self.assertEqual(rules.dedupe_id(base + tail), "DAFrM7qUnpo", tail)
        for tail in ("/remix", "/abc/remix/", "/remix?x=1"):
            self.assertIsNone(rules.dedupe_id(base + tail), tail)
        self.assertIsNone(rules.dedupe_id("https://www.canva.com/folder/1"))

    def test_urls_without_scheme_are_provisional_titles(self):
        self.assertTrue(rules.is_provisional_title("accounts.google.com/v3/signin/challenge/pk?TL=abc&checkConnection=x"))
        for title in ("Sign in - Google Accounts", "Budget 2026/27 - Presentation", "v1.2/final", "a.b/c"):
            self.assertFalse(rules.is_provisional_title(title), title)

    def test_provisional_titles(self):
        for title in ("", "  ", "https://www.canva.com/design/x", "www.canva.com/design/DAF/edit", "Redirecting... | Canva", "about:blank"):
            self.assertTrue(rules.is_provisional_title(title), title)
        for title in ("Falab - Presentación (4:3)", "Home - Canva", "Programming Test - Video"):
            self.assertFalse(rules.is_provisional_title(title), title)

    def test_redact_drops_query_and_fragment(self):
        self.assertEqual(rules.redact("https://www.canva.com/oauth?code=secret#frag"), "https://www.canva.com/oauth")


if __name__ == "__main__":
    unittest.main()
