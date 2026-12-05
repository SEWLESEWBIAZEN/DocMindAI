# Document intelligence

How to ask questions about your documents, get summaries, extract information and let the
assistant remember what you confirm.

## Asking questions in a conversation

Status: Available

Anyone in the workspace, including viewers, can ask questions.

1. Open **Chat**.
2. Type (or speak) a question.
3. Optionally choose which documents or collections the conversation should use.

DocuMind finds the passages most relevant to your question, by meaning and by words, and writes
an answer only from them. Answers appear as they are written; you can stop an answer or ask for
it again (**Regenerate**). If you refresh or leave the page, the answer keeps being written and
the page picks it up again.

**When the documents don't contain the answer, DocuMind says so** instead of guessing. If your
admin has allowed web search, it may then answer from public web pages and mark the answer as
coming from the web (status: configuration-dependent).

Conversations are private to the person who started them. They can't be shared with or handed
over to colleagues.

## Citations

Status: Available

Every answer cites its sources with numbers. Each citation shows the document, page and a short
excerpt; clicking it opens the exact passage in the viewer. DocuMind removes a citation when the
cited passage has nothing in common with the sentence it is attached to. This is a simple
automatic check, not a guarantee that every cited sentence is fully supported, so open the
citation when it matters.

## Asking from other tools

- **Slack** (status: not fully verified): after an admin adds the DocuMind app and you link your
  Slack account with a code, ask with `/documind` followed by your question, or mention the app.
  Answers posted in channels never use your personal memory.
- **MCP clients and API keys** (status: available): an admin creates an API key with chosen
  permissions; AI tools that support the Model Context Protocol can then search, ask, list and
  read the workspace's documents and collections, within that workspace and respecting
  restricted collections.

## Summaries

Status: Available

In a document's **Reading mode**, ask for a summary of the whole document or of a page range.
The summary has citations and can be read aloud. Summary quality with a production AI model
hasn't been measured separately.

## Extracting information into a table

Status: Available

1. Open **Extract**.
2. Choose the documents.
3. Choose a template, or define your own fields:
   - **Obligations and deadlines**: every obligation, who must do it and when (payments,
     notices, reports, renewals).
   - **Contract key terms**: parties, dates, term and renewal, notice periods, payment terms,
     liability and similar terms.
   - **Invoice details**: vendor, invoice number, invoice date, due date and total.
   - **Custom fields**: name and describe the fields you need.
4. Run it. A background job reads each document.

The result is a table in which every value links to the passage it came from. **Export CSV**
downloads it. The accuracy of extraction with a production AI model hasn't been measured on
customer-like documents.

### Comparing documents

Status: Available with limitations

When you extract fields from several documents, **Compare side by side** shows the same fields
for each document next to each other. This compares extracted fields only: there is no
word-by-word difference view, redlining or clause-by-clause comparison.

### Invoices

Status: Available with limitations

The *Invoice details* template extracts five header fields: vendor, invoice number, invoice
date, due date and total. It doesn't extract line items or tax breakdowns, match purchase
orders, detect duplicates, run an approval flow or export to accounting software.

### People, companies and places

Status: Not supported as a feature

There is no dedicated named-entity extraction. You can approximate it with custom fields (for
example "parties" or "counterparty name").

## Deadlines

Status: Available

Dates found by extraction can become **deadlines**. You can also add, edit and delete deadlines
by hand. DocuMind sends reminder emails (these need email delivery to be working) and offers a
**calendar file** (.ics) of open deadlines for your calendar app.

## Voice

Status: Not fully verified; configuration-dependent

- **Ask by voice:** hold the microphone button to speak a question (push-to-talk; there is no
  hands-free conversation mode).
- **Listen:** have an answer or summary read aloud.

Audio isn't stored. Voice needs a speech service configured by DocuMind's operator, a plan that
includes it, and your admin's voice setting. It hasn't yet been verified with the live speech
service.

## Memory

Status: Not fully verified

The assistant can remember things that help it answer you, but only what you confirm.

1. Say something worth keeping, for example "I prefer short answers" or "our travel policy
   requires manager approval".
2. After the answer, a card offers to remember it. **Nothing is saved until you click
   Remember.**
3. Later answers use relevant memories, found by meaning.

Two kinds of memory:

- **Personal memory**: about you (preferences, role, tools). Only you can see and use it;
  workspace admins can't.
- **Workspace knowledge**: your organization's rules, processes and decisions. It is used in
  everyone's answers only after an approver accepts it. Some items can be limited to approvers.

Open **Memory** to see what is remembered and **Forget** anything. Memories can't be edited;
a newer confirmed offer replaces an old one.

Limits:

- An offer appears only when your message states something to remember. A plain question gets
  no offer, and there is no "remember this answer" button.
- How well the assistant notices what is worth remembering, and how well it recalls it, hasn't
  been measured with a production AI model.
- Answers posted where others can read them (Slack channels) never use personal memory.

## Personalized answers

Status: Available with limitations

For questions about yourself ("what should I focus on in my career?"), DocuMind can use a
document that describes you, such as your CV, together with supporting material, and keeps a
colleague's CV from being mistaken for yours. Marking a document as your profile and setting how
a document should be used are possible only through DocuMind's API today; there is no screen for
them yet. Answer quality with a production AI model hasn't been measured.

## Rating answers

Status: Available

Rate an answer with thumbs up or down. Admins see how members rate answers on the
**Answer quality** page; they see the question and answer only if the member chose to share
them.

### Reporting a wrong answer

Status: Not fully verified

You can report what was wrong with one of your answers. Reviewers in your workspace triage
reports and can turn them into checks that are re-run against future answers.
