"""Open the existing iCloud editor on the selected unified-list contact."""

from .icloud_contacts_ui import ContactsDialog


class SelectedICloudContactDialog(ContactsDialog):
    def __init__(self, parent, client, book, summary, **kwargs):
        self.initial_book = book
        self.initial_summary = summary
        super().__init__(parent, client, **kwargs)

    def _open_books(self):
        # The unified list already discovered this exact book and contact.
        self.notice.SetLabel(self.notice.GetLabel() + "\nOnly the selected contact is shown; "
                             "choose Refresh to load the address book.")
        self._set_books([self.initial_book])
        self.book = self.initial_book
        self.book_choice.SetSelection(0)
        self.book_commit.sync()
        self._set_contacts([self.initial_summary])
        self._open_request = (self.initial_summary.url, True)
        self._load_url(self.initial_summary.url, f"Opening “{self.initial_summary.name}”.")


def open_selected_icloud_contact(parent, client, book, summary):
    dialog = SelectedICloudContactDialog(parent, client, book, summary)
    try:
        dialog.ShowModal()
    finally:
        pending = tuple(future for future in (dialog.future, dialog.books_refresh)
                        if future is not None and not future.done())
        dialog.shutdown()
        dialog.Destroy()
    return pending
