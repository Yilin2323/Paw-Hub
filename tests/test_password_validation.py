"""Password validation unit tests using the real app function and a safe import."""

import unittest
from signup_test_support import load_isolated_app

REQUIREMENTS_MESSAGE = (
    "Password must be at least 8 characters long and include an uppercase "
    "letter, a lowercase letter, a number, and a symbol."
)


class PasswordValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_isolated_app(cls)

    def assert_password_result(self, password, expected):
        actual = self.module.is_strong_password(password)
        outcome = "PASS" if actual == expected else "FAIL"
        print(
            f"\nInput: {password!r} | Expected: {expected!r} | "
            f"Actual: {actual!r} | {outcome}",
            flush=True,
        )
        self.assertEqual(actual, expected)

    def test_01_valid_strong_password(self):
        self.assert_password_result("PawHub@123", (True, ""))

    def test_02_missing_uppercase_and_symbol(self):
        self.assert_password_result("pawhub123", (False, REQUIREMENTS_MESSAGE))

    def test_03_shorter_than_eight_characters(self):
        self.assert_password_result("Paw@12", (False, REQUIREMENTS_MESSAGE))

    def test_04_missing_lowercase(self):
        self.assert_password_result("PAWHUB@123", (False, REQUIREMENTS_MESSAGE))

    def test_05_exactly_eight_characters(self):
        password = "Pawhub@1"
        self.assertEqual(len(password), 8)
        self.assert_password_result(password, (True, ""))

    def test_06_empty_password(self):
        self.assert_password_result("", (False, REQUIREMENTS_MESSAGE))


if __name__ == "__main__":
    unittest.main(verbosity=2)
