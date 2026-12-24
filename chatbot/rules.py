"""Static help. Each role's links resolve only within its own menu."""

from typing import NamedTuple


class Topic(NamedTuple):
    title: str
    text: str
    links: tuple


WELCOME = "Hi! I'm Paw Hub Assistant 👋\n" "How can I help you today?"


OWNER = {
    "menu": Topic(
        "Main menu",
        WELCOME,
        ("owner_post", "owner_manage", "owner_choose", "owner_finish"),
    ),
    "owner_post": Topic(
        "Create a service",
        "1. Click **Services** in the sidebar, then **Create service**.\n"
        "2. Choose **Pet Type** and **Service Type**. Enter **Number of Pets** (at least 1).\n"
        "3. Set a future **Service Date** and **Service Time** in Kuala Lumpur time. Choose **Duration**.\n"
        "4. Select **Location** and enter **Salary (RM)** of at least 1.\n"
        "5. For **Pet Taxi**, enter **Pickup Address** and **Destination Address**.\n"
        "6. Add any care notes in **Description** and click **Submit**.",
        ("owner_fields", "owner_manage", "owner_choose"),
    ),
    "owner_fields": Topic(
        "Location and address help",
        "• Under **Location**, choose Petaling Jaya, Bukit Bintang, Bukit Jalil, Puchong or Cheras. "
        "The form shows **Other**, but Paw Hub cannot save it.\n"
        "• **Pet Taxi** requires both addresses, up to 255 characters each.\n"
        "• For other services, **Full Address** is optional.",
        ("owner_post", "owner_manage"),
    ),
    "owner_manage": Topic(
        "Manage my services",
        "1. Click **Services** in the sidebar.\n"
        "2. Under **Category**, choose a list.\n"
        "• **Latest post** shows requests waiting for a sitter until their start time.\n"
        "• **Upcoming** shows assigned bookings.\n"
        "• **Completed** shows past bookings. Click **View details** to expand one.",
        ("owner_edit", "owner_choose", "owner_upcoming"),
    ),
    "owner_edit": Topic(
        "Edit or delete a listing",
        "1. Click **Services**, then **Latest post**.\n"
        "2. Find the listing by its service type and date.\n"
        "• To change only the description, click **Edit**, update the text and confirm.\n"
        "• To remove the listing, click **Delete** and confirm **Delete this listing?**",
        ("owner_post", "owner_choose"),
    ),
    "owner_choose": Topic(
        "Review applications",
        "1. Click **Applications** in the sidebar. Under **Show**, click **Pending**.\n"
        "2. Find your service and compare **Experience** and **Sitter reputation**. Check **Recent feedback** if available.\n"
        "3. Click **Approve** to select a sitter or **Reject** to decline one application. Confirm your choice.\n"
        "• Approval rejects the other pending applications for that service.\n"
        "• If the sitter has a conflicting booking, choose another applicant.",
        ("owner_upcoming", "owner_manage"),
    ),
    "owner_upcoming": Topic(
        "Check upcoming services",
        "1. Click **Services**, then **Upcoming** under **Category**.\n"
        "2. Check the booking date, time and duration.\n"
        "3. To find the selected sitter, click **Applications**, then **Approved** under **Show**.",
        ("owner_finish", "owner_choose"),
    ),
    "owner_finish": Topic(
        "Complete or review a service",
        "1. Once care is finished, click **Applications** in the sidebar.\n"
        "2. Under **Show**, click **Approved** and find the booking.\n"
        "3. Click **Mark as complete** and confirm.\n"
        "• If the job is already complete, look for **Rate & review** or **Your review**.",
        ("owner_review", "owner_upcoming"),
    ),
    "owner_review": Topic(
        "Rate and review a sitter",
        "1. Click **Applications**, then **Approved** under **Show**.\n"
        "2. Find the completed booking and click **Rate & review**.\n"
        "3. Select 1 to 5 stars under **Your rating**. Add an optional **Comment** (up to 2,000 characters).\n"
        "4. Click **Save review**.\n"
        "• You can review each service once. **Your review** shows the saved rating.",
        ("owner_finish", "owner_manage"),
    ),
}

SITTER = {
    "menu": Topic(
        "Main menu",
        WELCOME,
        ("find_jobs", "apply_steps", "after_apply", "upcoming"),
    ),
    "find_jobs": Topic(
        "Find a job",
        "1. Click **Services** in the sidebar. Under **Category**, click **Latest post**.\n"
        "2. Narrow the list using **Pet type**, **Types of services** and **Location**.\n"
        "3. Check the date, time, duration and salary before clicking **Apply**.",
        ("apply_steps", "no_jobs", "problems"),
    ),
    "no_jobs": Topic(
        "No matching jobs",
        "1. Click **Services**, then **Latest post**.\n"
        "2. Select **All pet types**, **All types** and **All locations**.\n"
        "3. If the list is still empty, check again later. Assigned jobs, past listings and jobs that rejected your application are hidden here.",
        ("find_jobs", "after_apply"),
    ),
    "apply_steps": Topic(
        "Apply for a job",
        "1. Click **Services**, then **Latest post**. Click **Apply** on the job.\n"
        "2. In **Apply for this job**, check **Name**, **Years of experience**, **Gender** and **Phone number**. Enter **Age**.\n"
        "3. Add a **Short description** if you like (up to 100 words).\n"
        "4. Click **Submit application**.",
        ("after_apply", "requirements", "problems"),
    ),
    "requirements": Topic(
        "Application requirements",
        "• Choose an open job that has not started. You can apply only once per job.\n"
        "• Enter your name and phone number. Choose **Gender** and **Years of experience** (0–10). Enter **Age** (1–120).\n"
        "• Choose a time that does not overlap a confirmed job or pending application.",
        ("apply_steps", "conflict"),
    ),
    "problems": Topic(
        "Why can’t I apply?",
        "• **Applied** means you already sent an application.\n"
        "• **Unavailable** means there is a scheduling issue. Read the reason below the button.\n"
        "• If **Submit application** fails, check the required fields and the 100-word description limit.",
        ("after_apply", "conflict", "requirements"),
    ),
    "conflict": Topic(
        "Check time conflicts",
        "1. Check assigned jobs in **Services** under **Upcoming**.\n"
        "2. Click **Applications**, then **Pending** under **Status**.\n"
        "3. Compare dates, start times and durations before choosing another job.\n"
        "• Approved or ongoing jobs and pending applications block overlapping times. Rejected applications and completed jobs do not.\n"
        "• One job can start when another ends. Paw Hub rechecks confirmed bookings at approval.",
        ("find_jobs", "after_apply"),
    ),
    "after_apply": Topic(
        "Check application status",
        "1. Click **Applications** in the sidebar.\n"
        "2. Under **Status**, click a link to jump to that group.\n"
        "• **Pending** — the owner has not decided yet.\n"
        "• **Approved** — the owner selected you. Check the card for contact details.\n"
        "• **Rejected** — you were not selected. You cannot reapply for that job.",
        ("upcoming", "find_jobs", "conflict"),
    ),
    "upcoming": Topic(
        "Check upcoming jobs",
        "1. Click **Services**, then **Upcoming** under **Category**.\n"
        "2. Check the schedule and care details. Assigned jobs show **Ongoing** until the owner marks them complete.\n"
        "3. After that, click **Completed**, then **View details** on the job.",
        ("after_apply", "conflict", "find_jobs"),
    ),
}

ADMIN = {
    "menu": Topic("Main menu", "Which records do you need?", ("users", "applications")),
    "users": Topic(
        "Find a user",
        "1. Click **Users** in the sidebar.\n2. Search by name, email or phone.",
        ("applications",),
    ),
    "applications": Topic(
        "Find an application",
        "1. Click **Applications** in the sidebar.\n"
        "2. Filter by **Status** or **Service**, then click **View** on the matching row.",
        ("users",),
    ),
}

TOPICS = {"owner": OWNER, "sitter": SITTER, "admin": ADMIN}


def reply_to(option, role):
    """Resolve a button inside the authenticated role's tree."""
    topics = TOPICS[role]
    if not isinstance(option, str) or option not in topics:
        option = "menu"
    topic = topics[option]
    return {
        "node": option,
        "title": topic.title,
        "reply": topic.text,
        "options": [{"value": key, "label": topics[key].title} for key in topic.links],
    }
