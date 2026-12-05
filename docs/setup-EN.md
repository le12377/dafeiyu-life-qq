> English translation of [setup.md](setup.md) · [中文版](setup.md)

# Setup

Corresponding tutorial: [《想给大肥鱼完整的一生？DeepSeek 接入 QQ 零基础教程，让她记住你》](https://www.bilibili.com/video/BV1ZSnU6REuC) · 泽轩604 · 20:18

This document covers **only the video's original flow**, in the order of its ten chapters. Anything the video didn't cover — parts added later — is in [../README-EN.md](../README-EN.md).

Each section follows the same format:

- **Original video flow** — the steps as the video gives them
- **This machine** — the corresponding values on this machine

---

## Chapter 1 · Installing the Brain (AstrBot)

**Original video flow**

1. Open the AstrBot releases page in your browser and double-click the installer
2. Windows shows a blue window (SmartScreen) → click "More info" → "Run anyway"
3. The **default** install location is fine
4. Open the launcher after installing → on the left, "**Advanced**" → turn on "**One-click acceleration for mainland China**"
5. Go to "**Component Management**" → click "Download" on **all three components** → wait for the progress bars to finish
6. Click "**Create Instance**" → name it "我的 astrbot" → pick the **latest** version → **leave the port blank** → click "Deploy"
7. Wait for the deployment to succeed (it takes a while)
8. On success it **pops up a set of default backend credentials** → copy them into Notepad

**This machine**

| Item | Value |
|---|---|
| Install location | `<ASTRBOT_INSTALL>` — the video says the default is fine; this machine moved it to the E: drive |
| Launcher | `astrbot-launcher.exe` |
| Instance version | **v4.29.4** |
| Three components | Python **3.10.22** + **3.12.16**, Node **v26.13.0**, uv **0.13.6** |
| Default account | `astrbot` |
| Default password | **24-character** random string generated on first launch, with at least one uppercase, one lowercase, and one digit |

The video doesn't go into the password mechanism, so one extra note: `dashboard.password` stores a PBKDF2-HMAC-SHA256 hash (600,000 iterations, 16-byte salt), so that plaintext string only appears once, in the popup. If you lose it, reset it with an environment variable:

```powershell
$env:ASTRBOT_DASHBOARD_INITIAL_PASSWORD = "新密码"
```

Full steps in [install/astrbot.md](install/astrbot.md).

---

## Chapter 2 · Installing the QQ Login Tool (NapCat)

> ⚠️ **Note (2026-12-05): the NapCat releases page no longer has any downloadable installers (the release list is empty), so the video flow below can't be followed anymore. New users should use the one-click starter (LLBot, see the [README top](../README-EN.md) / [v1.4 release](https://github.com/le12377/dafeiyu-life-qq/releases)); the rest of this chapter is kept as a record of the original video flow and this machine's actual setup (this machine still runs NapCat.52230.Shell).**

**Original video flow**

1. Search for `napcat` in the search box → open the releases page
2. Find the **OneKey** **Windows one-click package**
3. After downloading, it's a zip → right-click "Extract All" → change the directory to the **NapCat folder on the D: drive** → click Extract
4. After extracting, double-click **`NapCatInstaller.exe`** inside
5. The installer automatically downloads QQ from Tencent's official site and sets up the NapCat environment
6. When the interface says "Installation complete", you're done

The video specifically notes: **it installs a QQ meant for the alt account, and won't affect the main account you normally keep logged in on this computer**.

**This machine**

| Item | Value |
|---|---|
| Install location | `NapCat.52230.Shell` on the Desktop (the video suggests the D: drive; this machine put it on the Desktop) |
| Built-in QQ | **9.9.33-52230** |
| Installer | `NapCatInstaller.exe` |
| Releases page | https://github.com/NapNeko/NapCatQQ/releases |
| Asset name | `NapCat.Shell.Windows.OneKey.zip` |

The video doesn't say this, but watch out: the extraction path **must not contain Chinese characters or spaces**, or the hook-injection step is likely to fail.

Full steps in [install/llbot.md](install/llbot.md).

---

## Chapter 3 · Applying for Two API Keys

**Original video flow**

Preparation: a DeepSeek Open Platform account + a Volcengine account.

**DeepSeek's key:**

1. Search for "DeepSeek 开放平台" in your browser and pick the official result
2. Log in with your phone number → open the console
3. Take a look at the top-up page first — **topping up a little is enough to try it out**
4. In the left menu, "**API keys**" → create a new key
5. The name can be anything (the video fills in "大肥鱼")
6. This string is the API key — it **only appears in full once** → click Copy → paste it into Notepad

**Doubao voice's two items:**

1. In the Volcengine Doubao voice console, get the **app id** and **access token**
2. The video specifically warns: **the API key from Volcengine Ark won't work** — don't grab the wrong one
3. Save both in Notepad

The video's own words: an API key "is like an access card — the program uses it to call the model, and you're charged by usage. If someone else gets your API key, it's the same as them being able to spend your balance. **Keep it to yourself, and never send it to anyone**".

Doubao voice billing: charged by duration; each voice message is two or three seconds, so it works out to **a few cents**. Downside: generating a voice message takes a bit — about **20+ seconds** of waiting.

**This machine**

| Item | Value |
|---|---|
| DeepSeek key | Redacted; the endpoint is uniformly written as `<YOUR_API_BASE>` in the configs — replace it with your own |
| Voice | **Doubao wasn't used**; replaced with local Breeze-TTS-2 — a choice outside the video, see [../README-EN.md](../README-EN.md) |
| Extra providers | nvidia / openai / anthropic also configured as backups |

**Adding a free NVIDIA key (optional):**

The two nvidia models above (nemotron-3-ultra-550b for text, nemotron-3.5-super-vl-120b for vision) run on NVIDIA's officially hosted free API — free all year, no card required. Four steps:

**Step 1: Create an account**

1. Open build.nvidia.com in your browser
2. Click "Sign In" at the top right (or "Create an Account" if you don't have one)
3. Enter your email → set a password → sign up, which also joins the NVIDIA Developer Program (free)
4. Click the verification link in your email
5. If the page asks for phone verification: enter your mobile number → type in the SMS code; if it never arrives, wait a while instead of resending over and over
6. No card and no ID check anywhere in this flow

**Step 2: Generate an API key**

1. Once logged in, open build.nvidia.com/settings/api-keys (or click "Generate API Key" on any model page — same place)
2. Click "Generate API Key" → give it a name (for example "Dafeiyu") → set the expiration to **Never**, or the key will stop working when it expires
3. Click "Copy Key" and paste it into Notepad right away
4. The key starts with `nvapi-` and is **only shown in full once** — close the page and it is gone
5. Same rule as the DeepSeek key: it is an access card, anyone holding it can spend your quota, **never send it to anyone**

**Step 3: Add it to AstrBot**

1. Open the AstrBot backend → on the left, click "Model Providers" → go to "Chat"
2. Click "Add Provider" → pick the OpenAI-compatible type (`openai_chat_completion`)
3. Set the endpoint to `https://integrate.api.nvidia.com/v1`
4. Paste the `nvapi-` key from Notepad into the API key field
5. ⚠️ **After filling in the key, first click "Save Config" at the top**
6. Then click "Get Model List" — the list will include `nvidia/nemotron-3-ultra-550b-a55b` and `nvidia/nemotron-3.5-super-vl-120b-a12b`
7. Pick `nvidia/nemotron-3-ultra-550b-a55b` as the chat model → click Save
8. Then go to "Config File" → open "Model" under AI → switch the **chat model** to ultra-550b and the **image description model** to super-vl-120b → click the little **floppy-disk icon** in the bottom right to save

**Step 4: Verify it works**

1. First check the list: run `curl https://integrate.api.nvidia.com/v1/models -H "Authorization: Bearer $NVIDIA_API_KEY"` — 30 models come back, both of them in it, and the key works
2. Then ask one question: the text model answered a one-sentence question, costing 61 tokens
3. Then send a picture: the vision model described Dafeiyu's selfie accurately
4. Note that the vision model reasons before answering, so a small `max_tokens` gets eaten by reasoning — 200 was not enough to produce a word, 1024 worked

Free quota (as published): 40 requests per minute, 10,000 per day.

---

## Chapter 4 · Creating the Bot

**Original video flow**

1. Type the AstrBot backend address into your browser (the exact address is in the companion docs)
2. Log in with the default credentials from Chapter 1
3. The system **forces you to set up an account** → switch to your own account → set a somewhat complex password
4. Go to the backend → on the left, "**Bot**" → click "Create Bot"
5. Expand the message platform type → pick **OneBot v11**
6. Name it "大肥鱼" → check "Enable"
7. Reverse WebSocket → **fill in the host as shown on screen** → **leave the port at the default 6199**
8. Type your own password as the reverse WebSocket **token** — this is the passphrase NapCat will need to match later. **Write it down and keep it**
9. Check everything and click Save → the list will show "大肥鱼 正在运行"

**This machine**

`config/astrbot/platform.json`:

```json
{
  "id": "大肥鱼",
  "type": "aiocqhttp",
  "enable": true,
  "ws_reverse_host": "127.0.0.1",
  "ws_reverse_port": 6199,
  "ws_reverse_token": "<REDACTED>"
}
```

The adapter is just named "大肥鱼", and session IDs look like `大肥鱼:FriendMessage:<QQ号>`.

---

## Chapter 5 · Binding a Model

**Original video flow**

1. On the left, click "**Model Providers**" → go to "Chat"
2. Click "Add Provider" → pick **DeepSeek**
3. Paste the key from Notepad into the API key field
4. ⚠️ **After filling in the key, first click "Save Config" at the top**
5. Then click "Get Model List" — the list pulls two models
6. Pick the **cheap and fast DeepSeek flash** → click Save
7. Then go to "Config File" → open "Model" under AI
8. Switch both the **chat model** and the **image description model** to DeepSeek flash
9. Click the little **floppy-disk icon** in the bottom right to save

**This machine**

`config/astrbot/cmd_config.json`, with **7** providers in the pool (5 chat + 1 embedding + 1 voice):

| id | Type | Actual call count |
|---|---|---|
| `deepseek-responses/deepseek-v4.1-flash` | Chat | 599 (before migration) |
| `nvidia/nvidia/nemotron-3-ultra-550b-a55b` | Chat | 413 (Agent main loop) |
| `dp/deepseek-v4.1-flash` | Chat | 140 (after migration) |
| `openai-responses/gpt-6.1-sol` | Chat | 70 |
| `anthropic/claude-opus-5.5` | Chat | 11 |
| `nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b` | Chat + vision | 2 |
| `大肥鱼记忆-本机` | Embedding | For memory, see Chapter 9 |
| `大肥鱼语音-Breeze` | TTS | For voice, see [../README-EN.md](../README-EN.md) |

The video only teaches "one DeepSeek provider". This machine added three backup routes — nvidia / gpt / claude — and handed the Agent main loop to nemotron on its own. That part is outside the video; see the README.

The two nvidia models above use the free NVIDIA API (see the new section in Chapter 3 for the key). Verified 2026-12-02: both models work; the chat model is ultra-550b and the image description model is super-vl-120b; the vision model reasons before answering, so give `max_tokens` 1024.

---

## Chapter 6 · Connecting It All (Log In the Alt Account + Link Up)

> New users: install the QQ adapter with the one-click starter (LLBot, see the note in Chapter 2) before following this chapter; below is the video's NapCat flow plus this machine's actual setup.

**Original video flow**

**Logging in the alt account:**

1. Open the **show folder** in the NapCat directory on the D: drive
2. Double-click the napcat script to run it
3. Click "Run" on the security warning
4. A **QR code** appears → scan it with the **alt account** logged in on your phone
5. It refreshes the login data, and the alt account is online
6. ⚠️ **Don't close this black window** — just minimize it normally. Close it and your DeepSeek goes offline with it

**Getting NapCat connected to AstrBot:**

1. The black window shows NapCat's backend address → copy it into your browser
2. Click "**Network Config**" on the left → click "New" → pick **WEBSOCKET client**
3. Turn on "Enable"
4. Name it `astrbot`
5. **Fill in the URL as shown on screen** — ⚠️ the colon must be an **English punctuation mark**, and the **trailing slash at the end must not be dropped**
6. Fill in the password/token you made up earlier
7. Change both the **heartbeat interval** and the **reconnect interval** to **1000**
8. Click Save
9. Go back to the AstrBot backend, "**Data & Logs**" → search the logs for "**适配器已连接**"
10. If you can see that line, all three pieces are successfully linked
11. Send the alt account a casual message from the main account — if it sends and receives normally, the basics work

**This machine**

Two ways to connect, pick one; this machine uses **AstrBot as the server, with NapCat connecting to it**. So in this machine's `napcat_protocol_<QQ号>.json`, the network config is **all off**:

```json
{ "enable": false, "network": { "httpServers": [], "websocketServers": [], "websocketClients": [] } }
```

Don't be fooled into thinking it's not connected — the connection is established by AstrBot; NapCat doesn't need a client config.

**Verification**: in the NapCat directory, `quick-login.log` contains lines like `接收 <- 私聊` and `发送 -> 私聊`.

---

## Chapter 7 · Locking Down (Must Be Done Before Tuning the Persona)

**Original video flow**

The video's own words: without locking down, "as soon as someone adds the alt account as a friend or pulls it into a group, it will answer anyone, all the chat costs land on you, and some people can even fish your personal information out of it".

1. Go to the AstrBot backend, "Config File" → find "**Access Control**"
2. Make sure "**Enable Whitelist**" is on
3. Fill the whitelist ID list with the **main account's session ID**
   - How to get it: send `/sid` to the alt account from the main account; it replies with a string of code — just copy it in
4. Click "Save Config"
5. In "**Admin IDs**", click "Add more" → fill in the main account's QQ number → Save
   - The video's words: "Admins have the highest control permissions — **this can only be yours**"
6. Finally, the "**Use Computer**" permission is generally left **off** by default
7. Go to "Config File" → open "**Capabilities**" under AI → look at the "Runtime environment" row under "Computer Use"
   - The default is "**No environment allowed**" — that way it can only chat; it can't read files on your computer or run commands

**This machine**

`config/astrbot/cmd_config.json`:

```json
{
  "platform_settings": {
    "enable_id_white_list": true,
    "id_whitelist": [
      "大肥鱼:FriendMessage:<OWNER_QQ>",
      "大肥鱼:FriendMessage:<GUEST-A>",
      "大肥鱼:FriendMessage:<GUEST-B>"
    ]
  },
  "admins_id": ["<OWNER_QQ>"]
}
```

The video says "the whitelist only takes the main account"; this machine added two visitor accounts — a change made later, see the README.

Computer use on this machine is tiered **by role** (the video says off by default; this machine changed it to tiers):

```json
{
  "computer_use_require_admin": true,
  "computer_use_local_permissions": {
    "member": { "allow_execution": false, "allow_network": false, "filesystem_scope": "none" },
    "admin":  { "allow_execution": true,  "allow_network": true,  "filesystem_scope": "host" }
  }
}
```

Regular members can't do anything; the admin (you) can run commands, access the network, and read/write the whole disk.

---

## Chapter 8 · Importing the Config Pack (Persona + Sticker Packs + Voice)

**Original video flow**

The video author tuned the persona, plugins, sticker packs, and all the parameters, and packaged them into a config pack. The download link is in the companion docs.

1. Extract the config pack
2. **Make sure AstrBot is running**
3. Double-click "导入大肥鱼" in the config pack
4. The window asks you item by item:
   - **Backend address**: usually already filled in by default — just press Enter
   - **Backend account and password**: enter the ones you set in Chapter 4
   - **Main QQ account**: fill in yours. The video's words: "**it will only recognize this number as its owner**"
   - **Memory**: pick **0** for this step (the next chapter installs it)
   - **Voice**: just press Enter — that selects **Doubao**
   - Paste in the **app id and access token** from Chapter 3, one after the other
5. The Doubao voice plugin comes with the import tool, so there's no need to set it up in the backend
6. ⚠️ **The first run downloads plugins and hundreds of sticker images** — wait a few minutes
7. When it finishes, it lists whether each item succeeded
   - If any item has a cross next to it, just double-click again following the prompt on that line
8. Finally, send it a **`/reset`** in QQ to clear that customer-service conversation
9. Then say anything to it — the replies should be fairly normal by now
10. Its replies come with sticker packs — the pack includes two sets: **157 blue Dafeiyu stickers** + **174 DeepSeek fan-art stickers**
11. Voice works normally too

**What it becomes after installation** (the video's own words):

- It comes to talk to you on its own — the video author set it to **not come to you between 1 AM and 7 AM**, which you can change yourself
- Tell it something important to remind you of, and it **first asks exactly which day and time**, then sets its own alarm and calls you when the time comes
- Want it to post a QQ Zone status or change its signature? **Just tell it directly**
- Want to hear it sing? **Just ask it to sing**
- The config pack leaves "**have it post a QQ Zone note by itself every evening**" **off by default**; the docs leave a switch for it if you want it on

**This machine**

| Item | Value |
|---|---|
| Persona | **3,431 characters**, full text [config/personas/大肥鱼.system_prompt.md](../config/personas/大肥鱼.system_prompt.md) |
| Sticker packs | The video says two sets, 157 + 174; this machine actually has **3 packs, 763 images** (added the 410-image official pack) |
| Silent hours | **1–7 AM** no proactive messages (same as the video) |
| Voice | **Switched to local Breeze**, not Doubao (a choice outside the video) |

---

## Chapter 9 · Installing Memory

**Original video flow**

**Why it forgets** (the video's own words):

> AI forgets easily because every time it replies, it has to read the whole history from the start. Once the conversation gets long, the context runs out of room, and it quietly throws away the earlier records. And if you happen to clear the chat window, it forgets everything you ever talked about on the spot and treats you as a stranger.

**The fix**: install a memory plugin — the equivalent of **handing it a little notebook**, which it flips through before every reply.

There's something called an "**embedding model**" — it turns what you say into a string of number coordinates, so sentences that mean similar things sit close together, and it can follow the thread to the matching note.

**Two ways to connect it — pick one:**

**Option 1: Run it locally on your own computer (Ollama)**

1. Search `ollama` in your browser → open the official site → click Download → install
2. Upside: completely free, no internet needed, private conversations stay on your computer
3. Downside: it takes memory; the installer is **1.5 GB**, and you still have to pull the model afterwards, which takes more of your machine
4. Once installed, open PowerShell and **one command** pulls the model down

**Option 2: Use SiliconFlow**

1. Search for "硅基流动" in your browser → register and log in
2. In the "Model Plaza", search `BGE-M3`
3. You'll see the `BAAI BGE-M3` marked **1024 dimensions**
4. Click "API Key" on the left → create a new key
5. Write the description as "大肥鱼的记忆" → copy it out once created
6. The platform marks this model as **free**

**Double-click "导入大肥鱼" again after installing:**

1. Answer the earlier items the same way as in Chapter 8
2. ⚠️ **Don't pick 0 for voice** — picking 0 turns voice off
3. **Pick 1 or 2 for the memory step** (if you pick 2, fill in the SiliconFlow key)
4. This time it's fast — it skips anything already installed on its own

**This machine**

Picked **Option 1** (local Ollama):

```json
{
  "id": "大肥鱼记忆-本机",
  "type": "openai_embedding",
  "embedding_api_base": "http://127.0.0.1:11434/v1",
  "embedding_model": "bge-m3",
  "embedding_dimensions": 1024,
  "embedding_api_key": "ollama"
}
```

| Item | Value |
|---|---|
| Ollama version | **0.40.14** |
| Model | `bge-m3`, **1.2 GB**, 1024 dimensions, 8K context |
| Memory plugin | LivingMemory **2.8.2** |
| Memory volume | 79 episodic memories, 326 atoms, 629 nodes, 2261 edges |

This machine's **full pipeline works**: both FAISS indexes are there (`livingmemory.index`, 1024 dims, 79 entries; `livingmemory_graph.index`, 1024 dims, 71 entries), and reverse-solving via `document_vector_provider_fingerprint` confirms they were computed by `大肥鱼记忆-本机` (bge-m3). Ollama is a service in step 5 of the pipeline, and like AstrBot/NapCat/ComfyUI it runs in the background permanently; the installer registers it to auto-start at boot.

Episodic memory stopped for two days, 11-05 and 11-06 daytime, but **another entry was written at 11-06 20:55** (importance 0.78), and the index grew from 70 to 71 in sync — the pipeline is intact. See [memory.md](memory.md), Section 4.

The full pipeline (seven write steps + two read paths) is in [memory.md](memory.md), Section 3.

---

## Chapter 10 · Hand It to an AI Helper

**Original video flow**

If your computer already has an AI helper that can operate the system (for example, **DeepSeek Harness**), most of the clicking around above **can be done by it instead**.

How: paste the author's **prompt straight to it**. The prompt has four parts:

| Part | What it does |
|---|---|
| Part 1 | Wire up AstrBot, NapCat, and DeepSeek from scratch, and set up the security permissions |
| Part 2 | Automatically import Dafeiyu's config |
| Part 3 | Install the memory module |
| Part 4 | Help you change her personality |

Once sent, the AI helper operates on your screen.

**Timed in the video**: importing the config pack took **just over 2 minutes**, installing memory **6 minutes**, changing the personality **under 4 minutes**.

**You still have to step in manually**: logging into QQ, confirming Windows popups, and the API keys for the open platforms.

**This machine**

This archive itself is the product of that "AI helper does it" path — compiled by DeepSeek Harness after reading all the configs on this machine.

---

## Frequently Asked Questions (Q&A from the video)

**Where do I change the personality and the way she talks**

It's written in the backend's **persona settings** — a passage of ordinary **plain language**. Just edit that text directly. Or have your AI help you change it.

**Stickers or voice coming too often / too rarely**

Each has its own **frequency** parameter, and the docs have a comparison table — adjust using that.

**Doubao is too slow or you don't want to pay**

Run the import tool again and **pick Edge for voice** — it's free, at the cost of a somewhat robotic voice.

**Changed the persona but nothing changed in QQ**

If sending a command doesn't do it, check the backend's **image generation config**: this conversation might be **bound to a different config on its own**.

**The two most typical errors**

| Symptom | Cause | Fix |
|---|---|---|
| **403** while deploying | The acceleration mirror redirect was blocked | Click retry; if it still fails, **turn off one-click acceleration** and deploy again |
| Backend **won't connect** | The reverse WebSocket address is wrong | Check three things: whether the colon became a **Chinese colon**, whether the **trailing slash is missing**, and whether the **tokens match on both sides** |
| NapCat frequently **`[KickedOffLine]`** | The Zone plugin fetches cookies too often, or the proxy IP keeps changing | If you don't use Zone, disable it, or set `cookie_ttl: 21600`, `read_prob: 0`; route the proxy for `QQ.exe`/`qq.com`/`127.0.0.1` as `DIRECT`; set the heartbeat to `30000` |

**No GPU / want a quick cloud image-and-voice trial (optional)**

If you don't want to download 15+ GB of image and voice models on this machine, merge [`config/astrbot/mcp_server.agensi.example.json`](../config/astrbot/mcp_server.agensi.example.json) into AstrBot's `mcp_server.json` to connect Agensi-hosted tools via `mcp-remote` (FLUX, GPT Image, Nano Banana, ElevenLabs, MiniMax, etc.).

**Cost**

Generally **private chats are cheaper**; pulling it into a group or sending it images to look at costs **a bit more**. You can see each day's spending in the DeepSeek console.

**Can it connect to other platforms** (the video says none of these three were actually tested)

| Platform | Situation |
|---|---|
| Douyin DMs | AstrBot has a plugin, but in practice **a phone-number verification pops up after about 10 minutes** |
| Bilibili | Risk controls tightened; logging in an alt account requires real-name verification, and the author never got it working |
| WeChat | The official channel only lets you chat with it one-on-one — **no voice messages, and it can't come to you on its own**; desktop emulation triggers WeChat's risk controls and may throttle or drop the login |

---

## That's the End of the Tutorial

The video's ten chapters end here. It stops at "can chat, can remember, has sticker packs, has voice".

This machine later added quite a few things on top — local voice replaced Doubao, local image generation was added, 5 patch plugins were written, the sticker packs grew to 763 images, and the persona was rewritten from the config-pack version into 3,431 characters. **None of that is in the video** — it's all in:

👉 [../README-EN.md](../README-EN.md)

Install details (the full commands, parameters, and pitfalls for each step) are in [install/README.md](install/README.md).
