"""Send text messages using Discord webhooks."""

import os
from typing import Any
from typing import Optional

import click
from discord_webhook import DiscordWebhook

from disputable_values_monitor import ALWAYS_ALERT_QUERY_TYPES


def generic_alert(msg: str) -> None:
    """Send a Discord message via webhook."""
    send_discord_msg(msg)
    return


def started_alert(msg: str) -> None:
    """Send a Discord message announcing the dvm has started monitoring."""
    MONITOR_NAME = os.getenv("MONITOR_NAME")
    send_discord_msg(msg, header=f"✅ {MONITOR_NAME} DVM Started ✅\n")
    return


def get_alert_bot_1(content: str = "") -> DiscordWebhook:
    """Read the Discord webhook url from the environment."""
    DISCORD_WEBHOOK_URL_1 = os.getenv("DISCORD_WEBHOOK_URL_1")
    if DISCORD_WEBHOOK_URL_1 is None:
        raise Exception(
            "At least one DISCORD_WEBHOOK_URL is required. Set it in ./vars.sh "
            "(cp vars.example.sh vars.sh; it is loaded automatically at startup). "
            "See docs."
        )
    alert_bot_1 = DiscordWebhook(url=DISCORD_WEBHOOK_URL_1, content=content)
    return alert_bot_1


def get_alert_bot_2(content: str = "") -> DiscordWebhook:
    return DiscordWebhook(url=os.getenv("DISCORD_WEBHOOK_URL_2"), content=content)


def get_alert_bot_3(content: str = "") -> DiscordWebhook:
    return DiscordWebhook(url=os.getenv("DISCORD_WEBHOOK_URL_3"), content=content)


def dispute_alert(msg: str) -> None:
    """send an alert that the dispute was successful to the user"""
    send_discord_msg(msg)
    print(msg)
    return


def alert(all_values: bool, new_report: Any) -> None:

    if new_report.query_type in ALWAYS_ALERT_QUERY_TYPES:
        msg = generate_alert_msg(False, False, new_report.link)
        send_discord_msg(msg)

        return

    disputable = new_report.disputable is True

    # If user wants ALL NewReports
    if all_values:
        msg = generate_alert_msg(True, disputable, new_report.link)
        send_discord_msg(msg)
        return

    if disputable:
        # Always alert on a disputable report, even if alertable is False
        # (possible when disp_amount < alrt_amount).
        msg = generate_alert_msg(new_report.alertable or disputable, True, new_report.link)
    elif new_report.alertable:
        msg = generate_alert_msg(True, False, new_report.link)
    elif new_report.alertable is None:
        # verdict never computed (report with no auto-dispute config): surface it
        msg = generate_alert_msg(False, False, new_report.link)
    else:
        return
    send_discord_msg(msg)


def generate_alert_msg(alertable: bool, disputable: bool, link: str) -> str:
    """Generate an alert message string that
    includes a link to a relevant expolorer."""

    if disputable:
        return f"\n❗DISPUTABLE VALUE❗\n{link}"
    elif alertable:
        return f"\n *DEVIANT (ALERTABLE) VALUE* \n{link}"
    else:
        return f"\n❗NEW VALUE❗\n{link}"


def send_discord_msg(msg: str, header: Optional[str] = None) -> None:
    """Send Discord alert. `header` replaces the default "Found Something" prefix."""
    if header is None:
        MONITOR_NAME = os.getenv("MONITOR_NAME")
        header = f"❗{MONITOR_NAME} Found Something❗\n"
    message = header
    get_alert_bot_1(message + msg).execute()
    try:
        get_alert_bot_2(message + msg).execute()
    except Exception as e:
        click.echo(f"alert bot 2 not used? {e}")
        pass
    try:
        get_alert_bot_3(message + msg).execute()
    except Exception as e:
        click.echo(f"alert bot 3 not used? {e}")
        pass
    click.echo("Alerts sent!")
    return
