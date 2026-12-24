"""Check workflow order and controls against Paw Hub's interface."""
import unittest

from chatbot.rules import reply_to


class ChatbotFunctionalTests(unittest.TestCase):
    def check_steps(self, role, node, *labels):
        text = reply_to(node, role)["reply"]
        for label in labels:
            marker = f"**{label}**"
            self.assertIn(marker, text)
            text = text.split(marker, 1)[1]

    def test_owner(self):
        self.check_steps("owner", "owner_post", "Services", "Create service", "Pet Type",
                         "Service Type", "Number of Pets", "Service Date", "Service Time",
                         "Duration", "Location", "Salary (RM)", "Submit")
        self.check_steps("owner", "owner_edit", "Services", "Latest post", "Edit", "Delete")
        self.check_steps("owner", "owner_choose", "Applications", "Show", "Pending", "Approve", "Reject")
        self.check_steps("owner", "owner_finish", "Applications", "Approved", "Mark as complete")
        self.check_steps("owner", "owner_review", "Applications", "Approved", "Rate & review",
                         "Your rating", "Comment", "Save review")

    def test_sitter(self):
        self.check_steps("sitter", "find_jobs", "Services", "Latest post", "Pet type",
                         "Types of services", "Location", "Apply")
        self.check_steps("sitter", "apply_steps", "Apply", "Apply for this job", "Age", "Submit application")
        self.check_steps("sitter", "after_apply", "Applications", "Status", "Pending", "Approved", "Rejected")
        self.check_steps("sitter", "upcoming", "Services", "Upcoming", "Completed", "View details")
        self.assertIn("pending applications block overlapping times", reply_to("conflict", "sitter")["reply"])
