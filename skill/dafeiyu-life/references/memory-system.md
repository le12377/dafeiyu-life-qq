# 记忆系统

> 「清空聊天记录也还记得你」靠的是**持久化存储 + 双路向量召回**，不是靠模型上下文。本文数字来自本机实测（数据库、FAISS 索引文件、插件源码、配置文件交叉核对）。

## 真实结构（先纠正一个流传说法）

网上「三层记忆」在本机**不成立**。真实结构是：

```
一份主存储（documents）
      +
一份细粒度事实（memory_atoms，只用来过滤）
      +
一套图结构（graph_nodes / edges / entries）
      ↓
两路并行召回：文档路 + 图谱路
```

`memory_atoms` **不是第三层**，它挂在记忆上做「原子过滤」。`astrbot_plugin_self_learning` 是完全独立的插件，有自己的库，不属于 LivingMemory。

## 本机各表实测量

| 表 | 存什么 | 量 |
|---|---|---|
| `documents` | 长期记忆正文 + 元数据（情景小结） | **79 篇** |
| `memory_atoms` | 细粒度事实单元（带 TTL / 过期 / 衰减） | **326 条**（active 230 + expired 68） |
| `graph_nodes` | 实体节点 | **629** 个 |
| `graph_edges` | 实体关系 | **2261** 条 |
| `graph_entries` | 图条目 | **2587** 条 |
| `memory_sources` | 记忆对应的原始消息 | 独立表，**不进检索、不做 embedding** |

## 写入链路：从一句话到一条向量

```
用户发来一句话
      │
      ▼
session_manager 捕获（context_window_size: 20）
      │
      ▼
攒够 summary_trigger_rounds: 20 轮
      │
      ▼
大模型总结成一篇「情景记忆」（她自己口吻）
      │
      ├─▶ 写入 documents 表（正文 + metadata）
      ├─▶ 调用嵌入服务算向量：POST http://127.0.0.1:11434/v1/embeddings，bge-m3 → 1024 维
      ├─▶ 追加到 FAISS: livingmemory.index
      ├─▶ 抽出原子写入 memory_atoms（带 TTL）
      └─▶ 抽出实体与关系写入 graph_* → livingmemory_graph.index
```

FAISS 索引实测：`livingmemory.index` 316.7 KB / 1024 维 / 79 条；`livingmemory_graph.index` 284.6 KB / 1024 维 / 71 条。向量提供方指纹反解确认是 `大肥鱼记忆-本机`（bge-m3）。

## 召回链路

```
用户发来一句话
      │
      ▼
同时启动两条路
      ├─ 文档路 ──┬─ BM25 关键词（jieba 分词）
      │           └─ 向量检索 livingmemory.index
      └─ 图谱路 ──┬─ FTS5 trigram
                  └─ 向量检索 livingmemory_graph.index
      │
      ▼
RRF 融合（文档 0.65 + 图谱 0.35 + 双命中加 0.08）
      │
      ▼
原子过滤（只留未过期且 active 的事实）
      │
      ▼
top_k 10 条拼进上下文，套上 memory_injection_header 的规则
      │
      ▼
大模型生成回复
```

关键配置（`assets/config-templates/livingmemory.json` 已包含）：

| 项 | 值 | 含义 |
|---|---|---|
| `recall_engine.top_k` | 10 | 每次最多注入 10 条 |
| `fusion_bm25_weight` | 0.5 | BM25 与语义各半 |
| `fusion_agreement_bonus` | 0.25 | 两路一致再加分 |
| `recent_memory_count` / `recent_memory_max_age_hours` | 2 / 72 | 最近 72 小时内最多 2 条总带进去 |
| `min_similarity_for_retrieval` | 0.2 | 低于 0.2 不召回（2026-11-30 由 0.0 收紧） |
| `rerank_enabled` | false | 重排是关的 |
| `reflection_engine.summary_trigger_rounds` | 20 | 攒满 20 轮才总结 |
| `memory_consolidation.enabled` / `trigger` | true / daily | 每天归纳（2026-11-30 开启） |
| `memory_consolidation.keep_original` | archive | 归纳后原文归档，不删除 |
| `agent_tools.enable_memorize_tool` | true | 显式记忆工具开 |
| `agent_tools.enable_recall_tool` | true | 显式召回工具开 |
| `forgetting_agent.auto_archived_enabled` | true | 清理走归档，不真删 |
| `backup_settings.keep_days` | 30 | 备份保留 30 天 |
| `memory_dedup.similarity_threshold` | 0.92 | 相似度超 0.92 就合并 |

## 3.7 会不会串人（最关键的一条）

`filtering_settings.memory_scope_mode` 是 `global`：79 篇记忆全部属于同一召回池，无论私聊还是访客，池子是同一个。

她分得清人，靠的是注入提示 `prompts/memory_injection_header.txt`（原文）：

> - 以下记忆是你（大肥鱼）与所有联系人共享的完整记忆库，包含你与不同人各自的对话。
> - 每条记忆都有它的"对象"：正文里出现的主人公称呼指各自具体的人，不代表当前和你说话的人。
> - `<OWNER_QQ>` 永远是你的主人，记忆里的"主人、爸"一律指他；当前对话者是谁以本条消息附带的身份说明为准，两者未必是同一个人。
> - 向当前对话者提起别人的记忆时，用"和XX聊过"的第三人称说法，不要把别人的经历安到当前对话者头上，也不要喊非主人的人"主人/爸"。

开头还有全局规则：记忆是过去的记录，不是当前对话；记忆与用户现在说的话冲突时，永远以当前对话为准。

**诚实说明**：这是提示词层面的隔离，不是数据库层面的隔离。介意这一点就直接把 `memory_scope_mode` 改成分会话隔离，或别让访客接触同一个机器人。

## 遗忘与衰减

| 机制 | 规则 |
|---|---|
| 每日衰减 | 重要度 **-0.01** |
| 访问强化 | 30 天内访问过的，衰减速率打 **0.5 折** |
| 清理线 | **30 天 + 重要度 < 0.3**（走归档，不真删） |
| 原子遗忘 | **7 天**进候选，**30 天**彻底清除 |
| 保护线 | 重要度 **≥ 1.0** 永不衰减（本机目前没有一条达到） |

重要度实测：总体均值 0.607，范围 0.2762–0.8431。情感倾向：positive 50 / neutral 17 / negative 3。

## 风格学习（独立插件，不属于 LivingMemory）

`astrbot_plugin_self_learning` 有自己的库 `messages.db`：raw 1005 条 → 过滤后 920 条 → 学出 804 条「情境 → 表达」模式。每 6 小时一批，攒够 50 条才学，一批最多 200 条。人格自动备份 36 次。

## 嵌入与索引重建

嵌入配置：`大肥鱼记忆-本机`，`openai_embedding`，`http://127.0.0.1:11434/v1`，`bge-m3`，1024 维。换供应商或换模型后，插件算出的 `document_vector_provider_fingerprint` 会变，不一致就触发索引重建。手动确认：

```sql
SELECT value FROM migration_status WHERE key='document_vector_provider_fingerprint';
```

## 速查

| 你要 | 答案 |
|---|---|
| 她记得多少 | documents 79 篇 / 原子 326 / 图谱 629 节点 |
| 检索走哪两路 | 文档 0.65 + 图谱 0.35，BM25 与向量各半 |
| 向量在不在 | 在，`livingmemory.index` 1024 维 79 条 |
| 向量谁算的 | `大肥鱼记忆-本机` bge-m3（指纹已反解确认） |
| 会不会串人 | global 池 + 注入提示区分身份 |
| 会不会忘 | 每天 -0.01，30 天 + <0.3 归档 |
| 完整链路 | 捕获→攒 20 轮→总结→落库→算向量→写 FAISS→建图；读时双路召回→RRF→原子过滤→注入 |
