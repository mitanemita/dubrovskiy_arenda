import unittest
from unittest.mock import patch

from app.web.auth import Auth, SESSION_TTL, Submissions


class WebSessionTest(unittest.TestCase):
    def test_expired_session_is_rejected(self):
        auth = Auth()
        with patch("app.web.auth.monotonic", return_value=100):
            session = auth.open_session(123)
        with patch("app.web.auth.monotonic", return_value=100 + SESSION_TTL):
            self.assertIsNone(auth.user(session))

    def test_rotation_revokes_only_the_account_sessions(self):
        auth = Auth()
        session = auth.open_session(123)
        other = auth.open_session(456)
        auth.revoke(123)
        self.assertIsNone(auth.user(session))
        self.assertEqual(auth.user(other), 456)

    def test_logout_revokes_the_current_session(self):
        auth = Auth()
        session = auth.open_session(123)
        auth.close_session(session)
        self.assertIsNone(auth.user(session))

    def test_only_same_session_can_consume_confirmation_once(self):
        submissions = Submissions()
        key = submissions.begin("owner")
        self.assertFalse(submissions.take("other", key))
        self.assertTrue(submissions.take("owner", key))
        self.assertFalse(submissions.take("owner", key))
