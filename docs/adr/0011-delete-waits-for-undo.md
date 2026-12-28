# Hold a delete in the browser for a few seconds so it can be undone

The server deletes a Note and its audio at once and for good. The app hides the Note, offers Undo for eight seconds, and only then sends the delete. If the page is closed first, it sends the delete as it closes. A confirmation box was the alternative, but it interrupts every delete and is easily tapped through. A trash folder on the server would need a new state in every query and a clean-up job for a one-person app.
