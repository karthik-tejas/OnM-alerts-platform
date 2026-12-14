"""HTML digest builder and Resend email sender."""

from datetime import datetime, timedelta, timezone
from html import escape
import logging
import os
import sys
from typing import Optional

import resend

from sources.base import Article

logger = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30), name="IST")


def get_ist_now() -> datetime:
    """Return the current datetime in Indian Standard Time (IST)."""
    return datetime.now(IST)


def build_subject(subject_prefix: str, reference_time: Optional[datetime] = None) -> str:
    """Build the email subject line with the current IST date."""
    now_ist = (reference_time or get_ist_now()).astimezone(IST)
    return f"{subject_prefix} - {now_ist.strftime('%d %b %Y')}"


def _format_published_ist(published: Optional[datetime]) -> str:
    """Format an article's publication timestamp in IST for display."""
    if published is None:
        return "Time unavailable"
    dt_ist = published.astimezone(IST)
    return dt_ist.strftime("%d %b %Y, %I:%M %p IST")


def build_email_html(
    articles: list[Article],
    subject_prefix: str,
    reference_time: Optional[datetime] = None,
) -> str:
    """Render a clean, single-column, Outlook-compatible HTML email with inline CSS."""
    now_ist = (reference_time or get_ist_now()).astimezone(IST)
    date_label = now_ist.strftime("%d %b %Y")
    count_label = (
        f"{len(articles)} update{'s' if len(articles) != 1 else ''} collected"
        if articles
        else "No updates found"
    )

    if articles:
        list_items = []
        for article in articles:
            safe_title = escape(article.title)
            safe_link = escape(article.link, quote=True)
            safe_source = escape(article.source)
            safe_time = escape(_format_published_ist(article.published))
            safe_keyword = escape(article.matched_keyword)

            list_items.append(
                f"""
                <li style="margin:0 0 16px 0;padding:0 0 14px 0;border-bottom:1px solid #e5e7eb;color:#111827;">
                  <div style="margin:0 0 6px 0;line-height:1.45;">
                    <a href="{safe_link}" target="_blank" rel="noopener noreferrer"
                       style="font-family:Arial,Helvetica,sans-serif;font-size:15px;font-weight:bold;color:#1d4ed8;text-decoration:none;">
                      {safe_title}
                    </a>
                  </div>
                  <div style="font-family:Arial,Helvetica,sans-serif;font-size:13px;line-height:1.5;color:#4b5563;">
                    <span style="font-weight:bold;color:#374151;">{safe_source}</span>
                    &nbsp;&middot;&nbsp;
                    <span>{safe_time}</span>
                    &nbsp;&nbsp;
                    <span style="display:inline-block;padding:2px 8px;font-size:11px;font-weight:bold;color:#1e40af;background-color:#eff6ff;border:1px solid #bfdbfe;border-radius:12px;">
                      {safe_keyword}
                    </span>
                  </div>
                </li>
                """.strip()
            )

        body_section = f"""
        <ul style="margin:0;padding:0 0 0 18px;list-style-type:disc;">
          {''.join(list_items)}
        </ul>
        """.strip()
    else:
        body_section = """
        <p style="margin:0;padding:16px;font-family:Arial,Helvetica,sans-serif;font-size:15px;line-height:1.6;color:#374151;background-color:#f9fafb;border:1px solid #e5e7eb;border-radius:6px;">
          No new Operation &amp; Maintenance developments or tenders were found in the last 24 hours.
        </p>
        """.strip()

    safe_heading = escape(subject_prefix)
    safe_date = escape(date_label)
    safe_count = escape(count_label)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{safe_heading} - {safe_date}</title>
</head>
<body style="margin:0;padding:0;background-color:#f3f4f6;font-family:Arial,Helvetica,sans-serif;color:#111827;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:#f3f4f6;width:100%;">
    <tr>
      <td align="center" style="padding:24px 12px;">
        <table role="presentation" width="640" cellpadding="0" cellspacing="0" border="0" style="width:100%;max-width:640px;background-color:#ffffff;border:1px solid #e5e7eb;border-radius:8px;">
          <tr>
            <td style="padding:24px 28px 18px 28px;background-color:#0f172a;border-radius:8px 8px 0 0;">
              <h1 style="margin:0 0 6px 0;font-family:Arial,Helvetica,sans-serif;font-size:20px;line-height:1.3;font-weight:bold;color:#ffffff;">
                {safe_heading}
              </h1>
              <p style="margin:0;font-family:Arial,Helvetica,sans-serif;font-size:13px;line-height:1.4;color:#cbd5e1;">
                {safe_date} &nbsp;&middot;&nbsp; {safe_count}
              </p>
            </td>
          </tr>
          <tr>
            <td style="padding:24px 28px 16px 28px;">
              {body_section}
            </td>
          </tr>
          <tr>
            <td style="padding:14px 28px 20px 28px;border-top:1px solid #e5e7eb;background-color:#f9fafb;border-radius:0 0 8px 8px;">
              <p style="margin:0;font-family:Arial,Helvetica,sans-serif;font-size:12px;line-height:1.5;color:#6b7280;">
                Automated Operation &amp; Maintenance and Tender Monitor &middot; Sorted by most recent first
              </p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>
"""


def send_email(
    recipient_emails: list[str],
    sender_email: str,
    subject: str,
    html_body: str,
) -> dict:
    """Send the HTML digest email via the official Resend Python SDK."""
    api_key = os.environ.get("RESEND_API_KEY", "").strip()
    if not api_key:
        logger.error("RESEND_API_KEY environment variable is missing or empty.")
        sys.exit(1)

    if not recipient_emails:
        logger.error("No recipient emails configured in config.json.")
        sys.exit(1)

    resend.api_key = api_key
    params: resend.Emails.SendParams = {
        "from": sender_email,
        "to": recipient_emails,
        "subject": subject,
        "html": html_body,
    }

    try:
        response = resend.Emails.send(params)
        logger.info("Digest email sent successfully via Resend: %s", response)
        return response
    except Exception as exc:
        logger.error("Failed to send digest email via Resend: %s", exc)
        sys.exit(1)
