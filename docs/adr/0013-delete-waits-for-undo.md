# Hold a delete in the browser for a few seconds so it can be undone

The server deletes a Note and its audio at once and for good. The app hides the Note, offers Undo for eight seconds, and only then sends the delete. Switching to another app sends it at once and takes Undo off the screen, because it would no longer work. A pending delete is also saved in the browser, because Android can close an app before it can send anything. In that case the Note stays hidden there and is deleted from the server the next time the app opens.

The tab that offers Undo holds a Web Lock for that Note, so another open tab does not finish the delete early. Deletes and uploads never run at the same time. If the same audio is sent again while its delete is pending, the delete is dropped, because the person evidently wants the Note.

A confirmation box was the alternative, but it interrupts every delete and is easily tapped through. A trash folder on the server would need a new state in every query and a clean-up job for a one-person app.
