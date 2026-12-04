import copy

import pytest

from fse.config import load_config


@pytest.fixture(scope="session")
def base_cfg():
    return load_config()


@pytest.fixture
def cfg(base_cfg):
    return copy.deepcopy(base_cfg)
