# X 平台单个视频下载失败诊断报告

- 测试链接：https://x.com/ignis_fatum/status/2119085895156486431?s=20
- 测试时间：2026-11-17
- 结论：**不是下载器 bug，也不是 yt-dlp 版本问题，也不是网络问题。该推文被 X 标记为「敏感/成人内容（sensitiveMedia）」，未登录（游客令牌）访问时 X 只返回被模糊处理的占位墓碑（BlurredMediaTombstone），不返回任何视频媒体信息。** 其他 X 视频能正常下载，是因为它们是公开推文，游客令牌可以直接拿到 Tweet JSON。

---

## 1. 复现（使用下载器内部完全一致的 yt-dlp 命令）

下载器 `DownloadThread.run()`（`video_downloader.py:1641`）与 `_apply_base_yt_dlp_safety()`（`video_downloader.py:2801-2829`）拼接出的探测命令为：

```
yt-dlp --ignore-config --no-cache-dir --windows-filenames --trim-filenames 128
       --remote-components ejs:github --ffmpeg-location <程序目录>
       --dump-json --list-subs --no-playlist <URL>
```

执行结果（exit 1）：

```
[twitter] Extracting URL: https://x.com/ignis_fatum/status/2119085895156486431?s=20
[twitter] 2119085895156486431: Downloading guest token
[twitter] 2119085895156486431: Downloading GraphQL JSON
ERROR: [twitter] 2119085895156486431: No video could be found in this tweet
```

程序随后走的正是 `video_downloader.py:4340-4376` 的 X 平台错误分支，打印 `_analyze_x_platform_no_video_error()`（`video_downloader.py:2871-2896`）里那 5 条「可能原因」，最后报「下载失败」。

## 2. 根本原因（X 侧返回的实际数据）

### 2.1 游客令牌拿到的 GraphQL 结果

`--write-pages` 抓到的原始响应（`_https_-_x.com_i_api_graphql_...TweetResultByRestId...dump`）：

```json
{"data":{"tweetResult":{"result":{"__typename":"TweetTombstone"}}}}
```

注意：`result` 里**连 `tombstone` 字段都没有**。yt-dlp 的 Twitter 提取器逻辑：

- `yt_dlp/extractor/twitter.py:1084-1086`：只有 `'tombstone' in result` 时才会抛出带原因的 `Twitter API says: ...`；
- 本例 `tombstone` 字段缺失 → 落到 `twitter.py:1348-1377`，`videos` 为空 → `raise_no_formats('No video could be found in this tweet')`（`twitter.py:1377`）。

所以程序只能看到「这条推文没有视频」这一句误导性的错误，而看不到真正原因。

### 2.2 推文页面里内嵌的完整数据（真实原因）

抓取 `https://x.com/ignis_fatum/status/2119085895156486431` 的 HTML，内嵌的 GraphQL 结果里明确写着：

```json
{"tweetResult":{"result":{"__typename":"TweetTombstone",
  "tombstone":{"__typename":"BlurredMediaTombstone",
    "blurred_image_url":"https://pbs.twimg.com/media/GxJIrSUagAAK-ZP?format=jpg&name=240x240",
    "text":{...}}}}}
```

以及页面元数据：

```
metadata: { status:"unavailable", reason:"sensitiveMedia",
            authorName:"paralel_universe", screenName:"ignis_fatum", ... }
```

页面 `<meta property="og:description">`：

> Age-restricted adult content. This content might not be appropriate for people under 18 years old.
> **To view this media, you'll need to log in to X.**

即：**该推文被标记为年龄限制/敏感媒体，X 要求登录才展示媒体**；未登录时只有一张模糊占位图，媒体清单（extended_entities）被整段剔除，所以 yt-dlp 无法解析出任何格式。

### 2.3 排除「推文不存在 / 被删除 / 账号问题」

| 探测 | 结果 | 说明 |
|---|---|---|
| `cdn.syndication.twimg.com/tweet-result?id=2119085895156486431` | `{"__typename":"TweetTombstone","tombstone":{}}` | 推文存在，但被墓碑化 |
| `...?id=2119085895156486430`（不存在的 ID） | HTTP 404 | 对比：真不存在的推文是 404，不是墓碑 |
| `...?id=20`（公开推文） | 完整 Tweet JSON（jack 的 "just setting up my twttr"） | 对比：公开推文游客可直接拿到 JSON |
| `https://x.com/ignis_fatum` 账号页 | 正常返回 `paralel_universe (@ignis_fatum)` | 账号正常，非冻结/受保护 |

推文本身也真实存在：创建时间 2026-11-07 15:13:42 UTC，作者 @ignis_fatum（paralel_universe）。

### 2.4 视频确实存在，而且媒体直链匿名可下载

通过第三方解析 API（api.fxtwitter.com）拿到该推文的媒体信息：

- 媒体 ID：`2119080958947176448`（amplify_video）
- 时长 6.133s，576×1024，H.264/AAC
- 格式：320×568（632k）、480×852（950k）、576×1024（2176k）三个 mp4，外加 m3u8 播放列表
- 原始发布者：@POchmanek（Paweł Ochmanek）——这是转发/引用链上的原视频

直接用 `video.twimg.com` 的 mp4 直链下载（不带任何 Cookie）：

```
[download] 100% of 793.30KiB in 00:00:02
```

ffprobe 校验结果：`h264 576x1024` + `aac`，`duration=6.199728`，文件 812,335 字节。

**这说明：被锁住的只是「推文条目的可见性」，CDN 上的媒体文件本身是公开可取的。** 只要拿到带登录态的 Tweet JSON，yt-dlp 就能正常解析并下载。

## 3. 为什么其他 X 视频都正常

公开推文 → 游客令牌 GraphQL 返回完整 `Tweet` 对象 → `extended_entities.media` 里有 `video_info.variants` → yt-dlp 正常出格式 → 下载成功。
本推文 → `TweetTombstone`（敏感媒体）→ 没有任何媒体字段 → 报 "No video could be found in this tweet"。

与 yt-dlp 版本无关：yt-dlp 无论新旧都必须拿到 Tweet JSON 才能解析；本例是 X 在 API 层就不给数据。当前捆绑的 `yt-dlp.exe` 是 **2026.10.26**（文件版本），测试用的 Python 模块是 2026.08.19，二者在本例行为一致。

## 4. 顺带发现的两个代码问题（非本次失败的原因，但建议修）

### 4.1 「切换 API 模式重试」是空转，等于同一条命令重试 3 次

`_retry_x_platform_with_different_api()`（`video_downloader.py:2898-2927`）设置了 `self.x_api_retry_mode`（syndication → graphql → legacy），但全文件检索显示 `x_api_retry_mode` 只在 :2904、:2911、:2924 三处出现，**构建 yt-dlp 命令的地方从未读取它**。因此「尝试不同 API 模式」实际是三次完全相同的失败调用，只是日志里换了名字，白白多耗 1~2 分钟并误导用户。

### 4.2 X 的 Cookie 解析会串到别的平台

`cookies/` 目录里只有 `www.facebook.com_cookies.txt`、`www.youtube.com_cookies.txt`，**没有 `x.com_cookies.txt`**。
`_resolve_internal_cookie_for_url()`（`video_downloader.py:1595-1619`）在找不到同域 Cookie 时会回退到「最新的内部 Cookie 文件」（当前是 2026-11-17 15:11 的 YouTube Cookie），再经 `_attach_internal_cookie()`（:1621-1637）作为 `--cookies` 传给 yt-dlp。跨域 Cookie 不会被发送到 x.com（yt-dlp 按域过滤），所以无害，但对 X 来说毫无意义；`_probe_x_multi_video()`（:19620-19644）里也有一份同样的回退逻辑。

## 5. 建议的解决方式

1. **给下载器提供 X 登录态（推荐，也是程序已经设计好的路径）**
   在内置浏览器打开 x.com 并登录（用能查看敏感内容的账号，年龄已验证），点 🍪 提取 Cookie，生成 `cookies/x.com_cookies.txt`，再重试该链接。程序在缺 Cookie 时已经提示过这一点（`video_downloader.py:3101`：「ℹ 未检测到内置浏览器Cookie；若为受限视频，请先在内置浏览器登录并点击🍪提取」）。
   > 说明：受限于我没有 X 账号，登录后能成功这条路径**未实测**；但已实测媒体直链匿名可取，且 yt-dlp 在 `_logged_in`（`twitter.py:98`，检查 `auth_token`）时会用带登录态的 GraphQL 拿完整 Tweet 数据，因此该路径预期可行。

2. **改进错误提示（建议做）**
   捕获 `No video could be found in this tweet` 后，程序可再做一次二次判定：请求 `cdn.syndication.twimg.com/tweet-result?id=<id>` 或解析推文 HTML，若命中 `BlurredMediaTombstone` / `reason:"sensitiveMedia"` / `og:description` 含 "Age-restricted adult content"，就直接提示「该推文被 X 标记为敏感/成人内容，需登录 X 才能下载」，而不是列出 5 条无法命中的猜测。

3. **顺手修 4.1 的空转重试**：要么真正让 `x_api_retry_mode` 改变命令（例如分别试 syndication / graphql / legacy 的提取策略），要么删掉这个伪重试，避免误导和浪费。

4. **可选兜底**：若能从其他渠道取得媒体直链（如登录后嗅探），可直接走直链下载——已验证该视频的 CDN 文件匿名可下载。

---

### 附：测试产物

- 证据片段：`.reatmpA/x_evidence.txt`
- 抓包原始响应：`.reatmpA/xprobe/*.dump`
- 直链实测文件：`.reatmpA/xprobe/direct_test.mp4`（812,335 字节，576×1024，6.2s）

---

## 6. 修复记录（2026-11-17）

回滚点：tag `pre-xfix-20261117`（commit 8a124e6，「修复前完整快照」）。

改动文件（单体版与包版**同步改**，因为实际打包运行的是包版 `video_downloader/`）：

| 文件 | 改动 |
| --- | --- |
| `video_downloader.py`（单体版） | 新增 `_diagnose_x_unavailable_tweet()`、重写 `_analyze_x_platform_no_video_error(diagnosis=None)`、删除伪重试、Cookie 不回退、探测逻辑不回退 |
| `video_downloader/threads/download.py` | 同上（包版下载线程） |
| `video_downloader/app.py` | `_probe_x_multi_video()` 去掉「最新任意 Cookie 文件」回退，只按 x.com/twitter.com 精确匹配 |
| `video_downloader/threads/subtitle_preview.py` | 自带的一份 `_resolve_internal_cookie_for_url()` 补上 no-fallback 保护 |

1. **错误提示改为「先探测、再结论」**：新增 `_diagnose_x_unavailable_tweet(url)`，先用 `cdn.syndication.twimg.com/tweet-result?id=<id>` 判定 404 / `Tweet` / `TweetTombstone`，遇墓碑再抓 `https://x.com/i/status/<id>` 页面，按 `Age-restricted adult content` / `BlurredMediaTombstone` / `sensitiveMedia` 与 `These Tweets are protected` 等标记细分为 `sensitive` / `protected` / `not_found` / `no_media` / `tombstone` / `unknown`，然后输出对应结论。本例现在会直接告诉用户：「该推文被 X 标记为敏感/成人内容，需登录 x.com 并提取 Cookie」，而不是原文那 5 条命中不了的猜测。探测会复用下载线程的代理设置，超时 10s / 12s，失败只降级为通用提示，不影响下载失败本身的处理。
2. **删掉伪重试**：`_retry_x_platform_with_different_api()` 已移除（它只改 `self.x_api_retry_mode`、再递归 `self.run()`，命令完全不变）。原先失败后的「再重试 3 次」不再发生，少等 1~2 分钟，日志也不再宣称「正在尝试不同 API 模式」。
3. **Cookie 不再跨平台回退**：`no_fallback_hosts` 增加 `x.com` / `twitter.com` / `t.co`（B站等原有条目保留）；`_probe_x_multi_video()` 的「最新 Cookie 文件」回退删除。现在没有 `cookies/x.com_cookies.txt` 时就是不带 Cookie，日志不会误报已带登录态。
4. **推文 ID 正则放宽**为 `\d{2,25}`，兼容 2006~2008 年的短 ID 老推文。

验证（本机 `QT_QPA_PLATFORM=offscreen`，实测通过）：

- `_diagnose_x_unavailable_tweet` 四类样本分类正确：本例 → `sensitive`（syndication 200 / `TweetTombstone`）；`…/status/2119085895156486430` → `not_found`（404）；`…/status/20` → `no_media`（`Tweet`，无 `video_info`）；无法解析 ID 的链接 → `unknown`。
- Cookie 解析（`cookies/` 只有 youtube 与 facebook 两份）：x.com → `mode=none`；bilibili → `mode=none`；youtube → `mode=direct`（原有行为不变）。
- `py_compile` 四个文件通过；`pytest tests -q` → **273 passed**（`tests/test_vdh_capture_preview.py` 的 9 个 error 是沙箱禁止 pytest 创建/清理临时目录导致的 `PermissionError [WinError 5]`，与本次改动无关）。
- 单体版 `video_downloader.py` 用 `importlib` 单独加载后同样验证通过（`kind=sensitive`、`no_media`、不含 `_retry_x_platform_with_different_api`）。

注意：改动只落在源码。**需要重新打包（`SourceCraft.spec`）才会进入 exe/安装包**；若直接用 `run_dev.bat`（`python -m video_downloader`）运行则可立即生效。另：本例的根治办法仍是给 X 登录态（`cookies/x.com_cookies.txt`），本次修复只保证失败时给出准确原因与指引。
