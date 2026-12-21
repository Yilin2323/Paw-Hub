"""FUT-022/023/024: owner application workflows with isolated mocked persistence."""

import unittest
from unittest.mock import MagicMock, call, patch

from flask import request
from signup_test_support import load_isolated_app


def sql(value):
    return " ".join(value.split())


RETRIEVE = """SELECT a.application_id, a.service_id AS job_service_id, a.sitter_id,
 a.applicant_name, a.applicant_phone, a.applicant_gender, a.experience_years,
 a.applicant_age, a.short_description, a.status, s.service_type, s.pet_type,
 s.number_of_pets, s.status AS service_status, u.email AS sitter_email,
 u.avatar_filename AS sitter_avatar_filename FROM applications a
 INNER JOIN services s ON s.service_id = a.service_id
 INNER JOIN users u ON u.user_id = a.sitter_id WHERE s.owner_id = ?
 ORDER BY a.application_id DESC"""
APPROVE_SELECT = """SELECT a.application_id, a.sitter_id, a.service_id, s.owner_id,
 s.service_type, s.pet_type, s.service_date, s.service_time, s.duration,
 s.status AS service_status, a.status AS application_status FROM applications a
 INNER JOIN services s ON s.service_id = a.service_id WHERE a.application_id = ?"""
REJECT_SELECT = """SELECT a.application_id, a.sitter_id, s.owner_id, s.service_type,
 s.pet_type FROM applications a INNER JOIN services s ON s.service_id = a.service_id
 WHERE a.application_id = ?"""
REVIEW_SELECT = "SELECT service_id, owner_id, status, approved_sitter_id FROM services WHERE service_id = ?"
REVIEW_DUP = "SELECT 1 FROM reviews WHERE service_id = ?"
REVIEW_INSERT = "INSERT INTO reviews (service_id, owner_id, sitter_id, rating, review_comment) VALUES (?, ?, ?, ?, ?)"
COMPLETE_SELECT = "SELECT approved_sitter_id, service_type FROM services WHERE service_id = ? AND owner_id = ?"
COMPLETE_UPDATE = "UPDATE services SET status = 'completed' WHERE service_id = ? AND owner_id = ? AND status IN ('approved', 'ongoing')"


class OwnerApplicationsFunctionalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_isolated_app(cls)

    def setUp(self):
        self.db = self.enterContext(patch.object(self.module, "get_db"))
        self.conn = MagicMock()
        self.db.return_value = self.conn
        self.flash = self.enterContext(patch.object(self.module, "flash"))
        self.render = self.enterContext(
            patch.object(
                self.module, "render_template", return_value="APPLICATION HTML"
            )
        )
        self.notify = self.enterContext(
            patch.object(self.module, "create_notification")
        )
        self.conflict = self.enterContext(
            patch.object(self.module, "_sitter_booking_time_error", return_value=None)
        )
        self.rep = self.enterContext(
            patch.object(
                self.module,
                "_fetch_sitter_reputation_bundle",
                return_value={"avgRating": 4.5, "reviewCount": 2, "pastReviews": []},
            )
        )
        self.avatar = self.enterContext(
            patch.object(
                self.module, "_avatar_url_for_storage", return_value="/avatar.svg"
            )
        )
        self.enterContext(
            patch.object(self.module, "session", {"user_id": 42, "role": "owner"})
        )

    def reset_mocks(self):
        for mock in (
            self.db,
            self.conn,
            self.flash,
            self.render,
            self.notify,
            self.conflict,
            self.rep,
            self.avatar,
        ):
            mock.reset_mock(side_effect=True)

    def fixture(self, *results):
        cursors = []
        for result in results:
            cursor = MagicMock()
            cursor.fetchone.return_value = result
            cursor.fetchall.return_value = result
            cursors.append(cursor)
        self.conn.execute.side_effect = cursors
        return cursors

    def queries(self):
        return [(sql(c.args[0]), *c.args[1:]) for c in self.conn.execute.call_args_list]

    def invoke(self, endpoint, ident=None, data=None):
        paths = {
            "owner_applications": "/owner/applications",
            "owner_application_approve": f"/owner/applications/{ident}/approve",
            "owner_application_reject": f"/owner/applications/{ident}/reject",
            "owner_service_complete": f"/owner/services/{ident}/complete",
            "owner_service_review": f"/owner/services/{ident}/review",
        }
        with self.module.app.test_request_context(
            paths[endpoint], method="GET" if ident is None else "POST", data=data
        ):
            self.assertEqual(request.endpoint, endpoint)
            self.assertIsNone(self.module.mock_auth_gate())
            return getattr(self.module, endpoint)(*(() if ident is None else (ident,)))

    def redirect(self, response, service=False):
        self.assertEqual(
            (response.status_code, response.location),
            (
                302,
                "/owner/applications" + ("#applications-approved" if service else ""),
            ),
        )

    def closed(self, commit=False):
        self.db.assert_called_once_with()
        self.conn.close.assert_called_once_with()
        if commit:
            self.conn.commit.assert_called_once_with()
        else:
            self.conn.commit.assert_not_called()

    def application(self, status="pending", owner=42, service_status="pending"):
        return dict(
            application_id=201,
            sitter_id=3,
            service_id=101,
            owner_id=owner,
            service_type="Pet Sitting",
            pet_type="Cat",
            service_date="2026-12-15",
            service_time="10:00",
            duration="2 Hours",
            service_status=service_status,
            application_status=status,
        )

    def record(self, aid, status):
        return dict(
            application_id=aid,
            job_service_id=101,
            sitter_id=3,
            applicant_name="Jason",
            applicant_phone="0123456789",
            applicant_gender="Male",
            experience_years=2,
            applicant_age=28,
            short_description=" Careful sitter ",
            status=status,
            service_type="Pet Sitting",
            pet_type="Cat",
            number_of_pets=2,
            service_status="ongoing",
            sitter_email=" jason@example.com ",
            sitter_avatar_filename=None,
        )

    def expected_record(self, aid, status):
        return dict(
            applicationId=aid,
            serviceId=101,
            serviceStatus="ongoing",
            sitterId=3,
            name="Jason",
            gender="Male",
            age="28",
            experience="2 years",
            avgRating=4.5,
            reviewCount=2,
            pastReviews=[],
            serviceType="Pet Sitting",
            petType="Cat",
            pets=2,
            status=status.capitalize(),
            description="Careful sitter",
            phone="0123456789" if status == "approved" else "",
            phoneLocked=status != "approved",
            email="jason@example.com",
            avatarUrl="/avatar.svg",
            reviewEligible=False,
            hasReview=False,
        )

    def test_FUT022_01_existing_applications_and_contact_privacy(self):
        statuses = [(203, "rejected"), (202, "approved"), (201, "pending")]
        self.fixture([self.record(aid, status) for aid, status in statuses])
        self.assertEqual(self.invoke("owner_applications"), "APPLICATION HTML")
        self.render.assert_called_once_with(
            "owner_applications.html",
            owner_applications_payload=[
                self.expected_record(aid, status) for aid, status in statuses
            ],
        )
        self.assertEqual(self.queries(), [(sql(RETRIEVE), (42,))])
        self.rep.assert_called_once_with(self.conn, 3)
        self.assertEqual(self.avatar.call_args_list, [call(None)] * 3)
        self.closed()

    def test_FUT022_02_no_applications(self):
        self.fixture([])
        self.assertEqual(self.invoke("owner_applications"), "APPLICATION HTML")
        self.render.assert_called_once_with(
            "owner_applications.html", owner_applications_payload=[]
        )
        self.assertEqual(self.queries(), [(sql(RETRIEVE), (42,))])
        self.rep.assert_not_called()
        self.avatar.assert_not_called()
        self.closed()

    def test_FUT022_03_other_owner_access_and_mutations(self):
        # Retrieval has no single-application route: owner scope is the SQL predicate.
        self.fixture([])
        with self.module.app.test_request_context("/owner/applications?owner_id=99"):
            self.assertEqual(self.module.owner_applications(), "APPLICATION HTML")
        self.assertEqual(self.queries(), [(sql(RETRIEVE), (42,))])
        self.render.assert_called_once_with(
            "owner_applications.html", owner_applications_payload=[]
        )
        self.closed()
        for action, query in [("approve", APPROVE_SELECT), ("reject", REJECT_SELECT)]:
            with self.subTest(action=action):
                self.reset_mocks()
                row = self.application(owner=99)
                self.fixture(*([None, row] if action == "approve" else [row]))
                self.redirect(self.invoke("owner_application_" + action, 201))
                expected = ([("BEGIN IMMEDIATE",)] if action == "approve" else []) + [
                    (sql(query), (201,))
                ]
                self.assertEqual(self.queries(), expected)
                self.flash.assert_called_once_with("Application not found.", "danger")
                self.conflict.assert_not_called()
                self.notify.assert_not_called()
                self.closed()

    def test_FUT023_01_approve_pending(self):
        row = self.application()
        self.fixture(None, row, [{"sitter_id": 4}], None, None, None)
        self.redirect(self.invoke("owner_application_approve", 201))
        self.assertEqual(
            self.queries(),
            [
                ("BEGIN IMMEDIATE",),
                (sql(APPROVE_SELECT), (201,)),
                (
                    "SELECT sitter_id FROM applications WHERE service_id = ? AND application_id != ? AND lower(status) = 'pending'",
                    (101, 201),
                ),
                (
                    "UPDATE applications SET status = 'rejected' WHERE service_id = ? AND application_id != ?",
                    (101, 201),
                ),
                (
                    "UPDATE applications SET status = 'approved' WHERE application_id = ?",
                    (201,),
                ),
                (
                    "UPDATE services SET approved_sitter_id = ?, status = 'ongoing' WHERE service_id = ? AND owner_id = ?",
                    (3, 101, 42),
                ),
            ],
        )
        self.conflict.assert_called_once_with(self.conn, 3, row, 101)
        self.flash.assert_called_once_with(
            "Application approved. The sitter is assigned to this service.", "success"
        )
        self.assertEqual(
            self.notify.call_args_list,
            [
                call(
                    3,
                    "You're booked! The pet parent chose you for their Pet Sitting (Cat) request. Check Applications for date, time, and any notes they left.",
                    "success",
                ),
                call(
                    4,
                    "Your application for the Pet Sitting (Cat) was not selected.",
                    "info",
                ),
            ],
        )
        self.closed(commit=True)

    def assert_rejection(self):
        self.redirect(self.invoke("owner_application_reject", 201))
        self.assertEqual(
            self.queries(),
            [
                (sql(REJECT_SELECT), (201,)),
                (
                    "UPDATE applications SET status = 'rejected' WHERE application_id = ?",
                    (201,),
                ),
            ],
        )
        self.flash.assert_called_once_with("Application rejected.", "info")
        self.notify.assert_called_once_with(
            3, "Your application for the Pet Sitting (Cat) was not selected.", "info"
        )
        self.closed(commit=True)

    def test_FUT023_02_reject_pending(self):
        self.fixture(self.application(), None)
        self.assert_rejection()

    def test_FUT023_03_processed_application_rules(self):
        for status in ("approved", "rejected"):
            with self.subTest(action="approve", status=status):
                self.reset_mocks()
                self.fixture(None, self.application(status=status))
                self.redirect(self.invoke("owner_application_approve", 201))
                self.assertEqual(
                    self.queries(),
                    [("BEGIN IMMEDIATE",), (sql(APPROVE_SELECT), (201,))],
                )
                self.flash.assert_called_once_with(
                    "This application is no longer available for approval.", "warning"
                )
                self.conflict.assert_not_called()
                self.notify.assert_not_called()
                self.closed()
            with self.subTest(action="reject", status=status):
                self.reset_mocks()
                # Current rejection handler never selects/checks status; document behavior.
                self.fixture(self.application(status=status), None)
                self.assert_rejection()

    def test_FUT024_01_complete_service(self):
        for affected in (1, 0):
            with self.subTest(affected_rows=affected):
                self.reset_mocks()
                cursors = self.fixture(
                    {"approved_sitter_id": 3, "service_type": "Pet Sitting"}, None
                )
                cursors[1].rowcount = affected
                self.redirect(self.invoke("owner_service_complete", 101), service=True)
                self.assertEqual(
                    self.queries(),
                    [(COMPLETE_SELECT, (101, 42)), (COMPLETE_UPDATE, (101, 42))],
                )
                if affected:
                    self.flash.assert_called_once_with(
                        "Service marked as completed. Rate your sitter on this Applications page.",
                        "success",
                    )
                    self.notify.assert_called_once_with(
                        3,
                        "The pet parent has marked your Pet Sitting visit as finished in Paw Hub. Thanks again for taking great care of their pet.",
                        "success",
                    )
                else:
                    self.flash.assert_called_once_with(
                        "Could not mark that service complete. It may already be finished or not assigned yet.",
                        "danger",
                    )
                    self.notify.assert_not_called()
                self.closed(commit=True)

    def test_FUT024_02_submit_review(self):
        self.fixture(
            {
                "service_id": 101,
                "owner_id": 42,
                "status": "completed",
                "approved_sitter_id": 3,
            },
            None,
            None,
        )
        self.redirect(
            self.invoke(
                "owner_service_review",
                101,
                {"rating": "5", "review_comment": " Excellent care! "},
            ),
            service=True,
        )
        self.assertEqual(
            self.queries(),
            [
                (REVIEW_SELECT, (101,)),
                (REVIEW_DUP, (101,)),
                (REVIEW_INSERT, (101, 42, 3, 5, "Excellent care!")),
            ],
        )
        self.flash.assert_called_once_with("Thanks — your review was saved.", "success")
        self.notify.assert_called_once_with(
            3,
            "The pet parent just left you a 5-star review. Open your applications to see what they said.",
            "success",
        )
        self.closed(commit=True)

    def test_FUT024_03_invalid_review(self):
        for form, message in [
            ({"rating": "abc"}, "Please choose a rating from 1 to 5."),
            ({"rating": "0"}, "Rating must be between 1 and 5."),
            ({"rating": "6"}, "Rating must be between 1 and 5."),
            (
                {"rating": "5", "review_comment": "x" * 2001},
                "Review comment is too long (max 2000 characters).",
            ),
        ]:
            with self.subTest(form_kind=message, rating=form["rating"]):
                self.reset_mocks()
                self.redirect(
                    self.invoke("owner_service_review", 101, form), service=True
                )
                self.flash.assert_called_once_with(message, "danger")
                self.db.assert_not_called()
                self.conn.execute.assert_not_called()
                self.notify.assert_not_called()
        base = dict(
            service_id=101, owner_id=42, status="completed", approved_sitter_id=3
        )
        for row, duplicate, message, category in [
            (dict(base, owner_id=99), None, "Service not found.", "danger"),
            (
                dict(base, status="ongoing"),
                None,
                "You can only review sitters after the service is completed.",
                "danger",
            ),
            (
                dict(base, approved_sitter_id=None),
                None,
                "This service has no assigned sitter to review.",
                "danger",
            ),
            (
                base,
                {"1": 1},
                "You already submitted a review for this service.",
                "info",
            ),
        ]:
            with self.subTest(reason=message):
                self.reset_mocks()
                self.fixture(row, duplicate)
                self.redirect(
                    self.invoke("owner_service_review", 101, {"rating": "5"}),
                    service=True,
                )
                expected = [(REVIEW_SELECT, (101,))] + (
                    [(REVIEW_DUP, (101,))] if duplicate else []
                )
                self.assertEqual(self.queries(), expected)
                self.flash.assert_called_once_with(message, category)
                self.notify.assert_not_called()
                self.closed()


if __name__ == "__main__":
    unittest.main(verbosity=2)
