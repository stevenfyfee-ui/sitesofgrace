"""sitesofgrace/wsgi.py serves Django through PlanGate.

Django's test Client calls the handler directly and never imports wsgi.py,
so this checks the real entry point gunicorn loads.
"""
import importlib
import os
from unittest import mock

from django.core.handlers.wsgi import WSGIHandler
from django.test import SimpleTestCase

from core.plan_gate import PlanGate


class WsgiEntryPointTests(SimpleTestCase):
    def test_application_is_plan_gate_around_django(self):
        with mock.patch.dict(os.environ, {"PLAN_GATE": "on"}):
            import sitesofgrace.wsgi as wsgi
            wsgi = importlib.reload(wsgi)
        self.assertIsInstance(wsgi.application, PlanGate)
        self.assertIsInstance(wsgi.application.app, WSGIHandler)
        self.assertTrue(wsgi.application.enabled)
