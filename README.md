**简体中文** | [English](README_EN.md)

# IMA 知识库 · LangBot 插件

> 🤖 **AI 生成声明**：本项目的全部代码、文档与测试均由 AI 助手（WorkBuddy）完成，人工仅负责提出需求、验收测试与发布。

通过腾讯 **ima**（ima.qq.com）官方 **OpenAPI**（Client ID + API Key），把你的 ima 知识库与笔记接入 LangBot 的 Agent。

安装配置后，可以直接在聊天里向机器人提问你 ima 知识库中的资料，也可以让它检索、浏览你的 ima 笔记 —— Agent 会自动在 ima 中搜索、读取内容，并基于真实内容回答。

## 提供的工具

| 工具 | 作用 |
|---|---|
| `ima_list_knowledge_bases` | 列出 ima 账号下的全部知识库（名称、文档数量、描述）。 |
| `ima_get_knowledge_base` | 获取单个知识库的详细信息（描述、文档数量、推荐问题）。 |
| `ima_list_addable_knowledge_bases` | 列出有权限添加内容的知识库（只读查询，本插件不会写入）。 |
| `ima_search_documents` | 在某个知识库（或全部知识库）中按标题 / 关键词搜索文档。 |
| `ima_list_documents` | 浏览知识库里的文件夹与文件（支持子文件夹、翻页）。 |
| `ima_read_document` | 读取知识库文档（PDF / Word / PPT / Excel / Markdown / TXT / HTML / 笔记 / 网页）或 ima 笔记的正文；填 `query` 时只返回最相关的片段。 |
| `ima_list_notebooks` | 列出 ima 笔记中的笔记本（分类 / 文件夹）及笔记数量。 |
| `ima_list_notes` | 列出 ima 笔记（全部或某个笔记本内）。 |
| `ima_search_notes` | 按标题或正文全文搜索 ima 笔记。 |

本插件是**只读**的：不会对 ima 账号里的内容进行上传、修改或删除。

笔记属于用户隐私：插件只在用户明确问及笔记时才会检索笔记；在群聊中只展示标题与摘要，不展示笔记正文。

## 安装配置

1. 在 <https://ima.qq.com/agent-interface> 生成 ima OpenAPI 凭证，复制 **Client ID** 和 **API Key**（API Key 只显示一次）。
2. 在 LangBot 中安装本插件（从插件市场搜索「IMA 知识库」、从本 GitHub 仓库安装，或本地上传 `.lbpkg`），然后打开 **插件管理 → IMA 知识库 → 配置**，填写：
   - `IMA Client ID`
   - `IMA API Key`
3. 启用插件；聊天使用的模型需要支持**工具调用**，并使用内置 Agent（或使用它的 pipeline）。
4. 在聊天里提问 ima 知识库或笔记中的内容，例如：
   *“帮我查一下知识库里关于某个主题的资料”*、*“我最近记了哪些笔记？”*。

## 说明

- `ima_search_documents` 是按**文档标题 / 名称**匹配的（ima 官方搜索接口就是如此）；定位到文档后再用 `ima_read_document` 读正文。标题搜不到时，换更短 / 同义的关键词，或用 `ima_list_documents` 浏览知识库目录。
- `ima_search_notes` 支持按笔记标题（默认）或正文全文搜索。
- 扫描版 PDF / 纯图片、音视频没有可提取的文本，插件会提示改用 ima 客户端查看原文。
- 凭证只保存在你的 LangBot 服务器（插件配置）里，只发送给 `ima.qq.com`。
- 知识库列表与已提取的文档正文会在内存里缓存数分钟，以加快后续查询。

## License

[MIT](LICENSE)
