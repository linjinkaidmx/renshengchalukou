# music_library —— BGM 曲库（歌曲文件直接进仓库）

```
music_library/
├── approved/     正式曲库（前端 /music/<文件名> 可取）
├── candidates/   候选池（队友收歌先放这里）
└── tracks.json   全部档案卡清单（进 git，可 diff、可在 PR 里审）
```

## 队友提交一首歌的流程

队友只做两件事：**下载歌 + 填登记表**。剩下的入库动作由库管理员完成：

1. 从免版权网站（Pixabay / FMA / incompetech）下载 mp3；
2. 填写《BGM 收歌登记表》（Excel，列：歌名/作者/基调/使用时机/节奏/来源网站/来源网址）；
3. 管理员审核登记表后，用批量导入脚本一次性入库转正：

```bash
# 把登记表 xlsx 和所有 mp3 放进同一个文件夹，然后：
python backend/scripts/import_music_from_sheet.py \
  --sheet 登记表.xlsx --audio-dir ./songs
```

脚本会：自动跳过示例行、按歌名模糊匹配音频文件、按「基调-时机-歌名.mp3」规范
重命名复制进 `approved/`、来源网站归一化、每个基调自动补一首默认曲、
重复歌和缺文件的行只报告不中断（补齐后重跑不会重复入库）。

> 零散补歌也可以走管理接口的"登记候选 → 审核转正"流程（见下表）。

## 硬性要求（审核不通过直接退回）

1. 纯音乐（不带唱词，纯哼唱可以）；
2. 可循环（连听 3 遍不烦，开头结尾不突兀）；
3. 来源只收三个免版权/可商用站（Pixabay / FMA / incompetech）或「原创合成」；
   外站来源网址必须备案，「原创合成」必须在 source_url 写明仓库内的生成脚本路径。

## 当前内置曲库（原创合成，零版权风险）

`tracks.json` 已内置 8 首按基调划分的 24 秒循环环境音乐，由
`backend/scripts/generate_ambient_bgm.py` 用 numpy 离线合成（不调用任何外部 API），
WAV 文件直接放在 `approved/`。运行该脚本可原样重建，来源完全可审计。

| 基调 | 文件 |
|---|---|
| 平凡日常 / 温情治愈 / 奋斗拼搏 / 转折悬念 | daily-calm / warm-healing / strive-forward / turn-suspense |
| 高光成就 / 紧张追逐 / 失落低谷 / 结局余韵 | highlight-achieve / tense-chase / low-valley / ending-afterglow |

每首都是本基调默认曲，任意幕都能选到 music；选不到精确匹配时按基调默认曲兜底。

## 管理接口（开发模式可用，挂在 /api/v2 下）

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/v2/music/tracks?status=approved` | 列出曲库 |
| GET | `/api/v2/music/candidates` | 列出待登记的候选文件 |
| POST | `/api/v2/music/tracks` | 登记候选（body：filename + title/artist/mood/timing/rhythm/source_site/source_url/license） |
| PATCH | `/api/v2/music/tracks/{track_id}` | 改标签/介绍/播放细节 |
| POST | `/api/v2/music/tracks/{track_id}/approve` | 试听转正（可顺手设默认曲/渐变时长/音量） |
| POST | `/api/v2/music/tracks/{track_id}/disable` | 停用 |

选曲规则（零额外大模型调用）：每幕由节点元数据推导"基调×时机×节奏"需求 →
正式曲库打分匹配（基调命中 > 时机命中 > 节奏接近）→ 匹配不到放该基调默认曲 →
再没有就静默不放。**音乐任何故障都不影响故事生成。**
