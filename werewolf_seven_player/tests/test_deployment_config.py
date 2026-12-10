import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


PROJECT_DIR = Path(__file__).resolve().parents[1]
CONFIG_PROBE = (
    'import app, json; '
    'print(json.dumps({'
    '"app_env": app.app.config["APP_ENV"], '
    '"debug": app.app.config["DEBUG"], '
    '"secret_key": app.app.config["SECRET_KEY"], '
    '"cors": app.socketio.server.eio.cors_allowed_origins'
    '}))'
)


class DeploymentConfigTests(unittest.TestCase):
    def run_config_probe(self, overrides):
        env = os.environ.copy()
        for key in (
            'APP_ENV',
            'FLASK_DEBUG',
            'SECRET_KEY',
            'CORS_ALLOWED_ORIGINS'
        ):
            env.pop(key, None)
        env.update(overrides)
        return subprocess.run(
            [sys.executable, '-c', CONFIG_PROBE],
            cwd=PROJECT_DIR,
            env=env,
            capture_output=True,
            text=True,
            check=False
        )

    def test_development_defaults_to_debug_with_generated_secret_and_same_origin(self):
        result = self.run_config_probe({})

        self.assertEqual(result.returncode, 0, result.stderr)
        config = json.loads(result.stdout)
        self.assertEqual(config['app_env'], 'development')
        self.assertTrue(config['debug'])
        self.assertTrue(config['secret_key'])
        self.assertIsNone(config['cors'])

    def test_production_requires_secret_key(self):
        result = self.run_config_probe({'APP_ENV': 'production'})

        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            'SECRET_KEY must be configured in production.',
            result.stderr
        )

    def test_production_disables_debug_and_uses_configured_cors_origins(self):
        result = self.run_config_probe({
            'APP_ENV': ' production ',
            'FLASK_DEBUG': 'true',
            'SECRET_KEY': 'deployment-test-key',
            'CORS_ALLOWED_ORIGINS': 'https://game.example, https://play.example'
        })

        self.assertEqual(result.returncode, 0, result.stderr)
        config = json.loads(result.stdout)
        self.assertEqual(config['app_env'], 'production')
        self.assertFalse(config['debug'])
        self.assertEqual(config['secret_key'], 'deployment-test-key')
        self.assertEqual(config['cors'], [
            'https://game.example',
            'https://play.example'
        ])


if __name__ == '__main__':
    unittest.main()
