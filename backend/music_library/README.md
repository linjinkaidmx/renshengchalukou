# music_library —— BGM 曲库（歌曲文件直接进仓库）

```
music_library/
├── approved/     正式曲库（前端 /music/<文件名> 可取）
├── candidates/   候选池（队友收歌先放这里）
└── tracks.json   全部档案卡清单（进 git，可 diff、可在 PR 里审）
```

## 队友提交一首歌的流程

1. 从免版权网站（Pixabay / FMA / incompetech）下载 mp3，放进 `candidates/`，
   文件名按 `基调-时机-歌名.mp3`（例：`温情治愈-剧情推进-snowy-home.mp3`）；
2. 填写收歌登记表（Excel），或在管理接口登记档案卡；
3. 负责人试听后调审核接口转正：文件自动搬到 `approved/`，状态改 `approved`；
4. 每个基调设一首**默认曲**（`is_default=true`）——该基调精确匹配不到时兜底用。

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
