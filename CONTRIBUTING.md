# Contributing to Perspective Meetings for Windows

Thank you for helping improve Perspective Meetings. You can report a problem,
suggest an improvement, test a change, improve documentation or contribute
code. See [accessibility guidance](ACCESSIBILITY.md) for reporting
accessibility barriers and designing accessible changes.

## Get started

1. Read the [README](README.md) for the Windows source setup and feature
   limitations.
2. Discuss substantial changes in a
   [GitHub issue](https://github.com/Community-Access/perspective-meetings-windows/issues)
   before investing significant effort.
3. Make a focused change and run the relevant tests with `python -m pytest`.
   Include tests for changed behavior where practical. Note any tests you
   could not run.
4. Open a pull request describing the change, how you tested it, and any
   accessibility or compatibility considerations.

For user-interface changes, check keyboard operation, focus, control names and
state changes. Automated tests are useful but do not replace testing with a
screen reader. Do not include real meeting links, credentials, contacts or
private calendar information in reports or test data.

## Developer Google integrations

These developer-only features are hidden by default. To enable them,
create `developer-features.json` in the app's data folder with:

```json
{"google_integrations": true}
```

The installed and source editions use `%LOCALAPPDATA%\Perspective Meetings`;
the portable edition uses its `data` folder. Restart the app, enable Google
integrations in Preferences, and restart again. Removing the file or changing
the value to `false` hides the features after restarting without deleting
saved credentials or data. Malformed files stop startup with an error.
Only use test accounts and fictional data; review authorization and write
confirmations. Never include the override or credentials in release artifacts.

Contributions are made under the project's [MIT License](LICENSE).
