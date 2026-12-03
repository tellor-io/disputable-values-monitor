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


def dispute_alert(msg: str, new_report: Any = None) -> None:
    """send an alert that the dispute was successful to the user"""
    if new_report is None:
        send_discord_msg(msg)
    else:
        send_discord_msg(
            generate_alert_msg(
                False,
                True,
                new_report.link,
                new_report,
                why="dispute submitted",
            )
            + f"\n{msg}"
        )
    print(msg)
    return


def alert(all_values: bool, new_report: Any) -> None:

    if new_report.query_type in ALWAYS_ALERT_QUERY_TYPES:
        msg = generate_alert_msg(False, False, new_report.link, new_report, why="always-alert")
        send_discord_msg(msg)

        return

    disputable = new_report.disputable is True

    # If user wants ALL NewReports, label from the real flags. An unevaluated
    # report (alertable is None) is NEW VALUE, not DEVIANT.
    if all_values:
        msg = generate_alert_msg(
            new_report.alertable is True,
            new_report.disputable is True,
            new_report.link,
            new_report,
        )
        send_discord_msg(msg)
        return

    if disputable:
        # Always alert on a disputable report, even if alertable is False
        # (possible when disp_amount < alrt_amount).
        msg = generate_alert_msg(new_report.alertable or disputable, True, new_report.link, new_report)
    elif new_report.alertable:
        msg = generate_alert_msg(True, False, new_report.link, new_report)
    elif new_report.alertable is None:
        # verdict never computed (report with no auto-dispute config): surface it
        msg = generate_alert_msg(False, False, new_report.link, new_report)
    else:
        return
    send_discord_msg(msg)


def _why_header(alertable: bool, disputable: bool, why: Optional[str]) -> str:
    """The first line of an alert: why this message was sent."""
    if why == "always-alert":
        return "\n❗❗❗❗ VERY IMPORTANT DATA SUBMISSION ❗❗❗❗"
    if why == "value not 32 bytes":
        return "\nSpotPrice value not 32 bytes!"
    if why == "no source":
        return "\nDropped report with no source."
    if why == "dispute submitted":
        return "\nDispute submitted"
    if disputable:
        return "\n❗DISPUTABLE VALUE❗"
    if alertable:
        return "\n *DEVIANT (ALERTABLE) VALUE* "
    return "\n❗NEW VALUE❗"


def _clip(value: Any, limit: int = 300) -> str:
    """Shorten calldata and raw bytes so a Discord body stays under 2000 characters."""
    if isinstance(value, bytes):
        text = "0x" + value.hex()
    else:
        text = str(value)
    if len(text) <= limit:
        return text
    return text[:limit] + "...(truncated)"


def _trusted_lines(new_report: Any) -> list[str]:
    """Trusted values from the checks that actually fetched one."""
    alert_value = new_report.alert_trusted_value
    dispute_value = new_report.dispute_trusted_value
    if alert_value is None and dispute_value is None:
        return []
    if alert_value is not None and dispute_value is not None and alert_value != dispute_value:
        return [
            f"Trusted value (alert check): {_clip(alert_value)}",
            f"Trusted value (dispute check): {_clip(dispute_value)}",
        ]
    chosen = alert_value if alert_value is not None else dispute_value
    return [f"Trusted value: {_clip(chosen)}"]


def _report_details(new_report: Any, link: str) -> str:
    """Decoded query, reported value, and trusted value when we have them."""
    query_type = new_report.query_type or "unknown"
    lines = [
        f"Chain: {new_report.chain_id}",
        f"Query type: {query_type}",
        f"Query id: {new_report.query_id or 'n/a'}",
    ]
    if new_report.query_descriptor:
        lines.append(f"Decoded query data: {_clip(new_report.query_descriptor, 500)}")
    else:
        lines.append("Decoded query data: unavailable")
    lines.append(f"Reported value: {_clip(new_report.value)}")
    lines.extend(_trusted_lines(new_report))
    if link:
        lines.append(link)
    return "\n" + "\n".join(lines)


def generate_alert_msg(
    alertable: bool,
    disputable: bool,
    link: str,
    new_report: Any = None,
    why: Optional[str] = None,
) -> str:
    """Generate an alert message string that
    includes a link to a relevant expolorer."""

    header = _why_header(alertable, disputable, why)
    if new_report is None:
        return f"{header}\n{link}"
    body = header + _report_details(new_report, link)
    if len(body) <= 1900:
        return body
    return body[:1884] + "\n...(truncated)"


def send_discord_msg(msg: str, header: Optional[str] = None) -> None:
    """Send Discord alert. `header` replaces the default "Found Something" prefix."""
    if header is None:
        MONITOR_NAME = os.getenv("MONITOR_NAME")
        header = f"❗{MONITOR_NAME} Found Something❗\n"
    message = header
    if len(message) > 2000:
        message = message[:1984] + "\n...(truncated)"
    # Missing webhook URL raises in get_alert_bot_1 (fatal at boot). execute()
    # failures are not: a mid-run network error must not kill the poll loop.
    bot_1 = get_alert_bot_1(message + msg)
    try:
        bot_1.execute()
    except Exception as e:
        click.echo(f"alert bot 1 failed: {e}")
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
