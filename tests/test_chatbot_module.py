"""FUT-046/047/048: Python rule/route tests and isolated Node UI tests."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch
from chatbot.rules import TOPICS, reply_to
from signup_test_support import load_isolated_app

class ChatbotModuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_isolated_app(cls)

    def setUp(self):
        self.session = {'user_id': 3, 'role': 'sitter'}
        self.enterContext(patch.object(self.module, 'session', self.session))
        self.db = self.enterContext(patch.object(self.module, 'get_db', side_effect=AssertionError('Chatbot must not use DB')))

    def test_ui(self):
        from flask import render_template

        node = shutil.which("node")
        self.assertIsNotNone(node)
        for role, path in (("owner", ["owner_finish", "owner_review"]),
                           ("sitter", ["find_jobs", "apply_steps"])):
            self.session["role"] = role
            with self.module.app.test_request_context("/"), patch.object(
                self.module, "count_unread_notifications", return_value=0
            ):
                template = render_template("chabot.html")
            responses = {key: reply_to(key, role) for key in ["menu", *path]}
            responses[path[1]]["reply"] += '\n**<img onerror=bad>** <script>bad</script>'
            for scenario in ("open", "options", "close", "navigation", "reset"):
                with self.subTest(role=role, scenario=scenario):
                    result = subprocess.run(
                        [node, str(Path(__file__).with_name("chatbot_ui_harness.js"))],
                        input=json.dumps(dict(scenario=scenario, responses=responses,
                                              template=template, path=path)),
                        text=True, capture_output=True, timeout=15)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(json.loads(result.stdout)["result"], "PASS")
        self.db.assert_not_called()

    def test_routes_use_session_only(self):
        for role, topics in TOPICS.items():
            self.session["role"] = role
            for key in [*topics, "unsupported_button", "owner_post", "apply_steps"]:
                payload = {"option": key, "role": "owner" if role != "owner" else "sitter"}
                with self.module.app.test_request_context("/chatbot/message", method="POST", json=payload):
                    response = self.module.chatbot_message()
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.get_json(), {"mode": "rule_based", **reply_to(key, role)})
        self.db.assert_not_called()

    def test_route_auth_and_malformed_payloads(self):
        cases = [({}, {'option': 'journey'}, 401, 'Your session has expired.'),
            ({'user_id': 3, 'role': 'sitter'}, [], 400, 'Invalid request. Please choose a help option.'),
            ({'user_id': 3, 'role': 'sitter'}, {'option': 7}, 400, 'Please choose a help option.')]
        for session, payload, status, message in cases:
            with self.subTest(status=status, payload=payload):
                self.session.clear()
                self.session.update(session)
                with patch.object(self.module, 'reply_to') as rules:
                    with self.module.app.test_request_context('/chatbot/message', method='POST', json=payload):
                        response, code = self.module.chatbot_message()
                        self.assertEqual(code, status)
                        self.assertEqual(response.get_json(), {'reply': message})
                    rules.assert_not_called()
                self.db.assert_not_called()


if __name__ == '__main__':
    unittest.main(verbosity=2)
