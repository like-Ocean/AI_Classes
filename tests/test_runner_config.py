from unittest.mock import patch

import pytest

from core.config import Settings, settings


@pytest.mark.parametrize('docker, configured, expected', [
    (True, '', 'http://runner-relay:18102'),
    (True, None, 'http://runner-relay:18102'),
    (True, 'http://custom:9000', 'http://custom:9000'),
    (False, '', None),
    (False, 'http://localhost:18102', 'http://localhost:18102'),
])
def test_runner_address(docker, configured, expected):
    with patch('core.config.Path') as path:
        path.return_value.exists.return_value = docker
        values = settings.model_dump()
        values["CODE_RUNNER_URL"] = configured
        config = Settings(_env_file=None, **values)
    assert config.CODE_RUNNER_URL == expected
