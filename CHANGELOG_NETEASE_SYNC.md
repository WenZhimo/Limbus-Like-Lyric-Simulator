# 网易云歌词同步问题：给原版开发者的修复手册

生成时间：2026-08-28 +08:00

## 快速索引

| 编号 | 问题                                       | 原因摘要                                               | 建议修复入口                                                                              |
| ---- | ------------------------------------------ | ------------------------------------------------------ | ----------------------------------------------------------------------------------------- |
| P0-1 | 点击“获取歌词”后从头播放，无法同步当前进度 | 原版没有真实播放器 position，只按本程序启动时间计时    | 接入网易云 `cloudmusic.elog` + Windows SMTC，同步到 `LyricWindow.set_external_position()` |
| P0-2 | 拖动网易云进度条后歌词不跳转               | `historyTracks.playtime` 只能推算起播时间，看不到 seek | 监听 `setPlayingPosition` 日志事件，把 `cloudmusicElog` 设为最高优先级进度源              |
| P0-3 | 切到纯音乐/无歌词时继续播放上一首歌词      | 当前歌曲歌词获取失败时没有清除已加载歌词状态           | 新增“等待歌词/无歌词”状态，失败时停显但不停止监听                                         |
| P1-1 | 歌词与实际网易云版本略有不同               | 只靠歌名/歌手搜索会误配同名、翻唱、专辑/现场版        | 当前 songId -> 本地缓存 -> songId 歌词 API；无 songId 时才使用搜索 fallback                |
| P1-2 | 一次获取失败后影响后续自动播放             | `current_track_key` 与 `loaded_track_key` 没有明确分离 | 当前歌曲失败只影响当前 key；切歌后清失败状态并重新获取                                    |
| P1-3 | 原文/翻译不能同时显示                      | 原版把 `lrc` 与 `tlyric` 当作二选一文本                | 按时间戳合并 `lrc` 与 `tlyric`，UI 支持多行歌词                                           |
| P2-1 | 程序/exe 图标不一致                        | exe 外壳图标和运行时窗口图标是两个路径                 | `--icon cutout.ico` 写 exe 图标，`--add-data cutout.png` 供 PyQt 运行时加载               |
| P2-2 | 悬浮窗在任务栏区域留下系统窗口阴影          | 全屏透明顶层窗口覆盖任务栏，且 Qt/DWM 仍可能绘制边缘阴影 | 使用 `availableGeometry()` 避开任务栏，并刷新无边框/无激活/无阴影原生窗口样式           |
| P2-3 | 歌词从屏幕边缘开始或长句横穿屏幕            | 随机的是绘制起点，不考虑整句文字外框；长句没有自动换行 | 先按字体度量自动换行，再按歌词块边界选择安全随机落点                                      |

## 改动地图

开发者可以从这些位置切入当前实现：

| 功能                            | 当前代码入口                                                       |
| ------------------------------- | ------------------------------------------------------------------ |
| 网易云 songId 歌词入口          | `testauto.py:328` `LyricSearchEngine.search_netease_by_id()`       |
| 网易云搜索 fallback             | `testauto.py:444` `LyricSearchEngine.search_netease()`             |
| 纯音乐/无歌词识别               | `testauto.py:217` `LyricSearchEngine._looks_like_no_lyrics()`      |
| 网易云播放状态 worker           | `testauto.py:633` `NeteaseMediaSessionWorker`                      |
| 启动网易云日志检测器            | `testauto.py:668` `_start_cloudmusic_detector()`                   |
| 将日志状态转为统一 snapshot     | `testauto.py:693` `_cloudmusic_detector_snapshot()`                |
| 合并 SMTC、elog、history、clock | `testauto.py:1194` `_build_snapshot()`                             |
| 双语 LRC 生成                   | `testauto.py:1552` `build_display_lrc()`                           |
| 同句内字进度更新                | `testauto.py:2025` `LyricWindow._start_line()`                     |
| 外部进度驱动                    | `testauto.py:2080` `LyricWindow.set_external_position()`           |
| 失败/待获取时暂停显示           | `testauto.py:2332` `ControlPanel.pause_lyrics_until_fetch()`       |
| 外部进度强制 seek 判断          | `testauto.py:2485` `ControlPanel._apply_external_sync_position()`  |
| 250ms 周期同步                  | `testauto.py:2497` `ControlPanel.sync_current_playback_position()` |
| 歌词模式下拉                    | `testauto.py:2767` 到 `testauto.py:2771`                           |
| 程序图标资源                    | `testauto.py:30` `APP_ICON_FILE = "cutout.png"`                    |
| 悬浮窗窗口阴影禁用              | `testauto.py:50` `overlay_work_area()` / `testauto.py:63` `disable_windows_dwm_shadow()` / `LyricWindow.__init__()` |
| 歌词自动换行                    | `testauto.py:1606` `wrap_lyric_line_to_width()` / `LyricWindow._wrap_display_lines()` |
| 歌词安全随机落点                | `testauto.py:1653` `lyric_block_bounds()` / `testauto.py:2151` `_bounded_origin()` / `place_randomly()` |
| 独立效果测试窗阴影禁用          | `effect.py:12` `overlay_work_area()` / `effect.py:25` `disable_windows_dwm_shadow()` / `TestWindow.__init__()` |

## 新增依赖

当前 `requirements.txt`：

```text
PyQt5==5.15.11
requests==2.34.2
psutil==7.2.2
pywin32==312
winsdk==1.0.0b10
netease-cloudmusic-detector==2.0.5
pyinstaller==6.22.2
```

| 依赖                          | 为什么需要                                                                                                  |
| ----------------------------- | ----------------------------------------------------------------------------------------------------------- |
| `winsdk`                      | 读取 Windows 系统媒体会话，拿标题、歌手、播放状态；当目标播放器正确暴露 timeline 时也可拿 position/duration |
| `netease-cloudmusic-detector` | 解码和监听网易云本地 `cloudmusic.elog`，是当前修复 seek/拖动进度条的关键                                    |
| `pyinstaller`                 | 生成单文件 Windows exe，并嵌入图标、隐藏导入和资源文件                                                      |
| `psutil` / `pywin32`          | 保留原版基于进程与窗口标题的 fallback                                                                       |
| `requests`                    | 保留并强化在线歌词请求                                                                                      |
| `PyQt5`                       | 保持原版 UI 架构，不做 UI 框架迁移                                                                          |

如果上游不想引入 `netease-cloudmusic-detector` 这个包，也可以把它的核心思路内置到项目里：读取 `cloudmusic.elog`、解码日志、解析 `setPlayingPosition` / `native播放state` / 切歌事件。该包为 MIT License，内置时要保留许可证说明。

## 问题 P0-1：获取歌词后从头播放

### 症状

用户在网易云歌曲已经播放到中段时打开程序，点击“获取歌词”后，歌词从第一句开始，而不是跳到当前播放位置。

### 原因

原版歌词播放以本程序自己的计时器为准：

```text
start_time = 当前时间
elapsed = 当前时间 - start_time
```

这只能表达“歌词窗口从什么时候开始播放”，不能表达“网易云播放器实际播放到哪里”。如果程序是在歌曲播放中途启动，原版没有任何可靠来源可以知道网易云当前 position。

原版窗口标题解析只能拿到类似：

```text
歌名 - 歌手
```

它不包含播放进度、暂停状态、歌曲时长，也不包含用户是否拖动过进度条。

### 修复方法

新增统一播放快照：

```text
title
artist
position_ms
duration_ms
playing
position_source
```

每次自动获取歌词时，不再默认从 0 开始，而是先解析当前播放快照，再把 `position_ms` 传入歌词窗口。

落地流程：

1. 启动 `NeteaseMediaSessionWorker`。
2. 每 250ms 拉取一次网易云状态。
3. 自动获取歌词成功后调用 `ControlPanel._resolve_auto_start_position()`。
4. 将最终 `position_ms` 传给 `ControlPanel.start()`。
5. `ControlPanel.start()` 调用 `LyricWindow.start_lyric(..., start_position_ms=..., external_sync=True)`。
6. `LyricWindow.seek_to_position()` 按 LRC 时间戳定位歌词行。

### 关键点

不要只在点击“获取歌词”的瞬间同步一次。同步应该持续进行，否则暂停/继续、播放器状态变化、轻微漂移都会重新出现。

## 问题 P0-2：拖动网易云进度条后歌词不跳转

### 症状

歌词第一次能和网易云同步，但用户拖动网易云进度条后，歌词仍沿旧进度继续播放。

### 原因

之前尝试过三类来源：

| 来源                      | 能否拿标题     | 能否拿 position | 能否识别 seek | 问题                                                       |
| ------------------------- | -------------- | --------------- | ------------- | ---------------------------------------------------------- |
| Windows SMTC              | 通常可以       | 网易云经常不给  | 不稳定        | `position=0`、`duration=0`、`last_updated_time=1601-01-01` |
| `webdb.dat/historyTracks` | 可以间接匹配   | 可以推算        | 不能可靠识别  | 只记录播放历史起点，拖动进度条通常不改 `playtime`          |
| 本地 session clock        | 不需要外部数据 | 只能自增        | 不能          | 只是程序自己的计时器                                       |

核心问题是：如果 position 来源只是“当前时间 - 起播时间”，那用户 seek 时没有任何输入信号，程序当然不会知道。

### 修复方法

把网易云 `cloudmusic.elog` 作为最高优先级进度源。网易云拖动进度条时会写入 `setPlayingPosition` 事件，`netease-cloudmusic-detector` 会把该事件解析为新的 position。

当前来源优先级：

```text
cloudmusicElog
  > cloudmusicMemory
  > Windows SMTC
  > historyTracksById
  > historyTracks
  > sessionClock
```

实现方式：

1. `NeteaseMediaSessionWorker._start_cloudmusic_detector()` 启动日志检测。
2. `NeteaseMediaSessionWorker._cloudmusic_detector_snapshot()` 把检测器状态转成统一 snapshot。
3. `_build_snapshot()` 优先采用 `cloudmusicElog` 的 position/duration/playing。
4. `ControlPanel._apply_external_sync_position()` 比较外部 position 和本地推算 position。
5. 若差值超过约 900ms 且来源可靠，使用 `force=True` 调用 `LyricWindow.set_external_position()`。
6. `LyricWindow.seek_to_position()` 立即跳到新 LRC 时间点。

### 关键点

`historyTracks` 只能作为 fallback，不能拿来修拖动进度条。它的价值是程序启动时估算播放位置，而不是实时 seek 检测。

## 问题 P0-3：纯音乐/未获取到歌词时仍播放上一首

### 症状

网易云切到纯音乐，或当前歌曲没有可用歌词时，悬浮窗继续显示上一首歌的歌词。

### 原因

原版没有明确区分两个状态：

```text
current_track_key = 播放器当前歌曲
loaded_track_key  = 歌词窗口当前加载的歌曲
```

当新歌歌词获取失败时，如果不清空 `loaded_track_key` 和歌词窗口时间线，UI 会继续认为上一首歌词仍然有效。

另一个问题是纯音乐并不一定返回空字符串，它可能返回短占位文本：

```text
[00:00.00]纯音乐，请欣赏
[00:00.00]暂无歌词
```

如果把这类文本当普通歌词，播放器就会显示无意义占位，或者保留旧歌词。

### 修复方法

新增 `ControlPanel.pause_lyrics_until_fetch()`：

```text
1. loaded_track_key = None
2. loaded_song_id = None
3. lyric_window.stop_lyric()
4. 状态栏显示当前原因
5. 不关闭 player_sync_enabled
6. 不停止媒体监听 worker
```

使用位置：

- 切到新歌并开始获取歌词前，先暂停旧歌词显示。
- 当前歌曲歌词获取失败时，暂停显示并安排重试。
- 纯音乐/暂无歌词被识别时，作为失败结果进入同一流程。

### 纯音乐识别

`LyricSearchEngine._looks_like_no_lyrics()` 会把以下短文本视为无可播放歌词：

```text
纯音乐
暂无歌词
暂无填词
无歌词
没有歌词
敬请欣赏
instrumental
no lyric
no lyrics
```

网易云接口返回 `nolyric` 或 `uncollected` 时，也直接返回失败结果：

```text
error = "纯音乐或暂无歌词"
```

### 关键点

获取失败时不要调用全局停止同步。正确行为是“停显歌词，但继续监听播放器和重试”。下一首歌到来时，旧失败状态应该自动失效。

## 问题 P1-1：歌词与实际网易云版本略有不同

### 症状

用户播放网易云歌曲时，程序能显示歌词，但歌词内容和网易云客户端当前歌曲略有不同。常见表现是同名歌曲、翻唱版、专辑版、现场版、伴奏版、重新录制版之间错配；时间轴也可能只差几百毫秒到几秒，造成“看起来能用但越播越不对”。

### 原因

只用歌名和歌手去搜索歌词，本质上无法唯一定位网易云当前播放版本。原版和早期修复版都可能走这类路径：

```text
song title + artist
  -> /api/search/get?...&type=1&limit=1 或 limit=20
  -> 选第一个或相似度最高的候选
  -> 用候选 song_id 请求歌词
```

即使用 `limit=20` 和相似度评分，也只能减少错配，不能根除错配。原因是搜索结果里很多候选的标题、歌手高度相似，但网易云实际播放的是另一个 `songId`。对歌词同步器来说，真正可靠的身份不是标题，而是网易云当前播放歌曲的真实 `songId`。

### 修复方法

当前实现把网易云歌词来源改为 songId-first：

```text
当前播放 songId
  -> 本地缓存 %LOCALAPPDATA%\NetEase\CloudMusic\webdata\lyric\<songId>
  -> 网易云 songId 歌词 API /api/song/lyric?id=<songId>&lv=-1&kv=1&tv=-1
  -> 纯音乐/无歌词/失败重试状态
```

只有拿不到真实 `songId` 时，才回退到歌名/歌手搜索。这样能保留窗口标题 fallback，但不会在已经知道真实歌曲 ID 的情况下又搜索出另一个版本。

### 本地缓存优先

网易云客户端可能在以下位置保存歌词缓存：

```text
C:\Users\<用户名>\AppData\Local\NetEase\CloudMusic\webdata\lyric\<songId>
%LOCALAPPDATA%\NetEase\CloudMusic\webdata\lyric\<songId>
```

缓存命中时直接解析 JSON。常见字段：

```text
lrc.lyric      原文 LRC
tlyric.lyric   翻译 LRC
klyric.lyric   卡拉 OK / 扩展歌词，当前只保留不显示
romalrc.lyric  罗马音歌词，当前只保留不显示
pureMusic      纯音乐标记
nolyric        无歌词标记
uncollected    未收录歌词标记
```

这条路径优先级最高，因为它和本机网易云客户端当前缓存版本一致，能最大程度避免搜索误配，同时不依赖网络。

### songId API fallback

本地缓存不存在或为空时，按真实 `songId` 直接请求网易云歌词 API：

```text
https://music.163.com/api/song/lyric?id=<songId>&lv=-1&kv=1&tv=-1
https://music.163.com/api/song/lyric?os=pc&id=<songId>&lv=-1&tv=-1
```

当前实现会对接口做短重试，并识别 `nolyric`、`uncollected`、`pureMusic` 和“纯音乐，请欣赏”这类短占位文本。识别为纯音乐/无歌词时，不再继续标题搜索，因为标题搜索很可能拿到其他版本的歌词；正确行为是停显歌词、继续监听播放器、按当前歌曲退避重试。

### songId 贯穿点

`netease-cloudmusic-detector` 的 `Track` 对象包含：

```text
id
name
artists
album
cover_url
duration
```

当前实现从 `track.id` 取真实 `song_id`，写入统一 snapshot，并在以下链路中持续传递：

```text
NeteaseMediaSessionWorker._cloudmusic_detector_snapshot()
  -> NeteaseMediaSessionWorker._build_snapshot()
  -> ControlPanel.on_media_snapshot()
  -> LyricFetcher.fetch_and_set()
  -> ControlPanel.begin_lyric_fetch()
  -> LyricFetchWorker.run()
  -> LyricSearchEngine.search_netease_by_id()
```

`make_track_key()` 也改为 songId 优先：有合法 songId 时 key 为 `id:<songId>`，没有 songId 时才退回 `标题|歌手`。这样即便两首歌标题和歌手完全一样，只要 `songId` 不同，也会触发重新获取歌词，而不是复用上一首的歌词或失败状态。

### 当前返回结构

网易云歌词结果现在会保留更多诊断字段：

```text
ok
lrc
tlyric
klyric
romalrc
text
duration
song_id
matched_title
matched_artist
lyric_source
error
```

`lyric_source` 目前可能是：

```text
neteaseCache       本地缓存
neteaseSongIdApi   按真实 songId 请求 API
neteaseSearch      无 songId 时的搜索 fallback
```

UI 状态栏会显示歌词来源，方便复现“是否还走了搜索导致错配”。开发者排查时优先看状态栏来源和 debug 输出中的 `current_track_key` / `loaded_track_key`。

### 可选后续升级

如果未来想让逐字动画更接近网易云原生歌词，可以研究 `/lyric/new?id=<songId>` 返回的 `yrc` 字段。该方向不是当前必须项，因为现阶段主要目标是版本匹配和时间同步；逐字歌词会引入新的解析格式和动画粒度。

## 问题 P1-2：获取失败后影响后续歌曲

### 症状

某一首歌歌词获取失败后，后续歌曲歌词也不自动播放，或者状态栏停在失败状态。

### 原因

原版失败状态没有绑定到“当前歌曲 key”。当异步搜索返回较慢时，还可能出现旧请求覆盖新歌状态的问题。现在 key 会优先使用 `id:<songId>`，只有没有真实 songId 时才使用标题/歌手归一化结果。

### 修复方法

为每次自动获取保存 `context`：

```text
key
auto
position_ms
duration_ms
song_id
position_source
started_at
```

完成回调时先检查：

```text
如果 result.context.key != current_track_key：
    丢弃这个过期结果
```

失败重试也绑定当前 key：

```text
如果 key != current_track_key：
    不再重试
```

重试退避：

```text
2s -> 5s -> 10s -> 20s -> 30s
最多 5 次
```

这样一首歌失败不会阻断下一首歌。切歌后新 key 生效，旧失败结果和旧重试都会自然失效。

## 问题 P1-3：原文/翻译不能同时显示

### 症状

中外混合歌词只能显示原文或翻译，不能按同一时间戳同时显示两行。

### 原因

网易云歌词接口返回两份内容：

```text
lrc     = 原文
tlyric  = 翻译
```

原版没有把两份 LRC 按时间戳合并，而是把它们当作互斥文本。

### 修复方法

新增 `build_display_lrc()`：

1. `parse_lrc_entries()` 解析所有 `[mm:ss.xx]文本`。
2. `_entry_map()` 生成 `{timestamp_ms: text}`。
3. 合并原文和翻译的时间戳集合。
4. 根据用户选择生成最终 LRC。

当前四种模式：

| 模式         | 行为                                           |
| ------------ | ---------------------------------------------- |
| 原文         | 优先显示原文，没有原文则显示翻译               |
| 翻译         | 优先显示翻译，没有翻译则显示原文               |
| 双语         | 原文在上，翻译在下                             |
| 有翻译则翻译 | 每个时间点只显示一行，有翻译用翻译，否则用原文 |

UI 层同步改动：

- `FadingLine` 支持多行文本。
- `draw_lyric_lines()` 逐行绘制。
- `visible_lines_for_index()` 支持多行逐字显示。
- 当前行残影、发光、描边继续复用原有效果。

## 问题 P2-1：exe 图标和运行时图标

### 症状

程序运行窗口可能有自定义图标，但资源管理器里的 exe 仍显示默认图标，或者反过来。

### 原因

Windows exe 外壳图标和 PyQt 运行时窗口图标不是同一个机制：

| 图标位置            | 设置方式                                                        |
| ------------------- | --------------------------------------------------------------- |
| 资源管理器 exe 图标 | PyInstaller `--icon cutout.ico` 写入 PE 资源                    |
| 程序运行时窗口图标  | PyQt `QApplication.setWindowIcon()` / `QWidget.setWindowIcon()` |

另外，Windows 资源管理器会缓存同路径、同文件名 exe 的图标。即使 exe 已经写入新图标，资源管理器仍可能暂时显示旧默认图标。

### 图标授权说明

当前图标资源 `cutout.png` / `cutout.ico` 标注来源为 Pixiv 用户 `오릑`，但当前维护者未取得明确使用授权。如原作者或权利方认为存在侵权，请通过仓库联系维护者更换或移除图标。这个说明也同步写入仓库根目录的 `NOTICE.md` 和程序控制面板底部。

### 修复方法

1. 使用 `cutout.png` 作为源图。
2. 生成多尺寸 `cutout.ico`：256、128、64、48、32、16。
3. PyInstaller 使用：

```powershell
--icon cutout.ico
```

4. PyQt 运行时使用：

```python
APP_ICON_FILE = "cutout.png"
app.setWindowIcon(app_icon())
self.setWindowIcon(app_icon())
```

5. onefile 打包时加入 PNG：

```powershell
--add-data "cutout.png;."
```

6. 运行时用 `sys._MEIPASS` 兼容源码运行和 PyInstaller 解包目录。

### 如何验证

不要只看资源管理器。可以用系统 API 抽取 exe 关联图标：

```powershell
Add-Type -AssemblyName System.Drawing
$exe = (Resolve-Path 'dist\LimbusLikeLyricSimulator.exe').Path
$icon = [System.Drawing.Icon]::ExtractAssociatedIcon($exe)
$icon.Width, $icon.Height
```

如果这里能抽到 `cutout` 图标，而资源管理器仍显示默认图标，优先判断为 Explorer 图标缓存。可换 exe 文件名、重启资源管理器或清理 Windows 图标缓存。
## 问题 P2-2：悬浮窗在任务栏区域留下窗口阴影

### 症状

歌词悬浮窗本身是透明无边框、置顶、鼠标穿透的，但在系统任务栏上方或任务栏区域仍能看到一层窗口阴影。

### 原因

这不是歌词文字的描边、发光或淡出效果。`draw_lyric_lines()`、`FadingLine.draw()` 只绘制字形和歌词残影；覆盖任务栏的阴影来自顶层窗口本身。

Qt 透明顶层窗口在 Windows 上通常需要 `Qt.FramelessWindowHint` 和 `Qt.WA_TranslucentBackground`。但透明无边框并不必然等于没有系统投影，Qt 或 Windows DWM 仍可能给顶层窗口绘制非客户区阴影。

第一次只加 `Qt.NoDropShadowWindowHint` 和 `DWMWA_NCRENDERING_POLICY` 后仍有残影，核心原因是悬浮窗仍使用 `primaryScreen().geometry()` 铺满整块屏幕，透明窗口实际覆盖到了任务栏区域。即使窗口内容透明，任务栏与顶层透明窗口的合成边界仍可能留下影子或边缘痕迹。

### 修复方法

第一层修复是不要让悬浮窗覆盖任务栏。用 `QScreen.availableGeometry()` 替代 `QScreen.geometry()`，并保留少量边缘缓冲，避免不可见窗口边界紧贴任务栏：

```python
def overlay_work_area():
    screen = QApplication.primaryScreen()
    if screen is None:
        return None
    rect = screen.availableGeometry()
    if rect.isNull():
        rect = screen.geometry()
    guard = OVERLAY_EDGE_GUARD_PX
    if guard > 0 and rect.width() > guard * 2 and rect.height() > guard * 2:
        rect = rect.adjusted(guard, guard, -guard, -guard)
    return rect
```

第二层修复是在悬浮窗 flags 里加入 Qt 自带的无阴影、无焦点标志：

```python
flags = (
    Qt.FramelessWindowHint |
    Qt.WindowStaysOnTopHint |
    Qt.Tool |
    Qt.WindowTransparentForInput
)
no_shadow = getattr(Qt, 'NoDropShadowWindowHint', None)
if no_shadow is not None:
    flags |= no_shadow
self.setWindowFlags(flags)
```

第三层修复是在窗口句柄创建后调用 Windows 原生 API，并在 `showEvent()` 里再次刷新一次，避免 Qt `show()` 时重建或改写窗口样式：

```python
disable_windows_dwm_shadow(self)
```

当前实现里 `disable_windows_dwm_shadow()` 使用：

```text
SetWindowLongPtrW 移除 WS_CAPTION / WS_THICKFRAME / WS_SYSMENU 等普通窗口样式
SetWindowLongPtrW 加上 WS_EX_LAYERED / WS_EX_TRANSPARENT / WS_EX_TOOLWINDOW / WS_EX_NOACTIVATE
DwmSetWindowAttribute(hwnd, DWMWA_NCRENDERING_POLICY, DWMNCRP_DISABLED)
DwmSetWindowAttribute(hwnd, DWMWA_BORDER_COLOR / CAPTION_COLOR / TEXT_COLOR, DWMWA_COLOR_NONE)
SetWindowPos(..., SWP_FRAMECHANGED)
```

这样可以同时解决两个层面的问题：窗口不再覆盖任务栏；即使 Windows 给透明工具窗补上非客户区边框/阴影，也会被原生样式刷新压掉。该函数只在 `sys.platform == "win32"` 时执行，并吞掉异常，所以不会影响非 Windows 平台或缺少 DWM API 的旧环境。

### 修改位置

- 主悬浮窗：`testauto.py` 的 `LyricWindow.__init__()`。
- 独立效果测试窗：`effect.py` 的 `TestWindow.__init__()`。


## 问题 P2-3：歌词从屏幕边缘开始或长句横穿屏幕

### 症状

部分歌词会从屏幕左/右边缘开始绘制，导致大部分文字跑出屏幕；遇到很长的歌词或双语翻译时，一整排大字横在屏幕中间，可读性和观感都很差。

### 原因

原版 `place_randomly()` 只随机选择绘制起点：

```python
self.x = random.randint(int(sw * px_min / 100), int(sw * px_max / 100))
self.y = random.randint(int(sh * py_min / 100), int(sh * py_max / 100))
```

但 `draw_lyric_lines()` 是从这个起点继续向右逐字绘制的。也就是说，随机点在屏幕内不等于整句歌词在屏幕内；如果起点靠近右侧，整句歌词就会大面积越界。长句问题也来自同一处：原版没有根据字体度量做自动换行，所有内容都作为一行绘制。

### 修复方法

第一步是在设置当前歌词行时就按当前字体、字号、字距计算最大行宽，并自动换行：

```python
def _set_current_lines(self, lines):
    self.full_lines = self._wrap_display_lines(lines)
    self.full_text = "\n".join(self.full_lines)
    self.init_char_shakes()
```

当前默认最大行宽取工作区宽度的 56%，并设置 1180px 上限、420px 下限。中文长句会按字符拆分；英文长句优先在空格处断行，过长单词才按字符拆分。

第二步是在随机落点前，用 `QPainterPath` 计算整块歌词的真实绘制边界：

```python
bounds = lyric_block_bounds(
    self.full_lines, self.font, self.angle, self.spacing,
    self.stroke_width, self.glow, self.glow_size, self.shake_intensity
)
```

第三步是在用户设置的位置范围内优先随机，但会根据整块歌词边界把起点收回可见区。当前允许少量越界：最多 72px，或文字块宽/高的 12%，取较小值。这样保留一点“从边缘飞出”的随机感，但不会出现整句大半截在屏幕外。

### 修改位置

- 自动换行：`testauto.py` 的 `wrap_lyric_line_to_width()`、`wrap_lyric_lines_to_width()`、`LyricWindow._wrap_display_lines()`。
- 边界测量：`testauto.py` 的 `lyric_block_bounds()`。
- 安全落点：`testauto.py` 的 `LyricWindow._bounded_origin()` 和 `LyricWindow.place_randomly()`。


## 播放进度架构建议

建议把播放器状态抽象成统一 snapshot，不要让 UI 直接知道每个来源的细节。

```text
NeteaseMediaSessionWorker
  ├─ cloudmusicElog：真实事件，最高优先级
  ├─ Windows SMTC：系统媒体会话，适合标题/歌手/播放状态 fallback
  ├─ historyTracks：本地数据库推算，适合启动恢复 fallback
  └─ sessionClock：最后兜底，只负责不中断播放

ControlPanel
  ├─ 判断当前播放器歌曲 key
  ├─ 管理歌词获取任务和失败重试
  └─ 把 position_ms 传给 LyricWindow

LyricWindow
  ├─ start_lyric() 建立 LRC timeline
  ├─ set_external_position() 接收外部 position
  └─ seek_to_position() 跳到对应歌词行
```

### 推荐优先级

```text
cloudmusicElog
  > cloudmusicMemory
  > smtc
  > historyTracksById
  > historyTracks
  > sessionClock
```

### 为什么不只用 Windows SMTC

Windows SMTC 是标准方向，但当前网易云客户端经常只暴露标题/歌手/播放状态，不暴露有效 timeline。实测常见值：

```text
position = 0
duration = 0
last_updated_time = 1601-01-01
```

因此代码里要避免把“只有 duration 或只有空 timeline”的 SMTC 状态误判成真实进度。只有当 position 非零，或有有效 last_updated_time 时，才把 SMTC position 视为可信。

### 为什么不只用 historyTracks

`webdb.dat` 的 `historyTracks.playtime` 可以推算：

```text
position_ms = now_ms - playtime
```

但拖动进度条不会稳定更新 `playtime`。所以它只能恢复大致进度，不能解决 seek。

### 为什么选择 cloudmusic.elog

网易云本地日志会记录播放器事件，其中 `setPlayingPosition` 对应用户拖动进度条。只要日志格式不变，它比 SMTC 和 history 推算更接近真实行为。

当前实现使用 `netease-cloudmusic-detector` 处理：

- 日志二进制解码。
- 启动时回溯当前歌曲。
- 监听切歌事件。
- 监听播放/暂停事件。
- 监听 seek 事件。
- 从 `webdb.dat` 补全歌曲信息。

## 推荐落地顺序

如果原版开发者想分批合并，建议按下面顺序：

1. 先加 `requirements.txt`，锁定当前运行依赖。
2. 重构歌词搜索结果为结构化 dict，不再返回裸 `(lrc, tlyric, duration)`。
3. 接入真实 `songId` 歌词链：本地缓存 -> `/api/song/lyric?id=<songId>`；无 songId 时才保留搜索 fallback。
4. 拆分 `current_track_key` 和 `loaded_track_key`。
5. 加入失败/无歌词时 `pause_lyrics_until_fetch()`。
6. 加入 `winsdk` SMTC worker，作为标题和播放状态来源。
7. 加入 `netease-cloudmusic-detector`，把 `cloudmusicElog` 设为最高优先级。
8. 修改 `LyricWindow`，让歌词由外部 `position_ms` 驱动。
9. 修复同一句歌词内反复同步导致的字动画重置。
10. 加入双语 LRC 合并和四种显示模式。
11. 加入歌词自动换行和基于文字块边界的安全随机落点。
12. 最后处理 PyInstaller 打包、图标资源和 exe 验证。

## 回归测试清单

建议每次合并后手动测试以下场景：

| 场景                           | 预期结果                                            |
| ------------------------------ | --------------------------------------------------- |
| 歌曲播放到中途后点击“获取歌词” | 歌词跳到当前播放位置，而不是从头开始                |
| 网易云暂停                     | 歌词停止推进                                        |
| 网易云继续播放                 | 歌词继续推进                                        |
| 拖动网易云进度条到后半段       | 歌词在 1 秒内跳到对应行                             |
| 拖动网易云进度条回前半段       | 歌词能倒退到对应行                                  |
| 切到下一首                     | 旧歌词立即暂停/清空，获取到新歌词后播放新歌词       |
| 切到纯音乐                     | 不显示上一首歌词，状态栏提示无歌词或等待重试        |
| 同名/同歌手不同版本            | 有真实 songId 时不走搜索，歌词与网易云当前版本一致  |
| 歌词接口临时失败               | 当前歌词暂停显示，监听不中断，后续自动重试          |
| 纯中文歌词                     | 原文模式正常                                        |
| 英文歌带翻译                   | 双语模式显示上下两行                                |
| 部分行缺翻译                   | 双语模式保留原文，有翻译则补第二行                  |
| 超长中文/英文歌词              | 自动拆成多行，不形成一整排横贯屏幕的大字            |
| 歌词随机到屏幕边缘             | 允许少量越界，但不会让大部分内容跑出屏幕            |
| exe 启动                       | 无控制台窗口，窗口图标加载正常                      |
| 资源管理器 exe 图标            | 若显示旧图标，先用系统 API 验证内嵌图标，再判断缓存 |

自动检查命令：

```powershell
.\.venv\Scripts\python.exe -m py_compile testauto.py effect.py
.\.venv\Scripts\python.exe -c "from testauto import LyricSearchEngine; r=LyricSearchEngine.search_netease_by_id('1300111645', 'bilingual'); print(r['ok'], r['lyric_source'])"
.\.venv\Scripts\python.exe -c "import testauto; import cloudmusic_detector; print('import ok')"
.\.venv\Scripts\python.exe -m pip check
git diff --check
```

打包命令：

```powershell
.\.venv\Scripts\python.exe -m PyInstaller `
  --noconfirm `
  --clean `
  --onefile `
  --windowed `
  --icon cutout.ico `
  --add-data "cutout.png;." `
  --hidden-import winsdk.windows.media.control `
  --collect-submodules cloudmusic_detector `
  --name LimbusLikeLyricSimulator `
  testauto.py
```

## 当前实现产物

```text
源码入口: E:\projects\Limbus-Like-Lyric-Simulator\testauto.py
文档入口: E:\projects\Limbus-Like-Lyric-Simulator\CHANGELOG_NETEASE_SYNC.md
授权说明: E:\projects\Limbus-Like-Lyric-Simulator\NOTICE.md
图标资源: E:\projects\Limbus-Like-Lyric-Simulator\cutout.png / cutout.ico
说明: 本文档记录源码级修复方案；修改源码后需要重新运行上面的 PyInstaller 命令，旧 exe 的 sha256 不再作为当前源码校验依据。
```

## 资源与参考链接

以下链接建议直接保留在开发文档中，后续维护者不用重新搜索：

| 资源                                               | URL                                                                                                                               | 用途                                                         |
| -------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------ |
| `netease-cloudmusic-detector` PyPI                 | https://pypi.org/project/netease-cloudmusic-detector/                                                                             | 查看包版本、安装方式、发布说明；注意 PyPI Project links 里的旧仓库地址可能仍为 404 |
| `netease-cloudmusic-detector-py` GitHub            | https://github.com/YouRanCoder/netease-cloudmusic-detector-py                                                                     | 当前 Python 包源码入口，优先看这个仓库                       |
| 原始网易云检测项目                                 | https://github.com/Coooookies/netease-cloudmusic-detector                                                                         | 了解上游思路和许可来源                                       |
| 网易云 songId 歌词 API                             | https://music.163.com/api/song/lyric?id={songId}&lv=-1&kv=1&tv=-1                                                                | 按当前播放 songId 直接获取 `lrc` / `tlyric` / `klyric`       |
| 网易云 PC 歌词 API 变体                            | https://music.163.com/api/song/lyric?os=pc&id={songId}&lv=-1&tv=-1                                                               | 作为直接歌词接口备用 URL                                     |
| NeteaseCloudMusicApi 文档                          | https://gitlab.com/m6365/NeteaseCloudMusicApi/-/tree/master/docs                                                                 | 查 `/lyric/new`、`yrc` 等逐字歌词资料                        |
| NeteaseCloudMusicApi GitHub                        | https://github.com/Binaryify/NeteaseCloudMusicApi                                                                                | 社区维护的网易云 API 参考                                    |
| netease-watcher                                    | https://github.com/YUCLing/netease-watcher                                                                                       | 参考实时监听 songId 和播放进度的另一种实现                   |
| Windows Media Control namespace                    | https://learn.microsoft.com/en-us/uwp/api/windows.media.control?view=winrt-26100                                                  | 查看 SMTC/系统媒体会话 API                                   |
| `GlobalSystemMediaTransportControlsSessionManager` | https://learn.microsoft.com/en-us/uwp/api/windows.media.control.globalsystemmediatransportcontrolssessionmanager?view=winrt-26100 | 请求系统媒体会话 manager                                     |
| `GlobalSystemMediaTransportControlsSession`        | https://learn.microsoft.com/en-us/uwp/api/windows.media.control.globalsystemmediatransportcontrolssession?view=winrt-26100        | 读取媒体属性、timeline、播放状态                             |
| PyInstaller 使用说明                               | https://pyinstaller.org/en/stable/usage.html                                                                                      | `--onefile`、`--windowed`、`--icon`、`--add-data` 等命令参数 |
| PyInstaller runtime information                    | https://pyinstaller.org/en/stable/runtime-information.html                                                                        | 解释 onefile 解包目录、`sys._MEIPASS`、资源路径              |
| PyInstaller spec files                             | https://pyinstaller.org/en/stable/spec-files.html                                                                                 | 复杂打包场景、hidden imports、data files                     |
| Windows 图标概念                                   | https://learn.microsoft.com/en-us/windows/win32/menurc/about-icons                                                                | 理解 Windows icon/resource 基础                              |
| Qt WindowType / NoDropShadowWindowHint             | https://doc.qt.io/qt-6/qt.html                                                                                                    | 查看 `NoDropShadowWindowHint` 和透明窗口相关 flag            |
| DwmSetWindowAttribute                              | https://learn.microsoft.com/en-us/windows/win32/api/dwmapi/nf-dwmapi-dwmsetwindowattribute                                        | 设置 DWM 窗口属性                                            |
| DWMNCRENDERINGPOLICY                               | https://learn.microsoft.com/en-us/windows/win32/api/dwmapi/ne-dwmapi-dwmncrenderingpolicy                                         | 查看 `DWMNCRP_DISABLED` 的含义                               |

## 给上游的合并建议

这次修复里真正影响行为的主线是四件事：

1. 用 `cloudmusic.elog` 获取网易云真实进度，尤其是 seek。
2. 把歌词播放改成外部 position 驱动，而不是只靠本地启动时间。
3. 用真实 `songId` 获取歌词：本地缓存优先，songId API 其次，避免同名版本误配。
4. 把“当前歌曲”和“当前已加载歌词”拆开，失败或无歌词时暂停显示但继续监听。

其他改动，比如双语显示、图标、打包命令、文档，都可以独立合并。若只想先解决用户最明显的问题，优先合并 P0-1、P0-2、P0-3；若重点解决歌词版本不一致，优先合并 P1-1。
