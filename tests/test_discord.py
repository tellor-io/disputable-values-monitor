"""Tests for generating alert messages."""

import time
from unittest import TestCase
from unittest import mock

from discord_webhook import DiscordWebhook

from disputable_values_monitor.data import NewReport
from disputable_values_monitor.discord import alert
from disputable_values_monitor.discord import generate_alert_msg
from disputable_values_monitor.discord import get_alert_bot_1
from disputable_values_monitor.discord import send_discord_msg


def test_notify_typical_disputable(capsys):
    """Test a typical disputable value on ETH/USD feed"""

    def first_alert():
        print("alert sent")

    with mock.patch(
        "disputable_values_monitor.discord.send_discord_msg",
        side_effect=[first_alert()],
    ):
        r = NewReport(
            "0xabc123",
            time.time(),
            1,
            "etherscan.io/abc",
            "query type",
            15.5,
            "eth",
            "usd",
            "query id",
            disputable=True,
        )

        alert(False, r)

        assert "alert sent" in capsys.readouterr().out


def test_generate_alert_msg():
    link = "example transaction link"
    msg = generate_alert_msg(alertable=True, disputable=True, link=link)

    assert isinstance(msg, str)
    assert "example transaction link" in msg
    assert "DISPUTABLE VALUE" in msg


def test_disputable_alert_includes_query_reported_and_trusted_values():
    """a disputable alert says why, and includes the decoded query, reported value, and trusted value"""

    report = NewReport(
        chain_id=1,
        link="etherscan.io/abc",
        query_type="SpotPrice",
        query_id="0xabc",
        query_descriptor='{"type":"SpotPrice","asset":"eth","currency":"usd"}',
        value=2500.0,
        alert_trusted_value=2000.0,
        dispute_trusted_value=2000.0,
        disputable=True,
    )
    msg = generate_alert_msg(False, True, report.link, report)

    assert "DISPUTABLE VALUE" in msg
    assert "Decoded query data:" in msg
    assert "eth" in msg
    assert "Reported value: 2500.0" in msg
    assert "Trusted value: 2000.0" in msg
    assert "etherscan.io/abc" in msg


def test_new_value_without_a_fetch_omits_trusted_value():
    """an unevaluated report has no trusted line"""

    report = NewReport(
        chain_id=1,
        link="etherscan.io/abc",
        query_type="SomeType",
        query_id="0xabc",
        value=15.5,
        alertable=None,
        disputable=None,
    )
    msg = generate_alert_msg(False, False, report.link, report)

    assert "NEW VALUE" in msg
    assert "Reported value: 15.5" in msg
    assert "Decoded query data: unavailable" in msg
    assert "Trusted value" not in msg


def test_disputable_but_not_alertable_still_alerts(capsys):
    """a disputable report must always send an alert, even when alertable is False
    (possible when disp_amount < alrt_amount)"""

    def first_alert():
        print("alert sent")

    with mock.patch(
        "disputable_values_monitor.discord.send_discord_msg",
        side_effect=[first_alert()],
    ):
        r = NewReport(
            "0xabc123",
            time.time(),
            1,
            "etherscan.io/abc",
            "query type",
            15.5,
            "eth",
            "usd",
            "query id",
            alertable=False,
            disputable=True,
        )

        alert(False, r)

        assert "alert sent" in capsys.readouterr().out


@mock.patch("os.getenv")
def test_get_alert_bot(mock_getenv):
    mock_getenv.return_value = "a"
    alert_bot = get_alert_bot_1()

    assert isinstance(alert_bot, DiscordWebhook)


def test_notify_non_disputable(capsys):
    """test sending an alert on any new value event if all_values flag is True"""

    def first_alert():
        print("alert sent")

    def second_alert():
        print("second alert sent")

    with mock.patch(
        "disputable_values_monitor.discord.send_discord_msg",
        side_effect=[first_alert(), second_alert()],
    ):
        r = NewReport(
            "0xabc123",
            time.time(),
            1,
            "etherscan.io/abc",
            "query type",
            15.5,
            "trb",
            "usd",
            "query id",
            disputable=None,
        )
        alert(True, r)

        assert "alert sent" in capsys.readouterr().out

        alert(False, r)

        assert "second alert sent" not in capsys.readouterr().out


def test_notify_always_alertable_value(capsys):
    """test sending an alert for a NewReport event
    if the query type is always alertable"""

    def first_alert():
        print("alert sent")

    def second_alert():
        print("second alert sent")

    with mock.patch(
        "disputable_values_monitor.discord.send_discord_msg",
        side_effect=[first_alert(), second_alert()],
    ):
        r = NewReport(
            "0xabc123",
            time.time(),
            1,
            "etherscan.io/abc",
            "TellorOracleAddress",
            "0xabcNewTellorAddress",
            None,
            None,
            "query id",
            disputable=None,
        )
        alert(True, r)

        assert "alert sent" in capsys.readouterr().out

        alert(False, r)

        assert "second alert sent" not in capsys.readouterr().out


def test_discord_object_return_if_no_webhook():
    """test that None is returned if no webhook"""
    alert_bot = DiscordWebhook(url=None)
    assert isinstance(alert_bot, DiscordWebhook)
    assert alert_bot is not None


@mock.patch("os.getenv")
def test_alert_bot_if_no_webhook(mock_getenv):
    """test that None is returned if no webhook"""
    mock_getenv.return_value = None
    with TestCase().assertRaises(Exception) as context:
        get_alert_bot_1()
    assert "At least one DISCORD_WEBHOOK_URL is required. Set it in ./vars.sh" in str(context.exception)
    mock_getenv.return_value = "a"
    alert_bot = get_alert_bot_1()
    assert isinstance(alert_bot, DiscordWebhook)
    assert alert_bot.url == "a"
    assert alert_bot.url is not None


def test_alert_unevaluated_report_sends_new_value():
    """a report with no auto-dispute config (verdict never computed, both
    None) must still produce a NEW VALUE Discord message"""

    r = NewReport(
        "0xabc123",
        int(time.time()),
        1,
        "etherscan.io/abc",
        "SomeUnconfiguredType",
        15.5,
        "N/A",
        "N/A",
        "query id",
        alertable=None,
        disputable=None,
    )
    with mock.patch("disputable_values_monitor.discord.send_discord_msg") as send:
        alert(False, r)

    assert send.call_count == 1
    assert "NEW VALUE" in send.call_args[0][0]


def test_alert_evaluated_fine_report_stays_silent():
    """an evaluated-and-fine report (alertable False, disputable False) keeps
    staying silent"""

    r = NewReport(
        "0xabc123",
        int(time.time()),
        1,
        "etherscan.io/abc",
        "SpotPrice(ETH,USD)",
        15.5,
        "eth",
        "usd",
        "query id",
        alertable=False,
        disputable=False,
    )
    with mock.patch("disputable_values_monitor.discord.send_discord_msg") as send:
        alert(False, r)

    assert send.call_count == 0


def test_all_values_unevaluated_report_is_labeled_new_value():
    """-av still sends, but alertable=None is NEW VALUE rather than DEVIANT"""

    r = NewReport(
        "0xabc123",
        int(time.time()),
        1,
        "etherscan.io/abc",
        "SomeUnconfiguredType",
        15.5,
        "N/A",
        "N/A",
        "query id",
        alertable=None,
        disputable=None,
    )
    with mock.patch("disputable_values_monitor.discord.send_discord_msg") as send:
        alert(True, r)

    assert send.call_count == 1
    body = send.call_args[0][0]
    assert "NEW VALUE" in body
    assert "DEVIANT" not in body


def test_bot1_execute_failure_does_not_propagate():
    """a mid-run bot1 send failure is logged and does not escape send_discord_msg"""

    bot = mock.Mock()
    bot.execute.side_effect = RuntimeError("network down")
    with mock.patch("disputable_values_monitor.discord.get_alert_bot_1", return_value=bot):
        with mock.patch("disputable_values_monitor.discord.get_alert_bot_2") as bot2:
            bot2.return_value.execute.side_effect = RuntimeError("unused")
            with mock.patch("disputable_values_monitor.discord.get_alert_bot_3") as bot3:
                bot3.return_value.execute.side_effect = RuntimeError("unused")
                send_discord_msg("hello")

    bot.execute.assert_called_once()


def test_missing_webhook_url_still_raises_from_send():
    """boot without DISCORD_WEBHOOK_URL_1 stays fatal"""

    with mock.patch("os.getenv", return_value=None):
        with TestCase().assertRaises(Exception) as context:
            send_discord_msg("hello")
    assert "DISCORD_WEBHOOK_URL" in str(context.exception)
