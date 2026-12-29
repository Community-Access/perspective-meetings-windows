import wx
from perspective_meetings import icloud_contacts
from perspective_meetings.dav_contact_editor import DAVContactFieldDialog


def test_dav_contact_editor_stages_multiple_provider_supported_changes():
    app = wx.GetApp() or wx.App(False)
    contact = icloud_contacts.Contact(
        "Alex Example", "https://contacts.example.test/book/alex.vcf", '"v1"',
        (
            icloud_contacts.ContactField(0, "Display name", "", "Alex Example"),
            icloud_contacts.ContactField(10, "Email", "Work", "alex@work.example"),
            icloud_contacts.ContactField(20, "Email", "Home", "alex@home.example"),
            icloud_contacts.ContactField(30, "Phone", "Mobile", "+1 555 010 0100"),
        ),
        b"BEGIN:VCARD\r\nVERSION:3.0\r\nEND:VCARD\r\n",
    )
    dialog = DAVContactFieldDialog(None, contact)

    def stage_changes():
        dialog.editor.single_controls[0].SetValue("Alex A. Example")
        first_email = dialog.editor.rows["Email"][0]
        first_email.controls["value"].SetValue("alex@example.test")
        dialog.editor.add_row("Email")
        dialog.editor.rows["Email"][-1].controls["value"].SetValue("alex+new@example.test")
        dialog.editor.move_down(first_email)
        dialog.editor.remove_row(dialog.editor.rows["Phone"][0])
        dialog.on_save(None)

    try:
        wx.CallAfter(stage_changes)
        assert dialog.ShowModal() == wx.ID_OK
        changes, additions, removals, order = dialog.result()
        assert changes[0] == ("Alex A. Example", "")
        assert changes[10] == ("alex@example.test", "Work")
        assert additions == [icloud_contacts.ContactEntry(
            "Email", "alex+new@example.test", "Other")]
        assert removals == {30}
        assert order["Email"] == [20, 10, ("new", 0)]
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()
