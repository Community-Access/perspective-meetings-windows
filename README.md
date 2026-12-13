# Perspective Meetings for Windows

Save meeting links in folders, find a meeting by name and join with the keyboard. Jeff Bishop is leading Windows development. The project is in planning. There is no Windows build yet.

## First milestone

Save a named link, close the app, reopen it and join using only the keyboard. Verify the same steps with Narrator or NVDA. Document the choice of Windows framework, local storage and build steps when adding the first implementation.

- Follow the [shared meeting behavior](docs/behavior.md) for folders, links and Trash.
- Implement import and export using the [JSON format](docs/transfer.md) and [sample file](docs/meetings-v1.json). The Apple app supports manual file transfer. Its private iCloud store has no Windows sync API.
- Run the [Windows accessibility and compatibility checks](docs/testing.md).

## Contributing

Open a Windows issue or pull request here. Include the Windows version, steps, expected and actual results, and any screen reader used. Use fictional meeting links and omit passcodes.

The [Apple app](https://github.com/Techopolis/perspective-meetings) lives in a separate repository. Coordinate format changes there and keep the sample file compatible across both projects.

[MIT license](LICENSE)
