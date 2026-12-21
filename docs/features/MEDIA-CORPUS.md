# Media Corpus · v0.2.0-alpha11

## 1. 定位

Media Corpus 与 Practice Library 是两层不同的数据结构：

- **Media Corpus**：自动或按策略记录某个媒体中出现过的语言事实；按媒体资产组织，可跨视频检索并回到现场。
- **Practice Library**：用户主动选择要学习的内容，保存学习进度、练习配方与作答历史。

因此“一部两小时视频产生几千条语言单元”不会自动变成几千张待练习卡。

## 2. 当前可进入 Corpus 的内容

只要最终形成 `MediaTextUnit(stability=final)`，以下来源都可以被索引：

- ASR 语音文本 (`modality=audio`, `origin_kind=asr`)
- 内嵌/外挂文本字幕 (`subtitle_track`)
- 网页 DOM 字幕 (`dom_subtitle`)
- OCR 画面文字 (`ocr`)
- VLM 外部视觉文字 (`vlm`)

Association/Fusion 建立后，Corpus 使用关联组作为一个语义现场，同时保留组内所有证据。不会因为显示层只展示 preferred unit 就丢失 ASR/官方字幕/DOM 的原始观测。

## 3. MediaAsset

每个加入 Corpus 的媒体对应一个 `MediaAsset`：

- `media_id`：由媒体 source identity 稳定派生
- `source`：kind / source_id / label / capabilities / metadata
- `index_mode`
- `collections`
- `record_count`

本地 Web 播放器用 `文件名 + 大小 + lastModified` 生成稳定 source identity，避免同一文件反复打开后被拆成多个媒体资产。

mpv Adapter 继续使用基于 path 生成的稳定 source id，并把 path 放入 source metadata。

Chromium 扩展使用 URL 作为 browser-tab source identity，并允许选择“仅当前会话 / 仅手动挑选 / 持久媒体语料 / 不索引”。

## 4. CorpusRecord

`CorpusRecord` 表示一个媒体现场，而不是一道练习题：

- `media_id`
- `source_unit_ids[]`
- `association_id`
- `preferred_unit_id`
- `evidence_units[]`
- `language_views[]`
- `media_locator`
  - 原始 temporal
  - 经 Timeline Calibration 映射的 `media_temporal`
  - visual bbox
- evidence modalities / origins

如果两条字幕/ASR 后来被 Fusion 关联，原先的 standalone record 会被关联记录收束，搜索结果不会把同一句重复显示多次。

## 5. 索引策略

`source.index_mode`：

- `off`：完全不进入 Corpus
- `session`：当前 MediaSession 内可检索；Session 关闭后清除，不持久化
- `library`：自动索引 final units，并写入 `media-corpus.sqlite3`
- `selected`：不自动归档整部媒体；用户可对当前 final MediaTextUnit / AssociationGroup 显式执行 `POST /api/v1/corpus/promote`，只把挑中的现场写入 durable library。Promotion 不会把 Session 的全局 index_mode 改成 `library`。

默认：

- `local_media` / `mpv` → `library`
- `browser_tab` → `session`
- 其他 source → `off`

### selected 手动持久化（alpha22）

`selected` 的完整闭环现在是：

```text
browser/local MediaSession
index_mode=selected
      ↓
final MediaTextUnit 只存在于会话证据层
      ↓ 用户点击“永久保存当前语料”
POST /api/v1/corpus/promote
      ↓
当前 unit / AssociationGroup → retention=library
      ↓
MediaSession 继续保持 selected，不会开始自动归档后续所有内容
```

同一个接口也可把 `session` 模式中的当前现场提升为 durable library；`off` 明确拒绝 manual promotion。

## 6. 搜索

API：

`GET /api/v1/corpus/search?q=...&mode=auto`

alpha11 在 SQLite FTS5 trigram + NFKC/casefold 子串检索上增加可插拔 Corpus Search Analyzer。当前支持：

- `literal`：严格字面/子串
- `morphology`：保守的日语常见活用扩展
- `reading`：平/片假名统一 + 上游 reading alias
- `auto`：字面优先并补 morphology/reading

仍然支持 language / media_id / modality / origin_kind 过滤。结果会返回 `match_kind / matched_term / variants`，因此用户能知道真实视频中出现的是哪个表面形。

当前内建 Analyzer 不使用词典，因此不是完整 lemma/POS 分析，也不会凭空生成 Kanji 读音；向量语义检索和同义表达扩展仍保持后续能力边界。详见 `CORPUS-SEARCH-ENGINE.md`。

## 7. 回到现场

Web UI 的 Corpus 搜索结果支持：

- 进入现场
- 加入练习
- 立即练习

如果对应媒体当前已加载且 source identity 一致：

1. 优先读取 `media_temporal`
2. 播放器 seek 到目标位置前约 2 秒
3. 若记录带 visual bbox，则临时高亮对应区域
4. 用户可以现场播放、看前后上下文、再决定是否进入 Practice Runner

若媒体当前未加载，UI 会提示对应媒体名称/identity。浏览器安全模型下，普通 `<input type=file>` 打开的本地文件不能在重启后由页面无授权重新打开；mpv/path 等 Source 则已经保留 reopen 所需 metadata，后续可继续做 External Player reopen action。

## 8. 从 Corpus 进入 Practice

`POST /api/v1/corpus/records/{record_id}/practice`

会创建一个独立 PracticeItem：

- CorpusRecord 本身仍是事实档案，不记录学习成绩
- PracticeItem 保存 `corpus_record_id` / `media_id`
- 自动带入同一媒体时间轴上的前一条/后一条语料作为 context
- Practice Runner 继续使用原有 LanguageView / Recipe / Renderer 模型

## 9. 持久化

默认：

`jp-dtt-webbridge/data/media-corpus.sqlite3`

可通过：

`JP_DTT_CORPUS_LIBRARY_PATH`

覆盖。

Corpus 使用 SQLite 增量写入与 FTS5 trigram 索引。`library` 记录长期保留；`session` 记录标记为 transient，在 Session 关闭或下次启动时清理，不进入长期语料历史。
