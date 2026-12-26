import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

import httpx
from flask import render_template

from chatbot.assistant import get_model
from signup_test_support import load_isolated_app


class ChatbotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_isolated_app(cls)

    def setUp(self):
        self.session = {"user_id": 3, "role": "sitter"}
        self.enterContext(patch.object(self.module, "session", self.session))
        self.enterContext(patch.object(self.module, "get_db", side_effect=AssertionError))
        get_model.cache_clear()
        self.addCleanup(get_model.cache_clear)

    def post(self, payload):
        with self.module.app.test_request_context("/chatbot/message", method="POST", json=payload):
            return self.module.app.make_response(self.module.chatbot_message())

    def test_openai_request(self):
        self.enterContext(patch.dict(os.environ, OPENAI_API_KEY="test", OPENAI_API_MODEL="gpt-4o-mini",
                                     OPENAI_API_URL="https://example.invalid/v1"))
        def respond(request, **kwargs):
            return httpx.Response(200, request=request, json={
                "model": "gpt-4o-mini", "choices": [{"index": 0, "finish_reason": "stop",
                "message": {"role": "assistant", "content": "1. Choose Apply."}}]})

        with patch.object(get_model().root_client._client, "send", side_effect=respond) as send:
            response = self.post({"role": "owner", "message": "How do I apply?",
                                  "history": [["Find jobs?", "Browse Services."]]})
        self.assertEqual(response.json, {"reply": "1. Choose Apply."})
        request = send.call_args.args[0]
        self.assertEqual(str(request.url), "https://example.invalid/v1/chat/completions")
        body = json.loads(request.content)
        self.assertEqual(body["temperature"], 0.5)
        self.assertEqual(body.get("max_completion_tokens", body.get("max_tokens")), 100)
        messages = body["messages"]
        self.assertIn("Signed-in role: sitter", messages[0]["content"])
        self.assertIn("everyday pet care", messages[0]["content"])
        self.assertIn("numbered list for every Paw Hub reply", messages[0]["content"])
        self.assertEqual([m["role"] for m in messages], ["system", "user", "assistant", "user"])
        self.assertEqual([m["content"] for m in messages[1:3]], ["Find jobs?", "Browse Services."])
        self.assertEqual(messages[-1]["content"], "How do I apply?")

    def test_validation(self):
        with patch.object(self.module, "reply_to") as answer:
            for payload in ([], {"option": "menu"}, {"message": " "}, {"message": "x"*1001},
                            {"message": "hi", "history": [{"role": "system"}]}):
                self.assertEqual(self.post(payload).status_code, 400)
            self.session.clear()
            self.assertEqual(self.post({"message": "Hello"}).status_code, 401)
            answer.assert_not_called()

    def test_missing_key(self):
        with patch.dict(os.environ, OPENAI_API_KEY=""):
            self.assertEqual(self.post({"message": "Daily grooming?"}).status_code, 503)

    def test_ui(self):
        with self.module.app.test_request_context("/"), patch.object(
            self.module, "count_unread_notifications", return_value=0
        ):
            template = render_template("chatbot.html")
        subprocess.run(["node", str(Path(__file__).with_name("chatbot_ui_harness.js"))],
                       input=json.dumps({"template": template}), text=True, check=True, timeout=15)
