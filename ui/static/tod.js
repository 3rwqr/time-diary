/* ============================================================
   按一天里的**真实时间**调色（time of day，下面简称 tod）。

   参考了两个现成的做法：
   · COSTA Colour System（costawork.app/articles/colour-system）：
     钉 6 个「小时锚点」，相邻锚点之间线性插值，每分钟重算一次，
     并且在 <head> 里用一段同步脚本先写变量，保证首帧就是对的颜色、不闪。
     这三点我全抄了，连「0 点和 24 点必须是同一个颜色」这条也抄了 ——
     否则半夜跨日那一下颜色会跳一下。
   · Gemeos 的「按时间段换主色」：分段给名字（清晨/上午/正午/黄昏…）。
     只抄了「给每一段起个中文名」，因为这里要把它显示在页面上，
     让人一看就知道"为什么现在是这个颜色"。

   为什么是插值、不是切档：
   切档会在整点那一刻"啪"地换一套色，像主题崩了。插值是从这一刻起
   每秒都在慢慢挪，一天走下来是连续的光色变化，中间没有任何一下突变。

   色相怎么定：只钉**一个**色相（开始时间），另外两个由它加固定角度得出
   —— 结束 = +75°，时长 = +150°（对面）。
   为什么不各钉各的：四个色各自插值时，某些时刻会撞到同一片色域
   （正午那个金色最容易和橙、黄绿糊成一团）。固定角度差 = 永远等距，
   任何时刻都分得开。
   ============================================================ */
(function () {
  "use strict";

  /* 小时 → 色相。选色的依据是"那个时刻的自然光"：
     夜是靛蓝，天光是橙红，白天是晴空蓝，正午偏金，黄昏是玫红，入夜转紫。 */
  const STOPS = [
    [0,  "深夜", 238],   // 靛蓝夜空
    [4,  "凌晨", 258],   // 将晓的紫
    [6,  "清晨", 18],    // 低角度的暖光
    [9,  "上午", 198],   // 晴空
    [12, "正午", 46],    // 偏金的白光
    [15, "午后", 30],    // 暖橙
    [18, "黄昏", 345],   // 暮色玫红
    [21, "入夜", 278],   // 暮紫
    [24, "深夜", 238],   // 回到起点：跨日不许跳色
  ];

  /* 结束时间、使用时长各自的色相偏移（相对开始时间）。
     为什么不用"对面"那种 +150°：色环上离得越远越分得开，但也越像两件不相干的事。
     试过 +150°，黄昏那一段会变成"玫红 + 绿色"，看着很冲（像圣诞）。
     取 ±70，还是同一个色温里的三个色，既分得开又不打架。
     ★ 这三个数字是**整页颜色的性格**，改它等于改整套配色，不要随手调。 */
  const OPEN = -70;   // 结束时间
  const DUR = 70;     // 使用时长

  /* 色相是环形的，插值要走"近的那一边"，不然 345° → 18° 会绕一大圈
     从 200° 一路扫过去，中间那段颜色根本不属于这两个时刻。 */
  const arc = (a, b) => ((b - a) % 360 + 540) % 360 - 180;

  function at(hour) {
    for (let i = 0; i < STOPS.length - 1; i++) {
      const [h0, n0, x0] = STOPS[i];
      const [h1, n1, x1] = STOPS[i + 1];
      if (hour >= h0 && hour < h1) {
        const t = (hour - h0) / (h1 - h0);
        /* 名字取**这一段的起点锚**，不按中点切。
           按 t<0.5 切的话，10:30 会被叫成"正午"（离中午还有一个半小时），
           而按起点算，9–12 整段都叫"上午" —— 人报时的习惯就是这样。 */
        return { hue: (x0 + arc(x0, x1) * t + 360) % 360, name: n0 };
      }
    }
    return { hue: STOPS[0][2], name: STOPS[0][1] };
  }

  const pad = n => String(n).padStart(2, "0");

  /* 写变量 + 把页面上要显示"现在几点、什么时段"的地方一起更新。
     变量只有一个色相来源：饱和度和明度放在 CSS 里（两套主题各一套），
     所以切亮/暗主题时这里一行都不用重算。 */
  function tick() {
    const now = new Date();
    // 调试用：?tod=18.5 假装现在是 18:30（截图核对不同时段用，正常使用不受影响）
    const q = parseFloat(new URLSearchParams(location.search).get("tod"));
    const hour = isNaN(q) ? now.getHours() + now.getMinutes() / 60 : Math.min(23.99, Math.max(0, q));
    const { hue } = at(hour);
    const root = document.documentElement;

    /* ★ 2026-11-01 傍晚：整页背景**不再**由这里管。
       原来这里是"到哪一段就换哪张照片"，现在照片按**天**走（每天一张、
       当天固定），换图那件事连同淡入动画一起搬到了 scenery.js。
       这里只留下 slot.name —— 总结区那个「黄昏 · 18:42」的标签还用它。
       ★ 两处都不要，别只删一处：--page-img 留着会跟 scenery.js 抢同一个变量，
         谁最后写谁赢，表现是"翻了一天日历背景没变"。 */
    const slot = window.Slots ? window.Slots.at(hour) : null;
    const name = slot ? slot.name : at(hour).name;

    root.style.setProperty("--tod-h", hue.toFixed(1));
    root.style.setProperty("--tod-h2", ((hue + OPEN) % 360).toFixed(1));
    root.style.setProperty("--tod-h3", ((hue + DUR) % 360).toFixed(1));

    // 总结区那个小标签：「黄昏 · 18:42」。它就是这一页配色的出处 ——
    // 没有它，换了个颜色也没人知道为什么。
    // 用 data-tod 而不是只写死文字：总结区每次重画都会新建这个元素，
    // 这里按类名找回来填，重画一百次也还是对的。
    const clock = pad(now.getHours()) + ":" + pad(now.getMinutes());
    for (const n of document.querySelectorAll(".tod-chip")) {
      n.dataset.tod = name;
      n.textContent = name + " · " + clock;
    }
    for (const n of document.querySelectorAll("[data-tod-clock]")) n.textContent = clock;
  }

  /* 每分钟一次。整点前后最多差 59 秒，人眼看不出来 ——
     这一分钟的颜色变化本来就只有 0.3°，每秒重算纯属浪费电。 */
  setInterval(tick, 60 * 1000);

  /* 从别的窗口切回来时补一次：定时器在后台会被浏览器降频甚至暂停，
     切回来可能还是半小时前那个颜色。 */
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) tick();
  });

  window.TimeOfDay = { tick };

  tick();   // ★ 这个文件在 <head> 里、在 CSS 之前**同步**执行（不是 defer），
            //   所以第一帧画出来就已经是对的颜色，不会先绿一下再变成紫。
})();
