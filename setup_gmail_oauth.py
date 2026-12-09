"""One-time OAuth setup for sending mail through the Gmail API."""

import base64
import hashlib
import json
import secrets
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parent
CREDENTIALS_FILE = PROJECT_DIR / "credentials.json"
TOKEN_FILE = PROJECT_DIR / "gmail_token.json"
SCOPE = "https://www.googleapis.com/auth/gmail.send"


class OAuthCallback(BaseHTTPRequestHandler):
    def do_GET(self):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if query.get("state", [""])[0] != self.server.expected_state:
            self.server.oauth_error = "OAuth state did not match. Please run setup again."
        elif "error" in query:
            self.server.oauth_error = query["error"][0]
        else:
            self.server.auth_code = query.get("code", [""])[0]

        ok = bool(self.server.auth_code)
        message = (
            "Gmail authorization complete. You can close this tab."
            if ok else "Gmail authorization failed. Return to the terminal for details."
        )
        body = f"<html><body><h2>{message}</h2></body></html>".encode()
        self.send_response(200 if ok else 400)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        return


def main():
    if not CREDENTIALS_FILE.exists():
        raise SystemExit(
            "credentials.json not found. Download a Desktop OAuth client from Google Cloud and put it beside this script."
        )

    credentials = json.loads(CREDENTIALS_FILE.read_text(encoding="utf-8"))
    client = credentials.get("installed")
    if not client:
        raise SystemExit("credentials.json must be a Google OAuth Desktop app client file.")

    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()
    ).decode("ascii").rstrip("=")

    server = HTTPServer(("127.0.0.1", 0), OAuthCallback)
    server.timeout = 180
    server.expected_state = state
    server.auth_code = ""
    server.oauth_error = ""
    redirect_uri = f"http://127.0.0.1:{server.server_port}/"

    params = {
        "client_id": client["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(params)
    print("Opening your browser for Gmail send permission. Approve the request to continue.")
    if not webbrowser.open(auth_url):
        print(auth_url)
    server.handle_request()
    server.server_close()

    if server.oauth_error:
        raise SystemExit(f"Google authorization failed: {server.oauth_error}")
    if not server.auth_code:
        raise SystemExit("No authorization response received within 3 minutes. Run the script again.")

    token_request = urllib.request.Request(
        "https://oauth2.googleapis.com/token",
        data=urllib.parse.urlencode({
            "client_id": client["client_id"],
            "client_secret": client["client_secret"],
            "code": server.auth_code,
            "code_verifier": verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }).encode("ascii"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(token_request, timeout=30) as response:
            token = json.loads(response.read().decode("utf-8"))
    except Exception as e:
        raise SystemExit(f"Could not exchange Google authorization code: {e}") from e

    if not token.get("refresh_token"):
        raise SystemExit(
            "Google did not return a refresh token. Revoke this app at myaccount.google.com/permissions and run setup again."
        )

    token.update({
        "client_id": client["client_id"],
        "client_secret": client["client_secret"],
        "expires_at": time.time() + token.get("expires_in", 3600),
    })
    TOKEN_FILE.write_text(json.dumps(token, indent=2), encoding="utf-8")
    print(f"Gmail API authorization saved to {TOKEN_FILE.name}. Keep this file private.")


if __name__ == "__main__":
    main()
