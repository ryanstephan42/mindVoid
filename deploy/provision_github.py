"""Accept a repository-scoped token only through a hidden terminal prompt."""

import getpass
import os
from pathlib import Path
import sys

import httpx


if not sys.stdin.isatty():
    raise SystemExit("Use a visible interactive terminal; never pass a token as a command argument")
target = Path("/home/r/.local/share/mindvoid/github-token")
if target.exists():
    raise SystemExit("An existing token is present; do not overwrite it without an explicit rotation decision")
print("GitHub: create a fine-grained token for ryanstephan42/mindVoid only.")
print("Repository permissions: Issues read/write, Metadata read. No Contents, Actions or administration permission.")
print("Paste it at the hidden prompt below, not into chat. Token permissions will be exercised only by approved actions.")
token = getpass.getpass("Fine-grained GitHub token (input hidden): ").strip()
if not token.startswith("github_pat_") or any(character.isspace() for character in token):
    raise SystemExit("Not a valid fine-grained token; nothing was saved")
try:
    with httpx.Client(timeout=15, follow_redirects=False, headers={
        "Authorization": "Bearer " + token, "Accept": "application/vnd.github+json"}) as client:
        repo = client.get("https://api.github.com/repos/ryanstephan42/mindVoid")
        repo.raise_for_status()
        if repo.json().get("full_name", "").lower() != "ryanstephan42/mindvoid":
            raise SystemExit("Token did not verify the selected repository; nothing was saved")
        response = client.get("https://api.github.com/repos/ryanstephan42/mindVoid/issues",
                              params={"per_page": 1, "state": "open"})
        response.raise_for_status()
        if not isinstance(response.json(), list):
            raise SystemExit("Issue read permission did not verify; nothing was saved")
except (httpx.HTTPError, ValueError):
    raise SystemExit("GitHub authentication/repository access failed; token and response details withheld") from None
descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
with os.fdopen(descriptor, "w") as output:
    output.write(token + "\n")
print("Verified selected repository read access and saved the token privately. No issue was created.")
