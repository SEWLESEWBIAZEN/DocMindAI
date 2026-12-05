# Document management

How to bring documents into DocuMind, organize them, find them and control who sees them.

## Uploading documents

Status: Available

Members, admins and owners can upload; viewers can't.

1. Open **Upload** (or drag files onto it).
2. Choose **PDF, Word (DOCX), plain text (TXT) or Markdown** files.
3. Watch the status: *processing* while DocuMind reads the file, then *ready*.

DocuMind checks each file's real type, not just its name, and refuses Word files that contain
macros. The default size limit is 50 MB per file; DocuMind's operator can change it.

Spreadsheets, presentations, images on their own, email files, HTML and RTF can't be uploaded
(status: not supported).

## What happens after upload

Status: Available

A background worker extracts the text, splits it into passages and indexes them so they can be
searched by words and by meaning. When it finishes, the document is *ready* to read, search and
ask about. If processing fails, the document shows *failed* with the reason, and **Reprocess**
tries again. You can see a document's processing history on its page.

### Scanned PDFs

Status: Configuration-dependent

Pages that are images (scans) are read with optical character recognition (OCR) when DocuMind's
operator has installed it. OCR reads English by default. The quality depends on the scan.

### Charts and figures

Status: Configuration-dependent

DocuMind can describe charts and figures in PDFs with an AI vision model so their content can be
searched and cited. This is off unless DocuMind's operator turns it on. Charts drawn as vector
graphics and images inside Word files aren't described.

### Malware scanning

Status: Configuration-dependent

Uploads are scanned for malware only when DocuMind's operator runs a malware scanner. It is off
by default.

## Versions and renaming

Status: Available

Upload a **new version** of a document from its page. The new version is processed again, and
answers use the latest version. You can see the list of versions and rename a document.

## Collections

Status: Available

Collections group documents, like folders, except that one document can be in several
collections.

1. Open **Collections** and create a collection.
2. Add documents to it.

Deleting a collection keeps its documents. You can also choose collections as the sources of a
conversation (see [document intelligence](document-intelligence.md)).

## Restricted collections

Status: Available

Admins can restrict a collection to named members from its **Access** settings. Documents in a
restricted collection are then hidden from everyone else in the workspace: in the library, in
search, in answers and summaries, and through MCP. Slack answers use the same search, though
that path has no separate test of its own yet.

Restricted collections are the only way to limit access to particular documents inside a
workspace. You can't share a single document with one person, create a sharing link, or invite
a guest from outside the workspace (status: not supported).

## Reading a document

Status: Available

Open a document from the library to read its extracted text page by page. When you click a
citation in an answer, the viewer opens at the cited passage. **Download** gives you the
original file through a short-lived link.

## Searching

### By title and words

Status: Available with limitations

The library's search box finds documents by title and by words in their text. Word matching
uses English rules for every document (for example, it treats "contract" and "contracts" as the
same word), so it works less well for other languages.

### By meaning

Status: Available

Semantic search finds passages that mean the same thing as your search, even with different
words, across the ready documents you may see.

## Archiving, restoring and deleting

Status: Available

- **Archive:** members can archive documents they uploaded; admins can archive any document.
  Archived documents become read-only and are hidden from the library by default.
- **Restore:** brings an archived document back.
- **Delete permanently:** admins and owners only, after confirming their second step. This
  removes the file and everything indexed from it.

## Downloading all your data

Status: Available

From your account settings, **Download my data** prepares an archive of your data, which you
download through a short-lived link.

## Importing from Google Drive

Status: Not fully verified; configuration-dependent

Admins can connect a Google account from **Connectors** (after confirming their second step),
choose folders and **Sync**. Supported files in those folders are copied into the workspace and
processed like uploads.

- It is a one-way import: changes in DocuMind are not written back to Drive.
- Disconnecting keeps the documents already imported.
- DocuMind's operator must have set up the Google connection.
- It has been tested with a simulated Google service, but not yet with a real Google account.

Other connectors (SharePoint, OneDrive, Dropbox, Box, an email inbox) are not supported.

## Sample documents

Status: Available

A new workspace can load DocuMind's sample documents to try the product. They count toward
your quotas, and unchanged samples can be removed at any time.
