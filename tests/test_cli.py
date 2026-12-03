"""Startup and reload behavior for disputer-config.yaml."""

import logging
from unittest import mock

import pytest

from disputable_values_monitor import cli


class _Cfg:
    def __init__(self, feeds, error=None):
        self.monitored_feeds = feeds
        self.config_error = error


def _must_not_select_account(*args, **kwargs):
    raise AssertionError("started")


async def test_duplicate_query_id_refuses_to_start(caplog, monkeypatch):
    monkeypatch.setattr(cli, "TelliotConfig", lambda: mock.Mock())
    monkeypatch.setattr(
        cli,
        "AutoDisputerConfig",
        lambda **kwargs: _Cfg([object()], error="Duplicate query id 0xabc"),
    )
    monkeypatch.setattr(cli, "select_account", _must_not_select_account)

    caplog.set_level(logging.ERROR)
    await cli.start(
        all_values=False,
        wait=1,
        account_name="",
        is_disputing=False,
        confidence_threshold=0.1,
        initial_block_offset=0,
        skip_confirmations=True,
        password=None,
    )

    assert "Duplicate query id" in caplog.text


async def test_empty_reload_logs_once_per_streak(caplog, monkeypatch):
    calls = {"n": 0}

    def factory(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return _Cfg([object()])
        if calls["n"] >= 4:
            raise RuntimeError("stop the loop")
        return _Cfg(None)

    monkeypatch.setattr(cli, "TelliotConfig", lambda: mock.Mock())
    monkeypatch.setattr(cli, "AutoDisputerConfig", factory)
    monkeypatch.setattr(cli, "format_startup_config", lambda *args, **kwargs: "ok")
    monkeypatch.setattr(cli, "started_alert", lambda *args, **kwargs: None)
    monkeypatch.setattr(cli, "select_account", lambda *args, **kwargs: None)
    monkeypatch.setattr(cli, "sleep", lambda seconds: None)

    caplog.set_level(logging.ERROR)
    with pytest.raises(RuntimeError, match="stop the loop"):
        await cli.start(
            all_values=False,
            wait=1,
            account_name="",
            is_disputing=False,
            confidence_threshold=0.1,
            initial_block_offset=0,
            skip_confirmations=True,
            password=None,
        )

    assert caplog.text.count("retrying next poll") == 1
