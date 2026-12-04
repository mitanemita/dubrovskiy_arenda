import unittest
from unittest.mock import patch

from app.web.auth import Auth, LOGIN_TTL, SESSION_TTL


class WebAuthTest(unittest.TestCase):
    def test_code_requires_matching_employee_account_and_browser(self):
        auth = Auth()
        browser = auth.begin(123)
        delivery = auth.pending(browser).delivery_token
        self.assertIsNone(auth.issue_code(delivery, 456))
        self.assertIsNone(auth.issue_code(browser, 123))
        code = auth.issue_code(delivery, 123)
        self.assertIsNone(auth.finish(delivery, code))
        session = auth.finish(browser, code)
        self.assertEqual(auth.user(session), 123)
        self.assertIsNone(auth.finish(browser, code))

    def test_code_expires_and_has_limited_attempts(self):
        auth = Auth()
        with patch("app.web.auth.monotonic", return_value=100):
            browser = auth.begin(123)
            second = auth.begin(123)
            login = auth.pending(browser)
            code = auth.issue_code(login.delivery_token, 123)
            wrong = "000000" if code != "000000" else "111111"
            for _ in range(5):
                self.assertIsNone(auth.finish(browser, wrong))
            self.assertIsNone(auth.finish(browser, code))
        with patch("app.web.auth.monotonic", return_value=100 + LOGIN_TTL):
            self.assertIsNone(auth.pending(second))

    def test_expired_session_is_rejected(self):
        auth = Auth()
        with patch("app.web.auth.monotonic", return_value=100):
            browser = auth.begin(123)
            code = auth.issue_code(auth.pending(browser).delivery_token, 123)
            session = auth.finish(browser, code)
        with patch("app.web.auth.monotonic", return_value=100 + SESSION_TTL):
            self.assertIsNone(auth.user(session))


class SubmissionTest(unittest.TestCase):
    def test_only_same_session_can_consume_confirmation_once(self):
        from app.web.auth import Submissions

        submissions = Submissions()
        key = submissions.begin("owner")
        self.assertFalse(submissions.take("other", key))
        self.assertTrue(submissions.take("owner", key))
        self.assertFalse(submissions.take("owner", key))


class RevocationTest(unittest.TestCase):
    def test_key_rotation_revokes_only_the_account_sessions_and_pending_logins(self):
        auth = Auth()
        browser = auth.begin(123)
        code = auth.issue_code(auth.pending(browser).delivery_token, 123)
        session = auth.finish(browser, code)
        pending = auth.begin(123)
        other = auth.begin(456)
        auth.revoke(123)
        self.assertIsNone(auth.user(session))
        self.assertIsNone(auth.pending(pending))
        self.assertIsNotNone(auth.pending(other))
