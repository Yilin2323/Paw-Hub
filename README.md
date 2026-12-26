# 🐾 Paw Hub — Pet Care Service Platform

## 📌 Overview

**Paw Hub** is a web-based platform that connects **pet owners** with **pet sitters**. It allows pet owners to create pet care service requests and enables pet sitters to apply for available services through a structured and user-friendly system.

The **Paw Hub Assistant** answers questions about the platform and everyday pet care.

---

## 🎯 Objectives

- Provide a centralized platform for pet care service management
- Simplify the process of matching pet owners with pet sitters
- Help users manage service requests and applications efficiently
- Enhance user experience with AI assistance

---

## 👥 User Roles

### 🐶 Pet Owner

- Create and manage pet care service posts
- View sitter applications
- Accept or reject applicants
- Mark services as completed
- Leave reviews and ratings

### 🐱 Pet Sitter

- Browse available pet care services
- Apply for services
- Track application status
- View accepted or joined services

---

## ⚙️ Features

- 🔐 User registration and login
- 📋 Pet care service posting and management
- 📥 Service application system
- Booking-time conflict checks with popup warnings (no separate Schedule page)
- Today's Bookings on owner and sitter dashboards, including confirmed overnight and multi-day bookings, in Malaysia time
- ✅ Applicant approval and rejection
- ⭐ Review and rating system
- 📊 Dashboard for both roles
- 👤 User profile management
- LangGraph assistant with free-text questions

---

## Booking-time rules

Sitters cannot apply for a service that overlaps a confirmed assignment (a service
assigned to them with `approved` or `ongoing` status) or a pending application for
another pending service. Rejected applications and completed services do not block
new applications. Conflicting listings show a disabled button with the reason.
An owner approving an
application rechecks confirmed assignments, so a sitter who became unavailable
while waiting cannot be double-booked. A rejected action shows a popup warning
without changing the application or assignment.

Intervals overlap when each starts before the other ends. A job ending at 16:00
and another beginning at 16:00 are allowed; travel time is not included. Checks
use the full date and duration, including overnight and multi-day services.
Booking details remain available in Services and Applications.

## Paw Hub Assistant

Install with Python 3.10+ and `python -m pip install -r requirements.txt`.
The Mac launcher prefers the project's `.venv` if present.
Set these variables once each in the server's untracked `.env` and restart Flask.

```dotenv
OPENAI_API_MODEL=gpt-4o-mini
OPENAI_API_KEY=your-key-here
OPENAI_API_URL=https://api.openai.com/v1
```

The browser sends only the current question. Flask derives the LangGraph thread
from the signed-in role and account ID. LangGraph's SqliteSaver reopens the
thread in `chatbot.sqlite` for each request. Refreshing clears the visible
transcript, but the assistant remembers the account's context across refreshes,
sign-ins and server restarts. The model receives the system guide and role,
up to three completed exchanges, and the new question. Failed turns are excluded.

SQLite retains older checkpoints, including user messages, beyond the three
exchanges sent to the model. Keep this file and its sidecars private. There is
no automatic expiry. The model has no direct access to the Paw Hub database.
Edit [the assistant guide](chatbot/SKILL.md)
to adjust scope and platform knowledge, then restart. API usage may incur charges.

Run offline tests with `python -m unittest discover -s tests -v` and Node installed.

---

## 🖥️ Tech Stack

### Frontend

- HTML5
- CSS3
- JavaScript

### Backend

- Python (Flask)

### Database

- SQLite

---

## 🚀 System Flow

1. User registers an account and selects a role
2. Pet Owner creates a pet care service post
3. Pet Sitter browses available services
4. Pet Sitter applies for a service
5. Pet Owner reviews applications and selects a sitter
6. The service is completed
7. Pet Owner submits a review and rating
8. Use the Paw Hub Assistant for help

---
