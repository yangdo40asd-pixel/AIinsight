"""Launch behavior: environment precedence, useful errors and occupied ports."""
import socket
import os
import unittest
from unittest.mock import patch

from backend.config import (PROJECT_ROOT, database_settings, dart_api_key,
                            groq_settings, load_project_environment, runtime_settings)
from backend.services.server_startup import ensure_port_available


class RuntimeSettingsTests(unittest.TestCase):
    def test_optional_database_does_not_parse_unused_port(self):
        with patch.dict(os.environ, {"DB_HOST": "", "DB_PORT": "unused"}):
            self.assertFalse(database_settings().host)

    def test_secrets_do_not_appear_in_settings_representation(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": "private-key-value",
                                    "DB_PASSWORD": "private-password-value", "DB_HOST": ""}):
            self.assertNotIn("private-key-value", repr(groq_settings()))
            self.assertNotIn("private-password-value", repr(database_settings()))

    def test_optional_dart_alias_precedence_is_preserved(self):
        with patch.dict(os.environ, {"DART_API_KEY": "", "OPENDART_API_KEY": "alias",
                                    "OPEN_DART_API_KEY": "last-alias"}):
            self.assertEqual(dart_api_key(), "alias")

    def test_default_settings_preserve_existing_launch(self):
        settings = runtime_settings({})
        self.assertEqual((settings.host, settings.port, settings.show_browser),
                         ("0.0.0.0", 8080, True))

    def test_nicegui_port_takes_priority_over_port(self):
        self.assertEqual(runtime_settings({"PORT": "8081", "NICEGUI_PORT": "8082"}).port, 8082)

    def test_generic_port_and_headless_launch(self):
        settings = runtime_settings({"PORT": "8081", "NICEGUI_SHOW": "false"})
        self.assertEqual(settings.port, 8081)
        self.assertFalse(settings.show_browser)

    def test_invalid_port_is_rejected_before_startup(self):
        for value in ("", "0", "65536", "-1", "abc"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                runtime_settings({"NICEGUI_PORT": value})

    def test_invalid_browser_flag_does_not_silently_change_behavior(self):
        with self.assertRaises(ValueError):
            runtime_settings({"NICEGUI_SHOW": "maybe"})

    def test_environment_file_uses_project_root_without_overriding_process(self):
        with patch("dotenv.load_dotenv") as load:
            load_project_environment()
        load.assert_called_once_with(PROJECT_ROOT / ".env", override=False)

    def test_occupied_port_is_reported_without_stopping_its_owner(self):
        with socket.socket() as owner:
            owner.bind(("127.0.0.1", 0))
            owner.listen()
            port = owner.getsockname()[1]
            with self.assertRaisesRegex(RuntimeError, "NICEGUI_PORT"):
                ensure_port_available("127.0.0.1", port)
            # The original listener still accepts connections after the check.
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                connection, _ = owner.accept()
                connection.close()

    def test_available_port_probe_releases_the_socket(self):
        ensure_port_available("127.0.0.1", 0)
