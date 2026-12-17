/* ============================================================
   编排层：把「取数据 → 交给组件画」串起来。
   这里不出现任何组件的内部细节（不碰 .vc-* 类名、不碰 SVG）。

   依赖（都在 index.html 里按顺序引好）：
     Icon             components/icons.js
     CalendarPopup    components/calendar.js
     SettingsPage     components/settings.js
   ============================================================ */

const pad = n => String(n).padStart(2, "0");
const toKey = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const fromKey = s => {
  const [y, m, d] = s.split("-").map(Number);
  return new Date(y, m - 1, d);
};
const shiftDay = (key, n) => {
  const d = fromKey(key);
  d.setDate(d.getDate() + n);
  return toKey(d);
};
/* ★ 2026-11-07：一天从几点算起跟着配置走（`day_start`，默认 08:00）。
   凌晨 00:40 打开软件，"今天"还是昨天 —— 用户在玩到一点的那晚要的就是这个。
   ★ 定义在 ui/dayclock.py，服务端那边是同一套算法；两边都改才算改对。
   ★★ 这里**不能读 `state.cfg`**（2026-11-07 修，界面白屏过一次）：
      `const state = { date: todayKey(), ... }` —— 初始化 state 的时候读它自己，
      撞上 JS 的暂时性死区（TDZ），`Cannot access 'state' before initialization`。
      这个异常发生在模块顶层，**整份 app.js 从那一行就停了**，页面上只剩
      index.html 的静态框架（顶栏、左栏），右边一片空白 —— 看着像"崩了"，
      其实一行日志都没有。所以起点值先放在这里，配置读回来再覆盖。 */
let DAY_START_MIN = 8 * 60;                    // 08:00
const dayStartMin = () => DAY_START_MIN;
const setDayStart = (text) => {
  const [h, m] = String(text || "08:00").split(":").map(Number);
  DAY_START_MIN = (isNaN(h) ? 8 : h) * 60 + (isNaN(m) ? 0 : m);
};
const todayKey = () => {
  const d = new Date();
  d.setMinutes(d.getMinutes() - DAY_START_MIN);
  return toKey(d);
};
const WEEK_CN = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

const state = {
  date: todayKey(),
  cfg: null,
  summary: "",    // 已停用：那句手写总结的框 2026-11-02 深夜删了，前端不再读写它
  lastEnd: "",    // 这一天最后一条的结束时间（补记时拿来当"开始"的预填）
  hasCache: {},   // 'YYYY-MM' -> Set(有记录的日期)
};

const $ = id => document.getElementById(id);

async function api(path) {
  const res = await fetch(path, { cache: "no-store" });
  if (!res.ok) throw new Error(`${path} -> ${res.status}`);
  return res.json();
}

function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}

/* ---------------- 顶栏日期 ---------------- */

function paintDate() {
  const d = fromKey(state.date);
  const isToday = state.date === todayKey();
  $("dateMain").textContent = `${d.getMonth() + 1} 月 ${d.getDate()} 日`;
  // 这里只写"周几"，不再重复写"今天"——右边已经有「今天」按钮了
  $("dateSub").textContent = WEEK_CN[d.getDay()];
  $("todayBtn").classList.toggle("is-current", isToday);
}

/* ---------------- 当天表格 ---------------- */

/** 秒 → 人话时长。表格里和合计栏共用一套说法，免得同一个数出现两种写法 */
function fmtSpan(sec) {
  sec = Math.max(0, Math.round(Number(sec) || 0));
  const m = Math.round(sec / 60);
  if (m < 1) return `${sec} 秒`;
  if (m < 60) return `${m} 分`;
  const h = Math.floor(m / 60), rm = m % 60;
  return rm ? `${h} 小时 ${rm} 分` : `${h} 小时`;
}

/* ---------------- 顶部：总结区 ----------------

   结构实例（F:\实例.docx）里最上面那一块叫「总结区」，其余才是按开始时间
   一条条往下排的记录。现在这里是**两张卡**（2026-11-02 深夜，用户第十五轮）：

     ① 日记卡：这一天的日记
     ② 补记卡：「＋ 新增一条」

   ★ 用户这一轮的原话：「去掉红色矩形的区域，把新增一条和日记分开，分成两个框，
     这两个框后面的背景也是随机的，是从 F:\时间日记\img\背景 这个路径下随机选的」。
     所以：删掉「一句话总结」那个框、删掉日记右上角那颗「重写」按钮，
     日记和「＋ 新增一条」各成一个框，两个框各贴一张当天的照片当底（见 scenery.js）。

   ★ 一句话总结为什么彻底删掉，而不是挪个地方：它和「日记」是同一件事的两种写法
     （一句是人写的，一篇是替你写的）。留一个空框在那儿，人第一次打开会以为
     必须先写那句才能有日记 —— 其实日记跟它没关系（它只是日记里最先说的那句）。
     数据没删：`data/notes/<日期>.json` 里的 `__summary__` 还在，
     写日记时照样会把它原样放在最前面（ui/server.py 的 build_messages）。

   ★★ 2026-11-02 深夜第二轮（第十六轮），用户圈掉了日记卡的**左上角**：
     「去掉左上角的总结，然后对于日记也要像其他的内容区一样加上护眼背景，
      并且可以随时编辑」。红框圈的是「总结」那行小字 + 「这天一共记了 10 小时 20 分」。
     三件事的落点：
       ① 「总结」标题和那行合计整个不画了（.sum-head / .sum-line 连同样式一起删）
          —— 页面上从此没有"今天一共记了多久"。这条是红框里圈掉的，不是漏掉的。
       ② 日记正文套一层 .diary-line，时光集下和记录卡的内容区**同一块米色护眼底**。
       ③ 日记可以点开改（见下面的 beginDiaryEdit），改完存进 data/diary/<日期>.json。
     ★ 「夜晚 · 23:55」那颗 chip 没删：它本来是配着「总结」站在左边那行的，
       现在挪到日记标题这一行的右端（.diary-head 里），位置几乎没动。

   ★★ 2026-11-03 中午（第十七轮），用户圈了日记正文的**四处**：
     「上下的护眼背景要连起来，每一行开头位置对其，图片里最后一行太靠前了，
      每个句号后不需要换行，一行写满后再换行」。四件事是同一个病：**一句一行**。
     落点：
       ① diaryPaint() 把段落接成一串，满一行才折行；
       ② 缩进从 p 的 text-indent 改成 .diary-text 的 padding-left —— 每行都缩，
          折行那截不再掉回最左边（这是"最后一行太靠前"的根子）；
       ③ 存盘也跟着改成"一整段"（flatDiary），否则下次打开又变回一句一行。

   ★★ 2026-11-03 下午（第十八轮），用户又圈了正文的**左右两侧**：
     「左边要对齐，右边也要是一样长的，就算那一行没写满，后面的背景也要和上面
      一样长，上下两行之间有明显的背景之间的分割线……本质是只有一个文本背景，
      但可以拉伸，长度固定，只是上下的宽度会随着文本有几行进行变化」。
     一句话：**底色不能再跟着每行的字走了，要变成一整块能长高的纸**。
     落点：
       ① diaryPaint() 不再套 .diary-line，正文就是一个 <p>；
       ② 底色画在 .diary-text 这个块上（照片主题下），宽度定死、高度跟行数走；
       ③ 第十七轮那套"米色上下各伸 .45em、靠行距叠在一起"整段删掉 ——
          叠出来的接缝正是用户说的"分割线"。
     ★ 记录行（.what-line）当时判的是"不动"。**判错了**：2026-11-03 深夜
       他截了一条合并后的长标签，照样折成两行，底被劈成两块。
       现在记录行也改成块了（block + fit-content，见 styles.css）。
       一句话：**行数是数据决定的，不是"这句话短"就能当结构前提。**
   ============================================================ */

/** 顶部那块：两张卡 —— 日记一张、「＋ 新增一条」一张 */
function paintSummary(data) {
  const wrap = $("summaryWrap");
  /* 那张「补一条」的表也在这块里，重画就连着 DOM 一起没了。
     ★ 用 closeAdd() 而不是把变量置空：它会顺手 abort 掉挂在 document 上的
       那个 pointerdown（否则每重画一次就多留一个空转的监听）。 */
  closeAdd();
  wrap.innerHTML = "";
  const box = el("div", "summary");

  /* —— 第一张卡：这一天的日记 ——
     卡片自己的底纱是按这张照片的亮度算的（--veil），字才站得住；
     正文那一整块米色纸见 styles.css 的 `html[data-theme="photo"] .diary-text`。 */
  const card = el("section", "sumcard");

  /* 日记：机器写的那一篇（也可以自己改）。它自己去取数据
     （paintSummary 是同步的），取回来再画。
     ★ prev_diary：昨天那篇写好了没有（服务端只在这一页是"今天"时给）。
     ★ hasRows：这一天有没有记录 —— 有才给「写日记」那颗按钮。
       一条记录都没有时按下去只会得到「这一天没有记录，没什么可写的」，
       不如一开始就别让它出现（脏按钮比没有按钮更让人困惑）。 */
  paintDiary(card, data.prev_diary || null, (data.rows || []).length > 0);

  /* —— 第二张卡：「＋ 新增一条」——
     ★ 2026-11-01 深夜改。第一版是个 22px 的小胶囊，绝对定位在卡片右下角 ——
       我当时的理由是"它是备用出口，摆在最显眼的地方反而抢戏"。
       用户的原话：「这个新增太小了，我都没看见」。**看不见等于没做**，
       再克制的设计也得以"能找到"为前提。
     ★ 2026-11-02 深夜：用户要它**单独成一个框**。原来它挤在日记卡的最下面，
       和"这一天写了什么"是同一个框里的两件事 —— 一件是内容，一件是动作。
       现在它有自己的卡：框的高度就是它的高度，点开那张表也在它里面展开。 */
  const addCard = el("section", "sumcard is-add");
  const addBtn = el("button", "addrow", "＋ 新增一条");
  addBtn.type = "button";
  addBtn.title = "补一条：自己写开始、结束和内容";
  addBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    openAdd();
  });
  addCard.appendChild(addBtn);

  box.appendChild(card);
  box.appendChild(addCard);
  wrap.appendChild(box);

  /* 两张卡各贴一张当天的照片。★ 交给 scenery.js 而不是在这里 fetch：
     一天的图只问一次（整页那张和这两张都在同一个响应里），
     而且"贴上去 + 按亮度定纱的浓度"那段逻辑只能有一份。 */
  if (window.Scenery && Scenery.paintCard) {
    Scenery.paintCard(card, "diary");
    Scenery.paintCard(addCard, "add");
  }
  // 时段名和钟点由 tod.js 填。它自己每分钟刷一次，这里只是让它立刻填上
  if (window.TimeOfDay) TimeOfDay.tick();
}

/* ---------------- 日记 ----------------

   用户原话（2026-11-02，第十一轮）：
     「每天可以根据一天的时间安排进行自动总结，这里的总结不是简单的把一天时间
      排列，而是真的像日记一样的语言文字，每天晚上 12 点自动总结，这个方式允许
      可以联网实现，就是可以有个按钮，按一下这个按钮就检测有没有网络，
      有网络就可以开始自动总结」

   ★ 2026-11-02 深夜（第十五轮），用户把那个按钮划掉了：
     「去掉红色矩形的区域」—— 圈的是日记右上角那颗「重写」。
     所以这一块现在**只读**：写日记只有一条路，凌晨 0 点过后由服务端自己写
     （见 server.py 的 diary_tick）。前端不再有任何"现在写一篇"的入口。
     ★ 为什么删掉也不可惜：默认那档（本机拼）是确定性的，点一次只是换一个说法；
       模型那档才是真的重写，而它要 Key、要网、要钱 —— 三样都是半夜更省事。
     想再要手动入口，先把这话跟用户确认一遍再加。

   所以这里剩三种样子：

     ① 有日记   → 标题 + 正文 + 一行小字（什么时候、怎么来的）
     ② 没日记   → 一句说明「每天凌晨自动写」
     ③ 昨天的写好了 → 一个能走过去的入口

   ★ 为什么不在前端直接调模型接口：API Key 不能出现在浏览器里。
     哪怕只绑 127.0.0.1，页面上的脚本和扩展都读得到。key 只在服务端用一次。
   ============================================================ */

let diarySeq = 0;          // 每次重画/翻页 +1：异步回来的旧结果认不出自己就丢掉

function paintDiary(box, prevDiary, hasRows) {
  const ctx = {
    date: state.date,
    prev: prevDiary || null,
    rec: null,
    ready: true,
    auto: true,
    engine: "rule",        // rule = 本机拼（不联网）；llm = 调模型
    hasRows: !!hasRows,    // 这一天有没有记录（决定要不要给「写日记」按钮）
  };

  const wrap = el("div", "diary");
  const head = el("div", "diary-head");
  head.appendChild(el("span", "diary-k", "这一天的日记"));
  /* ★ 2026-11-03 晚（第十九轮）：「写日记」按钮挂在**标题那一行**的右端，
     不在这一行 —— 用户画的红框压在标题行右侧，见 diaryPaint 里的 .diary-trow。 */
  /* 时段 chip（「夜晚 · 23:55」）。它原来是配着「总结」站在卡片顶行左边的，
     2026-11-02 深夜那块被圈掉了，它挪到这一行的右端 —— 它是这一页配色的出处，
     也是页面上唯一写着"现在几点"的地方，不该跟着一起消失（见 paintSummary 上面那段）。 */
  head.appendChild(el("span", "tod-chip"));
  wrap.appendChild(head);

  const body = el("div", "diary-body");
  wrap.appendChild(body);

  ctx.wrap = wrap;
  ctx.body = body;
  box.appendChild(wrap);

  diaryLoad(ctx);
  return wrap;
}

async function diaryLoad(ctx) {
  const tag = ++diarySeq;
  let info;
  try {
    info = await api(`/api/diary?date=${ctx.date}`);
  } catch (e) {
    if (tag === diarySeq) diaryState(ctx, "日记读不出来（服务没在跑？）", true);
    return;
  }
  // 翻到别的日子了，或者这一块已经被重画掉了：结果作废，别往新页面上贴旧内容
  if (tag !== diarySeq || state.date !== ctx.date || !ctx.wrap.isConnected) return;
  ctx.rec = info.diary || null;
  ctx.ready = !!info.ready;
  ctx.auto = !!info.auto;
  ctx.engine = info.engine === "llm" ? "llm" : "rule";
  diaryPaint(ctx);
}

/** 按当前状态把这一块画出来。所有"样子"都在这里，别处不许直接改 DOM */
/** 标题行右端那颗「写日记」。

 *  ★ 2026-11-03 晚（第十九轮）：用户点名要的 —— 他的原话是「在红色矩形中加一个框，
 *    一个写日记的按钮，按了之后就会自动根据当天的日程写出一份日记，替换之前原本的
 *    日记，这个功能为了第二天修改第一天某个时间干的事情之后，按一下这个按钮可以
 *    自动修改」。
 *  ★ 和第十六轮删掉的那颗**不是**一回事：那颗是"写/重写"两段式（第一次问、第二次
 *    才真写），而且当时写日记只能靠它；现在凌晨会自己写，它只是"我把记录改过了，
 *    现在就要一篇新的"这个手动出口。所以没有确认弹层，点一次就写。
 *  ★ 位置按他画的红框：标题那一行的右端（不是上面「这一天的日记」那一行）。
 *  ★ 文字固定「写日记」，不在"写/重写"之间切换 —— 换字会让它左右抖，
 *    而且他要的就是这一个动作：按一下，换掉现在这篇。
 */
function diaryWriteBtn(ctx) {
  const b = el("button", "diary-write", "写日记");
  b.type = "button";
  b.title = "按这一天现在的记录重新写一篇（现在这篇会被换掉）";
  b.addEventListener("click", () => writeDiary(ctx, b));
  return b;
}

function diaryPaint(ctx) {
  const { body, rec } = ctx;
  body.innerHTML = "";

  if (rec) {
    /* ★ 标题和「写日记」同一行（用户红框的位置）。标题长了自己折行，按钮不让位。 */
    const trow = el("div", "diary-trow");
    if (rec.title) trow.appendChild(el("h3", "diary-t", rec.title));
    if (ctx.hasRows && ctx.date <= todayKey()) trow.appendChild(diaryWriteBtn(ctx));
    body.appendChild(trow);

    const t = el("div", "diary-text");
    /* ★★ 2026-11-03 中午（第十七轮）：整篇**连成一个流**，不再一段一个 <p>。
       用户原话：「上下的护眼背景要连起来，每一行开头位置对齐，图片里最后一行
       太靠前了，每个句号后不需要换行，一行写满后再换行」。
       原来一句一个 <p>：①每句各自占一行，句与句之间留一条缝，米色块看着像
       三块并排的砖；②`text-indent` 只管**首行**，折行后的那一小截回到最左边 ——
       就是他说"最后一行太靠前"。连成一串之后浏览器按容器宽度自己折行，
       缝隙和"太靠前的那一截"一起消失。
       ★ 段落之间的换行怎么处理：中文句子自带句号，直接接上就是通顺的一段；
         只有"上一段结尾和下一段开头都是英文/数字"时才补一个空格，
         否则 `PlayStation` + `5` 会粘成 `PlayStation5`。
       ★ 数据里那几段 **不删**（`ui/diary.py` 和规则生成还按段落写），
         只在画的时候接起来 —— 想改回分段显示，改这一处就够。 */
    const flat = String(rec.text || "").split(/\n+/)
      .map(s => s.trim()).filter(Boolean)
      .reduce((acc, s) => {
        if (!acc) return s;
        const glue = (/[A-Za-z0-9]$/.test(acc) && /^[A-Za-z0-9]/.test(s)) ? " " : "";
        return acc + glue + s;
      }, "");
    if (flat) {
      /* ★★ 2026-11-03 下午（第十八轮）：正文外面**不再套 .diary-line**。
         用户原话：「只用一个文本背景……本质是只有一个文本背景，但可以拉伸，
         长度固定，就算这一行没有写满背景也要像第一行这么长，只是上下的宽度
         会随着文本有几行进行变化」。
         所以底色从此画在 .diary-text 这**一个块**上（见 styles.css 里
         `html[data-theme="photo"] .summary .diary-text`）——宽度定死、高度跟
         行数走。第十七轮那套"每行各自一块米色、靠行距叠在一起"作废：
         行与行交界总会留下一条线，行尾也永远长短不齐（用户这次圈的就是这两处）。
         ★ 记录卡里那块底仍然跟着字走（.what-line）—— 那边是一句话，一行；
           日记是一整篇，多行。两者形状不同，不是同一种东西，别再互相抄。 */
      t.appendChild(el("p", "", flat));
    }
    t.title = "点一下就能改";
    t.addEventListener("click", (ev) => editDiary(ctx, ev));
    body.appendChild(t);

    /* 长文先收着。日记一长（400 字 ≈ 9 行），上面的记录会被顶出屏幕 ——
       上一轮总结卡长高 60px 就把第一张卡片挤出视口过。
       门槛用字数而不是量高度：量高度要等排版，翻页/缩放时还会算错。
       260 字以内不折（正常一两天的小日记都在这个范围里）。 */
    if ((rec.text || "").length > 260) {
      t.classList.add("is-clamped");
      const more = el("button", "diary-more", "展开全文");
      more.type = "button";
      more.addEventListener("click", () => {
        const stillClamped = t.classList.toggle("is-clamped");
        more.textContent = stillClamped ? "展开全文" : "收起";
      });
      body.appendChild(more);
    }

    const meta = el("div", "diary-meta", diaryMeta(rec));
    if (rec.edited) {
      meta.title = "这一篇是我自己改过的，凌晨那趟不会再重写它"
        + (rec.engine === "rule" ? "（原来是程序在本机拼的）" : "");
    } else if (rec.engine === "rule") meta.title = "程序在本机按规则拼的，这一天什么都没发出去";
    else if (rec.model) meta.title = `模型：${rec.model}`;
    body.appendChild(meta);
    return;
  }

  if (ctx.date > todayKey()) {
    body.appendChild(el("div", "diary-empty", "这一天还没到呢。"));
    return;
  }

  /* 先说现在是什么状态（没填 Key / 会自己写 / 关掉了），
     再说"昨天那篇写好了，要不要去看看" —— 顺序反了会像一句没头没尾的广告。
     ★ 这一天**有记录但还没写**（新的一天、或者自动写关掉了）时，按钮就站在
       这段说明字的右端 —— 不然"有记录可读却写不出来"，只能等凌晨。
     ★ 空态里不写"也可以点右边写一篇"：按钮就在旁边，看得见，
       再写一句"点那个"等于用手指头指自己。 */
  const erow = el("div", "diary-trow is-empty");
  if (!ctx.ready) {
    erow.appendChild(el("div", "diary-empty",
      "还没填 API Key。到「设置 → 日记」里填上，或者把「用模型写」关掉，"
      + "让它在本机拼一篇（不联网、不花钱）。"));
  } else {
    erow.appendChild(el("div", "diary-empty", ctx.auto
      ? (ctx.engine === "rule"
          ? "每天凌晨 0 点过后，它会把前一天在本机拼成一篇（不联网、不花钱）。"
          : "每天凌晨 0 点过后，它会把前一天写成一篇。")
      : "自动写已经关掉了（设置 → 日记 → 每天自动写）。打开它，凌晨就会自己写。"));
  }
  if (ctx.hasRows && ctx.date <= todayKey()) erow.appendChild(diaryWriteBtn(ctx));
  body.appendChild(erow);

  /* 昨天那篇写好了、今天还没有 —— 给他一条能走过去的线。
     自动写发生在凌晨 0 点后、写的是昨天，不提示的话他早上打开只看到"今天"。
     ★ 和"填没填 Key"无关：这是去**读**一篇已经写好的日记，不是再写一篇。 */
  if (ctx.prev && ctx.prev.date) {
    const go = el("button", "diary-prev");
    go.type = "button";
    go.textContent = `昨天的日记写好了${ctx.prev.title ? `：${ctx.prev.title}` : ""} →`;
    go.addEventListener("click", () => {
      state.date = ctx.prev.date;
      loadDay();
      syncMarks();
    });
    body.appendChild(go);
  }
}

function diaryMeta(rec) {
  /* 手改过的那一篇，时间用**改**的那一次 —— 人看到"11/02 23:40"想问的是
     "这字什么时候写上去的"，不是"机器什么时候生成的那一版"。 */
  const at = String((rec.edited && rec.edited_at) || rec.at || "");
  const hm = at.length >= 16 ? `${at.slice(5, 7)}/${at.slice(8, 10)} ${at.slice(11, 16)}` : at;
  /* ★ 「手动写的」= 他在标题行右端按了那颗「写日记」（src = manual）。
     和「自动写的」（凌晨那趟）相对；和「我改过」（手改正文）也是两回事 ——
     一个是重新生成一整篇，一个是在原文上改字。 */
  let s = `${rec.edited ? "我改过" : (rec.src === "auto" ? "自动写的" : "手动写的")}${hm ? " · " + hm : ""}`;
  /* 改过就不再提"本机拼的"：那句话说的是正文的出处，而正文现在是他写的了。
     来历没丢 —— 还在 rec.engine 里，也还在那个悬停提示里。 */
  if (!rec.edited && rec.engine === "rule") s += " · 本机拼的";
  if (rec.partial) s += " · 这一天还没过完，明天凌晨会重写";
  return s;
}

/** 一行状态/错误。同一时刻只留一条，别越攒越多。
 *  ★ 已经是"有日记"的状态时不把正文清掉 —— 重写失败了他还得看得见原来那篇。 */
function diaryState(ctx, msg, isErr) {
  if (!ctx.rec) ctx.body.innerHTML = "";
  const old = ctx.body.querySelector(".diary-state");
  if (old) old.remove();
  ctx.body.appendChild(el("div", "diary-state" + (isErr ? " is-err" : ""), msg));
}

/** 按这一天**现在**的记录写一篇，换掉现有那篇（右上角那颗「写日记」）。
 *
 *  ★ 用户的原话：「按了之后就会自动根据当天的日程写出一份日记，替换之前原本的
 *    日记，这个功能为了第二天修改第一天某个时间干的事情之后，按一下这个按钮
 *    可以自动修改」。所以这里**不问"真的要换吗"** —— 他要的就是换。
 *  ★ 手改过的那篇也会被换掉：服务端 generate_diary() 写出来的是全新一份，
 *    不带 edited 标记，凌晨那趟的"别覆盖他的字"自然也就不拦着了（本来就该这样：
 *    他按了按钮，等于他亲手授权了这次覆盖）。
 *  ★ 点之前如果正在改正文：先把它存下去、等它落盘，再发写请求。
 *    不这么做的话两个请求会撞在一起 —— 晚到的那个"存手改"拿着旧正文，
 *    会把刚写出来的新日记又换回那几行字（界面上还看不出来，刷新才发现）。
 */
async function writeDiary(ctx, btn) {
  if (btn.disabled) return;
  /* flushEdit 会被 close() 置空，所以先在本地取一份 */
  const flush = flushEdit;
  if (flush) {
    try { await flush(); } catch (e) { /* 存不上就算了：这次写会整篇换掉它 */ }
  }
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = "正在写…";
  try {
    const res = await fetch("/api/diary", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ date: ctx.date, op: "write" }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) throw new Error(data.error || `写不出来（${res.status}）`);
    /* 服务端回来的这一份就是新日记（标题、正文、时间、引擎全换过了） */
    if (data.diary) ctx.rec = data.diary;
    diaryPaint(ctx);
  } catch (e) {
    /* ★ 写失败时**不许**把原来那篇弄没了：diaryState 只在"没有日记"时才清正文，
       这里一定是"有日记"的状态，所以那篇还在，底下多一行橙字说原因。 */
    diaryState(ctx, `没写成：${e.message}`, true);
  } finally {
    btn.textContent = label;
    btn.disabled = false;
  }
}

/* ★ 第十六轮删掉的那颗按钮（diaryIdleBtn / diaryClick，"重写要再点一次"的两段式）
   没有还原 —— 现在这一颗点一次就写，见上面的 writeDiary。 */

/* ---------------- 日记：点一下就能改（2026-11-02 深夜，第十六轮） ----------------

   用户原话：「……并且可以随时编辑」。所以那一篇不再是只读的：点正文就进编辑，
   点别处（或换一天）就存，Esc 收回原样。任何一天都能改，不限于今天。

   ★ 为什么另写一份，不接着用下面那个 beginEdit()：
     两者的「回车」意思是**相反**的 ——
       记录行是一句话：回车 = 存（写完就走，这是它唯一的动作）；
       日记是一篇文章：回车 = 换段（按一次回车就存掉的话，一篇根本写不完）。
     其余手感全部照抄记录那一套（点开就改 / 点别处就存 / Esc 收回 /
     拼音选词时按回车不算 / 粘贴只收纯文本），这样两个地方用起来是同一个东西。

   ★ 只改正文，不改标题：标题是机器按内容起的名字，改了正文觉得标题不合适，
     那是另一件事（要的话再加，接口里加个 title 就行）。

   ★ 存不进就别装成功：正文退回改之前的版本，下面挂一行橙字说原因。
   ============================================================ */

const DIARY_MAX = 1200;        // 和 ui/diary.py 的 MAX_CHARS 一个数：两边都得拦

/** 页面上那篇文章 → 要存进文件里的正文。一个换行一段，空行丢掉，超长截断。
 *  ★ 和 ui/diary.py 的 clean_text() 同一套规则。前端做是为了当场看到结果，
 *    后端做是因为请求可以绕过前端（两边都做不是重复，是各守一道门）。 */
function cleanDiary(s) {
  return String(s || "").replace(/\r\n?/g, "\n")
    .split("\n")
    .map(ln => ln.replace(/[ \t\u3000]{2,}/g, " ").trim())
    .filter(Boolean)
    .join("\n")
    .slice(0, DIARY_MAX)
    .trim();
}

/** 日记存进文件的样子：**一整段，不留换行**（2026-11-03 中午，第十七轮）。
 *
 *  用户原话「每个句号后不需要换行，一行写满后再换行」—— 页面上已经连成一串，
 *  存盘也得是同一份，否则下次打开又是"一句一行"，改完和没改一个样。
 *
 *  ★ 和 cleanDiary 的关系：cleanDiary 是后端的规矩（一个换行一段，`clean_text`
 *    那边还在用，生成那一路照旧按段落写），这里是**界面这一层**的落地方式：
 *    先按 cleanDiary 洗（空白、超长都收拾掉），再把段落接起来。
 *  ★ 接的时候只有"两边都是英文/数字"才补空格 —— 中文句子自带句号，
 *    补空格会变成「快一个钟头。 下午两点…」。
 *  ★ 编辑时他手动回车分段，这里也会被接回去：那一层排版他看不见（画出来就是
 *    一整段），留着只会让"看见的"和"存下的"不一样。 */
function flatDiary(s) {
  return cleanDiary(s).split("\n")
    .reduce((acc, one) => {
      if (!acc) return one;
      const glue = (/[A-Za-z0-9]$/.test(acc) && /^[A-Za-z0-9]/.test(one)) ? " " : "";
      return acc + glue + one;
    }, "");
}

/** 点正文 → 进编辑。判据只有"有没有正文"：没有日记的日子这一块没有 .diary-text，
 *  那条点击路径自然就不存在（写一篇仍然只有凌晨那趟，上一轮定的）。 */
function editDiary(ctx, ev) {
  if (!ctx.rec || !ctx.body) return;
  if (editingRow) return;          // 有一条记录正在改，先让它改完
  if (addForm) return;             // 上面那张「补一条」还没写完
  const t = ctx.body.querySelector(".diary-text");
  if (!t || t.classList.contains("is-editing")) return;
  /* 吃掉"收摊那一下顺带补发的 click"：点别处保存之后，浏览器还会在同一个位置
     再发一次 click。如果那一瞬间重画后的正文刚好挪到光标底下，就会立刻又进编辑
     （记录行那边踩过这个坑，见 editWhat 里那段）。 */
  if (skipClick) {
    const s = skipClick;
    skipClick = null;
    if (s.diary && performance.now() - s.t < 500 && t.contains(ev.target)) return;
  }
  beginDiaryEdit(ctx, t, ev);
}

function beginDiaryEdit(ctx, t, ev) {
  const before = ctx.rec.text || "";
  editingRow = t;                  // 复用同一把锁：记录和日记不许同时改
  t.classList.add("is-editing");
  /* ★ 收着的那篇（.is-clamped = 六行高 + 底下渐隐）点开当然要能看见全部。
     那个类留着不拆：CSS 里 .diary-text.is-editing 会放开高度和渐隐
     （两条规则的权重一样，靠先后顺序盖住 —— 改样式时别把顺序弄反）。 */

  /* 兜底：万一正文里还留着 .diary-line 那层 span（第十八轮之后不再生成），
     编辑前先摊平成纯文本 —— 留着 span 在字中间，光标会停在它的边界上，
     打一个字位置就跳一下。现在米色底整个画在 .diary-text 上，摊不摊都一样。 */
  for (const s of [...t.querySelectorAll(".diary-line")]) {
    s.replaceWith(document.createTextNode(s.textContent));
  }

  t.setAttribute("contenteditable", PLAIN_OK ? "plaintext-only" : "true");
  t.spellcheck = false;
  t.focus();

  /* 光标放哪：点在哪落在哪，这样"改中间那个错字"不用先按一堆方向键。
     caretRangeFromPoint 是 Chrome/Edge/Safari 的老 API（Firefox 没有），
     拿不到就安静地退回末尾。 */
  const sel = window.getSelection();
  sel.removeAllRanges();
  let range = null;
  if (ev && typeof document.caretRangeFromPoint === "function") {
    const at = document.caretRangeFromPoint(ev.clientX, ev.clientY);
    if (at && t.contains(at.startContainer)) range = at;
  }
  if (!range) {
    range = document.createRange();
    range.selectNodeContents(t);
    range.collapse(false);
  }
  sel.addRange(range);

  const ac = new AbortController();
  const opt = { signal: ac.signal };
  let closed = false;

  /* 收摊。next：null = 不用存（Esc、或一个字没改）；字符串 = 这就是新正文。
     ★ 先收摊、请求在后台跑：眼睛看到的立刻是结果，网络慢也不会"点了别处没反应"。 */
  const close = (next) => {
    if (closed) return;
    closed = true;
    editingRow = null;
    flushEdit = null;
    ac.abort();
    t.classList.remove("is-editing");
    t.removeAttribute("contenteditable");
    if (next !== null) ctx.rec.text = next;
    diaryPaint(ctx);
  };

  const commit = () => {
    if (closed) return Promise.resolve();
    /* ★ 用 innerText 不是 textContent：编辑时是按"渲染出来的样子"取字，
       textContent 会把用户敲的换行和不可见字符一起端出来。 */
    const text = flatDiary(t.innerText);
    /* ★ 比之前**两边都走 flatDiary**（洗 + 接成一段）：段落是 <p>，innerText
       会在每个 </p> 后面补一个空行（实测 116 字取回来变 118 字），直接和
       rec.text 比会永远不等 —— 于是"点开、一个字没改、点别处"也会存一次，
       把这一篇打成"我改过"，凌晨那趟从此不再重写它。
       ★ 用 flatDiary 而不是 cleanDiary：文件里是多段、页面上是一整段，
         比的必须是"接起来之后是不是同一句话"，否则每次点开都被判成改过。 */
    if (text === flatDiary(before)) { close(null); return Promise.resolve(); }
    close(text);                   // 先收摊，界面立刻变成新样子
    /* ★ 返回这个 promise：右上角那颗「写日记」要先等手改存完，才发写请求
       （否则两个请求撞在一起，晚到的 save 会把新日记换回旧正文）。 */
    return fetch("/api/diary", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ date: ctx.date, op: "save", text }),
    })
      .then(res => res.json().catch(() => ({})).then(data => {
        if (!res.ok || !data.ok) throw new Error(data.error || `保存失败（${res.status}）`);
        /* 服务端会把连续空白压掉、超长截断，以它返回的为准。
           ★ 回来的这一份还带着 edited / edited_at —— 下面那行小字要用它。 */
        if (data.diary) ctx.rec = data.diary;
        if (!editingRow) diaryPaint(ctx);
      }))
      .catch(e => {
        /* 存不上就别装成功：退回**改之前**那一版，下面挂一行橙字说原因。
           ★ 只有"这一篇没在改"的时候才动 DOM —— 他已经又点开改了，
             这时候重画会把正在打的字抹掉。 */
        ctx.rec.text = before;
        if (editingRow) return;
        diaryPaint(ctx);
        diaryState(ctx, `没存上：${e.message}`, true);
      });
  };

  /* 回车 = 换段，不是存（这是和记录行唯一不一样的地方）。
     ★ 输入法仍然要留神：拼音还悬在候选框里时按回车是**选词**，
       那一下浏览器自己会插进字，不该拦也不该存 —— 这里什么都不做就对了。
     Escape 收回原样。 */
  t.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      e.preventDefault();
      close(null);
    }
  }, opt);

  // 粘贴只收纯文本：从网页/Word 粘进来会带一堆 span 和样式，把这一块撑变形。
  // 段落之间的换行留着（和记录行不一样：那边是一句话，空白要压掉）
  t.addEventListener("paste", (e) => {
    e.preventDefault();
    const raw = (e.clipboardData || window.clipboardData).getData("text/plain");
    document.execCommand("insertText", false,
      String(raw || "").replace(/\r\n?/g, "\n"));
  }, opt);

  /* 点别处 = 存。用 document 上的 pointerdown（捕获阶段），不是 blur —— 理由和
     记录行那边一模一样（见 beginEdit 最后一段注释）。 */
  document.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    if (t.contains(e.target)) return;      // 还在正文里 = 挪光标，接着改
    skipClick = { diary: true, t: performance.now() };
    commit();
  }, { signal: ac.signal, capture: true });

  // 切窗口、Tab 走、点地址栏：焦点没了也算改完（blur 不冒泡，用 focusout）
  t.addEventListener("focusout", () => { commit(); }, opt);

  /* 换一天之前先存掉（loadDay 会调它）—— 改到一半翻页，那几行不该跟着页面蒸发 */
  flushEdit = commit;
}

/* ---------------- 「干了啥」：一句话，点开就能改 ----------------

   用户的原话（2026-10-31）：「不要分系统的内容和用户的内容，合起来，
   用户修改之后就直接是修改后的，如同 md 文件修改保存后也不会出现两份吧」。

   所以这一块**只有一个文本层**：
     · 没改过 → 自动生成的那一句（程序名 + 从窗口标题洗出来的具体内容）
     · 改过   → 他写的那一句，一个字的自动内容都不掺
   两者字号、字色、位置完全一样，页面上永远只有一份，没有"原文 + 补充"叠着。

   也不加 <input>：输入框有自己的边框、字号、行高，一编辑就"跳"成另一个东西。
   这里让那一句**原地**变成可编辑区 —— 字号、位置全不变，只垫一层凹陷的底。

   中文输入法有三个坑，必须一起处理（查 contenteditable 的资料，几乎每篇都提到）：
   1. 拼音还悬在候选框里时按 Enter 是**选词**，不是保存 → 看 isComposing。
   2. compositionend 之后浏览器还会补发一下 keydown（keyCode 229），
      那一下也不能当保存，否则选完词直接就存了。
   3. Enter 在 contenteditable 里会自己插 <div> / <p>（Chrome 和 Firefox 还不一样）
      → 必须 preventDefault。

   存储还是老规矩：改写存在 data/notes/<日期>.json，键是这一行的 key
   （第一条原始记录的 sid），原始账本 data/*.jsonl 一个字节都不碰。
   ============================================================ */

const NOTE_MAX = 200;
const PLAIN_OK = (() => {          // Edge/Chrome 支持 plaintext-only，一步到位
  const d = document.createElement("div");
  d.setAttribute("contenteditable", "plaintext-only");
  return d.contentEditable === "plaintext-only";
})();
let editingRow = null;             // 同一时刻只改一条，避免两处抢焦点
let flushEdit = null;              // 正在编辑的那一条"先存下来"的入口，切日期前要调

/* 和 ui/notes.py 的 clean() 同一套规则。两边都做不是重复：
   前端做是为了当场看到结果，后端做是因为请求可以绕过前端。 */
function cleanNote(s) {
  return String(s || "").replace(/\s+/g, " ").trim().slice(0, NOTE_MAX);
}

/** 这一行「不靠用户改写」时自动生成的那句话。
 *  点开编辑时，输入框里预填的就是它 —— 看到什么就改什么，不打哑谜。
 *  ★ 不含「等 N 个」：那是个计数，不是内容，带进编辑框会被当成正文存下来。 */
function autoText(r) {
  return [r.app || "", r.detail || ""].filter(Boolean).join(r.joiner === undefined ? " " : r.joiner);
}

/** 一行的「刻度条」：把这一整天拉成一条细线，这条行真正占的每一段涂实。

 *  ★ 2026-11-15 用户选的方案（原来第二项「只写起点 + 段数」被他换成了这个）。
 *    起因：他连着两轮问「我设的不是 15 分钟吗，昨天的怎么没到也写上去了」，
 *    并成一条规则之后又追问「时间可以叠着，逻辑上还有 bug」。
 *    查下来真段落一次都没重叠 —— 错的是写法：一行写「16:35 – 18:18」，
 *    读的人就会以为它一直占着这 103 分钟，旁边再来一条 16:03 – 16:40 的，
 *    表上就成了"两件事同时进行"。
 *
 *    把每段摊在同一条轴上（0 = 一天的起点，1440 = 次日同一点），
 *    一眼能看出这行是集中用的还是零碎用的，也能看出两条行其实是错开的。
 *
 *  ★ 单段的行也画：都画才有共同的基准，纵向扫下来就是一张甘特图；
 *    只画多段的话，单段行反倒没有位置可比。
 *  ★ 最短给 2px：3 分钟的段按比例只有 0.2px，不给下限就等于没画。
 *    代价是极短的段看着比实际长一点 —— 悬停里有准确时间。 */
function timeRuler(r) {
  const segs = r.segs || [];
  if (!segs.length) return null;

  const pad = (n) => String(n).padStart(2, "0");
  const hm = (m) => {
    const t = ((m % 1440) + dayStartMin()) % 1440;
    return pad(Math.floor(t / 60)) + ":" + pad(t % 60);
  };

  const box = el("div", "entry-ruler");
  box.title = "真实在场的几段：" + segs.map(([a, b]) => hm(a) + "–" + hm(b)).join("　");

  /* 四道细刻度（每 6 小时一道）。没有它，一整条浅槽看着像"进度条"，
     有了才读得出"这是一把量尺，一格 6 小时"。位置按 0 = 一天的起点算，
     所以刻度落在 day_start、+6h、+12h、+18h、+24h。
     ★ 头尾两道贴在圆角上会被裁掉半个像素，无所谓 —— 有中间两道就够读。 */
  for (let i = 0; i <= 4; i++) {
    const tick = el("i", "ruler-tick");
    tick.style.left = (i * 25) + "%";
    box.appendChild(tick);
  }

  for (const [a, b] of segs) {
    const seg = el("i", "ruler-seg");
    const left = Math.max(0, Math.min(100, (a / 1440) * 100));
    const width = Math.max(0.35, Math.min(100 - left, ((b - a) / 1440) * 100));
    seg.style.left = left + "%";
    seg.style.width = width + "%";
    box.appendChild(seg);
  }
  if (segs.length > 1) box.classList.add("is-split");
  return box;
}

/** 把「干了啥」这一块画出来。渲染和保存后重画都走这里，保证长相一致 */
function paintWhat(what, r) {
  what.innerHTML = "";
  /* ★ 2026-11-01 用户：「红色矩形区域的背景换成护眼模式的颜色，
     这个区域会随着文字的长短进行适应」。
     所以文字都放进 .what-line 这一层里，底色画在它身上，右边那片空白仍然属于
     .what（整行可点、文本光标，全都不变）。
     ★ 2026-11-03 深夜（第二十二轮）：这一层从 inline 改成 block + fit-content。
       inline 的底一折行就被劈成两块（他截了图："标签合并后背景不是一个整体"）；
       块级的话宽度仍然是"跟着字走"（短句是小胶囊、长句铺满），但**永远只有一块**。
       字的位置没动：2em 缩进从 .what 的 text-indent 挪进了 .what-line 的 padding。 */
  const line = el("span", "what-line");
  what.appendChild(line);
  if (r.note) {                    // 他写过：只显示他那一句，不再拼任何自动内容
    // 包一层 span 是为了让「文字光标」只出现在字上（见 .what-note 的 cursor）。
    // 裸文本节点的样式和光标都只能从父级 .what 拿，而 .what 是整块 —— 光标
    // 就会铺满整块，包括右边一大片空白。
    line.appendChild(el("span", "what-note", r.note));
    return;
  }
  line.appendChild(el("span", "what-app", r.app || "（未知）"));
  /* ★ 2026-11-01 用户圈着「等 2 个」说「没必要写」，并要内容像日记、别太单调。
     ① 计数没了 —— 同时开了几个窗口不是"在干嘛"，那点信息在悬停的 parts 里；
     ② 中间的连接交给后端决定（r.joiner）：
        单程序行会把动词提到前面，「在视频网站看某视频」直接连；
        并列行（「A、B」）提不动动词，用逗号接。
        这里不自己猜 —— 猜错了就是「在视频网站看，某视频」。 */
  if (r.detail) {
    line.appendChild(el("span", "what-sub",
      (r.joiner === undefined ? "，" : r.joiner) + r.detail));
  }
}

/* ---------------- 每段自己那一片天 ----------------

   用户 2026-10-31 深夜：「去掉黑色背景，按照上面显示的时间出现合理的背景，
   比如第一条是 00:00……背景用一个夜晚，天空中有着星星，闪闪发光。第二个是 12 点，
   背景可以用一个大太阳，蓝天白云……每个时间点的背景都不一样」。

   所以天空的单位是**一段**，不是一天：同页十一段各有一片天，从上往下
   是"夜 → 晨 → 午 → 黄昏"一条连续的光。算法在 static/sky.js。 */

/** "12:23" → 12.383。拿不到就按正午算（宁可给个亮堂的天，也别给一片黑） */
function hourOf(hhmm) {
  const m = /^(\d{1,2}):(\d{2})$/.exec(String(hhmm || ""));
  return m ? (+m[1]) % 24 + (+m[2]) / 60 : 12;
}

/** 那片天上的东西：星 / 太阳 / 月亮 / 云。
 *  按需建节点 —— 白天那条不该挂着一颗"等着亮"的月亮（白挂一个 DOM，
 *  还可能在过渡的那几条里露出半个不该出现的圆）。 */
function skyDeco(sky) {
  const box = el("div", "sky-deco");
  box.setAttribute("aria-hidden", "true");
  if (sky.stars > 0.06) {
    // 三层错开闪：整片一起闪就成了呼吸灯
    box.appendChild(el("i", "sky-stars s1"));
    box.appendChild(el("i", "sky-stars s2"));
    box.appendChild(el("i", "sky-stars s3"));
  }
  if (sky.sun) box.appendChild(el("i", "sky-sun"));
  if (sky.moon) box.appendChild(el("i", "sky-moon"));
  if (sky.cloud > 0.06) {
    box.appendChild(el("i", "sky-cloud sky-cloud-a"));
    box.appendChild(el("i", "sky-cloud sky-cloud-b"));
  }
  return box;
}

/* ---------------- 点哪儿才开始改 ----------------

   记录里的每一行：判**行**（hitLine，2026-10-31 深夜用户改口：
   「鼠标只要点击内容区同一行的位置都可以对这一行内容进行修改，
   不一定必须点到文字上」）。只比 y，不管 x。

   总结区那一句：**判框**（2026-11-02 夜）。它空着的时候只有一句灰字，
   写了也只有一行字；按"点字上"判，可点范围就是那几个字的紧矩形，
   明明画了一个框，却只有框里 1/3 的地方点得动 —— 所以改成框内任意位置。

   ★ 这里曾经有一个 hitText()（按文本节点的 client rects 判"点没点在字上"，
     思路抄 ProseMirror 的 posAtCoords：它返回值里有个 inside 字段，
     专门区分「点在内容上」和「点在空隙里」）。记录行改判纵向后它就只剩
     总结这一处在用，这一版给了总结一个框，它也就没用了 —— 删掉，
     省得以后有人以为"总结仍然要瞄准字"。 */

/* 2026-10-31 深夜用户改口：「鼠标只要点击内容区同一行的位置都可以对这一行内容
   进行修改，不一定必须点到文字上」。所以记录行改判**纵向**，横向不管 ——
   只要 y 落在这句话所占的那几行里就算，点右边一大片空白也算，点上一行
   （开始时间）和下一行（时长/结束时间）不算。
   一行字很短的记录（比如三个字）如果还按"点字上"判，可点范围只有几十像素，
   用起来像在瞄靶。按整行高度算，点到哪都能进，才叫"这一行可改"。
   纵向仍然要求落在字所占的高度内（不是整条 .entry 的盒子）：上下 padding
   还属于"段与段之间的空白"，点了不该进编辑。 */
function hitLine(box, y) {
  const b = box.getBoundingClientRect();
  if (!b.width || !b.height) return false;
  return y >= b.top - 2 && y <= b.bottom + 2;
}

let skipClick = null;   // 「刚因为点了空白而收摊」的那一下，浏览器紧接着还会补一个 click，要吃掉

/* ---------------- 一句话的原地改写（两条路共用一份实现） ----------------

   能改的地方有两个：
     · 每条记录的「内容区」   —— 键是这一行的 key
     · 总结区那句手写的总结   —— 键是 __summary__

   两处的手感必须完全一样：点字才进、点别处就存、再改接着上次改、拼音选词不算数。
   所以只有一份实现，谁调谁传"怎么存、怎么重画"。

   中文输入法三个坑（见文件上方那段注释）：
   1. 拼音还悬在候选框里时按 Enter 是**选词**，不是保存 → 看 isComposing；
   2. compositionend 之后浏览器还会补发一下 keydown（keyCode 229），那一下也不算；
   3. Enter 在 contenteditable 里会自己插 <div>/<p> → 必须 preventDefault。
   ============================================================ */
function beginEdit(o) {
  const { host, box, key, before, prev, placeholder, editDate, ev, setText, redraw } = o;
  if (editingRow || !key) return;

  /* 把 程序名 / 具体内容 那几个 span 压成纯文本：从这里开始，改的就是一整句。
     保存后重画会按新的那句话渲染，不会出现"半截自动 + 半截手动"。 */
  /* ★ 2026-11-01：米色块画在 .what-line 上，所以编辑也要在**这一层**里改。
     否则 contenteditable 在 .what 上时，输入的字会插到 .what-line 外面 ——
     米色块空着、打的字浮在照片上，正好是要修的那个毛病。 */
  let line = box.querySelector(".what-line");
  if (!line) {                     // 兜底：老结构（或别处传进来的裸盒子）
    line = el("span", "what-line");
    box.innerHTML = "";
    box.appendChild(line);
  }
  line.textContent = before;

  editingRow = host;
  host.classList.add("is-editing");
  box.classList.add("is-editing");
  // 提示一直挂着，CSS 的 :empty 只在真的空掉时才显示 —— 清空之后也能看到该写什么
  // ★ 挂在 line 上：空的是这一层，.what 里始终有 line 这个子节点，永远不 empty
  line.dataset.placeholder = placeholder;
  line.setAttribute("contenteditable", PLAIN_OK ? "plaintext-only" : "true");
  line.spellcheck = false;
  line.focus();

  /* 光标放哪：点在哪就落在哪，这样"改中间那个错字"不用先按一堆方向键。
     兜底仍然放末尾 —— 十有八九是要往后加一句话。
     caretRangeFromPoint 是 Chrome/Edge/Safari 的老 API（Firefox 没有），
     拿不到就安静地退回末尾，不报错。 */
  const sel = window.getSelection();
  sel.removeAllRanges();
  let range = null;
  if (ev && typeof document.caretRangeFromPoint === "function") {
    const at = document.caretRangeFromPoint(ev.clientX, ev.clientY);
    /* ★ 只认落在 line 里的那个位置。点右侧空白时，caretRangeFromPoint 会给出
       .what 末尾的位置（在 line 之外）—— 认了它，光标就站在米色块外面，
       接着打的字会跑到块外去。落在块外就一律退回"块内末尾"。 */
    if (at && line.contains(at.startContainer)) range = at;
  }
  if (!range) {
    range = document.createRange();
    range.selectNodeContents(line);
    range.collapse(false);
  }
  sel.addRange(range);

  const ac = new AbortController();
  const opt = { signal: ac.signal };
  let composing = false;
  let closed = false;

  /* 收摊。next 三档：
       null  → 不改，原样退回去（Esc、没改动都是这个）
       字符串 → 就用这句（"" 也算，等于撤销改写、回到自动生成那句）
     ★ 先收摊、请求在后台跑：眼睛看到的立刻是结果。原来是等 fetch 回来才收摊，
       网络慢一点就会"点了别处没反应"，而且这段时间 editingRow 还占着，
       紧接着点旁边那一条会点不开。 */
  const close = (next) => {
    if (closed) return;
    closed = true;
    editingRow = null;
    flushEdit = null;
    ac.abort();                     // 所有监听一起摘掉，不留尾巴
    host.classList.remove("is-editing");
    box.classList.remove("is-editing");
    line.removeAttribute("contenteditable");
    delete line.dataset.placeholder;
    if (next !== null) setText(next);    // "" = 撤销改写，回到自动生成那句
    redraw();
    if (document.activeElement === line) line.blur();
  };

  /* 收摊后如果这条已经不在编辑了，才重画；正在改就不动它，
     否则用户打的字会被一次迟到的响应抹掉 */
  const repaint = () => { if (editingRow !== host) redraw(); };

  const commit = () => {
    if (closed) return;
    const text = cleanNote(box.textContent);
    if (text === before) { close(null); return; }   // 没改，别发请求
    close(text);                                    // 先收摊
    /* 存到哪儿由调用方决定：平时是 /api/notes（一条补充说明）；
       ★ 手记那一条（账本里没有它）不走 notes —— 它只有 edits 里那一份，
         改内容就是改写它自己那段，见 editWhat 传进来的 save。 */
    const done = (data) => {
      // 服务器会把连续空白压掉、超长截断，以它返回的为准
      if (data && typeof data.text === "string" && data.text !== text) {
        setText(data.text);
      }
      repaint();
    };
    const fail = (e) => {
      /* 存不上就别装成功：退回**上一版**（不是那句自动生成的），
         那条橙一下，把原因挂到悬停上 */
      setText(prev);
      repaint();
      host.classList.add("note-failed");
      host.title = e.message;
      setTimeout(() => host.classList.remove("note-failed"), 2400);
    };
    if (o.save) {
      o.save(text).then(done).catch(fail);
      return;
    }
    fetch("/api/notes", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ date: editDate, key, text }),
    })
      .then(res => res.json().catch(() => ({})).then(data => {
        if (!res.ok || !data.ok) throw new Error(data.error || `保存失败（${res.status}）`);
        done(data);
      }))
      .catch(fail);
  };

  box.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      if (composing || e.isComposing || e.keyCode === 229) return;   // 在选词
      e.preventDefault();           // 否则会插一个 <div>
      commit();
    } else if (e.key === "Escape") {
      e.preventDefault();
      close(null);
    }
  }, opt);

  box.addEventListener("compositionstart", () => { composing = true; }, opt);
  box.addEventListener("compositionend", () => { composing = false; }, opt);

  // 粘贴只收纯文本：从网页/Word 粘进来会带一堆 span 和样式，
  // contenteditable 会原样插进 DOM，把这一块撑变形
  box.addEventListener("paste", (e) => {
    e.preventDefault();
    const t = (e.clipboardData || window.clipboardData).getData("text/plain");
    document.execCommand("insertText", false, cleanNote(t));
  }, opt);

  /* 点别处 = 存。用的是 document 上的 pointerdown（捕获阶段），不是 blur：
     ① blur 只在焦点真的走掉时才来。点在一个不能聚焦的地方（页面空白、
        统计那一块、滚动条）时，有的浏览器压根不挪焦点，那一下就不保存了；
     ② pointerdown 比 click 早，能赶在"点旁边那一条"的 click 之前收摊，
        否则那一下会撞上 editingRow 占位 —— 表现为"点了没反应，要再点一次"。
     只认左键：右键、中键不该触发保存。
     "别处"的界线是**输入区本身**：编辑态整块都是输入区（连它那圈 padding
     也算），点了不该收摊；出了这块就算改完了。 */
  document.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    if (box.contains(e.target)) return;   // 还在输入区里 = 挪光标，接着改
    skipClick = { ent: host, target: e.target, t: performance.now() };
    commit();
  }, { signal: ac.signal, capture: true });

  // 切窗口、Tab 走、点浏览器地址栏：焦点没了也算改完。blur 不冒泡，用 focusout
  box.addEventListener("focusout", () => { commit(); }, opt);
  flushEdit = commit;
}

/** 改某一条记录的「内容区」 */
function editWhat(ent, r, ev) {
  if (editingRow || !r.key) return;
  if (addForm) return;              // 上面那张「补一条」还没写完，先让它写完
  const what = ent.querySelector(".what");
  if (!what) return;

  /* 点在这一行的纵向范围之外（上面的时间、下面的时长、段间空隙）什么都不做。
     横向故意不判：点在这句话右边一大片空白里也算"改这一行"。 */
  if (!ev || !hitLine(what, ev.clientY)) return;
  /* 吃掉"收摊那一下顺带补发的 click"：点空白保存之后，浏览器还会在同一个
     位置再发一次 click。如果那一瞬间重画后的文字刚好挪到了光标底下，
     就会立刻又被当成"要改"，表现为闪一下又进编辑。
     只认同一条记录、同一个目标、500ms 内的那一次，其余一律不挡 ——
     不然按过 Esc 之后想马上再点开都会被拦。 */
  if (skipClick) {
    const s = skipClick;
    skipClick = null;
    if (s.ent === ent && s.target === ev.target && performance.now() - s.t < 500) return;
  }

  /* ★ 预填的是**这一行现在显示的那句话**，不是"原始自动句"。
     用户 2026-10-31：「修改之后再次修改的时候要在之前修改的基础上进行修改，
     而不是从一开始啥也没修改的原始内容开始修改」。原来这里写死 autoText(r)，
     结果改第二次时看到的是自动生成的那句，等于把上一次的修改吞了。 */
  const prevNote = r.note || "";
  beginEdit({
    host: ent,
    box: what,
    key: r.key,
    before: prevNote || autoText(r),
    prev: prevNote,
    placeholder: "这段时间在干什么…",
    editDate: state.date,
    ev,
    setText: (t) => { r.note = t; },
    /* ★ 手记（自己补的那条）：它的正文只存在 edits 里，没有 notes 那一层。
       所以改内容 = 把那条重写一遍（同一个键，op 还是 add）。成功之后
       把 r.app 换成新句子 —— 那句话就是这一行的内容，note 不用再叠一层。 */
    save: r.manual
      ? (t) => put("/api/edits", {
          date: state.date, key: r.key, op: "add",
          start: r.start, end: r.end, text: t,
        }).then((data) => { r.app = t; r.note = ""; r.detail = ""; return data; })
      : null,
    redraw: () => paintWhat(what, r),
  });
}

/* ---------------- 删一条 / 改一条的时间 ----------------

   2026-11-01 夜用户：「每一条记录的右上角加上一个叉号，可以让用户不想要的去掉。
   当鼠标指在开始时间和结束时间上可以进行编辑，自由更改时间，但是结束时间必须
   比开始时间晚，同时自动更新使用时长，对于开始时间和结束时间的样式外观都保持不变。」

   两条规矩是这轮定的：
   ① **外观一个像素都不动** —— 输入框继承原来那个元素的字体/字号/字重/颜色，
      点开的瞬间字不跳、行不动（只多了一圈很淡的底，表示"这里能打字"）。
   ② **改完的账要跟着走** —— 不只这一行的时长，上面「今天一共记了多久」
      也要跟着变。所以改完不是本地改个数字，而是重新取一次这一天（服务端
      按覆盖表重算，见 ui/server.py 的 _account）。 */

/** 写请求。和 api() 一样只在这一个地方处理错误 */
async function put(path, body) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  let data = null;
  try { data = await res.json(); } catch (e) { /* 下面统一报错 */ }
  if (!res.ok || !data || data.ok === false) {
    throw new Error((data && data.error) || `保存失败（${res.status}）`);
  }
  return data;
}

/** 重取这一天的数据并重画，**滚动位置不动**。
 *  loadDay 会先清空 #rows 再填：清空那一瞬间页面变矮，浏览器会把 scrollTop
 *  归零。不救这一下，删掉第 9 条之后视线会被扔回页顶。 */
async function reloadDay() {
  const page = $("page-day");
  const y = page ? page.scrollTop : 0;
  await loadDay();
  if (page) page.scrollTop = y;
}

/** 底部闪一句。带动作时右边多一个可点的字（删除后的「撤销」） */
let toastTimer = null;
function showToast(text, actLabel, onAct, isErr) {
  let box = $("dayToast");
  if (!box) {
    box = el("div", "settoast");
    box.id = "dayToast";
    document.body.appendChild(box);
  }
  box.classList.toggle("has-act", !!actLabel);
  box.classList.toggle("is-err", !!isErr);
  box.innerHTML = "";
  box.appendChild(el("span", "toast-msg", text));
  if (actLabel) {
    const b = el("button", "toast-act", actLabel);
    b.type = "button";
    b.addEventListener("click", () => { hideToast(); if (onAct) onAct(); });
    box.appendChild(b);
  }
  /* 先挂上节点再加 is-on，否则同一帧里加、过渡不跑，字是硬闪出来的。
     ★ 后面那行 setTimeout 不是重复：无头浏览器/后台标签页里 rAF 会被掐掉，
       只在 rAF 里加的话提示条永远不出现（自测时就踩到了，is-on 一直没加上）。 */
  requestAnimationFrame(() => box.classList.add("is-on"));
  setTimeout(() => box.classList.add("is-on"), 80);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(hideToast, actLabel ? 9000 : 4000);
}
function hideToast() {
  const box = $("dayToast");
  if (box) box.classList.remove("is-on");
  clearTimeout(toastTimer);
}

/** 把用户打的这串收成 `HH:MM`，认不出返回空串。
 *  ★ 规则和 ui/edits.py 的 norm_hhmm 一模一样：两边都得认，否则前端放过去、
 *    后端退回来，白折腾一趟，用户还不知道为什么。
 *    「9:5」「0905」「9：5」「9.05」都收 —— 真人打字不会老老实实补零。 */
function hhmm(text) {
  const s = String(text || "").trim().replace(/：/g, ":").replace(/[.．]/g, ":");
  if (!s) return "";
  let h, m;
  if (s.includes(":")) {
    const parts = s.split(":");
    if (parts.length !== 2) return "";
    if (!/^\d+$/.test(parts[0]) || !/^\d+$/.test(parts[1])) return "";
    h = +parts[0];
    m = +parts[1];
  } else {
    if (!/^\d{1,4}$/.test(s)) return "";
    if (s.length <= 2) { h = +s; m = 0; }
    else { h = +s.slice(0, -2); m = +s.slice(-2); }
  }
  if (h < 0 || h > 24 || m < 0 || m > 59) return "";
  if (h === 24 && m !== 0) return "";      // 24:30 不存在
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
}

/** 点开始时间 / 结束时间就地改。which 是 "start" 或 "end" */
function editTime(ent, r, which) {
  if (editingRow) return;                       // 正在改内容，让它先改完
  if (addForm) return;                          // 上面那张「补一条」还没写完
  if (ent.querySelector(".time-edit")) return;  // 这一行已经在改时间了
  const box = which === "start" ? ent.querySelector(".entry-t")
                                : ent.querySelector(".entry-end-t");
  if (!box || !r.end) return;                   // 进行中的那条没有另一头，不改
  const cur = (which === "start" ? r.start : r.end) || "";
  const other = which === "start" ? r.end : r.start;

  const inp = document.createElement("input");
  inp.className = "time-edit";
  inp.type = "text";
  inp.value = cur;
  inp.maxLength = 5;
  inp.spellcheck = false;
  inp.autocomplete = "off";
  inp.setAttribute("aria-label", which === "start" ? "开始时间" : "结束时间");
  box.textContent = "";
  box.appendChild(inp);
  ent.classList.add("is-time-editing");
  inp.focus();
  inp.select();

  let settled = false;
  /* 收回文字。★ 换回的是**同一个元素**（box），不是把输入框整个换掉 ——
     换掉的话这一行的宽度会跳一下，上下两条跟着抖。 */
  const back = (keep) => {
    if (settled) return;
    settled = true;
    ent.classList.remove("is-time-editing");
    box.textContent = keep;
  };

  const blame = (msg) => {
    inp.classList.add("is-bad");
    showToast(msg, "", null, true);
    inp.focus();
    inp.select();
  };

  const commit = async () => {
    if (settled) return;
    const v = hhmm(inp.value);
    if (!v) { blame("时间要写成 09:30 这样"); return; }
    if (other) {
      const wrong = which === "start" ? v >= other : v <= other;
      if (wrong) {
        blame(which === "start" ? "开始时间要早于结束时间" : "结束时间要比开始时间晚");
        return;
      }
    }
    if (v === cur) { back(v); return; }         // 没动它，别发请求
    back(v);                                    // 先把字换回去，请求在后台跑
    const start = which === "start" ? v : r.start;
    const stop = which === "end" ? v : r.end;
    try {
      await put("/api/edits", {
        date: state.date, key: r.key, op: "time", start, end: stop,
      });
      await reloadDay();
    } catch (e) {
      showToast(e.message, "", null, true);
      await reloadDay();                        // 退回服务器上真实的样子
    }
  };

  inp.addEventListener("input", () => inp.classList.remove("is-bad"));
  inp.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); commit(); }
    else if (e.key === "Escape") { e.preventDefault(); back(cur); }
  });
  /* 点到别处：认得出来就替他存，认不出来就**悄悄退回**（人已经走了，
     这时候再弹一句"格式不对"是打扰）。 */
  inp.addEventListener("blur", () => {
    if (settled) return;
    const v = hhmm(inp.value);
    const ok = v && (!other || (which === "start" ? v < other : v > other));
    if (ok && v !== cur) commit();
    else back(cur);
  });
}

/** 删掉这一条。不弹确认框：**删错了能撤销**，比每次点都问一遍好 ——
 *  一天删不了几回，但每天翻页都能被确认框拦一次。 */
async function dropEntry(r) {
  const when = r.end ? `${r.start}–${r.end}` : r.start;
  /* ★ 只截程序名那一段，时间永远完整。第一版是整串一起截，结果提示条写成
     「看视频、用WorkBuddy　13:04–13…」—— 被砍掉的刚好是"删的是哪一段"。 */
  const app = r.app || "";
  const short = app.length > 16 ? app.slice(0, 15) + "…" : app;
  const label = [short, when].filter(Boolean).join("　");
  try {
    await put("/api/edits", { date: state.date, key: r.key, op: "del" });
  } catch (e) {
    showToast(e.message, "", null, true);
    return;
  }
  await reloadDay();
  /* ★ 撤销分两种：
     账本里的那一条 —— 只是"藏起来"（undel），它那句手写说明原样还在；
     自己补的那一条 —— 删就是真删了，撤销靠把内容重新发一遍（同一个键，op 还是 add）。
       所以补的那条被删掉之后是"彻底没有"，而不是"藏起来但仍然占着位置"。 */
  if (r.manual) {
    showToast(`已删掉「${label}」`, "撤销", async () => {
      try {
        await put("/api/edits", {
          date: state.date, key: r.key, op: "add",
          start: r.start, end: r.end, text: r.app,
        });
      } catch (e) {
        showToast(e.message, "", null, true);
        return;
      }
      await reloadDay();
    });
    return;
  }
  showToast(`已删掉「${label}」`, "撤销", async () => {
      try {
        await put("/api/edits", { date: state.date, key: r.key, op: "undel" });
      } catch (e) {
        showToast(e.message, "", null, true);
        return;
      }
      await reloadDay();
    });
}

/* ---------------- 补一条 ----------------

   2026-11-01 夜用户：「在我箭头处加一个新增标签，可以自己写下开始时间、结束时间、
   和内容，写完后按到其他空白处或者回车自动按开始时间排序归类到下面的标签中」。

   关键在最后半句：它不是"插在最下面的草稿"，而是**先问清时间，再自己找到位置**。
   所以这里不做本地插入 —— 存回去之后整页重取一次，服务端按开始时间重排
   （见 ui/server.py 的 _account）。这样它和删/改走的是同一条路，不会出现
   "补的这条排序和别的对不上"这种两套逻辑。

   存哪儿：`data/edits/<日期>.json` 里一条 {"add":1,"s":…,"e":…,"text":…}，
   账本一个字节不碰（见 ui/edits.py）。它和"改过时间的一行"是同一种东西，
   所以之后改时间、改内容，改的都还是它自己那段。
   ============================================================ */

let addForm = null;      // 正在写的那张表（同一时刻只有一张）

/** 补的一条的身份。没有原始记录，所以没有 sid 可用 —— 自己生一个。
 *  加了 `m` 前缀，一眼能看出它不是账本里的 sid。 */
function newKey() {
  return "m" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
}

/** 「开始」预填什么：今天就是现在，翻到以前那天就接在最后一条后面。
 *  这两件事占补记的绝大多数 —— "刚刚干了啥"和"接着刚才那条往下写"。
 *  预填了也能一把覆盖：openAdd 里 select() 过，直接打字就换了。 */
function addStartHint() {
  if (state.date === todayKey()) {
    const d = new Date();
    return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }
  return state.lastEnd || "";
}

function closeAdd() {
  if (!addForm) return;
  if (addForm.box.parentNode) addForm.box.parentNode.removeChild(addForm.box);
  if (addForm.ac) addForm.ac.abort();
  // 表收起来，那行「＋ 新增一条」回来（开表时藏起来了，见 openAdd）
  const row = $("summaryWrap").querySelector(".addrow");
  if (row) row.classList.remove("is-hidden");
  addForm = null;
}

function blameAdd(inp, msg) {
  if (!addForm) return;
  inp.classList.add("is-bad");
  showToast(msg, "", null, true);
  inp.focus();
  inp.select();
}

/** 表画出来 */
function openAdd() {
  if (editingRow) return;                       // 正在改某一条，让它先改完
  if (addForm) { addForm.start.focus(); addForm.start.select(); return; }
  const wrap = $("summaryWrap");
  if (!wrap) return;

  const box = el("div", "addform");
  const row = el("div", "addform-row");
  const mk = (ph, aria, val) => {
    const inp = document.createElement("input");
    inp.className = "addtime";
    inp.type = "text";
    inp.maxLength = 5;
    inp.placeholder = ph;
    inp.value = val || "";
    inp.spellcheck = false;
    inp.autocomplete = "off";
    inp.setAttribute("aria-label", aria);
    return inp;
  };
  const start = mk("开始", "开始时间", addStartHint());
  const end = mk("结束", "结束时间", "");
  row.appendChild(start);
  row.appendChild(el("span", "addform-dash", "–"));
  row.appendChild(end);
  row.appendChild(el("span", "addform-hint", "回车存下　Esc 算了"));
  box.appendChild(row);

  const text = document.createElement("input");
  text.className = "addtext";
  text.type = "text";
  text.placeholder = "这段时间在干什么…";
  text.maxLength = NOTE_MAX;
  text.spellcheck = false;
  text.autocomplete = "off";
  text.setAttribute("aria-label", "内容");
  box.appendChild(text);

  /* 表开着的时候把那行「＋ 新增一条」藏起来：不然同一个位置同时摆着
     "再加一条"的按钮和一张正在写的表，人不知道该看哪个。
     表一收（closeAdd）它就回来。
     ★ 2026-11-02 深夜起，那张表要插进**第二张卡**里（用户要它和日记分开、
       各成一个框）—— 插在框外面，框就只剩一条空带，表自己飘在下面。 */
  const addRowEl = wrap.querySelector(".addrow");
  const addCardEl = addRowEl ? addRowEl.closest(".sumcard") : null;
  (addCardEl || wrap).appendChild(box);
  if (addRowEl) addRowEl.classList.add("is-hidden");
  addForm = { box, start, end, text, dirty: false, busy: false,
              ac: new AbortController() };

  for (const inp of [start, end, text]) {
    /* dirty 决定"点到别处"是存还是散：一个键都没敲就说明他只是点开看了看，
       这时候替他存一条"开始=现在、结束=空"的表是打扰。预填的字不算敲过。 */
    inp.addEventListener("input", () => {
      inp.classList.remove("is-bad");
      if (addForm) addForm.dirty = true;
    });
    inp.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.preventDefault(); closeAdd(); return; }
      if (e.key !== "Enter") return;
      if (e.isComposing || e.keyCode === 229) return;   // 拼音还悬在候选框里
      e.preventDefault();
      /* 回车：**表单还缺东西就先送到缺的那一格**，齐了才存。
         缺东西时报错（"结束时间也要写"）等于骂人，他明明是想往下写。 */
      if (!start.value.trim()) { start.focus(); return; }
      if (!end.value.trim()) { end.focus(); return; }
      if (!text.value.trim()) { text.focus(); return; }
      submitAdd();
    });
  }

  /* 点空白处 = 存。和内容区那一套一样用 pointerdown 的捕获阶段：
     blur 在"点了不能聚焦的地方"时不一定会来。 */
  document.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || !addForm) return;
    if (addForm.box.contains(e.target)) return;
    // 点「＋ 新增」本身不算"走开"：那一下的 click 会把表重新打开，白闪一下
    if (e.target.closest && e.target.closest(".addrow")) return;
    submitAdd();
  }, { signal: addForm.ac.signal, capture: true });
  // Tab 走出这张表（焦点跑到页面别处）也算写完
  box.addEventListener("focusout", () => {
    setTimeout(() => {
      if (!addForm || addForm.busy) return;
      if (addForm.box.contains(document.activeElement)) return;
      submitAdd();
    }, 0);
  });

  start.focus();
  start.select();
}

/** 存下这张表。说不通就不收，标红那一格，让他接着改。 */
async function submitAdd() {
  const f = addForm;
  if (!f || f.busy) return;
  const s = hhmm(f.start.value);
  const en = hhmm(f.end.value);
  const body = cleanNote(f.text.value);

  if (!f.dirty) { closeAdd(); return; }        // 只是点开看了看
  if (!s) return blameAdd(f.start, "开始时间要写成 09:30 这样");
  if (!en) return blameAdd(f.end, "结束时间也要写，像 09:30 这样");
  if (en <= s) return blameAdd(f.end, "结束时间要比开始时间晚");
  if (!body) return blameAdd(f.text, "也写一句这段时间在干什么吧");

  const key = newKey();
  f.busy = true;
  try {
    await put("/api/edits", {
      date: state.date, key, op: "add", start: s, end: en, text: body,
    });
  } catch (e) {
    f.busy = false;
    showToast(e.message, "", null, true);
    return;                                    // 表留着，改完还能再按一次
  }
  closeAdd();
  await reloadDay();
  focusRow(key);
  const short = body.length > 14 ? body.slice(0, 13) + "…" : body;
  showToast(`已记下「${short}」　${s}–${en}`, "撤销", async () => {
    try {
      await put("/api/edits", { date: state.date, key, op: "del" });
    } catch (e) {
      showToast(e.message, "", null, true);
      return;
    }
    await reloadDay();
  });
}

/* ---------------- 补全日记（右下角，2026-11-03 深夜第二十三轮） ----------------

   用户原话：
     「用户可以设置每天的统计时间，就是非睡觉时间，然后每天在晚上 11:30 的时候
       右下角出现一个提示，这个提示栏的背景和日记区的背景一样随机，说今天来补全
       一下日记，还给一个按钮，点一下就自动打开一个时间标签，会自动计算好统计时间
       中没有记录的时间，类似于这个，然后自动填写开始时间和结束时间，这些时间是
       统计时间中没有自动记录的时间，并且加一个跳过按钮，可以跳过这个标签进入
       下一个时间标签，这里的时间标签和我截图给你的功能和效果该有的都有，
       另外还有一个跳过按钮，这个功能可以在设置中选择启动或者关闭，几点提醒也可以设置」

   三件事，按他说的顺序：
     ① **提醒** —— 到点（默认 23:30）在右下角浮一句。框里贴一张当天随机选的照片，
        和日记卡、补记卡同一套规则（见 server.py 的 SCENERY_SLOTS 多了 "fill"）。
        ★ "一样随机"不是随便给个米色：那两张卡的底是 img\背景 里随机一张照片，
          这里也走同一条路 —— Scenery.paintCard(bar, "fill")，一张代码都不多写。
     ② **一段一段补** —— 点「开始补全」，把空档列表的第一段端上来。这张卡就是
        记录卡本身（.entry + 天空 + 米色纸），开始/结束已经填好，改也行。
     ③ **跳过** —— 这一段不想补，按一下就换下一段。跳过的记在服务端
        （data/fill/<日期>.json），刷新页面不会再拿同一段烦他。

   ★ 空档怎么算、为什么从 build_day 的 rows 算，全在 ui/fill.py 顶上写着。
     前端这里只干一件事：把 gaps[0] 端上来，存完 / 跳过后再看新的 gaps[0]。
     不维护"第几段"的游标 —— 那一套在"他手动改了时间、空档被切开"之后必然错位。
     每次重取，第一段就是下一段，永远不会指回已经补过的地方。
   ============================================================ */

/* ============================================================
   mini：这一页是不是"桌面右下角那张小卡片"（2026-11-06）

   用户原话：「点开始补全后直接把图片这个放在桌面右下角，而不是先打开这个
   界面，出现这个界面的右下角」。

   托盘开小窗时地址是 `/?fill=<日期>&mini=1`，页面把顶栏、记录表全藏起来，
   只剩补全面板（CSS 见 styles.css 的 html.mini 那一段）。

   ★ 标题必须是 `补一下`，**不含软件名** —— 托盘靠窗口标题找这个窗口
     （tray.find_card_window），而它找主界面用的是软件名。两个标题撞了，
     点「打开界面」就会把补全小窗提到前面来。
   ============================================================ */
const MINI = new URLSearchParams(location.search).get("mini") === "1";
const CARD_TITLE = "补一下";
/* ★ 标题后面还要挂上"视口多大"（2026-11-06 深夜）：托盘要把窗口裁成
   "正好是视口那一块"，才做得到"只有卡片、没有窗框"——
   Chromium 应用模式的标题栏是它自己画的，改窗口样式去不掉，只能裁。
   它得知道那条标题栏多高，而"客户区高 − 视口高"就是它，所以视口只能问页面。
   走窗口标题传，是因为托盘本来就在按标题找这张窗，不用为此改服务端。
   格式：`补一下·430x400@1·fit180`（宽 x 高 @ 缩放 ·实际内容要多高），
   托盘那边用正则读。fit 那一段可能没有（"要填空档"那张卡就不报）。
   ★ 2026-11-07 凌晨又加一段 `·full`：这张是满高的那种（见 `miniNeed`），
   托盘照它把窗口长回 CARD_H —— 它那边是按"有没有空档"预判高度的，
   预判错了得有个地方纠正，不然就是把内容裁掉。 */
function miniTitle() {
  const need = miniNeed();
  document.title = `${CARD_TITLE}·${window.innerWidth}x${window.innerHeight}`
                 + `@${window.devicePixelRatio || 1}`
                 + (need < 0 ? "·full" : need ? `·fit${need}` : "");
}

/** 这张卡要多高：0 = 别管（还没画出来）/ -1 = 要满高 / >0 = 只要这么高。
 *
 *  ★ 用户 2026-11-07 凌晨：「下面不要留这么一大片空白」。截图里是
 *    "这一天已经没有空档要补了" 那张收尾卡：四行字，窗口却是 430×400，
 *    下面 270 像素全是照片背景，看着像卡坏了。
 *  ★ 只有"一句话就走"的状态才报确切高度；正在补全的那张（有 `.fillcard`）
 *    报 -1（满高），因为它在人打字的时候窗口跳一下最烦。
 *  ★ 量"最后一个子元素的下边缘 + 下内边距"，**不是** scrollHeight：
 *    `.fillbar` 在 mini 里是 `height:100%`，scrollHeight 永远等于窗口高，
 *    量出来等于没量（这个坑一试就知道）。
 *  ★ 内容比窗口还高时**照报不误**（2026-11-07 凌晨改的）。老版本这里返回 0，
 *    意思是"别管"——那时候托盘只会收矮，报个更大的数没处用。现在托盘两个方向
 *    都会对，返回 0 才真的会把内容裁掉。
 */
function miniNeed() {
  if (!MINI) return 0;
  const bar = document.querySelector(".fillbar");
  if (!bar) return 0;
  if (bar.querySelector(".fillcard")) return -1;   // 要填空档那张：满高
  const last = bar.lastElementChild;
  if (!last) return 0;
  const box = bar.getBoundingClientRect();
  const cs = getComputedStyle(bar);
  const h = Math.round(last.getBoundingClientRect().bottom - box.top
                       + (parseFloat(cs.paddingBottom) || 0));
  return h > 0 ? h : 0;
}
/* 尽早挂上：app.js 是 defer 的，执行到这里 DOM 已经解析完、样式表也已经生效，
   这一刻挂 class 就不会先闪一下整块界面。标题还得等 loadConfig 之后 —— 它会把
   标题设成软件名，所以那一步留在 init 里。 */
if (MINI) {
  document.documentElement.classList.add("mini");
  // 托盘会把窗口改成"正好是卡片"的大小，视口跟着变 —— 变了就说一声
  window.addEventListener("resize", miniTitle);
}

let fillMode = "";        // "" / "remind" / "card" / "done"
/* 这一轮补的是**哪一天**（不是"现在在看哪一天"）。
   ★ 2026-11-04 之前它一直等于 state.date —— 因为这个功能只给"今天"用。
     现在多了「补昨天」这条路（昨天 23:30 没弹、今天开机补上），两者就分开了：
     他可能正在看今天这张表，而弹出来的是昨天那段。所有写操作（存下 / 跳过 /
     不用了）都必须认 fillDay，认 state.date 就会把昨天的空档补到今天头上。 */
let fillDay = "";
let fillBusy = false;     // 正在存 / 正在跳过：两下点成不了一件事
let fillFilled = 0;       // 这一轮补了几段（只在最后那句"补了几段"里用）
let fillSkipped = 0;
/* 这一轮补全的日记重写过了没有（2026-11-06）：一次补全只重写一遍，
   补五段就是五次"都过了一遍"，每段写一篇等于五次模型调用。
   新一轮补全在 fillStart / fillStartOn 里归零。 */
let fillRedo = false;
/* 「都过了一遍」那张卡是什么时候画出来的（2026-11-08）。
   ★ 用户当天的原话：「我补完空余时间之后，还是显示这个」—— 截图里那张卡
     停在「正在按补的内容重写日记…」，而日记其实 33 秒前就写好了。
   ★ 为什么它收不掉：这张卡靠两个定时器自己走（1.8 秒 / 8 秒）。**窗口不在前台时，
     浏览器会把定时器掐住**（Chromium 对隐藏页面 1 秒一格，藏了五分钟之后改成
     一分钟一格）。他在玩游戏、窗口被压在后面，定时器就迟迟不响；等他切回来看，
     看到的就是一张过期没收、还写着"正在…"的卡 —— 像卡死了。
   ★ 所以补两条不靠定时器的路：① 一回到前台就按这个时间戳判断该不该收；
     ② 日记写完/写失败当场把那句话换掉，别让它一直"正在"。 */
let fillDoneAt = 0;
/* 那张卡上「正在按补的内容重写日记…」那一行。重写有结果了要把它换掉 ——
   只改这一个节点的字，不重画面板（重画会闪，也可能把焦点弄丢）。 */
let fillHintEl = null;
let fillCaughtUp = "";    // 本次打开页面已经问过"昨天还欠着"的那一天（同一天不反复问）
/* 在设置页上收到的提醒：先存在这里，切回记录页时再弹。
   不存的话，他打开软件时停在设置页，这次的"补一下昨天"就无声无息地没了。 */
let pendingRemind = null;
/* 点通知带过来的那句话已经处理到哪一个（服务端给的 at 时间戳）。
   同一条消息会被问两遍（页面获得焦点一次、每分钟轮询一次），
   按 at 去重才不会补到一半又被它从头开一遍。 */
let fillPendingAt = 0;

const fillKey = g => `${g.start}-${g.end}`;

/** "2026-11-03" → "11 月 3 日"（顶栏那个写法，同一个口径） */
const cnDay = key => {
  const t = fromKey(key);
  return `${t.getMonth() + 1} 月 ${t.getDate()} 日`;
};

/** 这一格写着「今天」还是「昨天」（2026-11-06 用户要求）。
 *
 *  ★ 以前只有标题在暗示（"补一下昨天" / "补全日记"），可标题一多就分不清
 *    手里这张卡补的是哪一天 —— 尤其小窗的标题栏只有"补一下"，卡片里
 *    除了 08:00 什么日期都没有。用户原话：「在补全日记右边写上是今天还是昨天」。
 *  ★ 更早的日子直接写日期（"11 月 3 日"）：补三天前的空档还说"昨天"是撒谎。
 */
function whenLabel(day) {
  if (!day) return "";
  if (day === todayKey()) return "今天";
  if (day === shiftDay(todayKey(), -1)) return "昨天";
  return cnDay(day);
}

function fillHost() { return $("fillWrap"); }

let fillEsc = null;        // 这一个面板的 Esc 监听（换一次面板就换一个）

function fillClear() {
  const host = fillHost();
  if (host) { host.innerHTML = ""; host.hidden = true; }
  if (fillEsc) { fillEsc.abort(); fillEsc = null; }
  fillMode = "";
  fillDoneAt = 0;
  fillHintEl = null;
}

/** 面板一回到眼前，就检查它是不是已经过期了（2026-11-08）。
 *
 *  ★ 为什么要这一条：那张「都过了一遍」是靠定时器自己收的，而**窗口不在前台时
 *    浏览器会把定时器掐住**（隐藏页面 1 秒一格，藏久了一分钟一格）。他在打游戏、
 *    窗口被压在后面，卡就一直在那儿；切回来看到的是"补了 1 段 + 正在重写日记…"，
 *    可日记早就写好了 —— 看着就是卡死。
 *  ★ 判据用"画出来多久了"而不是"定时器到点没"，因为定时器压根不可靠。
 *    留 2.5 秒：他自己刚补完、切出去看一眼再回来，别一回来就闪没了。
 *  ★ 只收"完成态"（done）。正在填的那张（card）和提醒（remind）不许碰 ——
 *    回来时他可能正想接着填，收掉等于把他的输入吞了。
 */
function fillSettle() {
  if (fillMode !== "done" || !fillDoneAt) return;
  if (Date.now() - fillDoneAt < 2500) return;
  fillClose();
}

function fillClose() {
  /* ★ 补了几段就自己关掉（Esc / 点叉 / 点「好」）—— 日记一样要跟上。
     补完那段「都过了一遍」已经写过一遍了（fillRedo 拦着），这里只是兜底。 */
  const redo = (fillFilled && !fillRedo) ? (fillDay || state.date) : "";
  if (MINI) {
    /* ★ 小窗是"关掉就没"的：window.close() 一执行，页面就没了，在途的请求
       也跟着断。所以补过东西时先等重写完（本机拼一篇几十毫秒）再关，
       最多等 1.5 秒 —— 走模型来不及也不能赖在屏幕上不走。 */
    if (!redo) return fillMiniClose();
    fillRedoDiary(redo).finally(fillMiniClose);
    setTimeout(fillMiniClose, 1500);
    return;
  }
  fillClear();
  fillDay = "";
  if (redo) fillRedoDiary(redo);
}

/** 小窗里"收起来"= 这个窗口该走了。
 *
 *  ★ 不能只是把面板 hidden 掉：这是个 430×430 的应用窗口，面板一藏就是一片空白，
 *    他看着像卡死了。先试 window.close()（Chromium 对 --app 窗口有时允许），
 *    关不掉就留一句话 + 一颗「关掉」，至少不白屏。
 *  ★ 关不掉不等于失败：窗口右上角本来就有 ×，他自己点也一样。
 */
function fillMiniClose() {
  window.close();
  setTimeout(() => {
    if (window.closed) return;         // 关掉了，下面这些根本不会执行
    const host = fillHost();
    if (!host || !host.isConnected) return;
    host.innerHTML = "";
    host.hidden = false;
    const bar = el("div", "fillbar");
    bar.appendChild(el("p", "fill-t", "这一轮过完了。"));
    const row = el("div", "fill-btns");
    const ok = el("button", "fill-primary", "关掉");
    ok.type = "button";
    ok.addEventListener("click", () => window.close());
    row.appendChild(ok);
    bar.appendChild(row);
    host.appendChild(bar);
  }, 300);
}

/** 造一个空框：照片、圆角、阴影都由 .fillbar 管，这里只管挂上去 */
function fillPanel() {
  const host = fillHost();
  if (!host) return null;
  host.innerHTML = "";
  host.hidden = false;
  host.classList.remove("is-hidden");
  /* Esc：卡片上退回提醒，提醒上等于"今天不用了"。
     ★ 挂在 document 上而不是每个输入框上：他可能刚点过「跳过」，
       焦点在按钮上，这时按 Esc 也该有反应（输入框那一版只在打字时管用）。 */
  if (fillEsc) fillEsc.abort();
  fillEsc = new AbortController();
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape" || e.isComposing || e.keyCode === 229) return;
    e.preventDefault();
    if (fillMode === "card") fillCollapse();
    else fillDismiss();
  }, { signal: fillEsc.signal });

  const bar = el("div", "fillbar");
  bar.setAttribute("role", "dialog");
  bar.setAttribute("aria-label", "补全空余时间");
  host.appendChild(bar);
  /* 照片：和日记卡同一套（当天固定、三张不撞）。别的主题里这条路自己会关掉，
     面板退回主题卡片色（见 styles.css 的 .fillbar） */
  if (window.Scenery && Scenery.paintCard) Scenery.paintCard(bar, "fill");
  return bar;
}

function fillHead(bar, title, sub) {
  const head = el("div", "fill-head");
  head.appendChild(el("span", "fill-k", title));
  /* ★ 标题右边紧跟一枚「今天 / 昨天」（2026-11-06）：补错日子是这张卡上
     最贵的错误 —— 一气补完三段才发现写到了今天，得一条条删。
     徽标自己找 fillDay，不额外传参：调用点已经够多了，多一个参数就多一处漏。 */
  const day = fillDay || state.date;
  if (day) {
    const w = el("span", "fill-when", whenLabel(day));
    w.title = cnDay(day);
    head.appendChild(w);
  }
  /* ★ 这一格**总是**要画出来（哪怕是空的）：它带着 margin-left:auto，
     少了它，右上角那颗叉就会贴到标题后面去。:empty 在 CSS 里收掉占位。 */
  head.appendChild(el("span", "fill-n", sub || ""));
  const x = el("button", "fill-x", "×");
  x.type = "button";
  x.title = "收起（今晚到点还会提醒）";
  x.setAttribute("aria-label", "收起");
  /* ★ 叉 = 收起，**不写服务端状态**（2026-11-06 深夜改）。
     原来这里直接调 fillDismiss()，等于「点一下叉 = 今天不用了」：
     用户只是看一眼卡片、随手关掉，当晚 23:30 的正经提醒就再也不来了
     —— 他 22:44 手动开卡试了试、关掉，23:30 一声没吭，就是这么丢的。
     「今天不用了」下面本来就有自己的一颗按钮，叉不用抢它的活。
     重复打扰也不会发生：到点那条提醒在托盘那边记了 .fill-opened，一晚只弹一次。 */
  x.addEventListener("click", () => { MINI ? fillClose() : fillCollapse(); });
  head.appendChild(x);
  bar.appendChild(head);
  return head;
}

/** 现在是不是停在设置页上。提醒这类浮层都要问一句：设置页上不弹。 */
function onSettingsPage() {
  const p = $("page-settings");
  return !!(p && p.classList.contains("active"));
}

/** ① 提醒：一句话 + 两个按钮
 *  ofDay 不给就是"今天到点自己冒出来"；给了就是"补那一天"（见 fillCatchUp）。 */
function fillRemind(d, ofDay) {
  if (MINI) return;            // 小窗里只有"补那一段"，没有"要不要补"这一问
  /* ★ 已经有人在写那一段了，就别拿"提醒"把它盖掉。
     这不是假想的：点「开始补全」和每分钟一次的轮询会同时发出请求，
     后回来的那个如果是提醒，卡片刚画出来就被换掉了（2026-11-03 实测踩到）。 */
  if (fillMode === "card") return;
  /* ★ 在设置页上先记下来，等回到记录页再弹（2026-11-05）。
     设置页右下角压着一块"补一下昨天"，正好盖住要改的那几行；
     但也不能就这么吞掉 —— 他切回记录页时还得看见。 */
  if (onSettingsPage()) { pendingRemind = { d, ofDay }; return; }
  const bar = fillPanel();
  if (!bar) return;
  fillMode = "remind";
  fillDay = ofDay || d.date || state.date;
  const past = fillDay !== todayKey();

  /* ★ 标题不再随日子变（2026-11-06）：日期交给标题右边那枚徽标，
     两处都写"昨天"就成了叠字。 */
  fillHead(bar, "补全空余时间", past ? "" : `${d.window.start}–${d.window.end}`);
  const n = d.gaps.length;
  bar.appendChild(el("p", "fill-t", past
    ? `昨天还有 ${n} 段没补上，现在补一下？`
    : `今天还有 ${n} 段没记上，来补全一下？`));
  const one = g => `${g.start}–${g.end}`;
  const list = d.gaps.slice(0, 3).map(one).join("、");
  bar.appendChild(el("p", "fill-sub", n > 3 ? `${list} 等 ${n} 段` : list));

  const row = el("div", "fill-btns");
  const go = el("button", "fill-primary", "开始补全");
  go.type = "button";
  go.addEventListener("click", fillStart);
  const no = el("button", "fill-ghost", past ? "昨天的不补了" : "今天不用了");
  no.type = "button";
  no.addEventListener("click", fillDismiss);
  row.appendChild(go);
  row.appendChild(no);
  bar.appendChild(row);
  /* ★ 不抢焦点：它是在 23:30 自己冒出来的，这时候把光标从他正在做的事
     上拽走（还带一圈聚焦框）是一种打扰。要键盘操作，Tab 一下就到。
     到卡片那一步才聚焦——那是他自己点进来的，本来就该开始打字。 */
}

async function fillFetch() {
  return api(`/api/fill?date=${fillDay || state.date}`);
}

async function fillStart(local) {
  if (fillBusy) return;
  /* ★ 「开始补全」= 把这张卡端到屏幕右下角（2026-11-06 用户要求）。
     小窗自己不走这条路 —— 它已经在右下角了。递不出去（托盘没在跑）就照旧在本页补。
     `local` 是给 `?fill=card` 那个调试入口用的：核对截图时不要它去开窗。 */
  if (!MINI && !local && await fillAskCard(fillDay || state.date)) return;
  fillBusy = true;
  try {
    fillFilled = 0;
    fillSkipped = 0;
    fillRedo = false;          // 新一轮补全：上一轮"日记写过了"那一笔不算数
    fillNext(await fillFetch());
  } catch (e) {
    showToast(e.message, "", null, true);
  } finally {
    fillBusy = false;
  }
}

/** 把补全卡片端到屏幕右下角去（2026-11-06）。
 *
 *  ★ 为什么是"递给服务端、由托盘开窗"：页面在浏览器里，开不了本机进程。
 *    托盘每 1.5 秒问一次服务端「有没有要开的」，这里只负责把话递过去。
 *  ★ 为什么要等到"被取走"才收本页这张卡：托盘没在跑（比如直接 python app.py
 *    起的服务）时没人取件，一上来就收会让面板凭空消失、屏幕右下角也没有东西。
 *    等不到就照旧在本页补 —— 功能不能因为托盘缺席而失效。
 */
async function fillAskCard(date) {
  if (!date) return false;
  try { await put("/api/fill/card", { date }); } catch (e) { return false; }
  for (let i = 0; i < 6; i++) {
    await new Promise(res => setTimeout(res, 300));
    let s;
    try { s = await api("/api/fill/card?peek=1"); } catch (e) { return false; }
    if (s && !s.pending) {          // 托盘取走了：那张卡现在在屏幕右下角
      fillClose();
      showToast("补全卡片放到屏幕右下角了", "", null, false);
      return true;
    }
  }
  return false;
}

/** 端出下一段；没有了就说一声"都过了一遍" */
function fillNext(d) {
  if (!d) return;
  const gaps = d.gaps || [];
  if (!gaps.length) return fillDone(d);
  fillCard(d, gaps[0]);
}

/** ② 卡片：和记录卡一模一样（同一套 .entry、同一片天、同一块米色纸） */
function fillCard(d, gap) {
  const bar = fillPanel();
  if (!bar) return;
  fillMode = "card";
  /* ★ 不在这里改 fillDay —— 它决定"补到哪一天"。这一格由 fillRemind /
     fillCatchUp 在开面板那一刻定下，中途重画（存完一段来下一段）不能把它冲掉，
     否则「补昨天补到一半」会忽然变成补今天。 */

  const n = d.gaps.length;
  fillHead(bar, "补全空余时间", `还剩 ${n} 段`);

  const card = el("div", "entry fillcard");
  /* 这一片天按**这一段的开始时间**算 —— 和真卡片同一条规矩
     （见 loadDay：Sky.at(hourOf(r.start))），补一段半夜的空档就该是星空。 */
  const sky = Sky.at(hourOf(gap.start));
  const kv = Sky.vars(sky);
  for (const k in kv) card.style.setProperty(k, kv[k]);
  card.dataset.sky = sky.name;
  card.appendChild(skyDeco(sky));

  // —— 开始时间：居中、两边各一条长线（记录卡的原样）——
  const head = el("div", "entry-head");
  head.appendChild(el("span", "entry-rule"));
  const tWrap = el("span", "entry-t");
  const tIn = document.createElement("input");
  tIn.className = "time-edit fill-time";
  tIn.type = "text";
  tIn.maxLength = 5;
  tIn.value = gap.start;
  tIn.spellcheck = false;
  tIn.autocomplete = "off";
  tIn.setAttribute("aria-label", "开始时间");
  tWrap.appendChild(tIn);
  head.appendChild(tWrap);
  head.appendChild(el("span", "entry-rule"));
  card.appendChild(head);

  // —— 内容：一整条米色纸，只等他写一句 ——
  const what = el("div", "what");
  const line = el("span", "what-line fill-line");
  const txt = document.createElement("input");
  txt.className = "fill-text";
  txt.type = "text";
  txt.maxLength = NOTE_MAX;
  txt.placeholder = "这段时间在干什么…";
  txt.spellcheck = false;
  txt.autocomplete = "off";
  txt.setAttribute("aria-label", "这段时间在干什么");
  line.appendChild(txt);
  what.appendChild(line);
  card.appendChild(what);

  // —— 右下角：时长在上、结束时间在下（和记录卡同一个位置）——
  const meta = el("div", "entry-meta");
  const dur = el("span", "entry-dur", fmtSpan(gap.sec));
  meta.appendChild(dur);
  const endWrap = el("span", "entry-end");
  const eIn = document.createElement("input");
  eIn.className = "time-edit fill-time";
  eIn.type = "text";
  eIn.maxLength = 5;
  eIn.value = gap.end;
  eIn.spellcheck = false;
  eIn.autocomplete = "off";
  eIn.setAttribute("aria-label", "结束时间");
  endWrap.appendChild(eIn);
  endWrap.appendChild(el("span", "entry-end-k", " 结束"));
  meta.appendChild(endWrap);
  card.appendChild(meta);
  bar.appendChild(card);

  const row = el("div", "fill-btns");
  const save = el("button", "fill-primary", "存下");
  save.type = "button";
  const skip = el("button", "fill-ghost", "跳过");
  skip.type = "button";
  row.appendChild(save);
  row.appendChild(skip);
  bar.appendChild(row);
  bar.appendChild(el("p", "fill-hint", "时间和内容都能改；回车存下，Esc 收起"));

  /* 时长跟着两个时间框实时算 —— 他改完一眼就能看出"这段是不是我想的那段时间" */
  const sync = () => {
    const a = hhmm(tIn.value), b = hhmm(eIn.value);
    const ok = a && b && b > a;
    dur.classList.toggle("is-bad", !ok);
    dur.textContent = ok ? fmtSpan((hhmmMin(b) - hhmmMin(a)) * 60) : "时间不对";
    return ok;
  };
  const onEdit = () => {
    tIn.classList.remove("is-bad");
    eIn.classList.remove("is-bad");
    sync();
  };
  tIn.addEventListener("input", onEdit);
  eIn.addEventListener("input", onEdit);
  tIn.addEventListener("blur", sync);
  eIn.addEventListener("blur", sync);

  const act = () => fillSave(tIn, eIn, txt, gap);
  save.addEventListener("click", act);
  skip.addEventListener("click", () => fillSkip(gap));
  for (const inp of [tIn, eIn, txt]) {
    inp.addEventListener("keydown", e => {
      if (e.isComposing || e.keyCode === 229) return;   // 拼音还悬在候选框里
      if (e.key === "Enter") { e.preventDefault(); act(); }
      // Esc 由面板统一挂在 document 上（见 fillPanel），这里不再重复一遍
    });
  }

  txt.focus({ preventScroll: true });
  sync();
}

/** HH:MM → 分钟（只在已经过 hhmm() 之后用） */
function hhmmMin(s) {
  const [h, m] = String(s).split(":").map(Number);
  return h * 60 + m;
}

function fillBad(inp, msg) {
  inp.classList.add("is-bad");
  showToast(msg, "", null, true);
  inp.focus({ preventScroll: true });
  inp.select && inp.select();
}

async function fillSave(tIn, eIn, txt, gap) {
  if (fillBusy) return;
  const s = hhmm(tIn.value);
  const e = hhmm(eIn.value);
  const body = cleanNote(txt.value);
  if (!s) return fillBad(tIn, "开始时间要写成 09:30 这样");
  if (!e) return fillBad(eIn, "结束时间也要写，像 09:30 这样");
  if (e <= s) return fillBad(eIn, "结束时间要比开始时间晚");
  if (!body) return fillBad(txt, "写一句这段时间在干什么吧");

  fillBusy = true;
  try {
    const day = fillDay || state.date;
    // 和「＋ 新增一条」走同一个接口：账本一个字节不碰，只写 data/edits（见 ui/edits.py）
    await put("/api/edits", {
      date: day, key: newKey(), op: "add",
      start: s, end: e, text: body,
    });
    /* 记一笔"补过一段"：只为了最后那句"补了 3 段，跳了 1 段"。
       ★ 单独 try —— 记录已经存好了，这一笔只是计数，它失败不该让整条路
         报错（报错的话面板会停在那一段，可那一段其实已经补完了）。 */
    fillFilled += 1;
    try {
      await put("/api/fill", { date: day, op: "filled", gap: fillKey(gap) });
    } catch (e) { /* 计数丢了就丢了，不影响记录 */ }
    /* 补的是今天 → 表格要按开始时间重新排（和补一条同一条路）。
       ★ 补的是以前的日子 → **不能重画**：当前这张表一个像素都没变，而
         loadDay() 末尾会走到 fillOnDay()，那边见 fillDay ≠ state.date 就把
         面板收掉 —— 相当于"补完昨天第一段，面板自己没了"。 */
    if (day === state.date) {
      await reloadDay();
    } else {
      showToast(`已补到 ${cnDay(day)}：${gap.start}–${gap.end}`, "", null, false);
    }
    fillBusy = false;
    // 重新问一次，而不是用上一步的返回值：万一空档因为"时间改到别处"变了形，
    // 这里拿到的是**现在**真实的下一段。
    fillNext(await fillFetch());
  } catch (err) {
    fillBusy = false;
    showToast(err.message, "", null, true);
  }
}

async function fillSkip(gap) {
  if (fillBusy) return;
  fillBusy = true;
  try {
    const r = await put("/api/fill", {
      date: fillDay || state.date, op: "skip", gap: fillKey(gap),
    });
    fillSkipped += 1;
    fillNext(r.fill);
  } catch (err) {
    showToast(err.message, "", null, true);
  } finally {
    fillBusy = false;
  }
}

/** Esc / 点叉以外的一种"先不补"：退回提醒那句话，还能再点开 */
function fillCollapse() {
  // 只有"今天"才退回提醒那句（翻到以前的日子时，没有"今晚"这回事，直接收起）
  if (fillDay && fillDay === state.date && state.date === todayKey()) {
    fillFetch().then(d => { if (d && d.gaps.length) fillRemind(d); else fillClose(); })
      .catch(() => fillClose());
  } else {
    fillClose();
  }
}

async function fillDismiss() {
  const day = fillDay || state.date;
  fillClose();
  try {
    await put("/api/fill", { date: day, op: "dismiss" });
  } catch (e) {
    // 存不上也不拦着人：面板已经收了。下次刷新它还会冒出来一次，不算大事。
  }
}

/** 补完之后，把这一天的日记重写一遍。
 *
 *  ★ 用户 2026-11-06 原话：「在补全之后要重新写一下日记」。
 *    日记是照记录拼出来的（本机规则或模型），记录补齐了、日记还停在原来的
 *    样子，读起来就是两件对不上的事。
 *  ★ 先问一句这一天改没改过（`edited`）：他亲手改过的那篇不动 ——
 *    自动覆盖他写的字是这个程序一路都在躲的事（凌晨那趟也停手，见
 *    server.py 的 diary_tick）。GET 是白读的，不花一次模型调用。
 *  ★ 失败只说一句，不拦着人：日记随时能按日记卡上那颗「写日记」再写一次。
 *  ★ 一次补全只重写一遍（fillRedo）：补五段就是五次"都过了一遍"，
 *    每段写一遍日记等于五次模型调用。
 */
async function fillRedoDiary(day) {
  if (fillRedo || !day) return;
  fillRedo = true;
  /* 那句话得有个头。写完了换成结果，写不出来就撤掉（原因用下面的 toast 说）——
     ★ 2026-11-08：原来这句话只在换面板时才消失，一旦面板没被收起，它就永远挂着
       "正在按补的内容重写日记…"，而日记其实早就写好了。用户看到的就是卡死。 */
  const say = txt => {
    if (!fillHintEl || !fillHintEl.isConnected) return;
    if (txt) fillHintEl.textContent = txt;
    else fillHintEl.remove();
  };
  let cur = null;
  try { cur = await api(`/api/diary?date=${day}`); } catch (e) { /* 读不出来就照常写 */ }
  if (cur && cur.diary && cur.diary.edited) {
    say("");
    showToast(`${cnDay(day)}的日记你改过，没动它`, "", null, false);
    return;
  }
  try {
    /* ★ 带超时（2026-11-08）：走模型时这一篇要十几秒，但"十几秒"和"永远"得分开。
       服务端那边在写别的日子、或者网络抽了一下，fetch 会一直挂着 —— 那句话
       就永远"正在"。10 秒到点自己断开，按失败说一句，面板照常收。 */
    const ac = new AbortController();
    const timer = setTimeout(() => ac.abort(), 10000);
    let res, data;
    try {
      res = await fetch("/api/diary", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ date: day, op: "write" }),
        signal: ac.signal,
      });
      data = await res.json().catch(() => ({}));
    } finally {
      clearTimeout(timer);
    }
    if (!res.ok || !data.ok) throw new Error(data.error || `写不出来（${res.status}）`);
    say("日记已经按补的内容更新了");
    showToast(`${cnDay(day)}的日记已经按补的内容重写好了`, "", null, false);
    /* 正看着这一天：日记卡要换成新的那一篇。
       ★ 面板还开着（"都过了一遍"那张）就别在这里刷 —— reloadDay 会走到
         fillOnDay，那边见 fillMode 不是 "card" 就把面板收掉，等于这张
         答案一闪就没。那张面板自己收尾时会刷（见 fillDone）。 */
    if (!MINI && day === state.date && fillMode !== "done") reloadDay();
  } catch (e) {
    say("");
    showToast(e && e.name === "AbortError"
      ? "日记重写超时了，回头点日记卡上的「写日记」再来一次"
      : `日记没重写成功：${e.message}`, "", null, true);
  }
}

/** ③ 都过了一遍 */
function fillDone(d) {
  const bar = fillPanel();
  if (!bar) return;
  fillMode = "done";
  const past = fillDay && fillDay !== todayKey();
  fillHead(bar, "补全空余时间", "");

  const bits = [];
  if (fillFilled) bits.push(`补了 ${fillFilled} 段`);
  if (fillSkipped) bits.push(`跳过 ${fillSkipped} 段`);
  const which = past ? `${cnDay(fillDay)} 的` : "今天的";
  bar.appendChild(el("p", "fill-t",
    bits.length ? `${which}空档都过了一遍：${bits.join("，")}。` : `${which}空档都过了一遍。`));
  bar.appendChild(el("p", "fill-sub",
    d && d.gaps && d.gaps.length ? "" : "记录已经连成一整天了"));

  /* 真补进去了才重写：全跳过的那一天记录没变，日记也没什么可改的 */
  const redo = (fillFilled && !fillRedo) ? (fillDay || state.date) : "";

  const row = el("div", "fill-btns");
  const ok = el("button", "fill-primary", "好");
  ok.type = "button";
  ok.addEventListener("click", fillClose);
  row.appendChild(ok);
  bar.appendChild(row);
  if (redo) {
    fillHintEl = el("p", "fill-hint", "正在按补的内容重写日记…");
    bar.appendChild(fillHintEl);
  }
  fillDoneAt = Date.now();       // 这张卡什么时候画出来的（见上面的 fillSettle）
  ok.focus({ preventScroll: true });
  /* 这张卡也只有几行字，顺手说一声"只要这么高"（同上，见 miniFit）。
     ★ 放在 hint 之后：那句话要不要出现会差二十来像素。 */
  if (MINI) miniTitle();

  if (redo) {
    /* 走模型时这一篇要十几秒，但等不等于干等：面板上多一行说明。
       主界面这里本来就有别的东西可看，等写完再收；小窗占着屏幕一角，
       别赖着不走 —— 3 秒就收，请求已经发出去了，服务端照样写完。
       ★ 至少留 1.8 秒：本机拼一篇只要几十毫秒，写完了立刻收等于这张
         "补了 3 段"的答案一闪就没（2026-11-06 实测踩到）。
       ★ 两个定时器都判 fillMode：他已经点「好」走了就别再调一次。 */
    const t0 = Date.now();
    fillRedoDiary(redo).finally(() => {
      const left = Math.max(0, 1800 - (Date.now() - t0));
      setTimeout(() => {
        if (fillMode !== "done") return;
        /* ★ 先收面板、再刷日记：顺序反了的话 reloadDay 会走进 fillOnDay，
           把这张"都过了一遍"直接收掉 —— 本机拼一篇只要几十毫秒，
           写完立刻刷等于面板一闪就没（2026-11-06 实测踩到）。 */
        fillClose();
        if (!MINI && redo === state.date) reloadDay();
      }, left);
    });
    setTimeout(() => { if (fillMode === "done") fillClose(); }, MINI ? 3000 : 8000);
    return;
  }

  // 说完就走：这块是给人"看见结果"的，不是要他再点一次
  setTimeout(() => { if (fillMode === "done") fillClose(); }, 4500);
}

/** 翻页 / 刷新之后：该收的收，该提醒的提醒 */
function fillOnDay() {
  /* 小窗里没有"翻页"这回事：它从头到尾只补那一天，别让它被收掉。 */
  if (MINI) return;
  /* 面板正为"另一天"开着（在补昨天）：别动它。它不是"今天到点的那句提醒"，
     是个还挂着的待办 —— 收起它的时机是他自己关掉、或者补完，
     不是每次 reloadDay。 */
  if (fillMode && fillDay && fillDay !== state.date) return;
  // 正在写某一段（且还是这一天）：别动它 —— reloadDay 会走到这里
  if (fillMode === "card" && fillDay === state.date) return;
  fillClose();
  if (state.date !== todayKey()) return;       // 提醒只给"今天"
  fillPoll();
}

/** 昨天 23:30 没弹？开机后补上。
 *
 *  用户 2026-11-04：「其实还有个问题，我希望是今天如果没有弹窗，第二天电脑开机的
 *  时候会把昨天晚上 11:30 的弹窗弹出来让用户填一下昨天的」。
 *
 *  什么时候算"没弹"：**不看弹没弹** —— 服务端不知道，弹是浏览器里发生的事
 *  （关着电脑、页面没开、窗口在后台，都是"没弹"）。只看昨天**还欠不欠**：
 *  还有没处理的空档、那一天"补没补"的变量还是 0、昨天有记录。前两件事记在
 *  `data/fill/<日期>.json` 里（`done` 字段，见 ui/fill.py 的 status()["missed"]）。
 *  ★ 2026-11-06 改的：「今天不用了」不再算结清 —— 它只压当晚那一次，
 *    没补就是 0，第二天开机照样提醒（11-05 就是被它吞掉的那次）。
 *
 *  ★ 只在看"今天"的时候问。翻到别的日子不该冒出来 —— 那是回看，不是补作业。
 *  ★ 一天只问一次（fillCaughtUp）：翻页来回都会走 loadDay，不记一下的话
 *    每翻一页就冒一次，他会以为坏了。
 */
async function fillCatchUp() {
  /* 小窗是**被叫来的**，它已经知道要补哪天 —— 再"先问一句昨天还欠不欠"
     会先把提醒面板画出来、再被卡片顶掉，肉眼能看见闪一下。 */
  if (MINI) return;
  if (fillMode || fillBusy) return;
  if (state.date !== todayKey()) return;
  const prev = shiftDay(state.date, -1);
  if (fillCaughtUp === prev) return;
  fillCaughtUp = prev;
  let d;
  try { d = await api(`/api/fill?date=${prev}`); } catch (e) { return; }
  if (!d || !d.missed) return;
  if (fillMode || fillBusy) return;   // 等它回来的这会儿，今天的提醒可能已经弹了
  fillRemind(d, prev);
}

/** 他点了右下角那条通知：**直接**补那一天，别再让他自己找一遍入口。
 *
 *  用户 2026-11-06：「点右下角打开页面补全之后并没有给我前一天时间段让我补，
 *  而是给我打开页面了」。通知上写着「点这里打开补一下」，点开却只是个首页 ——
 *  这条通知就只干了一半的活。他点的是"补"，落地就该是那一段空档。
 *
 *  两条路都得接上（谁也没法保证那一刻窗口开没开）：
 *    · 新开窗口 —— 托盘在网址上带 ?fill=2026-11-05（见 tray.open_ui）
 *    · 窗口已开着 —— 托盘递一句 POST /api/fill/pending，页面拿到焦点时来问
 */
/** 「这一天没有要补的了」。
 *
 *  ★ 小窗必须给一句交代：它是被"要补"叫来的、占着屏幕右下角一块地方，
 *    打开却是一片空白，看着就是坏了。主界面那条路不用这个 —— 那里空着就
 *    等于"什么都没发生"，页面上本来就有别的东西。
 */
function fillNothing() {
  const bar = fillPanel();
  if (!bar) return;
  fillMode = "done";
  fillDoneAt = Date.now();       // 同上：回到前台时它也该自己走（见 fillSettle）
  fillHead(bar, "补全空余时间", "");
  bar.appendChild(el("p", "fill-t", "这一天已经没有空档要补了。"));
  const row = el("div", "fill-btns");
  const ok = el("button", "fill-primary", "好");
  ok.type = "button";
  ok.addEventListener("click", fillClose);
  row.appendChild(ok);
  bar.appendChild(row);
  /* 告诉托盘"这张卡只要这么高"（2026-11-07 凌晨）。
     ★ 必须在这时候说、而且在画完之后说：托盘是照窗口标题里的数字收矮的，
       早一步说就成了上一张卡的数。
     ★ 只有小窗才改标题：主界面那条路的标题是软件名。 */
  if (MINI) miniTitle();
  setTimeout(() => { if (fillMode === "done") fillClose(); }, 3000);
}

async function fillStartOn(date) {
  if (!date) {
    if (MINI) fillNothing();
    return;
  }
  if (onSettingsPage()) showPage("day");   // 「补全日记」那一块在设置页上是收着的
  fillDay = date;
  let d;
  try { d = await api(`/api/fill?date=${date}`); } catch (e) {
    if (MINI) fillNothing();
    return;
  }
  // 已经补完 / 那天本来就没空档：别硬开一张空面板，回到正常页面就行
  if (!d || !d.gaps || !d.gaps.length) {
    if (MINI) fillNothing();      // 小窗不能白着，它是被"要补"叫来的
    return;
  }
  /* ★ 不改 state.date：他可能正在回看某一天，为了补一段把整张表翻走
     比"补完还停在原来的日子"更烦人。面板自己认 fillDay（见上面那一大段）。 */
  fillFilled = 0;
  fillSkipped = 0;
  fillRedo = false;
  fillCard(d, d.gaps[0]);
}

/** 「刚才那条通知是要补哪天？」—— 服务端手里那句十几分钟内有效的话。
 *  没有就什么都不做（正常翻页、正常打开的页面不该被它打扰）。 */
async function fillPending() {
  if (fillBusy) return;
  if (fillMode === "card") return;         // 已经在补了，别从头打断他
  let p;
  try { p = await api("/api/fill/pending"); } catch (e) { return; }
  if (!p || !p.date) return;
  if (p.at === fillPendingAt) return;      // 这一条已经处理过
  fillPendingAt = p.at;
  await fillStartOn(p.date);
}

/** 每分钟看一眼：到点了没有。只在面板没开、人也没在打字的时候弹。 */
async function fillPoll() {
  if (MINI) return;            // 小窗里只补那一天，不认"到点了"这套
  /* ★ 第三道网（2026-11-08）：每分钟这一趟顺手看一眼那张完成卡走没走。
     前两道是"切回前台"（focus / visibilitychange），可他要是一直把窗口摆在
     副屏上没碰过，只有这一道能扫到。 */
  if (fillMode === "done") fillSettle();
  if (fillBusy || fillMode) return;
  if (state.date !== todayKey()) return;
  // 在设置页上：把它留给"补全提醒"那张卡，别压在设置项上（下一分钟再看）
  if (onSettingsPage()) return;
  const a = document.activeElement;
  if (addForm || editingRow) return;
  if (a && (a.tagName === "INPUT" || a.tagName === "TEXTAREA" || a.isContentEditable)) return;
  let d;
  try { d = await fillFetch(); } catch (e) { return; }
  // ★ 这一等可能等了一两百毫秒 —— 期间他可能已经点了「开始补全」。
  //   回来再看一眼，别把刚打开的卡片换回提醒（同一个坑，两个入口都要拦）。
  if (fillMode || fillBusy) return;
  /* ★ 只有窗口真在前台才在页面里弹（2026-11-05 深夜）。
     用户原话：「我在电脑上干别的事情的时候，在整个电脑屏幕上的右下角有弹窗，
     不是这个界面的右下角弹窗」。
     也就是说他要的是**系统级**的提醒，不是"把界面切过去、在角落里画一块"。
     所以：窗口在前台（他正看着这张表）→ 页面里弹，看得见也点得到；
     窗口在后台/最小化/他在玩游戏 → 这里不弹，交给托盘的右下角通知。
     两边各管一段，不会重复吵他。 */
  if (d && d.due && document.hasFocus()) fillRemind(d);
}

/* ============================================================
   英文名改中文（2026-12-12，用户第六十八轮）

   用户原话：
     「一天中有英文进程会直接把英文列上去，导致过几天看不懂当时在干啥，
       我建议出现新的英文后在每天的总结后也出现一个类似每天补时间的弹窗，
       能把当天的用英文记录改成中文，改一次后以后都不需要再问了，
       如果当时选择不改以后也不用再问」

   ★ 三个"不"：
     · 不新建一套界面 —— 位置、外壳、按钮全是补全面板那一套（.fillbar）。
       他在右下角已经认识一件事了，第二件长得一样才不用重新学。
     · 不攒一堆问题一次问 —— **一次只问一个程序**，和补空档"一次只端一段"
       同一条规矩。十个英文名堆成一张表，他看一眼就关了。
     · 不猜名字 —— 输入框里先放英文原样、并全选：想改就直接打；
       不想改就点「以后不问」。翻译这件事交给 AI 只能换来"同一个程序
       今天叫这个明天叫那个"（见 naming/resolver.py 顶上那段）。

   ★ "改一次以后都不用问"是自动成立的：名字写进 names/overrides.json，
     按 exe 查；采集和读数据两边都查这张表，所以改完**这一天和以前的记录
     一起变**（见 ui/server.py 的 renamed）。下次它就不再是"英文名"，不会来问。
   ★ "不改"要单独记（names/skip.json），否则它还是英文，每天都会被问一遍。
   ============================================================ */

let nameDay = "";          // 这一轮问的是哪一天
let nameList = [];         // 还没答的那几个（一次问第一个）
let nameState = null;      // 服务端最近一次的整份状态
let nameEsc = null;        // 这一个面板的 Esc 监听
let nameBusy = false;      // 正在存：两下点成不了一件事
let nameAsked = "";        // 本次打开页面已经自动问过哪一天
let nameTriedAt = 0;       // 上次探过的时间（focus 会来回触发，别每次都读一整天）

function nameHost() { return $("nameWrap"); }

/** 顶栏那颗「英文名 N」：只有真有几个要改的时候才出现。
 *  ★ 为什么要它：自动弹一天只有一次，他当时点了叉，这一天就再也见不到了；
 *    而这颗按钮让他想改的时候随时能回来改（比如正看着某一天的表格）。 */
function nameBadge(st, date) {
  const b = $("nameBtn");
  if (!b) return;
  const mine = st && (!date || st.date === date);
  const n = mine && st.items ? st.items.length : 0;
  b.hidden = !n;
  if (n) {
    b.textContent = `英文名 ${n}`;
    b.title = `${cnDay(st.date)}还有 ${n} 个程序名是英文，点一下改成中文`;
  }
}

async function nameProbe(date) {
  try { return await api(`/api/names?date=${date}`); } catch (e) { return null; }
}

function nameClose() {
  const host = nameHost();
  if (host) { host.innerHTML = ""; host.hidden = true; host.style.bottom = ""; }
  if (nameEsc) { nameEsc.abort(); nameEsc = null; }
  nameDay = "";
  nameList = [];
}

/** 造外壳。和 fillPanel 一样：照片、圆角、阴影都由 .fillbar 管。 */
function namePanel() {
  const host = nameHost();
  if (!host) return null;
  host.innerHTML = "";
  host.hidden = false;
  /* 补全面板还在场（他刚从"补一下"回来）：这一张抬到它上面去。
     ★ 两块都是 fixed 右下角，不抬就是直接盖住 —— 而他可能正补到一半。 */
  const fw = $("fillWrap");
  const lift = (fw && !fw.hidden) ? Math.round(fw.getBoundingClientRect().height) + 10 : 0;
  host.style.bottom = lift ? `calc(var(--sp-4) + ${lift}px)` : "";
  if (nameEsc) nameEsc.abort();
  nameEsc = new AbortController();
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape" || e.isComposing || e.keyCode === 229) return;
    e.preventDefault();
    nameClose();
  }, { signal: nameEsc.signal });

  const bar = el("div", "fillbar");
  bar.setAttribute("role", "dialog");
  bar.setAttribute("aria-label", "把英文名改成中文");
  host.appendChild(bar);
  /* 照片借用"补全"那一格：同一天只有一张卡在场上，不会打架。
     别的主题里这条路自己关掉，退回普通卡片色（见 styles.css 的 .fillbar）。 */
  if (window.Scenery && Scenery.paintCard) Scenery.paintCard(bar, "fill");
  return bar;
}

function nameHead(bar) {
  const head = el("div", "fill-head");
  head.appendChild(el("span", "fill-k", "英文名改中文"));
  const d = nameDay || state.date;
  const w = el("span", "fill-when", whenLabel(d));
  w.title = cnDay(d);
  head.appendChild(w);
  const n = nameList.length;
  head.appendChild(el("span", "fill-n", n > 1 ? `还剩 ${n} 个` : (n === 1 ? "最后一个" : "")));
  const x = el("button", "fill-x", "×");
  x.type = "button";
  x.title = "收起（今天的总结后还会再提一次）";
  x.setAttribute("aria-label", "收起");
  x.addEventListener("click", nameClose);
  head.appendChild(x);
  bar.appendChild(head);
}

/** 把服务端回来的那份状态接过来，问下一个；没有下一个就说一声收工 */
function nameApply(st) {
  if (!st) return nameClose();
  nameState = st;
  nameList = (st.items || []).slice();
  nameBadge(st, state.date);
  if (!nameList.length) return nameDone();
  nameAsk();
}

function nameShow(st) {
  if (!st || !st.items || !st.items.length) return;
  if (onSettingsPage()) showPage("day");   // 面板说的是记录，别压在设置项上
  nameDay = st.date;
  nameApply(st);
  /* 记一笔"今天弹过了"：他关掉页面再打开时不该再自动冒出来。
     ★ 只影响"自动弹" —— 顶栏那颗按钮照样能点开（那才是他想要的时候）。 */
  put("/api/names", { date: nameDay, op: "asked" }).catch(() => {});
}

/** 一次问一个：这张卡就是表格上那一行的样子（几点到几点、多久、窗口标题） */
function nameAsk() {
  const it = nameList[0];
  if (!it) return nameDone();
  const bar = namePanel();
  if (!bar) return;
  nameHead(bar);

  bar.appendChild(el("p", "fill-t", "这个程序的名字还是英文，改成什么？"));
  bar.appendChild(el("p", "name-cur", it.name));

  const meta = [];
  if (it.start) meta.push(it.end ? `${it.start}–${it.end}${it.next ? " +1" : ""}` : it.start);
  if (it.sec) meta.push(fmtSpan(it.sec));
  if (it.n > 1) meta.push(`${it.n} 段`);
  if (it.exe) meta.push(it.exe);
  bar.appendChild(el("p", "fill-sub", meta.join(" · ")));
  if (it.sample) {
    bar.appendChild(el("p", "fill-hint", `那会儿窗口上写着「${it.sample}」`));
  }

  const inp = document.createElement("input");
  inp.className = "name-in";
  inp.type = "text";
  inp.maxLength = 24;
  /* ★ 先放英文原样并**全选**：想改就直接打（一键覆盖），想微调就点一下再改。
     留空让他从零写看起来更"干净"，可他还得先看清上面那串字母怎么拼。 */
  inp.value = it.name;
  inp.placeholder = "写成中文，比如「玩某某游戏」";
  inp.spellcheck = false;
  inp.autocomplete = "off";
  inp.setAttribute("aria-label", "这个名字改成什么");
  bar.appendChild(inp);

  const row = el("div", "fill-btns");
  const save = el("button", "fill-primary", "存下");
  save.type = "button";
  const no = el("button", "fill-ghost", "以后不问");
  no.type = "button";
  no.title = "这个程序以后不再问了（它就叫这个英文名）";
  row.appendChild(save);
  row.appendChild(no);
  bar.appendChild(row);
  bar.appendChild(el("p", "fill-hint",
    "存完这一天和以前的记录一起改过来；回车存下，Esc 收起"));

  const act = () => nameSave(it, inp);
  save.addEventListener("click", act);
  no.addEventListener("click", () => nameIgnore(it));
  inp.addEventListener("input", () => inp.classList.remove("is-bad"));
  inp.addEventListener("keydown", e => {
    if (e.isComposing || e.keyCode === 229) return;   // 拼音还悬在候选框里
    if (e.key === "Enter") { e.preventDefault(); act(); }
  });

  inp.focus({ preventScroll: true });
  inp.select && inp.select();
}

async function nameSave(it, inp) {
  if (nameBusy) return;
  const v = (inp.value || "").trim();
  /* 前端先拦一道：全是英文的"改名"没有意义（明天照样看不懂），
     而服务端也会拦 —— 两边都拦，是因为界面能绕过。 */
  if (!/[\u4e00-\u9fa5]/.test(v)) {
    inp.classList.add("is-bad");
    showToast("名字里要有汉字；不想改就点「以后不问」", "", null, true);
    inp.focus({ preventScroll: true });
    inp.select && inp.select();
    return;
  }
  nameBusy = true;
  try {
    const r = await put("/api/names",
      { date: nameDay, op: "save", key: it.key, name: v });
    showToast(`以后就叫「${v.trim()}」了`, "", null, false);
    nameApply(r.names);
    await reloadDay();          // 表格里那一行立刻换成新名字，不用他按 F5
  } catch (e) {
    showToast(e.message, "", null, true);
  } finally {
    nameBusy = false;
  }
}

async function nameIgnore(it) {
  if (nameBusy) return;
  nameBusy = true;
  try {
    const r = await put("/api/names", { date: nameDay, op: "ignore", key: it.key });
    nameApply(r.names);
  } catch (e) {
    showToast(e.message, "", null, true);
  } finally {
    nameBusy = false;
  }
}

/** 这一天一个不剩了：给一句交代再自己走（和 fillNothing 同一个收尾） */
function nameDone() {
  const bar = namePanel();
  if (!bar) return;
  nameHead(bar);
  bar.appendChild(el("p", "fill-t", "这一天没有英文名要改了。"));
  const row = el("div", "fill-btns");
  const ok = el("button", "fill-primary", "好");
  ok.type = "button";
  ok.addEventListener("click", nameClose);
  row.appendChild(ok);
  bar.appendChild(row);
  setTimeout(() => { if (!nameList.length) nameClose(); }, 2600);
}

/** 每天总结之后自动问一次（用户要的"类似每天补时间的弹窗"）。
 *
 *  ★ 问的是**刚过完的那一天**，不是今天：他要的是"总结之后"再看一遍整天。
 *    判据交给服务端（`done` = 那一天过完了没有，见第七十七层）。
 *  ★ 只在他停在"今天"这一页时问。他正翻上个月的表时弹一张"昨天还有英文名"
 *    是很打扰的；顶栏那颗按钮照样在。
 */
async function nameCatchUp() {
  if (MINI) return;
  if (nameDay) return;                       // 已经在问了
  if (state.date !== todayKey()) return;
  if (onSettingsPage()) return;
  const prev = shiftDay(todayKey(), -1);
  if (nameAsked === prev) return;
  if (Date.now() - nameTriedAt < 120000) return;   // focus 会来回触发，两分钟内不重复问
  nameTriedAt = Date.now();
  const st = await nameProbe(prev);
  if (!st || !st.items || !st.items.length) return;
  if (!st.done || st.asked) return;          // 没过完 / 今天已经弹过
  nameAsked = prev;
  nameShow(st);
}

let namePendingAt = 0;

/** 「刚才那条英文提醒是要改哪天？」——服务端手里那句几分钟有效的话。
 *  窗口本来开着时网址进不去（只把旧窗口提到前面），托盘点通知就递这句话，
 *  页面在 focus / 每分钟轮询时来取；取到就翻到那天、亮出英文名卡。
 *  没有就什么都不做（正常翻页、正常打开页面不该被它打扰）。 */
async function namePending() {
  if (MINI || nameDay) return;              // 小窗不管这个；已经在问了也别打断
  let p;
  try { p = await api("/api/names/pending"); } catch (e) { return; }
  if (!p || !p.date) return;
  if (p.at === namePendingAt) return;       // 这一条已经处理过
  namePendingAt = p.at;
  if (onSettingsPage()) showPage("day");
  if (state.date !== p.date) {
    state.date = p.date;
    await loadDay();
  }
  const st = await nameProbe(p.date);
  if (st && st.items && st.items.length) nameShow(st);
}


/* ---------------- 按住一张卡片拖到另一张上：合并成一条 ----------------

   用户（2026-11-02）：「鼠标在一个标签上按住，然后拖到下一个标签，这两个标签会相互合并，
   用这两个中最早的开始时间和最晚的结束标签，内容区也一并合并，这个不仅是从上向下
   划可以合并，从下向上一个标签划也可以合并」。

   抄的是谁：
     · **elmar**（Webastronaut/elmar，README 第一行写着 "merge entries via drag 'n' drop"）：
       jQuery UI 的 droppable，tolerance:'intersect'（真要叠上去才算，擦边不算）、
       hoverClass 高亮目标、revert:'invalid'（没落到合法目标就弹回去），
       并且 accepts ':not(.tracking)' —— **正在计时的那条不给拖**。
       ★ 但它把时长**相加**（worktime = dropped + dragged）。这里不抄这条：
         用户要的是"最早的开始 + 最晚的结束"，合并后就是一段，中间空档归它。
     · **dnd-manager** 的文档把这类交互的坑列全了：拖动阈值、点击阈值（拖完别当成点击）、
       贴边自动滚动、Escape 取消、用标记区分"拖动中 / 悬停中"。下面照着这几条做。

   为什么不用现成的库：SortableJS / dragula / snapdrag 解决的都是"排序"（把元素插到某个
   位置、给个占位），这里要的是"叠上去并成一条"—— 没有位置要算、没有动画要接。
   为几十行的事引一个库不划算。

   ★ 用 Pointer Events，不用 HTML5 的 draggable：那套在触摸屏上根本不触发，
     拖影还是浏览器画的，样式改不了。
   ============================================================ */

const DRAG_GAP = 6;             // 移动超过这么多像素才算"在拖"，否则还当点击
let drag = null;                // { src, id, x0, y0, x, y, on, timer }
let dragTarget = null;
const dragHint = el("span", "drop-hint", "松手，并进这一条");

function dragInstall() {
  document.addEventListener("pointerdown", dragDown);
}

function dragDown(e) {
  if (e.button !== 0) return;                     // 只认左键
  if (editingRow || addForm) return;              // 正在改字，先让他改完
  const ent = e.target.closest && e.target.closest(".entry");
  if (!ent || !ent.dataset.key) return;
  // 叉、时间输入框、任何按钮：按下就是按下，不是要拖
  if (e.target.closest(".entry-del, input, button, .is-time-editing")) return;
  if (ent.classList.contains("is-editing")) return;
  /* 「进行中」那条不给拖：它是"现在"，一拖就把正在记的这段冻进过去的记录里
     （elmar 的 accepts ':not(.tracking)' 也是这个意思）。
     但它可以当**落点** —— 把别的段并进"现在"是说得通的。 */
  if (ent.classList.contains("ongoing")) return;

  drag = { src: ent, id: e.pointerId, x0: e.clientX, y0: e.clientY,
           x: e.clientX, y: e.clientY, on: false, timer: 0 };
  document.addEventListener("pointermove", dragMove, { passive: false });
  document.addEventListener("pointerup", dragUp);
  document.addEventListener("pointercancel", dragUp);
  document.addEventListener("keydown", dragKey);
  // 触摸屏上没有"悬停"，6px 阈值会和翻页打架 —— 长按一下才算真要拖
  if (e.pointerType === "touch") {
    drag.timer = setTimeout(() => { if (drag && !drag.on) dragBegin(); }, 280);
  }
}

function dragMove(e) {
  if (!drag || e.pointerId !== drag.id) return;
  drag.x = e.clientX;
  drag.y = e.clientY;
  if (!drag.on) {
    const d = Math.hypot(e.clientX - drag.x0, e.clientY - drag.y0);
    if (e.pointerType === "touch") {
      if (d > 10) dragStop();          // 手指是在翻页，不是在拖
      return;
    }
    if (d < DRAG_GAP) return;          // 还没到阈值：这一下多半是点击
    dragBegin();
  }
  e.preventDefault();                  // 拖的时候别顺手选中一片文字
  dragAim(e.clientX, e.clientY);
}

function dragBegin() {
  if (!drag || drag.on) return;
  drag.on = true;
  clearTimeout(drag.timer);
  drag.src.classList.add("is-dragging");
  document.body.classList.add("is-dragging");
  // 抓住指针：手滑出卡片、滑出窗口，pointermove 还是这条卡片的
  try { drag.src.setPointerCapture(drag.id); } catch (err) { /* 不支持就算了 */ }
  dragScrollLoop();
}

/** 贴边自动滚动。列表能有二三十条，要把最上面那条拖到最下面，
 *  不自动滚就得先松手、滚、再拖一次 —— dnd-manager 的文档把这条列在第一位。 */
function dragScrollLoop() {
  if (!drag || !drag.on) return;
  const page = $("page-day");
  if (page) {
    const box = page.getBoundingClientRect();
    const m = 90;                       // 离边缘这么近就开始滚
    let dy = 0;
    if (drag.y < box.top + m) dy = -(box.top + m - drag.y) / 5;
    else if (drag.y > box.bottom - m) dy = (drag.y - (box.bottom - m)) / 5;
    if (dy) {
      page.scrollTop += Math.max(-24, Math.min(24, dy));
      dragAim(drag.x, drag.y);          // 滚完指针底下换了张卡，重新认一次
    }
  }
  requestAnimationFrame(dragScrollLoop);
}

/** 指针下面是哪一张（跳过正在拖的这张）。用 elementsFromPoint 而不是
 *  elementFromPoint：被拖的那张就在指针底下，单数版本永远先摸到它自己。 */
function dragAim(x, y) {
  let card = null;
  const list = document.elementsFromPoint ? document.elementsFromPoint(x, y) : [];
  for (const el of list) {
    const c = el.closest && el.closest(".entry");
    if (c && c !== drag.src && c.dataset.key) { card = c; break; }
  }
  if (card === dragTarget) return;
  if (dragTarget) dragTarget.classList.remove("is-drop");
  dragTarget = card;
  if (dragTarget) {
    dragTarget.classList.add("is-drop");
    dragTarget.appendChild(dragHint);   // 同一个提示条来回搬，不重复造
  } else if (dragHint.parentNode) {
    dragHint.parentNode.removeChild(dragHint);
  }
}

function dragKey(e) {
  if (e.key === "Escape") { e.preventDefault(); dragStop(); }
}

function dragUp(e) {
  if (!drag || e.pointerId !== drag.id) return;
  const wasOn = drag.on, src = drag.src, dst = dragTarget;
  dragStop();
  if (!wasOn) return;                   // 只是点了一下，别动它
  /* 拖完紧跟着会来一次 click，卡片上那个"点开改内容"会被它触发 ——
     在捕获阶段吃掉这一次，只吃一次（带超时，防止下一次点击被误吞）。 */
  const kill = ev => { ev.stopPropagation(); ev.preventDefault(); };
  document.addEventListener("click", kill, true);
  setTimeout(() => document.removeEventListener("click", kill, true), 400);
  if (dst) mergeRows(src, dst);
}

function dragStop() {
  if (!drag) return;
  clearTimeout(drag.timer);
  document.removeEventListener("pointermove", dragMove);
  document.removeEventListener("pointerup", dragUp);
  document.removeEventListener("pointercancel", dragUp);
  document.removeEventListener("keydown", dragKey);
  if (drag.src) {
    drag.src.classList.remove("is-dragging");
    try { drag.src.releasePointerCapture(drag.id); } catch (err) { /* 没抓过 */ }
  }
  document.body.classList.remove("is-dragging");
  if (dragTarget) dragTarget.classList.remove("is-drop");
  if (dragHint.parentNode) dragHint.parentNode.removeChild(dragHint);
  dragTarget = null;
  drag = null;
}

/** 两张卡片上现在各自显示的那句话，按先后顺序接起来。 */
function cardText(ent) {
  const w = ent.querySelector(".what");
  return (w ? w.textContent : "").trim();
}
function joinText(a, b) {
  // 谁在前看 DOM 顺序 —— 列表本来就是按开始时间排的，等于"先发生的那句在前"
  const first = (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING) ? a : b;
  const second = first === a ? b : a;
  return joinTwo(cardText(first), cardText(second));
}

/** 把一句话切成 [前面那个标点, 这一小句] 的数组，第一小句的标点记成 ""。
 *  ★ 切分只为比对，拼回去要用原标点 —— 一律换成「；」的话，
 *    「在视频网站看视频，顺手开着WorkBuddy」会变成两句并列的话，
 *    而那是「同一段时间的两半」（主活动 + 顺带在干什么），逗号才对。 */
function segsOf(text) {
  const raw = String(text || "").trim();
  if (!raw) return [];
  const parts = raw.split(/([；;，,、])/);       // 交替：文本, 标点, 文本, 标点 …
  const out = [];
  for (let i = 0; i < parts.length; i += 2) {
    const seg = parts[i].trim();
    if (!seg) continue;                          // 「A，，B」中间那个空段
    out.push([i === 0 ? "" : (parts[i - 1] || "；"), seg]);
  }
  return out;
}

/** 把一小句并进已有的 [标点, 小句] 列表，重复的不要。★ 同服务端 _absorb()。
 *    · 和前面某句一模一样     → 不要
 *    · 被前面某句包含         → 不要（前面那句信息更全）
 *    · 包含前面某句           → 顶掉它（换成信息更全的这句）
 *    · 都不是                 → 接上去，用它自己带来的标点
 *  三条判据都不设长度门槛：短的那句天然被长的吸收。 */
function absorbSeg(segs, sep, seg) {
  for (let i = 0; i < segs.length; i++) {
    const p = segs[i][1];
    if (seg === p) return;
    if (p.indexOf(seg) >= 0) return;
    if (seg.indexOf(p) >= 0) { segs[i] = [segs[i][0], seg]; return; }
  }
  segs.push([sep || "；", seg]);
}

/** 两句话接起来，**重复的小句只留一次**。★ 必须和服务端 _join_two() 一模一样。
 *
 *  2026-11-04 用户截图：6 条并成一条之后成了
 *    「边看视频边用WorkBuddy；用WorkBuddy，顺带在Edge上看时间日记；
 *      在视频网站看桌面端直播间，顺手开着WorkBuddy；…，顺手开着WorkBuddy」
 *  「用WorkBuddy」「顺手开着WorkBuddy」几乎每一句尾巴上都复读一遍。
 *
 *  ★ 老版本只比**整句**（相等 / 互相包含），可这几条都是「整句不相等、
 *    里面某半句重复」，所以一条都拦不住 —— 越是同一件事拖成好几条，
 *    越必然踩这个坑。现在落到小句上比。
 *
 *  整句的包含关系仍然先判一次：反方向时按小句比会多留一句出来。 */
function joinTwo(one, two) {
  one = (one || "").trim();
  two = (two || "").trim();
  if (!one) return two;
  if (!two || one === two) return one;
  if (one.indexOf(two) >= 0) return one;
  if (two.indexOf(one) >= 0) return two;

  const segs = segsOf(one);
  for (const [sep, seg] of segsOf(two)) absorbSeg(segs, sep, seg);
  let out = "";
  segs.forEach((s, i) => { out = i === 0 ? s[1] : out + (s[0] || "；") + s[1]; });
  return out;
}

async function mergeRows(src, dst) {
  const a = src.dataset.key, b = dst.dataset.key;
  if (!a || !b || a === b) return;
  const text = joinText(src, dst);
  try {
    await put("/api/edits", { date: state.date, key: a, op: "merge", other: b, text });
  } catch (e) {
    showToast(e.message, "", null, true);
    return;
  }
  await reloadDay();
  focusRow(b);                           // 合并后留下的那条：滚过去、亮一圈
  const short = text.length > 16 ? text.slice(0, 15) + "…" : text;
  showToast(`已合成一条「${short}」`, "撤销", async () => {
    try {
      await put("/api/edits", { date: state.date, key: a, op: "unmerge" });
    } catch (e) {
      showToast(e.message, "", null, true);
      return;
    }
    await reloadDay();
  });
}

/** 刚补的那条滚进视线，亮一下。不然它按时间排到了上面几屏，
 *  用户只看到提示条，会以为"没加进去"。 */
function focusRow(key) {
  const box = $("rows");
  if (!box || !key) return;
  const ent = box.querySelector(`.entry[data-key="${key}"]`);
  if (!ent) return;
  ent.classList.add("is-new");
  if (ent.scrollIntoView) ent.scrollIntoView({ block: "center", behavior: "smooth" });
  setTimeout(() => ent.classList.remove("is-new"), 1800);
}

async function loadDay() {
  // 换天之前先把正在改的那一行存掉：改到一半点日历翻页，
  // 那半句话不该跟着旧页面一起蒸发
  if (flushEdit) { const f = flushEdit; flushEdit = null; f(); }
  paintDate();
  const data = await api(`/api/day?date=${state.date}`);
  /* ★ 2026-11-02 深夜：`data.summary`（那句手写的总结）这里不再往 state 里存了 ——
     页面上改它的那个框已经删掉（见 docs/DESIGN.md 第二十五层），前端没有任何地方读它。
     数据还在服务端（写日记时会把它放在最前面），只是界面不碰了。 */
  /* 补记时「开始」的预填用得上（见 addStartHint）：翻到以前那一天时没有
     "现在几点"可言，最合理的默认值就是**接着最后一条往下写**。 */
  let lastEnd = "";
  for (const r of data.rows) if (r.end) lastEnd = r.end;
  state.lastEnd = lastEnd;
  const box = $("rows");
  box.innerHTML = "";
  paintSummary(data);

  if (!data.rows.length) {
    const empty = el("div", "empty");
    const ic = el("span", "empty-ico");
    ic.dataset.icon = "clock";
    ic.dataset.iconSize = "28";
    empty.appendChild(ic);
    empty.appendChild(el("div", "empty-t", "这一天没有记录"));
    empty.appendChild(el("div", "empty-s", "窗口活满门槛才会写进表格；或者还在采集，过一会儿再看"));
    box.appendChild(empty);
    Icon.fill(empty);
  } else {
    /* 一条一段，骨架照 F:\实例.docx 那张结构图：
         ———————— 00:00 ————————      ← 开始时间：居中、最显眼、两侧长线
         内容区：这段时间在干什么        ← 内容主体，点这一行就能改
                        使用时长        ← 右下角第一行
                     12:23 结束         ← 右下角第二行
       2026-10-31 深夜起：每条还带**自己的一片天** —— 按这条的**开始时间**算
       （不是按"现在几点"，也不是全页一个），00:00 那条是星空、12:23 那条是
       正午的蓝天白云，见 static/sky.js。 */
    for (const r of data.rows) {
      const ent = el("div", "entry" + (r.ongoing ? " ongoing" : ""));
      if (r.key) ent.dataset.key = r.key;   // 补完一条要滚到它（见 focusRow）

      /* 悬停能看到原始素材：具体内容全称、时段行里各占多久。
         2026-10-31 用户：「鼠标放在上面不需要显示是啥进程」——
         原来最后还拼了 `WorkBuddy.exe · WorkBuddy`，那是给调试看的，
         对读日记的人没有信息量（".exe" 是什么他不需要知道）。
         现在只留"这段时间里看到了什么 / 各占多久"，不再出现程序文件名。 */
      const tips = [];
      if (r.details && r.details.length) tips.push(r.details.join(" · "));
      if (r.episode && r.parts) {
        tips.push(r.parts.map(a => `${a.app} ${fmtSpan(a.sec)}`).join(" · "));
      }
      ent.title = tips.filter(Boolean).join("　｜　");

      /* ① 先铺这片天。变量写在这一条自己身上（不是 :root），所以同页十一条
         各是各的天；CSS 里再把 --tod-* 指到 --k-*，卡内所有颜色自动跟随。 */
      const sky = Sky.at(hourOf(r.start));
      const kv = Sky.vars(sky);
      for (const k in kv) ent.style.setProperty(k, kv[k]);
      ent.dataset.sky = sky.name;          // night / dawn / day / dusk，按它切装饰
      ent.appendChild(skyDeco(sky));

      // ② 开始时间：左右各一条线，把它夹在正中间
      const head = el("div", "entry-head");
      head.appendChild(el("span", "entry-rule"));
      const tStart = el("span", "entry-t", r.start);
      head.appendChild(tStart);
      head.appendChild(el("span", "entry-rule"));
      ent.appendChild(head);

      /* ②.5 这一行真实落在哪几段（2026-11-15）。
         写在开始时间下面、正文上面：时间的事归在一起，读的时候先看"几点"，
         再看"是集中在用还是切来切去"，最后才是"干了啥"。 */
      const ruler = timeRuler(r);
      if (ruler) ent.appendChild(ruler);

      // ③ 内容主体：只有一句。没改过是自动生成的，改过就是他写的那句（见 paintWhat）
      const what = el("div", "what");
      paintWhat(what, r);
      ent.appendChild(what);

      /* ③④ 右下角两行：上面使用时长，下面结束时间。
         2026-10-31 深夜用户：「结束时间放到右下角，使用时长的下面」。
         顺序是**先时长后结束** —— 时长是这一页真正要回答的问题，位置更高；
         结束时间只是把这一段另一头封住，垫在下面一档。 */
      const meta = el("div", "entry-meta");
      meta.appendChild(el("span", "entry-dur", fmtSpan(r.sec)));
      if (r.ongoing) {
        meta.appendChild(el("span", "entry-live", "进行中"));
      } else if (r.end) {
        /* ★ 2026-11-01 夜：「00:04 结束」拆成两截 —— 时间一截、后面「结束」
           两个字一截。点时间改成输入框时只换前面那截，「结束」不动；
           整块换掉的话，光标一动后面两个字也跟着闪一下。 */
        const endBox = el("span", "entry-end");
        endBox.appendChild(el("span", "entry-end-t", r.end));
        /* ★ 2026-11-07：一天从 08:00 算起之后，22:00→00:40 是一条完整的记录，
           钟点看着像"倒着走"。标一句"次日结束"，一眼就知道它跨了午夜 ——
           别让人以为表算错了。 */
        endBox.appendChild(el("span", "entry-end-k", r.next ? " 次日结束" : " 结束"));
        meta.appendChild(endBox);
      }
      ent.appendChild(meta);

      /* ④.5 删掉这一条（右上角的叉）。鼠标上来才显示，见 styles.css 的 .entry-del。
         进行中的那条也能删：它照样有 key，删掉之后采集器再记几百毫秒内也不会
         变出一条新行（这一行的 key 由它最早那条记录决定）。 */
      if (r.key) {
        const kill = el("button", "entry-del");
        kill.type = "button";
        kill.dataset.icon = "x";
        kill.dataset.iconSize = "13";
        kill.title = "删掉这一条";
        kill.setAttribute("aria-label", "删掉这一条");
        kill.addEventListener("click", (e) => {
          e.stopPropagation();          // 别把这一下当成"点开内容区改字"
          dropEntry(r);
        });
        ent.appendChild(kill);
      }

      /* 时间可以就地改：点开始时间、点结束时间，改完时长自动跟着变。
         ★ 只有「有结束时间」的行才绑 —— 进行中的那条另一头还没封口，
           改开始时间没法校验先后。要改就等它结束（或者整条删掉）。 */
      if (r.key && r.end) {
        tStart.title = "点一下改开始时间";
        tStart.addEventListener("click", (e) => {
          e.stopPropagation();
          editTime(ent, r, "start");
        });
        const tEnd = meta.querySelector(".entry-end-t");
        tEnd.title = "点一下改结束时间";
        tEnd.addEventListener("click", (e) => {
          e.stopPropagation();
          editTime(ent, r, "end");
        });
      }

      // 整条都能点着改 —— 悬停时整条已经亮了，只让中间那块能点会显得很怪。
      // 没有 key 的条没法存，就不绑
      if (r.key) ent.addEventListener("click", (e) => editWhat(ent, r, e));
      box.appendChild(ent);
    }
    Icon.fill(box);        // 右上角那些叉
  }

  const wrap = $("alldayWrap");
  wrap.innerHTML = "";
  if (data.allday.length) {
    const strip = el("div", "allday");
    strip.appendChild(el("span", "k", "全天挂着"));
    // 同一个程序可能落成好几条（微信 09:02–10:05 和 11:30–11:33 隔着 85 分钟，
    // 不算「挨得近」，各自保留）。不归并的话「微信」两个字会连着出现两遍，
    // 看着像两个不同的东西。归到一个名字下，只写「最早开始 – 最晚结束」。
    const byName = new Map();
    for (const a of data.allday) {
      const k = a.app || a.exe;
      if (!byName.has(k)) byName.set(k, []);
      byName.get(k).push(a);
    }
    for (const [name, list] of byName) {
      list.sort((x, y) => x.start.localeCompare(y.start));
      const first = list[0], last = list[list.length - 1];
      const group = el("span", "v");
      group.appendChild(el("span", "allday-name", name));
      group.appendChild(el("span", "r", `${first.start} – ${last.end || "现在"}`));
      strip.appendChild(group);
    }
    wrap.appendChild(strip);
  }

  /* 2026-11-01 傍晚：这一天换了，整页远景也跟着换。
     ★ 只在这一个地方调 —— loadDay() 是所有翻页（前一天 / 后一天 / 今天 /
       日历 / 刷新）的唯一入口，挂在别处迟早漏掉一路。
     setDate 同一天不会重发请求；refresh 是因为内容高度变了，视差的行程跟着变。 */
  if (window.Scenery) { Scenery.setDate(state.date); Scenery.refresh(); }

  /* 2026-11-03 深夜：翻到别的日子就把它收掉；翻回今天、又到点了，就再问一次。
     ★ 放在这里而不是各个翻页按钮里：loadDay() 是所有翻页的唯一入口，
       挂在别处迟早漏掉一路（这一条和上面 Scenery.setDate 是同一个道理）。

     2026-11-04：先问一句"昨天还欠不欠"。**必须等它回来再走 fillOnDay()** ——
     fillOnDay 一进来就会 fillClose()，两个请求都在飞的话，昨天那块刚画出来
     就被今天这条路收掉了。fillCatchUp 只在"看今天 + 本次还没问过"时才发请求，
     翻页到别的日子是立刻 return 的，不会拖慢表格。 */
  await fillCatchUp();
  fillOnDay();

  /* 2026-12-12：换天也要把「英文名 N」那颗按钮更新一遍 ——
     这一页有英文名它就出现，没有就藏起来。追加在最末：它只影响顶栏一颗按钮，
     不该让表格等它（一次 GET，读那一天的账）。
     ★ 放在 loadDay 里而不是各个翻页按钮里，理由和上面两处一样：
       这里是所有翻页的唯一入口。 */
  nameBadgeProbe();
}

/** 探一下这一页有几个英文名，更新顶栏那颗按钮（不弹面板）。 */
async function nameBadgeProbe() {
  if (MINI) return;
  const st = await nameProbe(state.date);
  if (!st) return;
  nameBadge(st, state.date);
}

/* ---------------- 月历上的"有记录"小点 ---------------- */

async function monthHas(ym) {
  if (!state.hasCache[ym]) {
    const data = await api(`/api/month?ym=${ym}`);
    state.hasCache[ym] = new Set(data.has);
  }
  return state.hasCache[ym];
}

async function syncMarks() {
  const d = fromKey(state.date);
  const ym = `${d.getFullYear()}-${pad(d.getMonth() + 1)}`;
  const has = await monthHas(ym);
  CalendarPopup.setMarks([...has]);
}

/* ---------------- 设置 ---------------- */

/** 换配色：根节点上的 data-theme 一变，theme.css 整张表跟着换，日历也要同步 */
const THEMES = ["dark", "light", "photo"];
function applyTheme(theme) {
  /* ★ 2026-11-07：春庭那一档删了（用户：「有关春庭的代码啥的都要去掉，
     只留深色浅色和时光集，并且默认是时光集」）。老配置里可能还写着
     `"theme": "garden"` —— 不认它，直接落到默认的时光集，
     免得整页按一张不存在的配色表渲染（那样连底都没有，一片白）。 */
  if (!THEMES.includes(theme)) theme = "photo";
  document.documentElement.dataset.theme = theme;
  /* 日历只认 light / dark 两套（第三方组件自带的）。
     时光集是"深底"（照片上全是浅字），跟着深色走 ——
     页面本身仍然是 data-theme="photo"，照片由 CSS 按这个属性铺。 */
  CalendarPopup.setTheme(theme === "photo" ? "dark" : theme);
}

function applyName(name) {
  const n = name || "时间日记";
  /* Edge 应用模式的标题栏读的就是 <title>，改这里等于改窗口标题。
     ★ 小窗除外（2026-11-06 深夜）：它的标题要带着视口尺寸给托盘用，
       改成软件名托盘就找不到它、也算不出该裁多大。 */
  if (MINI) miniTitle();
  else document.title = n;
  /* ★ 2026-11-01 夜：栏里那块「▢ 时间日记」删掉了 —— 窗口标题已经写着，
     同一条屏幕上两遍太重复。所以这里**没有**可以同步的页面元素了。
     留着 if 判断不是为了兜底：以后谁再把名字放回页面（比如做成一枚小字印章），
     这里会自己接上，不必再想起"改了名界面没变"这回事。 */
  const b = $("brandName");
  if (b) b.textContent = n;
}

/** 设置页存好一项之后回调：该立刻变的地方在这里变，别让用户再刷一次 */
function onConfigApplied(key, value) {
  if (key === "theme") applyTheme(value);
  else if (key === "app_name") applyName(value);
  else if (key === "always_on_apps") { loadDay(); }   // 分组变了，表格要重排
}

/** 采集器刚按新规则重开过：记录从这一刻重新分段，整页数据得重取 */
function onRestarted() {
  state.hasCache = {};
  loadDay();
  syncMarks();
}

async function loadConfig() {
  const data = await api("/api/config");
  state.cfg = data.values || {};
  state.schema = data.schema || { groups: [], fields: [] };

  // ★ 一天从几点算起：拿到配置就更新（2026-11-07）。必须在下面 render 之前，
  //   因为设置页里改的也是这个值 —— 顺序反了会先按旧值画一遍。
  setDayStart(state.cfg.day_start);

  // 调试用：?theme=light 可临时覆盖配色，不写回配置
  const qTheme = new URLSearchParams(location.search).get("theme");
  applyTheme(qTheme || state.cfg.theme || "photo");
  applyName(state.cfg.app_name);

  SettingsPage.render(
    $("settingsBody"),
    {
      values: state.cfg,
      schema: state.schema,
      // 采集器手上正在用的值 + 哪几项还没生效，由服务端算好（见 server.pending_keys）
      effective: data.effective || {},
      pending: data.pending || [],
    },
    { onApply: onConfigApplied, onRestarted }
  );

  // 调试用：?page=settings / ?page=search 直接打开那一页（截图核对用，正常使用不受影响）
  const qPage = new URLSearchParams(location.search).get("page");
  if (qPage === "settings") showPage("settings");
  else if (qPage === "search") showPage("search");
}

/* ================= 搜索：一段时间，时间被什么吃掉了 =================

   用户 2026-11-08 的原话：「在左边增加一个新按钮叫搜索，这个是要传入两个值，
   一个是开始时间，一个结束时间，之后根据日记上对应的数据来展示出对应的时长，
   要像（WinDirStat 那张截图）这种一样展示，块的大小跟时间长短有关，
   时间使用越长块越大」。

   所以这一页只有一条规则：**方块面积 = 秒数**，没有第二个含义。

   摆法分两层：
       最外面的框 = 整个范围
         里面一框 = 某一天（框顶上一行小字写着日期和那天一共多久）
           再里面一块 = 那天里的一个程序

   为什么按「天」分框而不是直接按程序铺满一整张：
     同一块大小，落在同一天里就是"那天主要干这个"，散在七八天里就是"天天都在干"。
     这个区别是搜索唯一的价值 —— 只按程序铺，只能看到总量，看不到"哪几天"。

   位置由 d3-hierarchy 的 squarified treemap 算（Bruls/Huizing/van Wijk 2000）：
   它只干一件事 —— 把一堆大小不一的数排成尽量接近正方形的块。
   自己写要六十行还要处理一堆边界，它 15KB、只算坐标不管画，
   配色、文字、悬停都还在我们手里（见 index.html 里引它那段注释）。

   ★ 数字全部来自 /api/span，那边是**逐日借 build_day 算的** —— 也就是
     和表格上看到的完全一致（改过时间的、删掉的、补的手记都已经生效）。
     这里绝不自己读原始记录再加总：两套算法迟早对不上。
*/
const SearchPage = (() => {
  let data = null;      // 服务端回来的那一份（{from,to,days,apps,total}）
  let seq = 0;          // 请求序号：慢的那次回来时，已经查过新的了，直接丢掉
  let lastW = 0, lastH = 0;
  let ro = null;
  /* 两种看法（2026-11-09 用户要的第二种搜索）：
       "app"  按程序 —— 一块 = 一个程序，回答「这段时间花在哪」；
       "name" 按名字 —— 一块 = 一天，回答「这个程序这些天用多久」。
     ★ 两种都吃同一个接口的同一份数据，所以切模式**不用重新请求**，
       只重画一次。名字匹配也在本地做（几十个名字，比发一次请求快得多）。 */
  let mode = "app";
  let query = "";

  const MAX_DAYS = 400;  // 服务端也这么截，这里写一份是为了先说清楚，不用等它截

  /* ---------- 范围 ---------- */

  function readRange() {
    let from = $("srchFrom").value || "";
    let to = $("srchTo").value || "";
    if (!/^\d{4}-\d{2}-\d{2}$/.test(from) || !/^\d{4}-\d{2}-\d{2}$/.test(to)) return null;
    if (to < from) [from, to] = [to, from];   // 反着填也认，不用退回去改
    // 想查一年以上：截到最近 400 天。日期框也跟着改，否则框里写着一年、
    // 图上只有 400 天，用户会以为漏了。
    const span = Math.round((fromKey(to) - fromKey(from)) / 86400000) + 1;
    if (span > MAX_DAYS) from = shiftDay(to, -(MAX_DAYS - 1));
    return { from, to, clamped: span > MAX_DAYS };
  }

  function setRange(from, to) {
    $("srchFrom").value = from;
    $("srchTo").value = to;
  }

  function quick(days) {
    const to = todayKey();
    setRange(shiftDay(to, -(days - 1)), to);
    run();
  }

  /* ---------- 取数 ---------- */

  async function run() {
    const r = readRange();
    if (!r) {
      $("srchSum").textContent = "两个日期都要填（形如 2026-11-01）。";
      return;
    }
    if (r.clamped) setRange(r.from, r.to);
    const my = ++seq;
    $("srchMap").classList.add("is-busy");
    try {
      const got = await api(`/api/span?from=${r.from}&to=${r.to}`);
      if (my !== seq) return;            // 已经有更新的一次在路上了
      data = got;
      render();
    } catch (e) {
      if (my !== seq) return;
      data = null;
      $("srchSum").textContent = `没查到：${e.message}`;
      $("srchMap").innerHTML = "";
      $("srchMap").classList.remove("is-empty");
      $("srchLegend").innerHTML = "";
      $("srchLegend").classList.remove("is-gone");
    } finally {
      if (my === seq) $("srchMap").classList.remove("is-busy");
    }
  }

  /* ---------- 画 ---------- */

  function render() {
    if (!data) return;
    // 色相只算一次：图、图例、图例里那行"零碎"都用它，三处才不会各画各的
    data._hues = assignHues(data.apps);
    if (mode === "name") {
      /* 按名字看时**不显示图例**：图里每块都是「同一天、同一个程序」，
         图例只会把日期再列一遍，白占一行高度（这一页的高度一直很紧）。
         ★ 只能清空 + 收高度，**不能 display:none** —— 那一格是 grid 的第 3 行，
           整个元素不参与布局之后地图会被挤到 `auto` 那一行，高度算出 0，
           图直接看不见（实测过一次，截图里就是一片照片）。 */
      const lg = $("srchLegend");
      lg.innerHTML = "";
      lg.classList.add("is-gone");
      paintNameSum();
      paintDayMap();
      return;
    }
    $("srchLegend").classList.remove("is-gone");
    paintSummary();
    paintMap();
    paintLegend();
  }

  /* ================= 按名字看（2026-11-09） =================

     用户原话：「搜索一个软件或者进程的名字，比如搜单机游戏，下面显示的是每一天
     的时长，哪一天使用时长越大块越大，这种搜索不需要精确搜索，有字匹配上就行」。

     和「按程序」是同一张方块图、同一份数据，只换了「一块代表什么」：
       按程序 —— 一块 = 一个程序（面积 = 这段时间它一共占多久）
       按名字 —— 一块 = 一天  （面积 = 那天这个程序用了多久）

     ★ 为什么不新开一个接口：/api/span 的 days[] 里本来就带着逐日分项
       （当初是为了让测试逐日核对、也为了查并行记账的重叠日），
       名字匹配只是把那些分项按名字挑出来加一下。再开一个接口 = 第二套算法，
       迟早和这边对不上。
     */

  function paintSummary() {
    const box = $("srchSum");
    box.innerHTML = "";
    if (!data) return;
    /* ★ 空态看的是 apps（图里有没有块），不是 days（有没有记录）——
       2026-11-08 起手记不画进图里，于是会出现"有记录、但一块都没有"的日子
       （那天只补了手记，没采到程序）。这种日子要单独说一句，
       不然图上一片空白，顶上却写着"3 天有记录"，看着像坏了。 */
    if (!data.apps.length) {
      box.appendChild(el("span", "srch-sum-main", `${cnDay(data.from)} → ${cnDay(data.to)}`));
      box.appendChild(el("span", "srch-sum-bit",
        data.days.length ? "这几天只有你补的手记，没采到程序记录" : "这期间一条记录都没有"));
      return;
    }
    box.appendChild(el("span", "srch-sum-main", `${cnDay(data.from)} → ${cnDay(data.to)}`));
    box.appendChild(el("span", "srch-sum-bit", `${data.days.length} 天有记录`));
    /* 说「电脑上有记录」而不是「合计」：手记不画之后，图上的面积只覆盖
       程序采到的那些钟点，比"这段时间"短得多。写"合计 42 小时"会让人
       以为七天只过了 42 小时 —— 剩下的在电脑外，这一页看不见。 */
    box.appendChild(el("span", "srch-sum-bit", `电脑上 ${fmtSpan(data.total)}`));
    box.appendChild(el("span", "srch-sum-bit",
      `平均每天 ${fmtSpan(data.total / data.days.length)}`));
    /* ★ 手记只在这里报一句，不画进图里（2026-11-08 用户定稿）。
       为什么：手记是"电脑上没记录"那段时间的补丁，混进图里会让同一件事
       出现两块（他补的写「玩肉鸽游戏」、程序叫「玩肉鸽游戏」），而且
       「11点起床，之后去食堂」一条就四五小时，本来就是一堆事的合集，
       画成一块回答不了"时间花在哪"。所以面积只留给程序，手记退到这一行。 */
    if (data.manual && data.manual.sec) {
      const m = data.manual;
      /* 单独占一行：这句话和上面那几项不是一回事（上面是"图里有什么"，
         这句是"图里没什么"）。挤在同一行里会被压到最后、字小又淡，
         2026-11-08 截图上看几乎读不出来。 */
      const nd = m.days ? `，摊在 ${m.days} 天` : "";
      box.appendChild(el("div", "srch-sum-note",
        `另有 ${fmtSpan(m.sec)} 是你补的手记（${m.n} 条${nd}），没画进图里`));
    }
    /* ★ 有些日子（10-29 那种）原始记录自己就互相重叠 —— 那时候是"并行记账"，
       同时开着的窗口各记一条。那几天的时长会远大于真实经过的时间，
       图里对应的块就特别大。这不是画错了，是数据本身如此；
       但不说一句，用户会以为搜索算错了（一个月怎么会有 400 小时）。 */
    if (data.overlap && data.overlap.length) {
      const names = data.overlap.slice(0, 3).map(cnDay).join("、");
      const more = data.overlap.length > 3 ? ` 等 ${data.overlap.length} 天` : "";
      box.appendChild(el("span", "srch-sum-warn",
        `${names}${more}的记录有重叠，那些天算得偏多，块也跟着偏大`));
    }
  }

  /* ---------- 按名字：匹配、逐日、画 ---------- */

  /* 「不需要精确搜索，有字匹配上就行」：两边先洗一遍（转小写、去掉空格和
     . _ - 这些分隔符），再比包含。
     ★ 查两个东西：程序名（单机游戏）和 exe 键（gamea）。他可能按中文名找，
       也可能脑子里蹦出来的是进程名，不该逼他猜哪个才行。 */
  function flat(s) {
    return String(s == null ? "" : s).toLowerCase().replace(/[\s._\-·]+/g, "");
  }

  function matchNames() {
    const k = flat(query);
    const hit = new Set();
    if (!k) return hit;
    for (const a of data.apps) {
      const words = [a.app].concat(a.exes || []).map(flat).filter(Boolean);
      /* 双向包含：打「巫师」命中「单机游戏」；打「单机游戏.exe」也命中「单机游戏」。
         反向那一半只在名字有两个字以上时才算，避免一两个字母到处乱认。 */
      if (words.some(w => w.includes(k) || (w.length > 1 && k.includes(w)))) {
        hit.add(a.app);
      }
    }
    return hit;
  }

  /* 每一天这个程序用了多久 —— 图上一块 = 一天。
     ★ 一天里可能好几个名字都匹配（搜「b」同时命中视频站和 videob），
       那天就把它们加起来，悬停里写清是哪几个。
     ★ 一天一秒都没用到的日子不出现 —— 不画成 0 高的占位，
       那会在图上留下看不见的缝，看着像数据缺了一块。 */
  function matchDays(names) {
    const out = [];
    if (!names.size) return out;
    for (const d of data.days) {
      let sec = 0;
      const hit = [];
      for (const a of d.apps) {
        if (!names.has(a.app)) continue;
        sec += a.sec;
        hit.push(a.app);
      }
      if (sec > 0) out.push({ date: d.date, sec, dayTotal: d.total || 0, hit });
    }
    // 从早到晚：图上从左到右就是时间在走
    out.sort((x, y) => (x.date < y.date ? -1 : x.date > y.date ? 1 : 0));
    return out;
  }

  /** "2026-11-03" → "11/3"（块上只有几十像素宽，中文的「11 月 3 日」放不下） */
  const dayShort = key => {
    const t = fromKey(key);
    return `${t.getMonth() + 1}/${t.getDate()}`;
  };

  function paintNameSum() {
    const box = $("srchSum");
    box.innerHTML = "";
    if (!data) return;
    if (!query) {
      box.appendChild(el("span", "srch-sum-main", "按名字查"));
      /* 这里说的是"这个看法是什么"，不是"该怎么输入" —— 输入提示放图里那句
         （两处说同一件事，字多还很像出错提示）。 */
      box.appendChild(el("span", "srch-sum-bit",
        "一块 = 一天：哪天的块大，那天就用了这么久"));
      return;
    }
    const names = matchNames();
    const rows = matchDays(names);
    box.appendChild(el("span", "srch-sum-main", `「${query}」`));
    box.appendChild(el("span", "srch-sum-bit", `${cnDay(data.from)} → ${cnDay(data.to)}`));
    if (!rows.length) {
      box.appendChild(el("span", "srch-sum-bit", "这些天里没出现过"));
      return;
    }
    const sum = rows.reduce((s, r) => s + r.sec, 0);
    const top = rows.reduce((a, b) => (b.sec > a.sec ? b : a), rows[0]);
    box.appendChild(el("span", "srch-sum-bit", `有 ${rows.length} 天用到`));
    box.appendChild(el("span", "srch-sum-bit", `合计 ${fmtSpan(sum)}`));
    box.appendChild(el("span", "srch-sum-bit", `平均 ${fmtSpan(sum / rows.length)}`));
    /* 单独一行（和"手记没画进图里"那种注脚一个位置）：
       这张图的重点是"哪一天最多"，那句话用字讲比让他在几十块里找最大的那块快。 */
    const many = [...names];
    box.appendChild(el("div", "srch-sum-note",
      `最多的一天是 ${cnDay(top.date)}（${WEEK_CN[fromKey(top.date).getDay()]}）`
      + ` · ${fmtSpan(top.sec)}`
      + (many.length > 1 ? `；匹配到 ${many.length} 个程序：${many.join("、")}` : "")));
  }

  function paintDayMap() {
    const host = $("srchMap");
    host.innerHTML = "";
    if (!data) return;
    if (!query) {
      host.classList.add("is-empty");
      host.appendChild(el("p", "srch-empty",
        "在上面打几个字，有字对上就算。"));
      return;
    }
    const names = matchNames();
    const rows = matchDays(names);
    if (!rows.length) {
      host.classList.add("is-empty");
      paintNoHit();
      return;
    }
    host.classList.remove("is-empty");
    /* 整张图只有一个程序，所以只有一个色相。颜色在这里不该再表示"是谁"
       （就一个），块上的日期和大小才是信息。
       取"排第一的那个匹配"的色：和按程序那张图里它自己的颜色一致。 */
    const base = names.values().next().value || "";
    const got = data._hues ? data._hues.get(base) : undefined;
    const hue = got === undefined ? hueOf(base) : got;
    const kids = rows.map((r, i) => ({
      key: r.date,
      label: dayShort(r.date),
      value: r.sec,
      hue,
      /* 隔一块错开一点亮度。★ 这不是"含义"：整张图只有一个程序，
         颜色不表示任何东西，它只负责让相邻两块看得出是两块 ——
         同一个色挨着排，几十块会连成一整片，块和块的分界、白字都糊掉
         （实测截图里就是一大块橄榄绿，日期要凑近才认得出）。 */
      shade: i % 2 ? 0.045 : 0,
      /* 实心（不透明）。★ 为什么这一种要跟按程序那张不一样：
         那个主题里块是半透明的，透出照片才好看；可那里十几块各一个色，
         透一点也不影响分辨。这里整张图是同一个颜色，半透明就成了一层
         色雾（实测更糊）。一张图只有一个色的时候，"看得清"比"有气氛"重要。 */
      solid: true,
      day: r.date,
      dayTotal: r.dayTotal,
      hit: r.hit,
    }));
    /* 缝比按程序那张宽 1 像素（3px）：这里所有块同一个色，只靠缝和一圈
       内描边分开，缝太细几十块会连成一整片。 */
    drawBlocks(kids, tipDay, 3);
  }

  /* 查不到。空话没用，给一个能点的下一步 —— 最常见的原因是范围太短
     （默认只有 7 天，一整周没碰过那个程序就什么都没有）。 */
  function paintNoHit() {
    const box = el("div", "srch-empty");
    box.appendChild(el("p", null,
      `${cnDay(data.from)} → ${cnDay(data.to)} 里没有「${query}」。`));
    const span = Math.round((fromKey(data.to) - fromKey(data.from)) / 86400000) + 1;
    if (span < 90) {
      const b = el("button", "ghostbtn", "看最近 90 天");
      b.addEventListener("click", () => quick(90));
      box.appendChild(b);
    } else {
      box.appendChild(el("p", "srch-empty-hint", "换个词试试？中文名和进程名都认。"));
    }
    $("srchMap").appendChild(box);
  }

  /* 一天那块：那天用了多久、占那天的几成、一共哪几个程序凑的。
     说"占那天多少"是因为同样 1 小时，占满一整天和挤在十分钟里不是一回事。 */
  function tipDay(item, sec) {
    const d = fromKey(item.day);
    const share = item.dayTotal
      ? ` · 占那天 ${Math.round((sec / item.dayTotal) * 100)}%`
      : "";
    const lines = [`${fmtSpan(sec)}${share}`];
    if (item.dayTotal) lines.push(`那天电脑上共 ${fmtSpan(item.dayTotal)}`);
    if (item.hit.length > 1) lines.push(item.hit.join(" + "));
    /* 10-29 那种"并行记账"的日子：原始记录自己互相重叠，那天的数偏大，
       块也跟着偏大。按程序看时摘要里有一句黄字，这里也得说一声 ——
       不然一块独占半张图，他会以为这个程序那天真用了那么久。 */
    if ((data.overlap || []).includes(item.day)) lines.push("那天记录有重叠，数偏大");
    return `${cnDay(item.day)} ${WEEK_CN[d.getDay()]}\n${lines.join("\n")}`;
  }

  /* 一句话：这一块是哪个程序、多久、占这段时间的百分之几、出现在几天里。
     悬停时才出现（浏览器的原生提示，不自己造浮层 ——
     造了要处理贴边、滚动、被裁，第一版不值得）。

     ★ 为什么要说"几天里都有"：整张图只有一层，看不出"这件事是天天干，
       还是某一天猛干了 8 小时"（上一版靠天框能看出来，但那样范围一长
       整张图就碎了）。这个数把那条信息补回来，而且不占地方。 */
  function tip(item, sec) {
    // ★ sec 单独传，不从 item 上取：item 是 hierarchy 的节点数据，
    //   那里字段叫 value（d3 的 sum 就是这么存的）。写成 item.sec 会
    //   **一声不响**地变成 "0 秒 · 占 NaN%"（undefined 不报错），
    //   而截图上看不出来 —— 只有把 DOM 导出来读 title 才发现。
    const pct = Math.round((sec / (data.total || 1)) * 100);
    if (item.dust && item.dust.length) {
      // 「零碎」那块：这三行是它在图上唯一的说明，必须写清是哪几个
      return `${item.app} ${item.dust.length} 项\n${fmtSpan(sec)} · 占这段时间 ${pct}%\n${item.dust.join("、")}`;
    }
    // ndays 为 1 时不说"1 天里都有" —— 那句读起来像在强调什么，其实啥也没说
    const nd = item.ndays > 1 ? `，${item.ndays} 天里都有` : "";
    return `${item.app}\n${fmtSpan(sec)} · 占这段时间 ${pct}%${nd}`;
  }

  function place(node, n) {
    node.style.left = `${Math.round(n.x0)}px`;
    node.style.top = `${Math.round(n.y0)}px`;
    node.style.width = `${Math.max(0, Math.round(n.x1 - n.x0))}px`;
    node.style.height = `${Math.max(0, Math.round(n.y1 - n.y0))}px`;
  }

  /* 颜色只跟程序名有关，跟位置和排名无关 ——
     换个范围再查，视频网站还是那个色，一眼认得出"这还是同一件事"。
     用途只有"区分"，不承载任何含义（谁多谁少看块大小，不看颜色）。 */
  function hueOf(name) {
    // 传进来的可能是 undefined（块的名字没接上）。转成空串算一个默认色，
    // 别让 "undefined.length" 那种错把整张图带下水。
    const s = String(name == null ? "" : name);
    let h = 2166136261;
    for (let i = 0; i < s.length; i++) {
      h ^= s.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return (h >>> 0) % 360;
  }

  /* 色相分配：先按名字算，再把撞车的错开。
     ★ 为什么要有这一步：两个程序撞成同一个色，图上就像同一件事被切成两块。
       2026-11-08 那张截图里「玩单机游戏」和「看视频」都是红的、
       「玩肉鸽游戏」和「用WorkBuddy」都是绿的 —— 纯哈希撞的，不是含义。
     ★ 错开只发生在同一张图里，不影响"换个范围 视频网站 还是那个色"：
       名字没变、排位没变（apps 按秒数排），算出来的色就不变。
       只有真的撞上了，后面那个才转一下。 */
  function assignHues(apps) {
    const used = [];
    const out = new Map();
    for (const a of apps) {
      let h = hueOf(a.app);
      let guard = 0;
      // 47° 约等于黄金角，转几圈都不会很快回到原地
      while (guard++ < 16
             && used.some(u => Math.min(Math.abs(u - h), 360 - Math.abs(u - h)) < 22)) {
        h = (h + 47) % 360;
      }
      used.push(h);
      out.set(a.app, h);
    }
    return out;
  }

  /* 给一个块上色。只有色相，没有别的。
     ★ hue 直接给的时候（按名字看）就用它：那种图里每块都是"一天"，
       没有程序名可查 —— 整张图是同一个程序，就该是同一个色。
     ★ 2026-11-08：这里原来还有一段"手记画成中性灰"。手记不画进图之后
       那段就该删；但「零碎」那块需要它 —— 它不是一个程序，
       跟「玩肉鸽游戏」撞成同一个绿会让人以为那是同一件事。
       灰的做法不是写死颜色，而是把彩度压到接近 0：
       深色、浅色、时光集三套主题下它自动跟着变亮变暗。
       顺带把不透明度拉满：照片主题里程序块是半透明的，
       两块灰叠在不同亮度的照片上会一块发白一块发暗，看着像两种东西。 */
  function tone(node, item) {
    /* 名字可能躺在三个地方：图例项是 .app，图里的块是 .key（一块的身份，
       按程序看时就是程序名）。以前这里只认 .app —— 改成统一的块结构之后
       按程序那张图会在这里炸（hueOf(undefined) 读 .length），
       而错误被 run 的 catch 吃成一句"没查到"，看着像接口坏了。 */
    const name = item.app !== undefined ? item.app : item.key;
    const h = item.hue !== undefined
      ? item.hue
      : (data && data._hues ? data._hues.get(name) : undefined);
    node.style.setProperty("--tm-h", String(h === undefined ? hueOf(name) : h));
    if (item.shade) node.style.setProperty("--tm-shade", String(item.shade));
    if (item.solid) node.style.setProperty("--tm-a", "1");
    if (item.dust) {
      node.style.setProperty("--tm-c", "0.02");
      node.style.setProperty("--tm-a", "1");
    }
  }

  function shortDur(sec) {
    const m = Math.round(sec / 60);
    if (m < 60) return `${m} 分`;
    /* 一律一位小数。原来 10 小时以上取整，于是块上写"13 小时"、
       图例里写"12 小时 46 分" —— 同一个数两个样子，人会以为哪边算错了
       （2026-11-08 截图里就是这样）。 */
    return `${(m / 60).toFixed(1)} 小时`;
  }

  /* 10 分钟以下的事不单独成块 —— 2026-11-08 用户：「有必要全写上去吗」。
     在整段图里它们只有几个像素：字画不出来，边框比内容还宽，
     唯一的效果是把大块切得七零八落（图上那排 0.01、0.02 小时的就是）。
     阈值取 10 分钟，和默认的「最短写成一行」一个量级 —— 比这短的事，表格里
     本来就不会单独成行（累计不到门槛），说明它自己撑不起一条。
     ★ 不是丢掉：合成一块「零碎 N 项」，悬停能看是哪几个。 */
  const DUST_SEC = 600;

  function splitApps() {
    const solid = data.apps.filter(a => a.sec >= DUST_SEC);
    const dust = data.apps.filter(a => a.sec < DUST_SEC);
    return { solid, dust };
  }

  /* 铺一张方块图。两种看法共用这一份 —— 差别只有三件事：
     块代表什么、悬停说什么、块与块的缝多宽。排版、字号阈值、跳过太小的块
     全都一样，所以走同一个函数（复制一份迟早会改歪一边）。 */
  function drawBlocks(kids, tipOf, inner) {
    const host = $("srchMap");
    host.innerHTML = "";
    host.classList.remove("is-empty");
    if (!window.d3 || !d3.treemap) {
      // 文件没加载上（改过 vendor 目录、或者被什么拦住了）。
      // 这里给一句话，不能白屏 —— 白屏是查起来最费劲的那种"坏"。
      host.appendChild(el("p", "srch-empty",
        "方块图的排版组件没加载上（vendor/d3-hierarchy）。先按 F5；还这样就是那个文件丢了。"));
      return;
    }

    const rect = host.getBoundingClientRect();
    const W = Math.max(320, Math.round(rect.width));
    const H = Math.max(240, Math.round(rect.height));
    lastW = W; lastH = H;

    const root = d3.hierarchy({ children: kids })
      .sum(d => (d.children ? 0 : d.value));

    d3.treemap()
      .size([W, H])
      .paddingOuter(2)
      .paddingInner(inner)
      // 默认比例是黄金比 1.618，块偏长条；1 更接近正方形，小块里也放得下字
      .tile(d3.treemapSquarify.ratio(1))(root);

    const layer = el("div", "tm-layer");
    /* 这一轮**真的画出来**的是哪几块。图例要照着它列 ——
       面积够但宽高不足 3px 的块会被跳过（下面 continue），图例却还列着，
       用户就会数"图里 8 块、下面 9 行，两边对不上"（2026-11-08 他抱怨过一次）。 */
    const drawn = new Set();
    for (const n of root.descendants()) {
      if (n.depth !== 1) continue;
      const w = n.x1 - n.x0, h = n.y1 - n.y0;
      // 太小的块画出来只是一条看不清的缝，反而把整张图弄脏。
      // 它们仍然参与排版（面积是对的），只是不生成 DOM。
      if (w < 3 || h < 3) continue;
      drawn.add(n.data.key);
      const cell = el("div", "tm-cell");
      place(cell, n);
      tone(cell, n.data);
      cell.title = tipOf(n.data, n.value);
      // 单层之后块普遍更大，文字阈值可以放宽一点（原来 38/76 是给
      // 套在天框里的窄块留的余量）
      if (w >= 34 && h >= 15) cell.appendChild(el("span", "tm-cell-name", n.data.label));
      if (w >= 68 && h >= 32) cell.appendChild(el("span", "tm-cell-dur", shortDur(n.value)));
      layer.appendChild(cell);
    }
    data._drawn = drawn;
    host.appendChild(layer);
  }

  function paintMap() {
    const host = $("srchMap");
    host.innerHTML = "";
    if (!data) return;
    if (!data.apps.length) {
      host.classList.add("is-empty");
      /* 两种"空"要分开说：一条记录都没有，和"只有手记、没采到程序"。
         后者是新规则带来的（手记不画），不说清会看着像图挂了。 */
      host.appendChild(el("p", "srch-empty",
        data.days.length
          ? "这几天只有你补的手记，没采到程序记录 —— 手记不画进图里，所以这里是空的。"
          : "这段时间没有记录。换个范围试试？"));
      return;
    }

    /* ★★ 2026-11-08 改：整个范围**一个大矩形**，不再按天切成一个个小框。
       用户原话：「给出一个时间范围之后，把这个时间内的数据看成一个整体，
       不要分每一天，而是只有一个大时间段」。
       上一版多套了一层「天 → 程序」，好处是能看出"这件事是天天干、还是集中
       在某一天"；代价是范围一长，天框就被压成一条条窄缝，框里的程序块跟着
       被切成碎纸屑 —— 那时这张图已经回答不了它唯一该回答的问题：
       **这段时间的时间都花在哪了。**
       现在只按程序铺满：一块多大，就是那件事花了多久。 */
    const { solid, dust } = splitApps();
    const kids = solid.map(a => ({
      key: a.app, label: a.app, value: a.sec, ndays: a.ndays || 0, dust: null,
    }));
    if (dust.length) {
      kids.push({
        // 名字就两个字：这块经常只占百分之几，宽度塞不下"零碎 7 项"，
        // 会被裁成"零碎 7…"。项数和清单放进悬停提示里（tip 会加）。
        key: "零碎",
        label: "零碎",
        value: dust.reduce((s, a) => s + a.sec, 0),
        ndays: 0,
        dust: dust.map(a => `${a.app} ${shortDur(a.sec)}`),
      });
    }
    drawBlocks(kids, tip, 2);
  }

  function paintLegend() {
    const box = $("srchLegend");
    box.innerHTML = "";
    if (!data || !data.apps.length) return;
    /* 图例必须和图上画的一致：图上把 10 分钟以下的并成「零碎 N 项」，
       图例要是还一条条列，两边就对不上了（用户会数"图里 8 块，下面怎么 13 行"）。 */
    const { solid, dust } = splitApps();
    /* 只列**图上真画出来的**。面积够、但排完宽高不足 3px 的块被跳过了，
       图例要是照列，用户一数就对不上（"图里 8 块，下面怎么 9 行"）。 */
    const drawn = data._drawn;
    const vis = drawn ? solid.filter(a => drawn.has(a.app)) : solid;
    const dustShown = !drawn || drawn.has("零碎") ? dust : [];
    /* ★ 只列前 8 名（2026-11-08 第二次修）：列 16 个时图例在 1400 宽的窗口里
       排成两行，把底下那行顶出可视区 —— 截图里最后一项被窗口下边缘切掉半行。
       图上本来就写着名字，图例的用处是「对颜色」，前 8 名够用；
       剩下的用一句话交代，想看具体数字把鼠标停到块上。 */
    const shown = vis.slice(0, 8);
    const more = vis.slice(8);
    for (const a of shown) {
      const row = el("div", "lg-item");
      const dot = el("span", "lg-dot");
      tone(dot, a);
      row.appendChild(dot);
      row.appendChild(el("span", "lg-name", a.app));
      row.appendChild(el("span", "lg-val", fmtSpan(a.sec)));
      row.appendChild(el("span", "lg-pct",
        `${Math.round((a.sec / (data.total || 1)) * 100)}%`));
      box.appendChild(row);
    }
    const tail = more.concat(dustShown);
    if (tail.length) {
      const sec = tail.reduce((s, a) => s + a.sec, 0);
      const row = el("div", "lg-item");
      const dot = el("span", "lg-dot");
      /* 只有"剩下全是不足 10 分钟的"才叫零碎；还有 10 分钟以上没列下的，
         是图例行数太多被截了，叫"另外 N 项"才对。 */
      const item = dustShown.length && !more.length
        ? { app: "零碎", dust: tail.map(a => `${a.app} ${shortDur(a.sec)}`) }
        : { app: `另外 ${tail.length} 项`, dust: null };
      tone(dot, item);
      row.appendChild(dot);
      row.appendChild(el("span", "lg-name", item.app));
      row.appendChild(el("span", "lg-val", fmtSpan(sec)));
      row.appendChild(el("span", "lg-pct",
        `${Math.round((sec / (data.total || 1)) * 100)}%`));
      if (item.dust) row.title = item.dust.join("、");
      box.appendChild(row);
    }
  }

  /* ---------- 进出这一页 ---------- */

  function setMode(m) {
    mode = m === "name" ? "name" : "app";
    for (const b of $("srchMode").querySelectorAll(".srch-tab")) {
      b.classList.toggle("is-on", b.dataset.mode === mode);
    }
    $("srchQWrap").style.display = mode === "name" ? "" : "none";
    /* 「按名字」时藏起图例（见 render 里的注释），顺便把日期那一组的
       分隔线也留着 —— 不用动，两种模式都要日期范围。 */
    if (mode === "name") $("srchQ").focus();
    render();
  }

  /* 只重画（尺寸变了、切回这一页）。不重新请求 —— 数据没变。 */
  function repaint() {
    if (!data) return;
    if (mode === "name") paintDayMap();
    else paintMap();
  }

  function init() {
    const to = todayKey();
    setRange(shiftDay(to, -6), to);
    /* 地址里点名了范围就用它（?page=search&from=2026-10-01&to=2026-10-31）：
       跟记录页的 ?date= 一个用途 —— 收藏一个"每月看一次"的范围；
       我核对截图也靠它，否则每次都要手点日期框。 */
    const q = new URLSearchParams(location.search);
    const qf = q.get("from"), qt = q.get("to");
    if (/^\d{4}-\d{2}-\d{2}$/.test(qf || "") && /^\d{4}-\d{2}-\d{2}$/.test(qt || "")) {
      setRange(qf, qt);
    }
    /* ?q=单机游戏 直接进「按名字」并查这个词（同上，收藏和截图都用得上） */
    const qq = q.get("q");
    if (qq) {
      query = qq;
      $("srchQ").value = qq;
    }
    $("srchGo").addEventListener("click", run);
    for (const b of $("srchMode").querySelectorAll(".srch-tab")) {
      b.addEventListener("click", () => setMode(b.dataset.mode));
    }
    /* 边打边变：数据已经在手里（一份范围的数据，几十个名字），
       匹配是本地几毫秒的事，不值得再发一次请求、也不用等回车。 */
    $("srchQ").addEventListener("input", () => {
      query = $("srchQ").value.trim();
      render();
    });
    $("srchQ").addEventListener("keydown", e => {
      if (e.key === "Enter") { e.preventDefault(); render(); }
    });
    for (const b of document.querySelectorAll(".srch-quick")) {
      b.addEventListener("click", () => quick(Number(b.dataset.days) || 7));
    }
    // 日期框里敲回车就查（不然回车什么都不会发生，看着像没反应）
    for (const id of ["srchFrom", "srchTo"]) {
      $(id).addEventListener("keydown", e => {
        if (e.key === "Enter") { e.preventDefault(); run(); }
      });
    }
    // 名字输入框在「按程序」模式下是藏着的（那种模式没有"名字"这回事）
    $("srchQWrap").style.display = "none";
    /* ?mode=name 直接进「按名字」（空词的那种，用来核对空态；和 ?q= 一样，
       是我截图核对和收藏用的，不是给日常点的那种入口） */
    if (query || q.get("mode") === "name") setMode("name");
    // 窗口变大变小 / 侧边栏出现：方块得重排，否则图会缩在左上角
    if (window.ResizeObserver) {
      ro = new ResizeObserver(() => {
        if (!data) return;
        const r = $("srchMap").getBoundingClientRect();
        if (Math.round(r.width) === lastW && Math.round(r.height) === lastH) return;
        repaint();
      });
      ro.observe($("srchMap"));
    }
    // 调试用：?page=search 直接打开（截图核对用，和设置页那条一样）
  }

  /* 每次切进这一页都会调：第一次进来才去查；已经有结果就只重画
     （离开这段时间窗口可能变过大小，方块得按新尺寸排一遍）。 */
  function onShow() {
    if (!data) run();
    else repaint();
  }

  return { init, run, onShow, quick };
})();

/* ---------------- 页面切换 ---------------- */

function showPage(which) {
  const isDay = which === "day";
  $("page-day").classList.toggle("active", isDay);
  $("page-search").classList.toggle("active", which === "search");
  $("page-settings").classList.toggle("active", which === "settings");
  $("navDay").classList.toggle("active", isDay);
  $("navSearch").classList.toggle("active", which === "search");
  $("navSettings").classList.toggle("active", which === "settings");
  /* 顶栏跟着换内容：记录页摆日期条，设置页摆「设置」，搜索页摆「搜索」。
     日期条留在设置页上，会让人以为改设置还要挑哪一天（2026-11-05）；
     留在搜索页上也一样 —— 那页问的是"一段时间"，不是"哪一天"。 */
  const bar = document.querySelector(".topbar-inner");
  if (bar) {
    bar.classList.toggle("is-settings", which === "settings");
    bar.classList.toggle("is-search", which === "search");
  }
  /* 右下角那块「补全日记」在设置页上收起来：它是记录页的东西，
     压在设置项上只会挡住要改的那一行（改完回记录页它自己会回来）。 */
  const fh = $("fillWrap");
  if (fh) fh.classList.toggle("is-hidden", !isDay);
  /* 在设置页上收到、先压着的提醒，回到记录页再弹出来 */
  if (isDay && pendingRemind) {
    const p = pendingRemind;
    pendingRemind = null;
    fillRemind(p.d, p.ofDay);
  }
  // 换了一页 = 换了一个滚动容器，视差要按新的那一页重新算（两页各滚各的）
  if (window.Scenery) Scenery.refresh();
  /* 搜索页：第一次进来才去查；已经有结果就按当前尺寸重排一遍 ——
     离开这段时间窗口可能被拖大拖小过，方块得跟着重排。 */
  if (which === "search") SearchPage.onShow();
}

/* ---------------- 事件绑定 ---------------- */

function bind() {
  $("prevDay").addEventListener("click", () => {
    state.date = shiftDay(state.date, -1);
    loadDay();
    syncMarks();
  });

  $("nextDay").addEventListener("click", () => {
    state.date = shiftDay(state.date, 1);
    loadDay();
    syncMarks();
  });

  $("todayBtn").addEventListener("click", () => {
    state.date = todayKey();
    loadDay();
    syncMarks();
  });

  // 整块日期按钮都能点，不再依赖那个小三角
  $("dateBtn").addEventListener("click", async e => {
    e.stopPropagation();
    await syncMarks();
    CalendarPopup.toggle(state.date, $("dateBtn"));
  });

  $("refreshBtn").addEventListener("click", () => {
    state.hasCache = {};
    loadDay();
    syncMarks();
  });

  /* 顶栏那颗「英文名 N」：想改的时候随时能点开。
     ★ 和自动弹的不同之处：它问的是**这一页那一天**（他可能正看着上周三），
       自动弹只问刚过完的那一天（见 nameCatchUp）。 */
  const nameBtn = $("nameBtn");
  if (nameBtn) {
    nameBtn.addEventListener("click", async () => {
      const d = state.date;
      const st = await nameProbe(d);
      if (st && st.items && st.items.length) nameShow(st);
      else { nameBtn.hidden = true; showToast("这一天没有英文名要改了", "", null, false); }
    });
  }

  $("navDay").addEventListener("click", () => showPage("day"));
  $("navSearch").addEventListener("click", () => showPage("search"));
  $("navSettings").addEventListener("click", () => showPage("settings"));

  // 搜索页的日期框、按钮、回车、尺寸变化 —— 都在它自己那儿绑
  SearchPage.init();

  /* 顶栏那个「展开说明」：一次把所有行的详细说明摊开 / 收起。
     按钮文案跟着状态走，不然点完看不出到底展开了没有。 */
  const moreBtn = $("setMoreBtn");
  if (moreBtn) {
    moreBtn.addEventListener("click", () => {
      const on = SettingsPage.expandAll(!SettingsPage.isAllOpen());
      moreBtn.textContent = on ? "收起说明" : "展开说明";
    });
  }
}

/* ---------------- 改完自己刷新 ---------------- */

/* 样式或脚本一改，页面自己重新加载，不用再让用户按 Ctrl+F5。

   做法：页面跟服务端只开一条长连接；服务端自己盯着 ui/static，发现变了
   才顺着这条连接推一声，页面收到就刷新。文件没动的时候，这条连接上一句
   话都没有（只有每 15 秒一个心跳注释），不占带宽、不占 CPU。

   以前是页面每 3 秒发一个 HTTP 请求问"我这版还新吗"，一天两万多次、
   几乎全是白问 —— 那是没长连接时代的土办法。

   两条自律不变：
     1. 正在输入框里打字时不刷 —— 免得把没保存的内容冲掉；
     2. 刷之前记住"在哪一页、看的是哪天"，回来还站在原地。
   打字挡住了就先记下"有新版本"，等手离开输入框（或用鼠标切走再切回来）
   再刷，不靠定时器硬等。 */
function watchFresh() {
  const KEEP = "td.restore";
  let known = null;      // 服务端在这条连接刚连上时报的那版，当基准
  let ready = null;      // 收到了新版但当时在打字，先记着
  let failures = 0;      // 连续重连失败次数

  const typing = () => {
    const a = document.activeElement;
    return !!a && (a.tagName === "INPUT" || a.tagName === "TEXTAREA" || a.isContentEditable);
  };

  const tryReload = () => {
    if (ready === null || typing()) return;
    sessionStorage.setItem(KEEP, JSON.stringify({
      page: $("page-search").classList.contains("active") ? "search"
        : $("page-settings").classList.contains("active") ? "settings" : "day",
      date: state.date,
    }));
    location.reload();
  };

  let es = null;
  const connect = () => {
    if (es) es.close();
    es = new EventSource("/api/events");

    es.onopen = () => { failures = 0; };

    es.onmessage = ev => {
      let d;
      try { d = JSON.parse(ev.data); } catch (e) { return; }
      if (!d.v) return;
      if (known === null) { known = d.v; return; }   // 连上时报的第一版：基准
      if (d.v === known) return;
      known = d.v;
      ready = d.v;
      tryReload();
    };

    /* 连不上（程序关了 / 服务在重启）：浏览器自己会重连。
       试几回还是不行就先歇着，别一直敲已经关掉的门；
       等用户切回这个页面时再试一次。 */
    es.onerror = () => {
      failures += 1;
      if (failures >= 5) {
        es.close();
        es = null;
      }
    };
  };

  document.addEventListener("focusout", tryReload);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) return;
    /* ★ 2026-11-08：从后台切回来，先把过期没收的"完成态"面板收掉 ——
       隐藏时浏览器把定时器掐住，那张卡会一直停在"正在重写日记…"。 */
    fillSettle();
    tryReload();
    if (!es) { failures = 0; connect(); }   // 歇着的连接，切回来再连
  });

  connect();
}

/* ---------------- 启动 ---------------- */

(async function init() {
  Icon.fill();                 // 静态位置的图标（顶栏、左栏）
  bind();

  CalendarPopup.mount({
    onPick: key => {
      state.date = key;
      loadDay();
      syncMarks();
    },
    // 翻到别的月份 → 取那个月的数据，回来在日历上点出圆点
    onMonthChange: async ym => {
      const has = await monthHas(ym);
      CalendarPopup.setMarks([...has]);
    },
  });

  await loadConfig();   // 里面会把配色和标题一并设好

  /* ★ 2026-11-07：模块开头那次 todayKey() 还没读到配置（不知道 day_start），
     拿到配置之后重算一次 —— 否则凌晨打开时日期会是日历上的今天。 */
  state.date = todayKey();

  /* ★ 必须放在 loadConfig 之后：它会把标题设成软件名，而小窗要一个**能被托盘认出来**
     的标题（见上面 MINI 那段）。class 在文件开头就挂上了，这里只管标题。 */
  if (MINI) miniTitle();

  // 上一次是"样式更新自动刷新"留下的现场：回到原来那一页和那一天
  try {
    const keep = JSON.parse(sessionStorage.getItem("td.restore") || "null");
    sessionStorage.removeItem("td.restore");
    if (keep && keep.date) state.date = keep.date;
    if (keep && keep.page === "settings") showPage("settings");
    if (keep && keep.page === "search") showPage("search");
  } catch (e) { /* 记不下来就算了，回到默认的今天 */ }

  // 地址里点名了哪天就看哪天（?date=2026-10-29）：收藏、发给别人、我自己核对截图都用得上。
  // 比 sessionStorage 优先 —— 手写的地址栏比你上次停在哪儿更说话算数。
  const qDate = new URLSearchParams(location.search).get("date");
  if (qDate && /^\d{4}-\d{2}-\d{2}$/.test(qDate)) state.date = qDate;

  /* 小窗那边，`?fill=<日期>` 就是它要看的那一天：记录表按那天取，
     卡片背后那张照片才对得上（Scenery.paintCard 跟的是 state.date）。 */
  if (MINI) {
    const qd = new URLSearchParams(location.search).get("fill") || "";
    if (/^\d{4}-\d{2}-\d{2}$/.test(qd)) state.date = qd;
  }

  dragInstall();        // 按住一张卡片拖到另一张上 = 合并（见上面那一大段说明）
  await loadDay();
  await syncMarks();
  /* 每天总结之后问一句"还有英文名要改吗"（2026-12-12 第六十八轮）。
     ★ 不 await：它是右下角一张卡，没弹也不该挡着表格出来。 */
  nameCatchUp();

  /* 调试用：?fill=card 直接打开补全卡片、?fill=remind 只弹提醒（截图核对用，
     正常使用不受影响 —— 和 ?cal=1、?page=settings 一个规矩）。
     ?fill=2026-11-05 是**正式**用法：托盘点通知时就这么打开（见 tray.open_ui）。 */
  const qFill = new URLSearchParams(location.search).get("fill");
  if (qFill === "card") fillStart(true);      // 调试：就在本页画，不去开小窗
  else if (qFill === "remind") fillFetch().then(d => {
    if (d && d.gaps.length) fillRemind(d);
  }).catch(() => {});
  else if (qFill && /^\d{4}-\d{2}-\d{2}$/.test(qFill)) {
    await fillStartOn(qFill);
    // 补到一半他按 F5：地址里那句话说完了就该忘掉，不然每次刷新都从头开一遍。
    // ★ 小窗例外：清了地址再刷新就变回"整块界面"，窗口一下就撑大了。
    if (!MINI) history.replaceState(null, "", location.pathname);
  } else if (MINI) {
    /* 小窗没带日期（地址被改过 / 手动开的）：给一句话，别留一片空白。 */
    fillNothing();
  } else {
    /* 窗口当时已经开着：托盘那句话到不了网址上（那只是把旧窗口提到前面），
       走服务端那一句。放在 loadDay 之后 —— 它刚问过"昨天欠不欠"，
       两边都弹的话是提醒面板先出来，这里再直接翻到第一段。 */
    await fillPending();
    await namePending();
  }

  // 调试用：?cal=1 直接展开日历（截图核对用，正常使用不受影响）
  if (new URLSearchParams(location.search).get("cal") === "1") {
    const btn = document.querySelector(".datebtn");
    if (btn) CalendarPopup.open(state.date, btn);
  }

  /* 调试用：?names=2026-12-01 直接打开"英文名改中文"那张卡（截图核对用）。
     ★ 和 ?fill=2026-11-05 一个规矩：顺手也把他翻到那一天，
       面板背后那张照片才对得上（Scenery 跟的是 state.date）。 */
  const qNames = new URLSearchParams(location.search).get("names") || "";
  if (/^\d{4}-\d{2}-\d{2}$/.test(qNames) || qNames === "1") {
    if (qNames !== "1" && qNames !== state.date) {
      state.date = qNames;
      await loadDay();
    }
    const st0 = await nameProbe(state.date);
    if (st0 && st0.items && st0.items.length) nameShow(st0);
  }

  watchFresh();        // 此后样式一改，服务端会推一声，页面自己刷新

  /* 补全提醒：每分钟问一次"到点了没有"（服务端按 fill_time 判，前端不记时）。
     ★ 为什么用轮询不用 SSE：到点是个**时间**事件，不是文件变化；SSE 那条线
       现在只推"样式改过了"。一分钟问一次、每次一个几百字节的 JSON，
       比另开一条长连接省事得多。
     fillPending 也搭这趟车：他点了通知、窗口被提到前面，万一 focus 事件没到
     （比如窗口本来就在前台的另一块屏幕上），最迟一分钟也能接上。
     ★ 小窗（MINI）不跑这一趟：它只负责把那一张卡摆在桌上，提醒是托盘的事。 */
  if (!MINI) setInterval(() => { fillPoll(); fillPending(); nameCatchUp(); namePending(); }, 60000);

  /* 托盘点了通知会把窗口提到前面 —— 那一刻就该补上，别等下一分钟。
     ★ 只听 window 的 focus（整个窗口），不是输入框的 focus：
       在页面上点来点去不该反复触发它。 */
  window.addEventListener("focus", () => { fillSettle(); fillPending(); nameCatchUp(); namePending(); });
})();
