# Security

Aino for QGIS runs inside QGIS on your computer, signs in to your Aino account
and uploads the layers you choose. This page says how to report a security
problem and what the plugin is built to guarantee.

## Reporting a vulnerability

Email **hello@aino.world** with the subject **"Security report"**. Include:

- the plugin version (`version=` in `metadata.txt`), your QGIS version and OS;
- what an attacker could do, and the steps to reproduce it.

Please do not open a public GitHub issue before a fix is released: the tracker
is public and plugin updates reach users slowly through the QGIS plugin
repository. Only the latest release on the QGIS plugin repository receives
fixes.

**In scope**: the code in this repository, its communication with
`api.aino.world`, credential handling, file handling and the links it opens.

**Out of scope**: wrong or incomplete analysis results (please open a normal
issue), attacks that require the user to already run attacker-controlled code,
and hostile QGIS plugins (all plugins share one Python process by design).

## What the plugin guarantees

| Guarantee | Where to check |
|---|---|
| API calls go only to the configured Aino API, over HTTPS (HTTP only for `localhost` in development); redirects are refused | `src/api_client.py` |
| Uploads go only to the HTTPS storage address the API issued; no credentials in query strings | `src/project_sync/upload_transport.py` |
| The API token is never sent to signed storage URLs for downloads | `src/results/download.py` |
| The password and access token are kept in memory only; nothing is written to disk | `src/session.py` |
| The recovery journal refuses to store passwords, tokens or upload addresses | `src/project_sync/recovery.py` (`_check_secrets`) |
| Saved project files are parsed with entity declarations rejected | `src/project_sync/recovery.py` |
| Text from the server is shown as plain text; reports render Markdown with HTML, images and links disabled | `src/main_tab/analysis_panel.py`, `src/analysis/actions.py` |
| *Open in Aino* opens only HTTPS addresses on `aino.world` | `src/main_tab/__init__.py` (`_project_url`) |
| No subprocesses, `eval`/`exec` or dynamic code loading | whole repository |

## Data handling

What the plugin sends and keeps is described in the
[README](README.md#data--privacy). How Aino stores and processes data is in the
[Data Security and Privacy page](https://www.aino.world/data-security-and-privacy)
and the [Privacy Policy](https://www.aino.world/tos/privacy-policy).
