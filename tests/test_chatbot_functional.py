"""Exact predefined chatbot responses, tested without Flask or a database."""

import unittest

from chatbot.rules import reply_to


class ChatbotFunctionalTests(unittest.TestCase):
    def assert_reply(self, option, expected):
        actual = reply_to(option)
        outcome = "PASS" if actual == expected else "FAIL"
        print(
            f"\nInput: {option!r}\nExpected: {expected!r}\n"
            f"Actual: {actual!r}\nResult: {outcome}",
            flush=True,
        )
        # Includes exact text, response keys, option IDs, labels, and ordering.
        self.assertEqual(actual, expected)

    def test_01_start_my_journey(self):
        self.assert_reply("journey", {
            "node": "journey",
            "title": "Start your journey",
            "reply": "Which journey would you like to explore?",
            "options": [
                {"value": "owner_start", "label": "I am a pet owner"},
                {"value": "sitter_start", "label": "I am a pet sitter"},
            ],
        })

    def test_02_pet_owner_guidance(self):
        self.assert_reply("owner_start", {
            "node": "owner_start",
            "title": "Pet owner journey",
            "reply": (
                "1. Register as a pet owner, verify your account, and sign in.\n"
                "2. Complete your profile.\n"
                "3. Create a service request for your pet.\n"
                "4. Review applications and choose a sitter."
            ),
            "options": [
                {"value": "owner_post", "label": "Help me post a service"},
                {"value": "owner_choose", "label": "How do I choose a sitter?"},
            ],
        })

    def test_03_how_to_apply(self):
        # The main-menu button labelled "How to apply" uses the ID "apply".
        self.assert_reply("apply", {
            "node": "apply",
            "title": "Application help",
            "reply": "Applying is for pet sitters. Which part would you like help with?",
            "options": [
                {"value": "apply_steps", "label": "Application steps"},
                {"value": "requirements", "label": "What do I need?"},
                {"value": "problems", "label": "I am having a problem"},
            ],
        })

    def test_04_unknown_selection(self):
        self.assert_reply("unsupported_button_id", {
            "node": "menu",
            "title": "Main menu",
            "reply": "Please choose one of the help options to continue.",
            "options": [
                {"value": "find", "label": "How to look for a service"},
                {"value": "apply", "label": "How to apply"},
                {"value": "journey", "label": "How to start my journey"},
            ],
        })


if __name__ == "__main__":
    unittest.main(verbosity=2)
