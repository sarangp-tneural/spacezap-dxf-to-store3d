"""The standard control panel of every Full quality page, added when a page is opened (never written by Claude).

Serve-time injection: the saved page stays exactly what Claude wrote; the app adds template/viewer_panel.js (with the brand's
colours) on the way to the browser, so an improved panel reaches every saved page without a re-run. A page that does not register
window.STORE3D (an older page, or a library-mode page) is served unchanged.
"""
import json
import re
from pathlib import Path

PANEL_JS = Path(__file__).parent / "template" / "viewer_panel.js"
MARKER = 'id="s3d-panel-script"'
HEX = re.compile(r"#[0-9a-fA-F]{6}")
DEFAULT_THEME = {"bg": "#1f1b1a", "fg": "#f2ece4", "accent": "#c9a24a"}


def theme_from_profile(profile):
    """Panel colours from the brand profile: sign background / text for the card, accent 2 (else accent) for the active buttons."""
    profile = profile or {}
    sign, palette = profile.get("sign") or {}, profile.get("palette") or {}
    pick = lambda value, default: value if isinstance(value, str) and HEX.fullmatch(value) else default      # noqa: E731
    return {"bg": pick(sign.get("bg"), DEFAULT_THEME["bg"]), "fg": pick(sign.get("fg"), DEFAULT_THEME["fg"]),
            "accent": pick(palette.get("accent2") or palette.get("accent") or sign.get("fg"), DEFAULT_THEME["accent"])}


def registers_contract(html):
    return "window.STORE3D" in html


def inject(html, profile=None):
    """html with the panel script added before </body>; unchanged when the page has no contract or already has the panel."""
    if MARKER in html or not registers_contract(html):
        return html
    theme = json.dumps(theme_from_profile(profile))
    tag = f'<script {MARKER}>window.__S3D_THEME={theme};\n{PANEL_JS.read_text(encoding="utf-8")}</script>\n'
    at = html.lower().rfind("</body>")
    return html + tag if at < 0 else html[:at] + tag + html[at:]
