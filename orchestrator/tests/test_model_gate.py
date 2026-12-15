"""Program data reaches models, embeddings or Qdrant only with an explicit record permission. Offline only."""

import datetime as dt
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import yaml

from harness import engagement
from harness.dedup import Dedup
from harness.engagement import EngagementRefused, model_use_permitted, require_model_use
from harness.models import Models

TODAY = dt.date(2026, 12, 14)
CFG = SimpleNamespace(litellm_base_url="http://127.0.0.1:9", litellm_key="synthetic")


def record(**overrides):
    base = {
        "program": "example-program",
        "platform": "example-platform",
        "policy_url": "https://example.invalid/policy",
        "enrolled_on": "2026-12-01",
        "reviewed_on": "2026-12-10",
        "expires_on": "2027-01-10",
        "reviewed_by": "reviewer",
        "automation_permitted": True,
        "test_accounts_owned": True,
        "max_rps": 2,
        "scope": ["api.example.invalid:443"],
        "out_of_scope": ["admin.example.invalid:443"],
        "data_handling": "own test accounts only; delete artifacts after triage",
        "disclosure_channel": "platform report form",
    }
    base.update(overrides)
    return {key: value for key, value in base.items() if value is not None}


class ModelUseGateTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "engagement.yaml"

    def _permitted(self, text_or_record, program="example-program"):
        if isinstance(text_or_record, str):
            self.path.write_text(text_or_record)
        else:
            self.path.write_text(yaml.safe_dump(text_or_record))
        return model_use_permitted(program, environ={engagement.ENV_VAR: str(self.path)}, today=TODAY)

    def test_lab_is_permitted_without_a_record(self):
        self.assertTrue(model_use_permitted("lab", environ={}))

    def test_non_lab_without_a_record_is_refused(self):
        self.assertFalse(model_use_permitted("example-program", environ={}))

    def test_record_without_the_permission_is_refused(self):
        self.assertFalse(self._permitted(record()))

    def test_permission_set_to_true_is_accepted(self):
        self.assertTrue(self._permitted(record(model_data_permitted=True)))

    def test_permission_must_be_the_literal_true(self):
        for text in ("model_data_permitted: false", "model_data_permitted: yes", "model_data_permitted: 'true'"):
            with self.subTest(text=text):
                body = yaml.safe_dump(record())
                self.assertFalse(self._permitted(body + text + "\n"))

    def test_permission_for_another_program_is_refused(self):
        self.assertFalse(self._permitted(record(model_data_permitted=True), program="other-program"))

    def test_expired_record_is_refused(self):
        self.assertFalse(self._permitted(record(model_data_permitted=True, expires_on="2026-12-01")))

    def test_require_names_no_program_or_record_content(self):
        with self.assertRaises(EngagementRefused) as refused:
            require_model_use("example-program", environ={})
        self.assertNotIn("example-program", str(refused.exception))
        self.assertIn("model_data_permitted: true", str(refused.exception))

    def test_models_client_is_not_built_for_a_non_lab_program_without_permission(self):
        with (patch.dict(os.environ, {}, clear=True),
              patch("harness.models.httpx.Client") as make_client):
            with self.assertRaises(EngagementRefused):
                Models(CFG, "run-1", "example-program")
        make_client.assert_not_called()

    def test_models_client_is_built_for_lab(self):
        with patch.dict(os.environ, {}, clear=True):
            models = Models(CFG, "run-1", "lab")
        models.close()

    def test_dedup_with_qdrant_is_refused_without_permission(self):
        with (patch.dict(os.environ, {}, clear=True),
              patch("harness.dedup.httpx.get") as get):
            with self.assertRaises(EngagementRefused):
                Dedup(0.9, "https://qdrant.invalid", program="example-program")
        get.assert_not_called()

    def test_dedup_in_memory_needs_no_vector_store_permission(self):
        with patch.dict(os.environ, {}, clear=True):
            Dedup(0.9, program="example-program")
