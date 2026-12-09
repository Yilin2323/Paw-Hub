"""FUT-046/047/048: Python rule/route tests and isolated Node UI tests."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import call, patch
from chatbot.rules import reply_to
from signup_test_support import load_isolated_app

MENU_OPTIONS = [
    {'value': 'find', 'label': 'How to look for a service'},
    {'value': 'apply', 'label': 'How to apply'},
    {'value': 'journey', 'label': 'How to start my journey'},
]
EXPECTED = {
    'menu': {'node': 'menu', 'title': 'Main menu', 'reply': "Hi! Let's find your next step. What would you like help with?", 'options': MENU_OPTIONS},
    'journey': {'node': 'journey', 'title': 'Start your journey', 'reply': 'Which journey would you like to explore?', 'options': [
        {'value': 'owner_start', 'label': 'I am a pet owner'}, {'value': 'sitter_start', 'label': 'I am a pet sitter'}]},
    'apply': {'node': 'apply', 'title': 'Application help', 'reply': 'Applying is for pet sitters. Which part would you like help with?', 'options': [
        {'value': 'apply_steps', 'label': 'Application steps'}, {'value': 'requirements', 'label': 'What do I need?'}, {'value': 'problems', 'label': 'I am having a problem'}]},
    'owner_start': {'node': 'owner_start', 'title': 'Pet owner journey', 'reply': '1. Register as a pet owner, verify your account, and sign in.\n2. Complete your profile.\n3. Create a service request for your pet.\n4. Review applications and choose a sitter.', 'options': [
        {'value': 'owner_post', 'label': 'Help me post a service'}, {'value': 'owner_choose', 'label': 'How do I choose a sitter?'}]},
    'owner_post': {'node': 'owner_post', 'title': 'Post a service request', 'reply': '1. Open Create Service as a pet owner.\n2. Select the pet type, service type, and number of pets.\n3. Enter the date, time, duration, location, and salary offered.\n4. Add care instructions if needed and submit.\n\nPet sitters can then apply to your listing.', 'options': [
        {'value': 'owner_choose', 'label': 'What happens next?'}]},
}


class ChatbotModuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_isolated_app(cls)

    def setUp(self):
        self.session = {'user_id': 3, 'role': 'sitter'}
        self.enterContext(patch.object(self.module, 'session', self.session))
        self.db = self.enterContext(patch.object(self.module, 'get_db', side_effect=AssertionError('Chatbot must not use DB')))

    def ui(self, scenario):
        node = shutil.which('node')
        self.assertIsNotNone(node, 'Node is required for actual JavaScript execution')
        responses = {key: reply_to(key) for key in ('menu', 'journey', 'owner_start')}
        for key, response in responses.items():
            self.assertEqual(response, EXPECTED[key])
        result = subprocess.run([node, str(Path(__file__).with_name('chatbot_ui_harness.js'))],
            input=json.dumps({'scenario': scenario, 'responses': responses}), text=True,
            capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report['result'], 'PASS')
        print(result.stdout.strip())
        self.db.assert_not_called()

    def route(self, value, expected):
        self.assertEqual(reply_to(value), expected)
        with patch('chatbot.rules.reply_to', wraps=reply_to) as rules:
            with self.module.app.test_request_context('/chatbot/message', method='POST', json={'option': value}):
                response = self.module.chatbot_message()
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.get_json(), {'mode': 'rule_based', **expected})
            expected_calls = [call(value)]
            if expected['node'] == 'menu' and value != 'menu':
                expected_calls.append(call('menu'))
            self.assertEqual(rules.call_args_list, expected_calls)
        self.db.assert_not_called()

    def test_FUT046_01_open(self):
        self.ui('open')

    def test_FUT046_02_initial_options(self):
        self.ui('options')

    def test_FUT046_03_close(self):
        self.ui('close')

    def test_FUT047_01_valid_selection(self):
        self.route('journey', EXPECTED['journey'])

    def test_FUT047_02_different_selection(self):
        self.route('apply', EXPECTED['apply'])

    def test_FUT047_03_unknown_selection(self):
        self.route('unsupported_button', {**EXPECTED['menu'], 'reply': 'Please choose one of the help options to continue.'})

    def test_FUT048_01_service_guidance_replaces_pet_advice(self):
        self.route('owner_post', EXPECTED['owner_post'])

    def test_FUT048_02_navigation_sequence(self):
        self.ui('navigation')

    def test_FUT048_03_back_and_home(self):
        self.ui('reset')

    def test_route_auth_and_malformed_payloads(self):
        cases = [({}, {'option': 'journey'}, 401, 'Please log in to use Paw Hub Assistant.'),
            ({'user_id': 3, 'role': 'sitter'}, [], 400, 'Invalid request. Please choose a help option.'),
            ({'user_id': 3, 'role': 'sitter'}, {'option': 7}, 400, 'Please choose a help option.')]
        for session, payload, status, message in cases:
            with self.subTest(status=status, payload=payload):
                self.session.clear()
                self.session.update(session)
                with patch('chatbot.rules.reply_to') as rules:
                    with self.module.app.test_request_context('/chatbot/message', method='POST', json=payload):
                        response, code = self.module.chatbot_message()
                        self.assertEqual(code, status)
                        self.assertEqual(response.get_json(), {'reply': message})
                    rules.assert_not_called()
                self.db.assert_not_called()


if __name__ == '__main__':
    unittest.main(verbosity=2)
