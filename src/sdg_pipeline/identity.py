"""How this project identifies itself to the services it reads.

Every request names the project, links to its code and says why it is asking.
Set SDG_CONTACT (an email address or URL) to add a way to reach the operator;
nothing personal is sent unless it is set.
"""

from __future__ import annotations

import os

PROJECT = "sdg-metric-measurer/1.0"
HOME = "https://github.com/cmarcum/sdg-metric-measurer"
REASON = "updating public U.S. statistics for the UN Sustainable Development Goal indicators"


def user_agent() -> str:
    contact = " ".join(os.environ.get("SDG_CONTACT", "").split())
    extra = f"; contact: {contact}" if contact else ""
    return f"{PROJECT} (+{HOME}; {REASON}{extra})"


USER_AGENT = user_agent()
