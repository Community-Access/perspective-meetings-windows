# Accessibility in Perspective Meetings for Windows

Perspective Meetings is designed with blind and low-vision people in mind.
People should be able to organize and join meetings, use calendars and
contacts, and read the documentation with a keyboard and assistive technology.
Accessibility is an ongoing responsibility, not a feature considered finished.

We are adopting the
[Open Source Accessibility Framework](https://open-source-accessibility.github.io/Open-Source-Accessibility-Framework/).
It is a practical framework for public, incremental improvement, not a
certification or a claim that the app conforms to an accessibility standard.
Follow our [public framework progress tracker](https://github.com/open-source-accessibility/Open-Source-Accessibility-Framework/issues/68).

## Report a barrier

[Open an accessibility issue](https://github.com/Community-Access/perspective-meetings-windows/issues/new)
in the Windows repository, or use **Help > Get Help from Support...** to prepare
an email to support@community-access.org. The app opens a draft for you to
review and send in your own mail program; it does not send email directly.
Describe what you were trying to do, the steps,
what happened and what you expected. If possible, include the app and Windows
versions, screen reader and version, and whether you used a keyboard, braille
display or another input method. Do not include meeting links, passcodes,
private calendar entries, contact details or other sensitive information.

Accessibility work is tracked with the repository's `accessibility` label.
Contributions and corrections are welcome; an accessibility barrier is worth
reporting even when you do not know how to fix it.

## What we aim for

- Every core task should be operable without a mouse, with a logical focus
  order, visible focus, meaningful control names and accessible state changes.
- Screen-reader and braille users should receive useful information without
  duplicate or misleading announcements.
- Documentation should use meaningful headings, descriptive links and clear
  instructions.
- Contributors should consider keyboard navigation, focus, accessible names,
  state changes and error feedback when changing a user interface.

## Keyboard and screen-reader support

The invitation preview, clipboard suggestions, iCloud workflows and
meeting-folder sync are designed for keyboard and screen-reader use. Core
actions preserve focus, expose meaningful control names and present warnings
and state changes in readable text. Native Windows file dialogs and message
boxes may provide their own help behavior rather than app-specific F1 help.

F1 in any other window gives help for the focused control first, then the
window's purpose. Every focusable control has its own help: when you add a
control, add a topic for it to the window's `bind_context_help` (or
`set_context_help`) dictionary; `context_help.standard_buttons` covers OK,
Cancel, Close, Yes and No. `tests/test_f1_help_coverage.py` builds every
window and fails on a control without a topic, and on a new window it does
not yet build.
