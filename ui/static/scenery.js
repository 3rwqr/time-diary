/* ============================================================
   整页远景：每天一张固定的照片 + 视差（2026-11-01 傍晚，用户提的）

   用户的原话：
     「帮我实现视差滚动效果：多层背景，越远的图层移动速度越慢；前景界面
      正常滚动，远景图层跟着做微弱的同向偏移，模仿空洞骑士的背景视差效果。」
     「红色矩形的区域不要模糊了，把 F:\时间日记\img\背景 这个路径中的图片
      放到上面，作为远图层当做背景，这里的图片只选一张进行使用，每天是从中
      随机选择一张……以后再打开这一天的时候背景也是这个不会再次随机生成。」

   —— 两件事，一件是"用哪张图"，一件是"这张图怎么动"。

   ① 用哪张图：问服务端 /api/scenery?date=…。服务端第一次问就随机选一张
      记进 data/scenery.json，同一天再来问永远是同一张（见 server.py 的
      scenery_pick）。这里只管把它贴上去。
      ★ 为什么不由前端随机：前端没有"昨天用过哪张"的记忆，一天打开三次
        就会换三张。要"选定之后不换"，只能存在磁盘上。

   ② 怎么动：见下面「视差」。抄的和没抄的写在那一节。

   参考（都是查过的现成做法，不是凭空想的）：
   · CSS 的 `animation-timeline: scroll()`（Chrome/Edge 115+）是现在最省事的
     写法：把 transform 的关键帧绑到滚动进度上，浏览器在合成线程跑。
     **这里没用**，理由很硬：它要求被动画的元素在滚动容器**里面**，
     而整页背景是 body 的伪元素，滚动容器是 .page（嵌套滚动，html/body 是
     overflow:hidden）。用 scroll(nearest) 也够不到 —— 那是"最近的祖先滚动
     容器"，body::before 的祖先里没有 .page。
   · 所以用各家文档都给的**降级方案**：passive 的 scroll 监听 + requestAnimationFrame
     + 只改 transform（不碰 top / margin / background-position）。
     三条都抄了：passive、一帧只算一次、只动 transform。
   · prefers-reduced-motion：系统开了"减少动效"就不动（用户这一套界面里
     本来就尊重这个开关，见 styles.css 的无障碍段落）。
   · 幅度：参考里给的经验值是"速度差 0.2–0.5 看起来自然，超过 0.7 会晕"。
     这里远景约 0.085 屏高、中景约 0.16 屏高，两层差不到 2 倍 ——
     用户要的是"微弱"，不是"炫技"。动得多一点就成了卡片在飘，不是背景在退。

   ★ 方向为什么是"往上"：
     往下滚时前景（卡片）在屏幕上往上走。越远的东西跟得越慢，所以远景也
     往上走、只是走得少。滚到底时远景一共只挪了 60 像素左右 —— 这就是
     「同向、更慢」。反过来（远景往下走）是另一种视差（镜头在拉远），
     不是用户要的那种。
   ============================================================ */
(function () {
  "use strict";

  const root = document.documentElement;

  /* 各层"跟多快"。0.10 = 每滚 100px，这一层自己走 10px（前景是 100px，1×）。
     越小 = 越远。★ 这两个数一动，styles.css 里 body::before / ::after 的
     bottom 负值也要跟着看：那一圈负 inset 是留给它们"往上走出去"的余量，
     余量比最大位移小，滚到底就会在屏幕底边露一条缝。 */
  const FAR_RATE = 0.10;
  const MID_RATE = 0.18;
  const FAR_MAX = 150;     // 上限：一天特别长时不至于把照片推出画面
  const MID_MAX = 260;

  /* ---------- 一、今天的照片是哪张 ---------- */

  let want = "";        // 当前要显示的日期
  let shown = "";       // 已经贴上去的照片地址
  let shownDay = "";    // 那张照片对应的是哪一天
  let seq = 0;          // 只认最后一次请求：连点翻页时晚到的旧结果必须丢掉
  let swapTimer = 0;

  const isPhoto = () => root.dataset.theme === "photo";

  const todayKey = () => {
    const d = new Date();
    const p = n => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
  };

  /* 一天的图只问一次。2026-11-02 深夜起，这个响应里除了整页那一张，
     还带着总结区两张卡各自的图（server.py 的 SCENERY_SLOTS）。
     不缓存的话：整页问一次、两张卡各问一次 = 三次请求。
     账本里还是那三张（服务端按天记账），只是白跑两趟。

     只留最近 12 天：翻一个月的老日子时别把内存堆成一叠。 */
  const dayCache = new Map();     // day -> 响应体
  const inflight = new Map();     // day -> 还没回来的 Promise

  function fetchDay(day) {
    if (dayCache.has(day)) return Promise.resolve(dayCache.get(day));
    if (inflight.has(day)) return inflight.get(day);
    const p = fetch("/api/scenery?date=" + encodeURIComponent(day),
                    { cache: "no-store" })
      .then(res => {
        if (!res.ok) throw new Error(String(res.status));
        return res.json();
      })
      .then(data => {
        dayCache.set(day, data);
        if (dayCache.size > 12) dayCache.delete(dayCache.keys().next().value);
        return data;
      })
      .finally(() => inflight.delete(day));
    inflight.set(day, p);
    return p;
  }

  async function load(day) {
    want = day;
    if (!day || !isPhoto()) return;
    const my = ++seq;
    let data;
    try {
      data = await fetchDay(day);
    } catch (e) {
      return;            // 拿不到就保持现状：CSS 里还有一块兜底色，不至于白闪
    }
    if (my !== seq) return;              // 期间又翻了页，这个结果已经过时
    if (!data || !data.url) return;      // 这个文件夹里一张图都没有：保持兜底色

    /* 换图时让新的从暗处浮上来。原来是"换时段"触发（tod.js），
       现在背景按天走，改成"换天"触发 —— 逻辑没变，触发条件挪了。 */
    if (shown && shown !== data.url) {
      root.classList.remove("bg-swap");
      void root.offsetWidth;             // 强制回流，同名动画才肯重新播
      root.classList.add("bg-swap");
      clearTimeout(swapTimer);
      swapTimer = setTimeout(() => root.classList.remove("bg-swap"), 820);
    }
    shown = data.url;
    shownDay = day;
    root.style.setProperty("--page-img", `url("${data.url}")`);
    measure(data.url, lum => {
      root.style.setProperty("--pv", pageVeil(lum).toFixed(3));
    });
  }

  /* ---------- 一·二、照片多亮 → 纱要多浓 ----------

     原来这层浓度是按"每个时段一张固定图"逐张量出来的（slots.js 的 veil），
     现在每天随机一张，只能按这张图自己算。
     算一次就够：缩到 32×32 取平均亮度，代表整张图足够准，
     而且这是本地图、同源，canvas 读得动。

     ★ 两种纱，两套系数，别混用：
       · 整页那张要"看得见照片"，所以压得客气（0.06–0.62）；
       · 卡片上的照片是**垫在字后面**的，而且是一整段正文压在上面，
         所以要压得狠（0.34–0.78）。卡片用整页那套系数，白字会直接化掉。 */

  const DEFAULT_LUM = 0.45;        // 量不出来时按中等亮度算，别留一张空卡
  const lumCache = new Map();      // url -> 0..1

  function pageVeil(lum) {
    return Math.min(0.62, Math.max(0.06, 0.06 + lum * 1.05));
  }
  /* 卡片那层纱。★ 第一版写的是 `0.34 + lum*0.95`，实测把暗图压成了黑块：
     这个文件夹里的九张图亮度在 0.15–0.67 之间（measured，32×32 平均），
     最暗那张（银河）本来就只有 .15，再加 .48 的纱等于把它涂掉。
     现在改成"从暗图几乎不压开始往上加"：
       .15 → .14    .41 → .48    .67 → .82
     换算成白字的底：.136 / .237 / .162 —— 最亮的那张也还压得住，
     暗图则能看清是张照片（这一层要的是"照片垫在字后面"，不是"糊成一块色"）。 */
  function cardVeil(lum) {
    return Math.min(0.82, Math.max(0.14, 0.14 + (lum - 0.15) * 1.30));
  }

  /** 量一张图有多亮。同址只量一次（卡片翻来覆去就那九张）。
   *  ★ 量不出来也要回调 —— 否则那张卡永远等不到"显出来"的那一步。 */
  function measure(url, cb) {
    if (!url) { cb(DEFAULT_LUM); return; }
    if (lumCache.has(url)) { cb(lumCache.get(url)); return; }
    const im = new Image();
    im.onload = () => {
      const N = 32;
      const c = document.createElement("canvas");
      c.width = c.height = N;
      const g = c.getContext("2d");
      if (!g) { cb(DEFAULT_LUM); return; }
      g.drawImage(im, 0, 0, N, N);
      let sum = 0;
      try {
        const d = g.getImageData(0, 0, N, N).data;
        for (let i = 0; i < d.length; i += 4) {
          sum += (0.2126 * d[i] + 0.7152 * d[i + 1] + 0.0722 * d[i + 2]) / 255;
        }
      } catch (e) {
        cb(DEFAULT_LUM);              // 读不到像素就算了，用 CSS 里的兜底浓度
        return;
      }
      const lum = sum / (N * N);
      lumCache.set(url, lum);
      cb(lum);
    };
    im.onerror = () => cb(DEFAULT_LUM);
    im.src = url;
  }

  /* ---------- 一·三、总结区那两张卡的底图（2026-11-02 深夜） ----------

     用户：「把新增一条和日记分开，分成两个框，这两个框后面的背景也是随机的，
     是从 F:\时间日记\img\背景 这个路径下随机选的」。

     ★ 由谁来贴：app.js 只管把卡片建出来、然后调 Scenery.paintCard(el, slot)。
       图的来源、一天的缓存、纱的浓度，全在这一支里 ——
       否则 app.js 也要学会 fetch /api/scenery，同一件事就两处写了。

     ★ 为什么只有照片主题（时光集）贴：照片是这个主题的语言，
       另外两套（浅色 / 深色）根本没有整页照片，卡片里塞一张照片
       会像贴错地方的贴纸。那两套里这两张卡就是普通卡片（见 styles.css）。 */

  let cardEls = [];      // [{el, slot}]，换回照片主题时要重贴一遍

  function paintCard(el, slot) {
    if (!el) return;
    el.dataset.slot = slot;
    cardEls = cardEls.filter(c => c.el.isConnected);
    cardEls.push({ el, slot });
    applyCard(el, slot);
  }

  async function applyCard(el, slot) {
    if (!el.isConnected) return;
    if (!isPhoto()) {                    // 别的主题：把上一张贴的撤掉
      el.classList.remove("is-ready");
      el.style.removeProperty("--card-img");
      return;
    }
    let data;
    try {
      data = await fetchDay(want || todayKey());
    } catch (e) {
      return;                            // 拿不到就保持卡片自己的底，不要空框
    }
    const url = (data && data.cards && data.cards[slot]) || "";
    if (!url || !el.isConnected) return;
    el.style.setProperty("--card-img", `url("${url}")`);
    measure(url, lum => {
      if (!el.isConnected) return;
      el.style.setProperty("--veil", cardVeil(lum).toFixed(3));
      el.classList.add("is-ready");
    });
  }

  /* ---------- 二、视差 ---------- */

  let raf = 0;

  function set(far, mid) {
    root.style.setProperty("--plx-far", far.toFixed(1) + "px");
    root.style.setProperty("--plx-mid", mid.toFixed(1) + "px");
  }

  function frame() {
    raf = 0;
    if (!isPhoto() || reduce()) { set(0, 0); return; }
    /* 滚动的是 .page（html/body 是 overflow:hidden），而且只有 .active 那个在滚：
       记录页和设置页各滚各的，换页之后要按新那一页重新算。 */
    const page = document.querySelector(".page.active");
    if (!page) { set(0, 0); return; }
    /* 位移 = 滚动距离 × 速度比，**不是**按"滚到百分之几"算。
       两种都试过：按进度算，长的一天（40 条、能滚 1800px）里远景总共只走
       60px，摊到每一屏只有 3% —— 肉眼看不出在动，等于白做；按距离算，
       滚一屏它走 45px，一屏之内就能感觉到"背景比卡片慢半拍"。
       上限是防呆：一天特别长时不至于把照片整个推出去。 */
    const y = page.scrollTop;
    set(-Math.min(y * FAR_RATE, FAR_MAX), -Math.min(y * MID_RATE, MID_MAX));
  }

  const queue = () => { if (!raf) raf = requestAnimationFrame(frame); };
  /* 系统"减少动效"开关。★ 缓存成一个 MediaQueryList，不在每一帧里新建
     （每帧 matchMedia 是白扔一次对象）；开关一动就重算一次，不用等下一次滚动。 */
  const RM = window.matchMedia("(prefers-reduced-motion: reduce)");
  const reduce = () => RM.matches;
  if (RM.addEventListener) RM.addEventListener("change", queue);

  /* ---------- 三、接线 ---------- */

  function bind() {
    // passive：滚动时绝不阻塞滚动本身（这是这类效果流畅的前提）
    for (const p of document.querySelectorAll(".page")) {
      p.addEventListener("scroll", queue, { passive: true });
    }
    window.addEventListener("resize", queue);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) queue(); });
  }

  window.Scenery = {
    /** 换到某一天。app.js 的 loadDay() 里调 —— 那是所有翻页的唯一入口 */
    setDate(day) {
      if (day === want) return;
      load(day);
    },
    /** 内容高度变了（刷新、换页、改完一条记录）之后重算一次 */
    refresh: queue,
    /** 给总结区的一张卡贴当天的照片（slot: "diary" / "add"，和 server 的 SCENERY_SLOTS 对得上） */
    paintCard,
  };

  /* 配色切回"时光集"时把照片贴回来（别的主题下这层是关掉的）。
     用 MutationObserver 而不是让设置页来通知：换配色是纯前端的事，
     不该为了背景去改设置页的代码。
     ★ 判据是"**照片对应的那天**和当前这几天对不对得上"，不是"有没有贴过图"：
       在深色主题下翻到别的日子（那时是直接 return 的），再切回时光集会
       贴着一张旧日子的照片 —— 看着像"换天不生效"。
     ★ 卡片也得跟着重贴一遍：它们贴图靠的是内联的 --card-img，不是 CSS，
       不重贴的话，切回照片主题那张卡还是光板。 */
  new MutationObserver(() => {
    if (isPhoto() && shownDay !== want) load(want || todayKey());
    cardEls = cardEls.filter(c => c.el.isConnected);
    for (const c of cardEls) applyCard(c.el, c.slot);
    queue();
  }).observe(root, { attributes: true, attributeFilter: ["data-theme"] });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => { bind(); load(todayKey()); });
  } else {
    bind();
    load(todayKey());
  }
})();
