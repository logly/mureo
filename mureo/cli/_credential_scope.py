"""The scope lines the credential status commands print.

Neither ``mureo auth status`` nor ``mureo byod status`` sees every way a
workspace can reach an account: a plugin can serve a built-in platform under
its own tool prefix with its own credentials, and a per-workspace credential
store can hold an account. Without a scope line, a bare "not authenticated" /
"no credentials" reads as "this platform is not connected" while the MCP
tools in fact reach the account. The two commands look at different things
(``auth status`` resolves the built-in credentials through the credential
store with an environment fallback; ``byod status`` only checks whether the
built-in credentials file exists), so each has its own sentence. They live
here rather than in either command module because neither imports the other.

Both are plain ASCII: the commands print to whatever console encoding the
operator has, and a cp932 console cannot encode typographic punctuation.
"""

from __future__ import annotations

AUTH_STATUS_SCOPE = (
    "These lines cover only the built-in Google Ads / Meta Ads / Amazon Ads "
    "credentials. An account configured through a plugin's own tool family "
    "is not listed here; a successful read with that tool family is the check."
)

BYOD_STATUS_SCOPE = (
    "This checks only the built-in credentials file on this machine. An "
    "account configured through a plugin or a per-workspace credential store "
    "is not reflected here."
)
