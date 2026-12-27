"""Deliver a completed report independently of the HTTP runner."""
from __future__ import annotations

from drun.models.report import NotifyResult, RunReport
from drun.utils.config import get_env_clean


def deliver(report_obj: RunReport, *, notify, notify_only, notify_attach_html, html_target,
            default_log, log) -> list[NotifyResult]:
    s = report_obj.summary
    notify_results = []
    try:
        from drun.notifier import (
            DingTalkNotifier,
            EmailNotifier,
            FeishuNotifier,
            NotifyContext,
        )

        env_channels = get_env_clean("DRUN_NOTIFY") or ""
        channels_spec = notify.strip() if (notify and notify.strip()) else env_channels
        channels = [c.strip().lower() for c in channels_spec.split(",") if c.strip()]

        feishu_webhook = get_env_clean("FEISHU_WEBHOOK")
        dingtalk_webhook = get_env_clean("DINGTALK_WEBHOOK")
        smtp_host_env = get_env_clean("SMTP_HOST")
        mail_to_env = get_env_clean("MAIL_TO")

        if not channels:
            auto_channels: list[str] = []
            if feishu_webhook:
                auto_channels.append("feishu")
            if dingtalk_webhook:
                auto_channels.append("dingtalk")
            if smtp_host_env or mail_to_env:
                auto_channels.append("email")
            if auto_channels:
                log.info(
                    "[NOTIFY] Auto-enabling channels from environment: %s",
                    ", ".join(auto_channels),
                )
            channels = auto_channels
        seen = set()
        channels = [c for c in channels if not (c in seen or seen.add(c))]
        policy_source = (
            notify_only.strip()
            if (notify_only and notify_only.strip())
            else get_env_clean("DRUN_NOTIFY_ONLY", "failed")
        )
        policy = (policy_source or "failed").lower()
        topn_raw = get_env_clean("NOTIFY_TOPN", "5") or "5"
        topn = int(topn_raw)

        log.info("[NOTIFY] channels=%s policy=%s", channels, policy)

        should_send = (policy == "always") or (
            policy == "failed" and (s.get("failed", 0) or 0) > 0
        )
        log.info(
            "[NOTIFY] should_send=%s (failed_count=%s)", should_send, s.get("failed", 0)
        )

        if channels and should_send:
            log.info(
                "[NOTIFY] Preparing to send notifications to: %s", ", ".join(channels)
            )
            if notify_attach_html and not html_target:
                log.info(
                    "[NOTIFY] HTML attachment requested but no HTML report path is configured; pass -html to attach a report"
                )
            ctx = NotifyContext(
                html_path=html_target,
                log_path=default_log,
                notify_only=policy,
                topn=topn,
            )
            notifiers = []

            if "feishu" in channels:
                fw = feishu_webhook or ""
                if fw:
                    fs = get_env_clean("FEISHU_SECRET")
                    fm = get_env_clean("FEISHU_MENTION")
                    style = (get_env_clean("FEISHU_STYLE", "text") or "text").lower()
                    notifiers.append(
                        FeishuNotifier(webhook=fw, secret=fs, mentions=fm, style=style)
                    )
                    log.info("[NOTIFY] Feishu notifier created (style=%s)", style)
                else:
                    log.warning(
                        "[NOTIFY] Feishu channel requested but FEISHU_WEBHOOK not configured"
                    )

            if "email" in channels:
                host = smtp_host_env or ""
                if host:
                    notifiers.append(
                        EmailNotifier(
                            smtp_host=host,
                            smtp_port=int(get_env_clean("SMTP_PORT", "465") or 465),
                            smtp_user=get_env_clean("SMTP_USER"),
                            smtp_pass=get_env_clean("SMTP_PASS"),
                            mail_from=get_env_clean("MAIL_FROM"),
                            mail_to=mail_to_env,
                            use_ssl=(
                                (get_env_clean("SMTP_SSL", "true") or "true").lower()
                                != "false"
                            ),
                            attach_html=bool(
                                notify_attach_html
                                or (
                                    (get_env_clean("NOTIFY_ATTACH_HTML") or "").lower()
                                    in {"1", "true", "yes"}
                                )
                            ),
                            html_body=(
                                (
                                    get_env_clean("NOTIFY_HTML_BODY", "true") or "true"
                                ).lower()
                                != "false"
                            ),
                        )
                    )

            if "dingtalk" in channels:
                dw = dingtalk_webhook or ""
                if dw:
                    ds = get_env_clean("DINGTALK_SECRET")
                    mobiles = get_env_clean("DINGTALK_AT_MOBILES") or ""
                    at_mobiles = [m.strip() for m in mobiles.split(",") if m.strip()]
                    at_all = (get_env_clean("DINGTALK_AT_ALL") or "").lower() in {
                        "1",
                        "true",
                        "yes",
                    }
                    style = (get_env_clean("DINGTALK_STYLE", "text") or "text").lower()
                    notifiers.append(
                        DingTalkNotifier(
                            webhook=dw,
                            secret=ds,
                            at_mobiles=at_mobiles,
                            at_all=at_all,
                            style=style,
                        )
                    )

            log.info(
                "[NOTIFY] Sending notifications via %d notifier(s)", len(notifiers)
            )

            notifier_channel_map = {
                "FeishuNotifier": "feishu",
                "EmailNotifier": "email",
                "DingTalkNotifier": "dingtalk",
            }

            active_channels = [
                notifier_channel_map.get(
                    n.__class__.__name__, n.__class__.__name__.lower()
                )
                for n in notifiers
            ]
            for case in report_obj.cases:
                case.notify_channels = active_channels.copy()


            for n in notifiers:
                notifier_name = n.__class__.__name__
                channel = notifier_channel_map.get(notifier_name, notifier_name.lower())
                try:
                    log.info("[NOTIFY] Sending via %s...", notifier_name)
                    if n.send(report_obj, ctx) is False:
                        raise RuntimeError("Delivery failed")
                    log.info(
                        "[NOTIFY] %s notification sent successfully", notifier_name
                    )
                    notify_results.append(
                        NotifyResult(channel=channel, status="success")
                    )
                except Exception as e:
                    log.error(
                        "[NOTIFY] Failed to send via %s: %s", notifier_name, str(e)
                    )
                    notify_results.append(
                        NotifyResult(channel=channel, status="failed")
                    )

            s["notifications"] = [entry.model_dump() for entry in notify_results]
            for case in report_obj.cases:
                case.notify_results = notify_results.copy()

            if html_target:
                from drun.reporter.html_reporter import write_html

                write_html(report_obj, html_target)
                log.info("[NOTIFY] HTML report updated with notification status")
    except Exception as e:
        log.error("[NOTIFY] Notification module error: %s", str(e))

    return notify_results
