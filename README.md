# IMA Knowledge

A LangBot plugin that connects your **Tencent ima** (ima.qq.com) knowledge bases to the
LangBot agent, through the official **ima OpenAPI** (`Client ID` + `API Key`).

Once installed and configured, you can ask your bot questions about the documents stored in
your ima knowledge bases — the agent searches your ima knowledge bases, reads the relevant
document, and answers from its actual content.

## Tools provided

| Tool | Purpose |
|---|---|
| `ima_list_knowledge_bases` | List all knowledge bases in your ima account (name, document count). |
| `ima_search_documents` | Search documents by title / keyword in one knowledge base, or across all of them. |
| `ima_list_documents` | Browse files and folders inside a knowledge base (supports folders and pagination). |
| `ima_read_document` | Read a document's text (PDF, Word, PPT, Excel, Markdown, TXT, HTML, notes, web pages) — with `query` it returns only the most relevant excerpts. |

The plugin is **read-only**: it never uploads, edits or deletes anything in your ima account.

## Setup

1. Create an ima OpenAPI credential at <https://ima.qq.com/agent-interface> and copy the
   **Client ID** and **API Key** (the API Key is shown only once).
2. In LangBot, open **Plugins → IMA Knowledge → config** and fill in:
   - `IMA Client ID`
   - `IMA API Key`
3. Enable the plugin and make sure your chosen model supports **tool calling**, and that the
   built-in Agent (or a pipeline using it) is used in chat.
4. Ask the bot about something in your ima knowledge base, e.g.
   *“帮我查一下知识库里关于某个主题的资料”*.

## Notes

- `ima_search_documents` matches **document titles / names** (that is how ima's public search
  API works). It then reads the document body with `ima_read_document`. If a title search finds
  nothing, try shorter or synonym keywords, or browse the knowledge base with
  `ima_list_documents`.
- Scanned PDFs / pure images and audio/video have no extractable text; the bot will tell you to
  open them in the ima client.
- Credentials stay on your LangBot server (stored in the plugin configuration) and are only sent
  to `ima.qq.com`.
- Knowledge-base listings and extracted document text are cached in memory for a few minutes
  to keep replies fast.

## License

MIT
