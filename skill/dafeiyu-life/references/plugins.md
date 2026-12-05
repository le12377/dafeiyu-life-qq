# 插件清单

> 来源：仓库 `config/plugins/PLUGIN_LIST.json`，共 20 个插件。第三方插件保留各自的作者与许可；`le12377` 自写的 3 个修复插件（`tts_wav_fix`、`local_media_uri`、`meme_marker_fix`）与 `zexuan604` 的 2 个配套插件（`dafeiyu_clean`、`dafeiyu_signature`）共 **5 个内置插件**均已随包附带在 `assets/custom-plugins/`（仓库主路径 `config/custom-plugins/`）。

| 插件 | 版本 | 作者 | 作用 |
|---|---|---|---|
| astrbot_plugin_anima_master | 0.9.3 | YayiMiko | 接本地 ComfyUI / Anima 工作流：生图、提示词优化、法术解析、图片反推 |
| astrbot_plugin_bilibili_shixun | v0.11.1 | yuease | 直连 B 站：免登录关键词搜索、聊天订阅、QQ 扫码、来源采集、个人简报 |
| astrbot_plugin_biliread | v1.2.0 | SodaCode & CodeBuddy & GLM-5 | 让 AI 理解 B 站视频，给出符合人设的自然回复 |
| astrbot_plugin_dafeiyu_clean | v0.1.0 | zexuan604 | 发出去之前删掉模型偶尔漏出来的内部标签（system_reminder、DeepSeek 的 DSML 工具调用标记），聊天记录里也一起清掉 |
| astrbot_plugin_dafeiyu_signature | v0.1.3 | zexuan604 | 让机器人自己改 QQ 个性签名：主人用大白话叫她改，或她心情变了自己改（一天最多自己改两次） |
| astrbot_plugin_image_companion | 0.4.5 | menglimi | 陪伴插件的生图、改图、参考图库与多后端扩展 |
| astrbot_plugin_irmia_vision | 1.1.8 | 伊尔弥亚 | 为 Agent 提供主动读图能力（而非被动式框架注入），读图结果落库存储，避免重复调用 VL 模型并保护上下文 |
| astrbot_plugin_listen_music | 0.1.3 | 57Darling02 | Bilibili 单源搜索、语音听歌与文件下载 |
| astrbot_plugin_livingmemory | 2.8.2 | lxfight | 长期记忆：完整记忆生命周期（v2.0 重构版）。配置见 `assets/config-templates/livingmemory.json`，机制见 `memory-system.md` |
| astrbot_plugin_llm_balance | v1.4.3 | XTsat | 查询各大模型平台余额，支持批量查询多个令牌 |
| astrbot_plugin_local_media_uri | v0.1.0 | le12377（自写，已随包附带） | 大语音（>3MB）改走本地 `file://` URI 发送，避免先转 WAV 再 base64 撑爆 NapCat 反向 WS 的 50MB 上限 |
| astrbot_plugin_matsuko_cover | v2.13.0 | Matsuko | AI 翻唱插件（RVC、SVC-Fusion、SoulX-SVC 参考音色、QQ 音乐、本地音频） |
| astrbot_plugin_meme_marker_fix | v0.1.0 | le12377（自写，已随包附带） | 模型偶尔把表情包标记写成半截（`&&happy` 少了收尾），导致 QQ 里露出标记文字、表情包发不出去。这个插件在历史、回复里一起修掉 |
| astrbot_plugin_private_companion | 6.5.6 | menglimi | 可独立运行的 AstrBot 陪伴核心；记忆核心缺失时相关能力降级，可选扩展缺失时对应功能关闭 |
| astrbot_plugin_proactive_chat | v1.2.6 | DBJD-CR | 让 Bot 在私聊和群聊里发起主动消息：上下文感知、持久化数据、动态情绪、免打扰时段、TTS 集成 |
| astrbot_plugin_qzone | v3.2.0 | Zhalslar | QQ 空间对接：查看/点赞/评论说说、自动发说说、AI 写说说、表白墙投稿与审核 |
| astrbot_plugin_self_learning | 4.4.5 | NickMo, EterUltimate | 风格学习：从聊天记录学「情境 → 表达」模式，有自己的库，与 LivingMemory 独立 |
| astrbot_plugin_tts_wav_fix | v0.2.0 | le12377（自写，已随包附带） | 修 Breeze 流式 TTS 的两个毛病：WAV 头长度字段 0xFFFFFFFF、句尾提前 EOS 吞字（换 seed 重生成） |
| astrbot_plugin_web_search | 1.0.0 | ayacyann | 联网搜索 |
| meme_manager | 5.2.10 | anka | 表情包管理 |

## 最关键的四个

1. **livingmemory**（记忆）—— 没有它就没有长期记忆。配置与机制见 `memory-system.md`。
2. **anima_master**（生图）—— 没有它就没有本地 ComfyUI 出图。配置见 `assets/config-templates/anima_master.json`，链路见 `image-generation.md`。
3. **tts_wav_fix + local_media_uri**（语音能正常发）—— 没有它俩，语音在 QQ 里时长乱跳、放一半停、大语音直接断连。机制见 `voice-tts.md`。
4. **dafeiyu_clean**（别露馅）—— 模型偶尔漏内部标签，没有它，QQ 里会看到 `system_reminder` 之类的东西。

其余插件（B 站、空间、翻唱、主动聊天、风格学习、联网搜索）都是可选的，按需要装。
