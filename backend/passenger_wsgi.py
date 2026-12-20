"""
Entry point for cPanel / LiteSpeed "Setup Python App" (Passenger).

Point the Python App's *Application startup file* at this file and its
*Application Entry point* at `application`. Passenger imports this module and
serves the `application` callable.
"""
import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

from config.wsgi import application  # noqa: E402  (must follow env setup)

# Load every URL (and with them every view, serializer and Excel library) now,
# while the process starts. Django otherwise does it inside the first request
# a process serves — and the host starts a fresh process whenever several
# requests arrive together, so that import was paid over and over, by people
# waiting 2–5 seconds for an answer that takes 3 milliseconds. Processes
# forked from this one inherit it ready-made. No database is touched here: a
# connection opened before a fork must not be shared.
from django.urls import get_resolver  # noqa: E402

get_resolver().url_patterns
