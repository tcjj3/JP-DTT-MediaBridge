# Corpus Search Engine · v0.2.0-alpha11

## 1. 目标

alpha10 已经能把多个视频中的 ASR、字幕、DOM 字幕、OCR/VLM 文本按 MediaAsset 建立 SQLite Corpus，并跨 LanguageView 做子串检索。alpha11 在此基础上新增查询分析层，目标是：

1. 保留严格字面搜索；
2. 允许日语常见词形在多个真实视频现场间聚合；
3. 允许假名表记/上游读音 alias 检索；
4. 每个命中都可解释；
5. Analyzer 可以替换，而 Corpus/API/Practice 不需要重写。

## 2. Analyzer 接口

`app/corpus/search.py` 提供：

- `register_analyzer(analyzer)`
- `get_analyzer(name)`
- `CorpusSearchAnalyzer` Protocol
- 默认实现 `BuiltinJapaneseLiteAnalyzer`

当前默认 Analyzer：`builtin-ja-lite`。

未来 Sudachi/MeCab/其他词典分析器只需要实现相同 query-plan contract，然后注册新的 analyzer name。

## 3. 搜索模式

### literal

只使用用户实际输入做 NFKC/casefold/去空白后的字面/子串搜索。与 alpha10 兼容。

### morphology

对简单日语词项进行保守活用扩展。目前覆盖：

- い形容词：`寒い / 寒く / 寒くて / 寒かった / 寒くない / 寒くなかった / 寒ければ / 寒そう / 寒さ ...`
- 常见上一/下一段活用（无词典情况下只处理高置信 kana stem）
- 常见五段词尾活用：う/く/ぐ/す/つ/ぬ/ぶ/む/る
- 部分高置信反向推导，例如 `寒かった → 寒い`

这不是完整日语形态分析器。对高度歧义、Kanji-only stem、特殊/不规则词，宁可少扩展，不批量制造错误 lemma。

### reading

- NFKC
- Katakana → Hiragana fold
- 对纯假名 LanguageView 自动建立 reading alias
- 若上游在 `MediaTextUnit.metadata` 提供 `reading` 或 `readings`，则进入 reading 索引

当前不会从 Kanji 自动推导读音。例如 `東京駅` 本身不会凭空得到 `とうきょうえき`；但 OCR/字幕分析器若提供 `metadata.reading="とうきょうえき"`，reading 搜索即可命中。

### auto

组合 literal + morphology + reading。字面命中权重最高；每个 matched view 返回：

- `match_kind`
- `matched_term`
- `match_note`
- `match_score`

因此 UI 可以明确显示“查询 寒い，实际命中 寒かった”，而不是隐藏查询扩展。

## 4. 结果聚合

`/api/v1/corpus/search` 额外返回：

- `search_plan`：本次查询展开了哪些 term
- `variants`：各实际命中表面形与数量
- 每条 record 的 `search_score`
- 每个 matched view 的命中种类/表面形

例如：

`GET /api/v1/corpus/search?q=寒い&language=ja&mode=auto`

可以得到：

- 寒かった × N
- 寒くて × N
- 寒そう × N

然后继续使用 alpha10 的“进入现场 / 加入练习 / 立即练习”。

## 5. SQLite migration

Corpus format version 升至 3，并新增 `corpus_search_terms`。

打开 alpha10 数据库时会执行幂等 backfill：

- 现有纯假名 view 建 reading alias
- 现有 `metadata.reading/readings` 回填 reading term

不会要求用户删除或重建旧 `media-corpus.sqlite3`。

## 6. 能力发现

`GET /api/v1/corpus/search/capabilities`

返回：

- 支持模式
- 默认 analyzer
- 已注册 analyzer
- 是否词典驱动
- 是否支持自动 Kanji reading
- 是否支持 semantic search

alpha11 当时明确返回 `semantic_search=false`；从 alpha12 起，配置 Semantic Embedding Provider 后已支持 `semantic` / `hybrid`，并继续保留 literal/morphology/reading 作为精确证据层。

## 7. 后续边界

Semantic Search 已在 alpha12 实现，并进一步演化为 Expression Graph、Phrase Mining 与 Phrase Semantic Graph。仍待补齐的是 **Dictionary Analyzer**：Sudachi/MeCab 等 tokenizer / lemma / POS / reading / inflection，以及更大规模语料下的 ANN/HNSW 检索。

任何新增 Analyzer / 向量召回都不应覆盖或删除 literal evidence；它们继续只作为额外召回证据和排名信号。
