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

## Testing and known limitations

Automated tests do not establish accessibility or replace testing with assistive
technology. Keyboard and screen-reader testing on Windows, including NVDA and
Narrator, is needed for core workflows and releases. Test results and any
remaining barriers should be recorded rather than assumed.

The reported state of the iCloud event-browsing section still needs
screen-reader verification. A Python native heap-corruption crash was also
observed; its cause has not been established. System-owned file dialogs and
message boxes do not guarantee app-specific F1 help.
