"""Shared pytest fixtures for BeyondTour."""
from typing import ClassVar

import pytest

from app import create_app
from app.extensions import db as _db
from config import Config


class TestConfig(Config):
    TESTING = True
    AUTO_SYNC_SCHEMA = True
    WTF_CSRF_ENABLED = False
    SQLALCHEMY_DATABASE_URI = 'sqlite:///:memory:'
    SQLALCHEMY_ENGINE_OPTIONS: ClassVar[dict] = {}
    RATELIMIT_STORAGE_URI = 'memory://'
    REDIS_URL = ''
    HEALTH_REQUIRE_REDIS = False
    LOG_JSON = True
    LOG_LEVEL = 'INFO'
    STUB_AI = True
    STUB_MAPS = True
    STUB_WEATHER = True


@pytest.fixture()
def app():
    application = create_app(TestConfig)
    with application.app_context():
        _db.create_all()
        yield application
        _db.session.remove()
        _db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()
