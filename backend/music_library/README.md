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
3. 只收三个免版权/可商用站：Pixabay / FMA / incompetech；来源网址必须备案。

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
