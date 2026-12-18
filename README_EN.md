[简体中文](README.md) | **English**

# IMA Knowledge · LangBot Plugin

> 🤖 **AI-Generated Project**: All code, documentation and tests in this repository were produced by an AI assistant (WorkBuddy). Humans only provided the requirements, acceptance testing and publishing.

Connect your Tencent **ima** (ima.qq.com) knowledge bases and notes to your LangBot agent through the official **ima OpenAPI** (Client ID + API Key).

Once installed and configured, you can ask the bot about the documents in your ima knowledge bases, or have it search and browse your ima notes — the agent searches ima, reads the actual content, and answers from it.

## Tools

| Tool | Purpose |
|---|---|
| `ima_list_knowledge_bases` | List all knowledge bases in your ima account (name, document count, description). |
| `ima_get_knowledge_base` | Get detailed information about one knowledge base (description, document count, recommended questions). |
| `ima_list_addable_knowledge_bases` | List the knowledge bases the user has permission to add content to (read-only query). |
| `ima_search_documents` | Search documents by title / keyword in one knowledge base or across all of them. |
| `ima_list_documents` | Browse files and folders inside a knowledge base (subfolders and pagination supported). |
| `ima_read_document` | Read a knowledge-base document (PDF, Word, PPT, Excel, Markdown, TXT, HTML, notes, web pages) or an ima note (by `note_id`); with `query` only the most relevant excerpts are returned. |
| `ima_list_notebooks` | List the notebooks (folders) in your ima notes, with note counts. |
| `ima_list_notes` | List your ima notes (all notes or inside one notebook). |
| `ima_search_notes` | Search your ima notes by title or full text. |

The plugin is **read-only**: it never uploads, edits or deletes anything in your ima account.

Notes are private: note tools are only meant to be used when the user explicitly asks about their notes; in group chats only titles and summaries may be shown — never note bodies.

## Setup

1. Create an ima OpenAPI credential at <https://ima.qq.com/agent-interface> and copy the **Client ID** and **API Key** (the API key is shown only once).
2. Install the plugin in LangBot (from the plugin marketplace, from this GitHub repository, or from a local `.lbpkg`), then open **Plugins → IMA Knowledge → config** and fill in:
   - `IMA Client ID`
   - `IMA API Key`
3. Enable the plugin and make sure your chosen model supports **tool calling**, and that the built-in Agent (or a pipeline using it) is used in chat.
4. Ask the bot about your ima knowledge base or notes, e.g. *"Find the documents about a topic in my knowledge base"* or *"What notes did I write recently?"*.

## Notes

- `ima_search_documents` matches **document titles / names** (that is how ima's public search API works). It then reads the document body with `ima_read_document`. If a title search finds nothing, try shorter or synonym keywords, or browse the knowledge base with `ima_list_documents`.
- `ima_search_notes` can search note titles (default) or note bodies.
- Scanned PDFs / pure images and audio/video have no extractable text; the bot will tell you to open them in the ima client.
- Credentials stay on your LangBot server (stored in the plugin configuration) and are only sent to `ima.qq.com`.
- Knowledge-base listings and extracted document text are cached in memory for a few minutes to keep replies fast.

## License

[MIT](LICENSE)
