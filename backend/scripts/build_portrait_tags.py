# -*- coding: utf-8 -*-
"""生成立绘库标签文件 portrait_library/tags.json（可重复执行，幂等）。

标签由人工按 50 张预置立绘的实际画面标注，用于「故事题材 + 主角人设/性格」
与库存立绘的综合匹配。修改 TAGS 后重跑本脚本即可，不需要手改 JSON。

标签维度：
  genres   系统题材 id（realistic/romance/healing/angst/uplift/suspense/horror/fantasy）
            标注为「这张图适合出现在哪些题材」，不是图片本身的画风。
  styles   视觉风格：ancient（古风/和风/旗袍/长衫/太极）、modern（现代）。
  art_family 画风族：photo-cinematic（写实电影感）/ ink-wash（水墨国风）
            / anime-cel（日漫赛璐璐）。背景与立绘共用此字段，匹配时按族约束。
            现有 50 张预置立绘全是日漫赛璐璐，默认标 anime-cel；
            后续补的 100 张由生成 Agent 明确标注，不在此覆盖。
  vibe     气质：给玩家感知的第一印象，用于性格气质匹配。
  traits   性格关键词：与账本 PersonRecord.traits / 用户人设描述做文本匹配。
  roles    适合的角色定位：主角/配角/长辈/职业身份等。
  keywords 外貌与特征词：与 appearance 文本做命中匹配。

注意：库里没有恐怖题材专用的怪物/非人立绘，horror 题材大多会走定制生图，
这是如实标注而非遗漏；悬疑题材可命中冷静/硬朗气质角色。
"""
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "resources" / "portraits" / "tags.json"

# key 为文件名（不含扩展名），与 portrait_library 中的 .webp 一一对应。
TAGS: dict[str, dict] = {
    "01_幼儿_男4岁_雨衣": {
        "genres": ["realistic", "healing", "uplift"],
        "styles": ["modern"], "vibe": ["童真", "活泼", "可爱"],
        "traits": ["天真", "好奇", "开朗"], "roles": ["儿童", "主角", "配角"],
        "keywords": ["雨衣", "小孩", "幼儿", "短发"],
    },
    "02_幼儿_女5岁_双马尾眼镜": {
        "genres": ["realistic", "healing", "uplift"],
        "styles": ["modern"], "vibe": ["聪慧", "可爱", "乖巧"],
        "traits": ["聪明", "认真", "好奇"], "roles": ["儿童", "主角", "配角"],
        "keywords": ["双马尾", "眼镜", "红裙", "幼儿"],
    },
    "03_幼儿_男6岁_倔强弹珠": {
        "genres": ["realistic", "uplift", "angst"],
        "styles": ["modern"], "vibe": ["倔强", "好胜", "童真"],
        "traits": ["倔强", "不服输", "坚毅"], "roles": ["儿童", "主角"],
        "keywords": ["背带裤", "弹珠", "短发", "幼儿"],
    },
    "04_幼儿_女4岁_困倦布熊": {
        "genres": ["healing", "realistic"],
        "styles": ["modern"], "vibe": ["安静", "软萌", "慵懒"],
        "traits": ["温柔", "内向", "安静"], "roles": ["儿童", "配角"],
        "keywords": ["玩偶", "布熊", "睡衣", "幼儿"],
    },
    "05_儿童_男8岁_棒球帽书包": {
        "genres": ["realistic", "uplift", "healing"],
        "styles": ["modern"], "vibe": ["阳光", "活力", "普通"],
        "traits": ["开朗", "活泼", "友善"], "roles": ["小学生", "主角", "配角"],
        "keywords": ["棒球帽", "书包", "小学生", "短发"],
    },
    "06_儿童_女9岁_抱书小学生": {
        "genres": ["healing", "realistic", "uplift"],
        "styles": ["modern"], "vibe": ["文静", "认真", "乖巧"],
        "traits": ["文静", "认真", "内向"], "roles": ["小学生", "主角", "配角"],
        "keywords": ["水手服", "书", "小学生", "黑发"],
    },
    "07_儿童_男10岁_足球少年": {
        "genres": ["uplift", "realistic", "healing"],
        "styles": ["modern"], "vibe": ["阳光", "活力", "热血"],
        "traits": ["开朗", "坚毅", "好胜"], "roles": ["少年", "主角"],
        "keywords": ["足球", "运动服", "短发", "球鞋"],
    },
    "08_儿童_女7岁_画画女孩": {
        "genres": ["healing", "realistic", "uplift"],
        "styles": ["modern"], "vibe": ["文艺", "安静", "童真"],
        "traits": ["温柔", "细腻", "内向"], "roles": ["儿童", "主角", "配角"],
        "keywords": ["背带裤", "画画", "短发", "儿童"],
    },
    "09_儿童_男9岁_牙套酷小孩": {
        "genres": ["realistic", "uplift", "healing"],
        "styles": ["modern"], "vibe": ["自信", "新潮", "活泼"],
        "traits": ["自信", "开朗", "幽默"], "roles": ["儿童", "主角", "配角"],
        "keywords": ["牙套", "条纹衫", "短发", "儿童"],
    },
    "10_少年_女12岁_抱书初中生": {
        "genres": ["realistic", "healing", "uplift"],
        "styles": ["modern"], "vibe": ["文静", "认真", "青涩"],
        "traits": ["文静", "认真", "内向"], "roles": ["初中生", "主角", "配角"],
        "keywords": ["校服", "书", "初中生", "黑发"],
    },
    "11_少年_男13岁_眼镜理科生": {
        "genres": ["realistic", "uplift", "suspense"],
        "styles": ["modern"], "vibe": ["理性", "冷静", "书卷气"],
        "traits": ["理性", "冷静", "聪明", "认真"], "roles": ["初中生", "主角", "配角"],
        "keywords": ["眼镜", "校服", "短发", "理科"],
    },
    "12_少年_女11岁_素描本少女": {
        "genres": ["healing", "realistic", "uplift"],
        "styles": ["modern"], "vibe": ["文艺", "安静", "细腻"],
        "traits": ["细腻", "内向", "温柔"], "roles": ["少女", "主角", "配角"],
        "keywords": ["素描本", "画画", "长发", "学生"],
    },
    "13_少年_男12岁_剑道部": {
        "genres": ["uplift", "fantasy", "realistic"],
        "styles": ["modern", "ancient"], "vibe": ["坚毅", "自律", "英气"],
        "traits": ["坚毅", "自律", "冷静"], "roles": ["少年", "主角"],
        "keywords": ["剑道", "竹刀", "剑道服", "短发"],
    },
    "14_少女_女14岁_冷淡优等生": {
        "genres": ["angst", "realistic", "suspense"],
        "styles": ["modern"], "vibe": ["冷淡", "疏离", "优等生"],
        "traits": ["冷淡", "理性", "独立", "认真"], "roles": ["初中生", "主角", "配角"],
        "keywords": ["黑长直", "校服", "冷淡", "优等生"],
    },
    "15_少年_男14岁_朋克叛逆": {
        "genres": ["angst", "uplift", "suspense"],
        "styles": ["modern"], "vibe": ["叛逆", "冷峻", "张扬"],
        "traits": ["叛逆", "桀骜", "独立"], "roles": ["少年", "主角", "配角"],
        "keywords": ["朋克", "黑衣", "莫西干", "叛逆"],
    },
    "16_少女_女16岁_吉他阳光": {
        "genres": ["uplift", "romance", "healing"],
        "styles": ["modern"], "vibe": ["阳光", "文艺", "开朗"],
        "traits": ["开朗", "热情", "自由"], "roles": ["高中生", "主角"],
        "keywords": ["吉他", "长发", "裙子", "音乐"],
    },
    "17_少年_男17岁_棒球部": {
        "genres": ["uplift", "romance", "realistic"],
        "styles": ["modern"], "vibe": ["阳光", "热血", "运动"],
        "traits": ["开朗", "坚毅", "友善"], "roles": ["高中生", "主角"],
        "keywords": ["棒球", "棒球服", "短发", "运动"],
    },
    "18_少女_女15岁_俏皮黑水手": {
        "genres": ["romance", "healing", "uplift"],
        "styles": ["modern"], "vibe": ["俏皮", "活泼", "青春"],
        "traits": ["活泼", "俏皮", "开朗"], "roles": ["高中生", "主角", "配角"],
        "keywords": ["水手服", "黑袜", "短发", "学生"],
    },
    "19_少年_男16岁_和风剑客": {
        "genres": ["fantasy", "uplift", "suspense"],
        "styles": ["ancient"], "vibe": ["冷峻", "英气", "孤高"],
        "traits": ["冷静", "坚毅", "独立", "孤高"], "roles": ["剑客", "主角"],
        "keywords": ["和风", "剑", "白发", "剑道服", "古风"],
    },
    "20_少女_女18岁_旗袍端庄": {
        "genres": ["fantasy", "romance", "realistic"],
        "styles": ["ancient"], "vibe": ["端庄", "优雅", "古典"],
        "traits": ["温柔", "端庄", "内敛", "坚定"], "roles": ["千金", "主角", "长辈"],
        "keywords": ["旗袍", "红裙", "长发", "古风"],
    },
    "21_青年_中性18岁_小提琴少年": {
        "genres": ["healing", "romance", "fantasy"],
        "styles": ["modern", "ancient"], "vibe": ["文艺", "清冷", "优雅"],
        "traits": ["细腻", "冷静", "温柔"], "roles": ["艺术生", "主角", "配角"],
        "keywords": ["小提琴", "中性", "白发", "艺术"],
    },
    "22_青年_男22岁_大学生": {
        "genres": ["realistic", "romance", "uplift"],
        "styles": ["modern"], "vibe": ["普通", "沉稳", "干净"],
        "traits": ["踏实", "温和", "普通"], "roles": ["大学生", "主角", "配角"],
        "keywords": ["西装", "大学生", "短发", "青年"],
    },
    "23_青年_女21岁_温柔针织": {
        "genres": ["healing", "romance", "realistic"],
        "styles": ["modern"], "vibe": ["温柔", "治愈", "恬静"],
        "traits": ["温柔", "体贴", "安静"], "roles": ["青年", "主角", "恋人"],
        "keywords": ["针织衫", "长裙", "长发", "温柔"],
    },
    "24_青年_男24岁_职场新人": {
        "genres": ["realistic", "uplift", "angst"],
        "styles": ["modern"], "vibe": ["干练", "认真", "青涩"],
        "traits": ["认真", "上进", "踏实"], "roles": ["职场新人", "主角", "配角"],
        "keywords": ["西装", "领带", "职场", "短发"],
    },
    "25_青年_女23岁_女机修师": {
        "genres": ["realistic", "uplift", "fantasy"],
        "styles": ["modern"], "vibe": ["干练", "爽朗", "专业"],
        "traits": ["干练", "独立", "直率"], "roles": ["技师", "主角", "配角"],
        "keywords": ["工装", "机修", "短发", "工具"],
    },
    "26_青年_男20岁_篮球少年": {
        "genres": ["uplift", "romance", "realistic"],
        "styles": ["modern"], "vibe": ["阳光", "热血", "运动"],
        "traits": ["开朗", "好胜", "友善"], "roles": ["大学生", "主角"],
        "keywords": ["篮球", "球衣", "短发", "运动"],
    },
    "27_青年_女25岁_医生": {
        "genres": ["healing", "realistic", "angst"],
        "styles": ["modern"], "vibe": ["专业", "冷静", "温柔"],
        "traits": ["冷静", "专业", "理性", "温柔"], "roles": ["医生", "主角", "配角"],
        "keywords": ["白大褂", "医生", "长发", "职业"],
    },
    "28_青年_男21岁_画师": {
        "genres": ["healing", "romance", "realistic"],
        "styles": ["modern", "ancient"], "vibe": ["文艺", "安静", "温柔"],
        "traits": ["细腻", "内向", "温柔"], "roles": ["画师", "主角", "配角"],
        "keywords": ["画师", "衬衫", "长发", "艺术"],
    },
    "29_壮年_女28岁_女高管": {
        "genres": ["realistic", "angst", "romance"],
        "styles": ["modern"], "vibe": ["干练", "强势", "冷艳"],
        "traits": ["强势", "理性", "独立", "果断"], "roles": ["高管", "主角", "配角"],
        "keywords": ["西装", "职业装", "短发", "高管"],
    },
    "30_壮年_男30岁_建筑师": {
        "genres": ["realistic", "healing", "romance"],
        "styles": ["modern"], "vibe": ["沉稳", "专业", "温和"],
        "traits": ["沉稳", "认真", "可靠"], "roles": ["建筑师", "主角", "配角"],
        "keywords": ["风衣", "建筑师", "短发", "职业"],
    },
    "31_壮年_女32岁_面包师": {
        "genres": ["healing", "realistic", "romance"],
        "styles": ["modern"], "vibe": ["温暖", "亲切", "朴实"],
        "traits": ["温柔", "踏实", "开朗"], "roles": ["面包师", "主角", "配角"],
        "keywords": ["围裙", "面包师", "长发", "烘焙"],
    },
    "32_壮年_男27岁_佣兵": {
        "genres": ["suspense", "fantasy", "angst"],
        "styles": ["modern"], "vibe": ["硬朗", "冷峻", "危险"],
        "traits": ["冷静", "坚毅", "孤高", "果断"], "roles": ["佣兵", "主角", "配角"],
        "keywords": ["迷彩", "佣兵", "战术", "短发"],
    },
    "33_壮年_女30岁_瑜伽教练": {
        "genres": ["healing", "uplift", "realistic"],
        "styles": ["modern"], "vibe": ["健康", "温柔", "活力"],
        "traits": ["温柔", "自律", "开朗"], "roles": ["教练", "主角", "配角"],
        "keywords": ["瑜伽", "运动装", "长发", "健身"],
    },
    "34_壮年_男34岁_疲惫社畜": {
        "genres": ["angst", "realistic", "healing"],
        "styles": ["modern"], "vibe": ["疲惫", "木讷", "压抑"],
        "traits": ["疲惫", "隐忍", "老实", "内向"], "roles": ["上班族", "主角", "配角"],
        "keywords": ["衬衫", "眼镜", "公文包", "社畜"],
    },
    "35_壮年_女26岁_偶像歌手": {
        "genres": ["uplift", "romance", "realistic"],
        "styles": ["modern"], "vibe": ["闪耀", "活泼", "自信"],
        "traits": ["自信", "开朗", "努力"], "roles": ["偶像", "主角", "配角"],
        "keywords": ["偶像", "舞台服", "双马尾", "歌手"],
    },
    "36_中年_男42岁_书法家": {
        "genres": ["fantasy", "healing", "realistic"],
        "styles": ["ancient"], "vibe": ["儒雅", "沉稳", "仙风"],
        "traits": ["沉稳", "内敛", "儒雅", "专注"], "roles": ["书法家", "长辈", "配角"],
        "keywords": ["长衫", "毛笔", "书法", "古风"],
    },
    "37_中年_女45岁_校长": {
        "genres": ["realistic", "healing", "angst"],
        "styles": ["modern"], "vibe": ["威严", "端庄", "理性"],
        "traits": ["威严", "理性", "负责", "果断"], "roles": ["校长", "长辈", "配角"],
        "keywords": ["西装", "校长", "短发", "职业"],
    },
    "38_中年_男38岁_摇滚乐手": {
        "genres": ["angst", "uplift", "romance"],
        "styles": ["modern"], "vibe": ["叛逆", "狂放", "沧桑"],
        "traits": ["叛逆", "自由", "桀骜"], "roles": ["乐手", "主角", "配角"],
        "keywords": ["皮衣", "吉他", "长发", "摇滚"],
    },
    "39_中年_女40岁_市场摊主": {
        "genres": ["realistic", "healing", "uplift"],
        "styles": ["modern"], "vibe": ["朴实", "热情", "干练"],
        "traits": ["热情", "踏实", "直率"], "roles": ["摊主", "长辈", "配角"],
        "keywords": ["围裙", "市场", "短发", "市民"],
    },
    "40_中年_男47岁_警察": {
        "genres": ["suspense", "realistic", "angst"],
        "styles": ["modern"], "vibe": ["正直", "硬朗", "可靠"],
        "traits": ["正直", "坚毅", "负责", "冷静"], "roles": ["警察", "主角", "配角"],
        "keywords": ["警服", "警察", "短发", "制服"],
    },
    "41_中年_女36岁_程序员": {
        "genres": ["realistic", "uplift", "healing"],
        "styles": ["modern"], "vibe": ["理性", "低调", "专注"],
        "traits": ["理性", "专注", "内向", "聪明"], "roles": ["程序员", "主角", "配角"],
        "keywords": ["卫衣", "眼镜", "程序员", "短发"],
    },
    "42_中老年_男58岁_退休工程师": {
        "genres": ["realistic", "healing", "uplift"],
        "styles": ["modern"], "vibe": ["沉稳", "慈和", "阅历"],
        "traits": ["沉稳", "温和", "认真"], "roles": ["长辈", "配角", "导师"],
        "keywords": ["退休", "工程师", "白发", "老人"],
    },
    "43_中老年_女55岁_广场舞阿姨": {
        "genres": ["healing", "uplift", "realistic"],
        "styles": ["modern"], "vibe": ["热情", "开朗", "活力"],
        "traits": ["热情", "开朗", "爱热闹"], "roles": ["长辈", "配角"],
        "keywords": ["广场舞", "扇子", "短发", "阿姨"],
    },
    "44_中老年_男62岁_铁匠": {
        "genres": ["fantasy", "realistic", "uplift"],
        "styles": ["ancient", "modern"], "vibe": ["质朴", "硬朗", "厚重"],
        "traits": ["踏实", "坚毅", "沉默"], "roles": ["铁匠", "长辈", "配角"],
        "keywords": ["铁匠", "围裙", "锤子", "灰发"],
    },
    "45_中老年_女60岁_旗袍老太太": {
        "genres": ["fantasy", "romance", "healing"],
        "styles": ["ancient"], "vibe": ["优雅", "端庄", "从容"],
        "traits": ["从容", "端庄", "温和"], "roles": ["长辈", "配角", "祖母"],
        "keywords": ["旗袍", "银发", "老太太", "古风"],
    },
    "46_中老年_男51岁_小馆主厨": {
        "genres": ["healing", "realistic", "uplift"],
        "styles": ["modern"], "vibe": ["亲切", "朴实", "手艺"],
        "traits": ["亲切", "踏实", "专注"], "roles": ["厨师", "长辈", "配角"],
        "keywords": ["厨师服", "围裙", "主厨", "短发"],
    },
    "47_老年_男72岁_太极宗师": {
        "genres": ["fantasy", "healing", "uplift"],
        "styles": ["ancient"], "vibe": ["仙风道骨", "沉稳", "威严"],
        "traits": ["沉稳", "内敛", "智慧", "威严"], "roles": ["宗师", "长辈", "导师"],
        "keywords": ["太极", "白衣", "白须", "古风", "宗师"],
    },
    "48_老年_女70岁_慈祥奶奶": {
        "genres": ["healing", "realistic", "angst"],
        "styles": ["modern"], "vibe": ["慈祥", "温暖", "包容"],
        "traits": ["慈祥", "温柔", "包容"], "roles": ["长辈", "配角", "祖母"],
        "keywords": ["奶奶", "银发", "开衫", "老人"],
    },
    "49_老年_男80岁_翻相册老人": {
        "genres": ["angst", "healing", "realistic"],
        "styles": ["modern"], "vibe": ["怀旧", "沧桑", "沉默"],
        "traits": ["怀旧", "沉默", "温和"], "roles": ["长辈", "配角", "祖父"],
        "keywords": ["相册", "老人", "白发", "回忆"],
    },
    "50_老年_女66岁_抱猫馆员": {
        "genres": ["healing", "fantasy", "realistic"],
        "styles": ["modern"], "vibe": ["温柔", "安静", "神秘"],
        "traits": ["温柔", "安静", "细腻"], "roles": ["馆员", "长辈", "配角"],
        "keywords": ["猫", "馆员", "银发", "图书"],
    },
}


def main() -> None:
    library = OUT.parent
    actual = {p.stem for p in library.glob("*.webp")}
    declared = set(TAGS)
    missing = actual - declared  # 有图无标签：匹配不到，会走生图，属安全降级
    stale = declared - actual    # 有标签无图：需清理，否则匹配到不存在的文件
    if stale:
        raise SystemExit(f"标签引用了不存在的立绘：{sorted(stale)}")

    # 预置 50 张全是日漫赛璐璐风；已显式标注 art_family 的条目（如后续补图）保留不动。
    for tag in TAGS.values():
        tag.setdefault("art_family", "anime-cel")

    payload = {
        "version": 2,
        "note": "人工标注的立绘库标签：题材/视觉风格/画风族/气质/性格/角色定位/外貌关键词。"
                "现有 50 张为 anime-cel，horror 没有专用立绘通常走定制生图。",
        "image_count": len(actual),
        "unlabeled": sorted(missing),
        "tags": TAGS,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT} with {len(TAGS)} tagged portraits; unlabeled={sorted(missing)}")


if __name__ == "__main__":
    main()
