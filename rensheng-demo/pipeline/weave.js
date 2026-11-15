// 真实素材 → 长篇互动故事编织器（构建期离线运行，运行时零 LLM）
// 结构由本地骨架保证（可走通、可收敛、5 次选择/局），叙事血肉由 DeepSeek 基于真实知乎帖子改写。
// 运行: node pipeline/weave.js [theme]
import { readFileSync, writeFileSync, existsSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createLLM } from '../src/llm/provider.js';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const SRC = join(ROOT, 'src', 'data', 'sources');
const OUT = join(ROOT, 'src', 'data', 'events');

const LINES = ['bold', 'steady', 'escape'];       // 冒进 / 求稳 / 转向
const TEND = ['dare', 'care', 'turn'];            // 选项倾向，用于结局因果收敛

const THEMES = {
  quit_job: {
    name: '裸辞',
    hero: '你叫林舟，28 岁，在一家不大不小的互联网公司做运营，工作三年。全文统一用「你」，主角身份始终不变。',
    open: '周五晚上十点，你改完第八版活动方案，领导在群里丢下一句「明天再对齐一下」。你盯着天花板，第一次把「走」这个字认真地在心里念了一遍。',
    stages: [
      { bold: '你递了辞职。交接完那天下午走出园区，午后的阳光刺得人睁不开眼。头两周你睡到自然醒、做饭、健身，第三周开始半夜惊醒，手指不自觉去摸手机看余额。',
        steady: '你决定先不走。开始记账、攒钱，午饭从三十块降到十五块的盒饭，把「攒够一年再说」写在备忘录第一行，然后继续改第八版方案。',
        escape: '你不裸辞，转而在公司内部找路：申请转岗、同时悄悄更新简历，想看看有没有不辞职也能换一种活法的可能。' },
      { bold: '空窗第二个月。存款数字每周都在变小，招聘软件上「已读不回」的红色数字在变大；面试官第一次抬起头，问起简历上那段空白。',
        steady: '攒钱到第四个月，体检报告多了两个向上的箭头。更糟的是，新项目交给了别人，你在周会上隐约觉得自己被挪到了桌子的边缘。',
        escape: '白天照常上班，晚上啃新技能、跑面试。你在两套生活之间切换，谁也没告诉，但身体先扛不住了，凌晨两点还在改一份不属于本职的作业。' },
      { bold: '第十一次面试结束后，你坐在写字楼下的花坛边发了很久的呆。手上是两个都不算好的选择：降薪去一家二十人的小公司，或者继续死磕到匹配为止。',
        steady: '摊牌时刻来了。猎头和领导几乎同时找你谈，一边是体面的台阶，一边是攒够了钱却也更疲惫的自己，你发现「再等等」已经不能当答案了。',
        escape: '两条线终于撞在一起：内部转岗有了结果，外部也有了回音。你必须选一个，而且这次没办法两边都留后路。' },
      { bold: '落地后的第一周。新工位、新工牌、新规矩，你在夜里把那半年从头复盘了一遍，第一次敢算清自己到底赢了还是输了。',
        steady: '一年后的某个普通傍晚。你回看那封始终没递出去的辞职信，和它背后被你按住的那点不甘心，灯没开，手机亮了一下又暗了。',
        escape: '尘埃落定前的最后一次盘点：账上的钱、手上的技能、和那些被你悄悄改掉、连自己都没察觉的人生参数。' },
    ],
    endings: {
      bold: '敢拼线 · 硬闯之后', steady: '求稳线 · 按住冲动之后',
      escape: '转向线 · 换轨之后', regret: '清醒线 · 绕回原点，但带着答案',
    },
  },
  startup: {
    name: '20 岁创业',
    hero: '你叫小陈，20 岁，大二辍学，手里攥着攒了三年的 8 万块。全文统一用「你」，主角身份始终不变。',
    open: '你住在城中村隔壁，夜里十点后整片学生区找不到一家像样的宵夜店，群里天天有人喊「有没有人拼单」。一个念头在你脑子里越烧越旺，你盯着那 8 万块的余额，一整夜没睡。',
    stages: [
      { bold: '8 万全砸进去：租了 80 平仓库，招了 8 个骑手，印了一千张传单。第三个月月流水冲到四十多万，你站在仓库门口，觉得这次真的要起飞了。',
        steady: '你只花 4000 块买了辆二手电动车，自己先送半年，把每栋宿舍楼的门禁时间、篮球场几点散场都记在一个卷了边的本子上。',
        escape: '你没孤注一掷，先去一家电商公司上班，拿 6000 块工资养着这个夜里的小生意，下班后再骑着车去谈档口、跑供应链。' },
      { bold: '第四个月，巨头带着「满 25 减 20」进了学校。订单一夜掉了一半，你第一次在 spreadsheet 前算清「每单亏多少、还能撑多少天」。',
        steady: '半年下来你攒了 200 多个固定客户，一个月能净赚六千。要不要找两个同学合伙、把这套打法复制到隔壁学校，成了你每天收车后都在想的事。',
        escape: '副业月利润破万，超过了工资。领导发现你上班总低头看手机，把你叫进了那间玻璃小会议室，门关上的声音很轻。' },
      { bold: '补贴战打到第三个月，8 万加上借来的 5 万全烧光了。8 个骑手围着你吃了顿散伙饭，有人放下筷子说了句让你记了很多年的话。',
        steady: '合伙第一学期就吵了三次：有人要招人铺量，有人坚持轻资产。你发现管人比送单难十倍，最难的一次，两个合伙人当场散了。',
        escape: '要么坦白换弹性工作，要么干脆辞职全职做。那封辞职信你已经在备忘录里写好了，只是光标还停在最后一行，没按发送。' },
      { bold: '关站之后的第一周。你重新骑上那辆二手电动车，或者坐在空了一半的仓库里盘点剩下的货，第一次不去看流水，只去看利润。',
        steady: '第二年春天，站点开到了第三所学校，或者你决定就守着这一所。有人在打听收购，报价写在餐巾纸背面推到你面前。',
        escape: '一年后的账本摊在桌上：哪些品类是真赚钱，哪些只是你自己感动自己，哪一单是整年最重要的转折点。' },
    ],
    endings: {
      bold: '敢拼线 · 烧光之后', steady: '小而美线 · 活着比故事重要',
      escape: '转身线 · 从副业到主业', regret: '复盘线 · 失败是教科书',
    },
  },
  kaoyan: {
    name: '考研',
    hero: '你叫苏晚，22 岁，大三，绩点排在专业中游。全文统一用「你」，主角身份始终不变。',
    open: '秋招的宣讲会你一场没落下，简历投出去石沉大海。室友已经保研了，你在图书馆坐到闭馆音乐响起，把「考研」两个字写在了草稿纸最上面，又划掉，又写了一遍。',
    stages: [
      { bold: '你报了那所报录比 15:1 的 985，把十年真题打印装订成册，每天在图书馆坐满 11 个小时，桌角贴着一张自己写的倒计时。',
        steady: '你报了本校的王牌专业，提前联系好一位导师，方向、书单、复习节奏都定下来了，一切都看起来很稳。',
        escape: '你想了整整三天，决定不考了，把全部精力砸回秋招，想抢在毕业前先给自己找一个落脚点。' },
      { bold: '第四个月，数学真题的正确率卡在 60% 上不去。十月底你在自习室第一次哭，不是因为累，是因为抬头发现身边每个人的进度都比你快。',
        steady: '十月，那位导师突然调去了南方一所新学校，只留下一句「欢迎报考我的新组」——那所学校的专业课，你要从零开始。',
        escape: '海投两百家，过笔试的七家，终面只有一家小公司的运营岗，月薪 5500。签三方的前一晚，辅导员在群里弹出报名截止提醒：还剩 48 小时。' },
      { bold: '十二月考前两周你发着烧刷题；也是这一周，你终于换了个策略：放弃压轴题，把每一道基础题做到零失误。',
        steady: '你要在「换导师留在本校求稳」和「跟着熟悉的导师去新学校、用两个月重啃两门没学过的专业课」之间，选一条不能回头的路。',
        escape: '要么签下那份三方先落脚，要么在截止前 47 小时报名，用 60 天干完别人一年的活。你把两种人生在纸上各写了一列。' },
      { bold: '出分那天。过线 11 分、差 4 分、还是擦线进复试，你盯着屏幕，手指抖得连验证码都点不开，反复刷新了三次。',
        steady: '复试候场。你听见前一个考生出来时低声说了句「老师问得好细」，手里的文献被你捏出了折痕，轮到你的号码被叫到。',
        escape: '入职半年后公司裁员，你在名单上；或者你带着那份 60 天冲刺换来的成绩单，站在调剂系统关闭前的最后一小时。' },
    ],
    endings: {
      bold: '上岸线 · 把一件事干到底', steady: '转弯线 · 天塌下来是换了张牌',
      escape: '职场线 · 没有路标的地方自己走出路', regret: '二战线 · 第一次为自己做决定',
    },
  },
};

// —— 素材挑选：偏好「亲历叙事」而非说教/清单文 ——
function storyScore(s) {
  const c = s.content || '';
  let n = Math.min(c.length, 1500) / 12;
  if (/(我|自己|当时|那年|后来|结果|没想到|第一次|那会儿)/.test(c)) n += 25;
  if (/(后来|结果|没想到|转折|直到|终于|却|反而)/.test(c)) n += 15;
  if (/(\d+年|\d+个月|第[一二三四五六七八九十]次|岁)/.test(c)) n += 10;
  if (s.vote > 20) n += 8;
  if (/(首先|其次|综上|方法论|建议如下|一、|二、|该如何|是否可行)/.test(c.slice(0, 120))) n -= 18;
  return n;
}

function pickSources(theme) {
  const file = join(SRC, `${theme}.json`);
  const list = JSON.parse(readFileSync(file, 'utf8'))
    .filter((s) => (s.content || '').length > 120)
    .sort((a, b) => storyScore(b) - storyScore(a));
  return list.length ? list : [{ author: '知乎答主', title: '真实经历', content: '一段真实的人生经历。', url: '' }];
}

function buildSkeleton(theme) {
  const cfg = THEMES[theme];
  const sources = pickSources(theme);
  let si = 0;
  const take = () => sources[si++ % sources.length];
  const nodes = [];

  nodes.push({ id: `${theme}_open`, stage: 0, line: null, enter: [], exclude: [], prefer: [], context: cfg.open, source: take(), ending: false, isOpen: true });

  for (let st = 1; st <= 4; st++) {
    for (const line of LINES) {
      nodes.push({ id: `${theme}_s${st}_${line}`, stage: st, line, enter: [line], exclude: [], prefer: [line], context: cfg.stages[st - 1][line], source: take(), ending: false });
    }
  }

  const ends = [
    { key: 'bold', prefer: ['bold', 'dare'] },
    { key: 'steady', prefer: ['steady', 'care'] },
    { key: 'escape', prefer: ['escape', 'turn'] },
    { key: 'regret', prefer: ['regret'] },
  ];
  for (const e of ends) {
    nodes.push({ id: `${theme}_end_${e.key}`, stage: 5, line: null, enter: [], exclude: [], prefer: e.prefer, context: `这是「${cfg.endings[e.key]}」的结局。请用 450~600 字收束这一路的因果，写出「因为这样选，所以活成了这样」，不要写成鸡汤，要落在具体的日子、具体的人、具体的一个瞬间上。`, source: take(), ending: true, endingKind: cfg.endings[e.key] });
  }
  return nodes;
}

const SYSTEM = `你是《人生岔路口》的「命运说书人」刘看山，把知乎真实人生亲历改编成可玩的沉浸式互动小说。
铁律：
1. 全程第二人称「你」叙事，一局只有一个主角，姓名、年龄、身份从头到尾一致，不得中途换人。
2. 每个非结局节点正文 380~520 字，分成 3~4 个自然段（段落之间用 \\n\\n 分隔）。必须有具体场景、感官细节、心理活动、对话和时间流逝，像在读一本小说；禁止写成概述、总结或鸡汤。
3. 必须忠于所给「真实素材」里真实发生过的事（人物处境、关键转折、真实结果），不得凭空编造未发生的狗血情节。每段至少扎进一条真实经历，把第一人称「我」的亲历改写成第二人称「你」。
4. 正文结尾停在抉择前一刻，不要写出选项内容，不要写「接下来你会怎么选」这类旁白。
5. 每个非结局节点另给 2~3 个「本情境专属、有真实张力」的选项，选项要是具体行动，禁止「继续」「随便选一个」「再想想」这类废话。
6. 结局节点写 450~600 字，choices 必须是空数组。
7. 输出严格 JSON 对象：键是节点 id，值是 {"narrative":"...","choices":["...","..."]}。不要 markdown 代码块，不要任何解释文字。`;

function nodeBrief(n, theme) {
  const cfg = THEMES[theme];
  const src = n.source;
  const body = (src.content || '').slice(0, 520);
  return `### ${n.id}  [第 ${n.stage} 幕 / ${n.line ?? '通用'} / ${n.ending ? '结局' : '普通节点'}]\n情境（必须承接这个剧情位置）：${n.context}\n真实素材（这一段的血肉来源，务必忠于其中发生的事）：《${src.title}》 答主 @${src.author}：${body}\n${n.ending ? '结局：choices 必须是 []' : '请给出 2~3 个本情境专属选项'}`;
}

function fallback(n) {
  const c = (n.source.content || '').replace(/我/g, '你').slice(0, 480);
  return `${n.context}\n\n${c}\n\n你在原地站了很久，知道这一刻必须做个决定。`;
}

function defaultChoices(n) {
  return ['咬牙按原计划走下去', '先退一步，给自己留条后路', '干脆换个方向试试'];
}

async function weaveTheme(theme) {
  const llm = createLLM();
  const cfg = THEMES[theme];
  const nodes = buildSkeleton(theme);
  const batches = [nodes.slice(0, 9), nodes.slice(9)];
  const narratives = {};
  for (let i = 0; i < batches.length; i++) {
    const batch = batches[i];
    const user = `主题：${cfg.name}\n主角设定：${cfg.hero}\n\n${batch.map((n) => nodeBrief(n, theme)).join('\n\n---\n\n')}\n\n请一次性输出这 ${batch.length} 个节点的 JSON（键为节点 id）。`;
    let ok = false;
    for (let attempt = 0; attempt < 3 && !ok; attempt++) {
      try {
        const raw = await llm.chat(SYSTEM, user, { json: true, maxTokens: 8000 });
        const clean = raw.replace(/^```json\s*/i, '').replace(/^```\s*/, '').replace(/```\s*$/, '').trim();
        const parsed = JSON.parse(clean);
        let hit = 0;
        for (const n of batch) {
          if (parsed[n.id]?.narrative) { narratives[n.id] = parsed[n.id]; hit++; }
        }
        console.log(`[weave] ${theme} batch${i + 1}: ${hit}/${batch.length} nodes (attempt ${attempt + 1})`);
        ok = hit >= Math.ceil(batch.length * 0.7);
        if (!ok) await new Promise((r) => setTimeout(r, 1500));
      } catch (e) {
        console.log(`[weave] ${theme} batch${i + 1} attempt ${attempt + 1} failed: ${e.message.slice(0, 120)}`);
        await new Promise((r) => setTimeout(r, 2000));
      }
    }
  }

  const events = nodes.map((n) => {
    const gen = narratives[n.id] ?? {};
    const narrative = (gen.narrative || fallback(n)).trim();
    const labels = n.ending ? [] : ((gen.choices?.length ? gen.choices : defaultChoices(n)) || defaultChoices(n)).slice(0, 3);
    const choices = labels.map((label, i) => {
      if (n.isOpen) return { id: String.fromCharCode(65 + i), label, set: [LINES[i] ?? LINES[0], TEND[i] ?? TEND[0], 's0'] };
      const tend = (n.stage >= 3 && i === 2) ? 'regret' : (TEND[i] ?? TEND[0]);
      return { id: String.fromCharCode(65 + i), label, set: [n.line, tend, `s${n.stage}_${i}`] };
    });
    const ev = {
      id: n.id, theme, stage: n.stage, enter: n.enter, exclude: n.exclude, prefer: n.prefer,
      narrative,
      attribution: { author: `@${n.source.author}`, url: n.source.url, note: `改编自知乎答主 @${n.source.author} 的真实经历《${n.source.title}》` },
      choices, ending: n.ending,
    };
    if (n.ending) ev.endingKind = n.endingKind;
    return ev;
  });

  writeFileSync(join(OUT, `${theme}.json`), JSON.stringify(events, null, 2), 'utf8');
  const minLen = Math.min(...events.map((e) => e.narrative.length));
  const avg = Math.round(events.reduce((s, e) => s + e.narrative.length, 0) / events.length);
  console.log(`[weave] ${theme}: ${events.length} events, avg ${avg} chars, min ${minLen}, sources ${new Set(events.map(e => e.attribution.author)).size}`);
  return events;
}

const only = process.argv[2];
const themes = only ? [only] : Object.keys(THEMES);
const results = await Promise.allSettled(themes.map(weaveTheme));
for (const r of results) if (r.status === 'rejected') console.error('[weave] FATAL', r.reason);
console.log('[weave] ALL DONE');
