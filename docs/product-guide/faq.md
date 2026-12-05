# Frequently asked questions

## What is DocuMind?

A workspace for your documents with three pillars: document management, document intelligence
(questions with cited answers, summaries, extraction) and electronic signing. See the
[overview](overview.md).

## What are the benefits of using DocuMind?

Answers you can check against the cited page; less copying by hand thanks to extraction into
tables; deadlines tracked with reminders and a calendar file; signing next to the documents
themselves; and control over who sees what and where data is stored. See the
[overview](overview.md).

## How do I upload and organize documents?

Open **Upload** and choose PDF, Word (DOCX), plain text or Markdown files. When they are
*ready*, group them into **Collections**; admins can restrict a collection to named members. See
[document management](document-management.md).

## Which file formats are supported?

PDF, Word (DOCX), plain text and Markdown. Spreadsheets, presentations, images, email files,
HTML and RTF are not supported.

## Can I share a single document with someone?

No. Access is by workspace membership and role; to limit who sees particular documents, an
admin restricts a collection to named members. Sharing links and outside guests are not
supported.

## Does DocuMind import from Google Drive?

Yes, admins can import chosen folders, one way. It is not fully verified: it has been tested
with a simulated Google service, not yet with a real Google account, and DocuMind's operator
must set it up.

## Can I ask questions about my documents?

Yes. Open **Chat** and ask; answers come from your documents and cite the page. If the documents
don't contain the answer, DocuMind says so. See [document intelligence](document-intelligence.md).

## Are answers supported by citations?

Yes. Every answer cites its sources, and a citation is removed when the passage has nothing in
common with the sentence. Open a citation to check the passage when it matters.

## How can I use AI to extract information?

Open **Extract**, choose documents and a template (*Obligations and deadlines*, *Contract key
terms*, *Invoice details*) or your own fields, and run it. You get a table with a source for
every value, a side-by-side comparison for several documents, and a CSV export.

## What are the limits of invoice extraction?

It extracts five header fields: vendor, invoice number, invoice date, due date and total. No
line items, taxes, purchase-order matching, duplicate detection, approvals or accounting export.

## Does DocuMind give personalized answers?

Partly. It can use a document that describes you, such as your CV, for questions about
yourself, but setting this up is possible only through the API today, and the quality hasn't
been measured with a production AI model. The assistant can also remember preferences you
confirm (memory, not fully verified).

## Can I send an agreement for signing?

Yes, from the Pro plan. Choose a PDF in the workspace, add signers and approvers, choose the
order (one after another, all at once, or in groups), place fields and send. External
recipients sign through an emailed link; members can sign in the app. See
[document signing](document-signing.md).

## Can external signers take part?

Yes, through a personal emailed link; they don't need an account. The link is the only identity
check today.

## What does the completion certificate represent?

An evidence summary that DocuMind generates: who signed or approved, how they were
authenticated, when, and the fingerprints of the documents. It is **not** a certificate issued
by a government or trust-service provider.

## Does DocuMind provide qualified electronic signatures?

No. Qualified, advanced and certificate-based (PKI) signatures are not supported, and DocuMind
makes no claim of legal validity.

## Are signing reminders available?

Not yet; an automatic reminder schedule is planned. You can resend a recipient's link by hand.

## Which AI providers can I connect?

You can add your own **OpenAI** key. Your own Anthropic, Azure OpenAI, Google, Mistral or
OpenAI-compatible keys are planned. OpenAI is the provider verified with real credentials; see
[integrations](integrations.md).

## Is Anthropic supported?

DocuMind's operator can run DocuMind's own answers on Anthropic models, but this is not fully
verified: it has been tested only against a simulated service. You can't add your own Anthropic
key yet.

## Does DocuMind support Azure Blob Storage?

Yes, as an option for an organization's own storage (with an account key), but it is not fully
verified: it has been tested with Microsoft's emulator, not a real Azure account.

## Does DocuMind support SAML?

No. Single sign-on uses OpenID Connect only.

## Which database does DocuMind need?

PostgreSQL with the pgvector extension. Other databases and vector databases are not supported.

## How much does DocuMind cost?

Plans and prices come from DocuMind's plan catalog, which the pricing page shows. Ask the
assistant for the current plans, or see the pricing page.

## How can DocuMind help a legal firm?

From what DocuMind does today: ask questions across contracts and policies with cited answers;
extract contract key terms and obligations into tables and compare them side by side; track
deadlines with reminders and a calendar file; keep sensitive matters in restricted collections;
and send PDFs for electronic signature with an audit trail. DocuMind doesn't give legal advice,
and its signatures carry no claim of legal validity, so check what your matters require.
