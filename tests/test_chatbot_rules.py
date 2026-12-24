"""Exercise every link without opening a database."""
import sqlite3
import unittest
from unittest.mock import patch

from chatbot.rules import TOPICS, reply_to


class ChatbotRulesTests(unittest.TestCase):
    def test_all_topics_reachable(self):
        with patch.object(sqlite3, "connect", side_effect=AssertionError("Unexpected database")):
            for role, topics in TOPICS.items():
                seen, pending = set(), ["menu"]
                while pending:
                    key = pending.pop()
                    if key in seen:
                        continue
                    seen.add(key)
                    result = reply_to(key, role)
                    self.assertEqual(result, reply_to(key, role))
                    self.assertEqual(result["node"], key)
                    self.assertTrue(result["title"] and result["reply"] and result["options"])
                    self.assertNotRegex(result["reply"].lower(), "register|sign in|verify your|complete your profile")
                    self.assertEqual(result["reply"].count("**") % 2, 0)
                    for item in result["options"]:
                        self.assertTrue(item["label"])
                        pending.append(item["value"])
                self.assertEqual(seen, set(topics))

    def test_unknown_and_cross_role_ids_reset_to_own_menu(self):
        for role, topics in TOPICS.items():
            foreign = set().union(*TOPICS.values()) - topics.keys()
            for key in [*foreign, "journey", "/ratings", "<script>", None, []]:
                self.assertEqual(reply_to(key, role), reply_to("menu", role))
