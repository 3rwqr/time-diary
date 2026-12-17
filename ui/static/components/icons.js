/* ============================================================
   图标：把 vendor/lucide/icons.js 里的图形数据变成 SVG 元素。

   业务代码里只写 <span data-icon="calendar-days"></span>，
   具体 SVG 路径不出现。换图标库只改这个文件。

   图标来自 Lucide（ISC 许可）。数据由 tools/build_icons.py 从官方
   SVG 里自动提取，不手写 path。
   ============================================================ */

const Icon = (() => {
  /* 白名单之外补的几个形状。
     vendor/lucide/icons.js 是 tools/build_icons.py 按白名单生成的（只挑了
     界面真正用到的十几个），下面这几个不在里面。
     这里不手改生成物，而是**在读取时垫一层**：EXTRA 优先级低于官方数据，
     将来白名单里真加了同名图标，官方那份会自动盖掉这里的临时版本。 */
  const EXTRA = {
    /* 叉号：删掉一条记录用。Lucide 里叫 x，两条对角线而已 ——
       官方 SVG 目录不在手边时，这里先垫一个形状完全一样的。
       （白名单里以后真加了 x，官方那份会盖掉这里，见下面的 Object.assign） */
    x: [
      { t: "path", a: { d: "M18 6 6 18" } },
      { t: "path", a: { d: "m6 6 12 12" } },
    ],
    /* 摊开的书：设置页「日记」那张卡片的图标（2026-11-02）。
       白名单里没有它，同 x 的待遇 —— 形状照抄 Lucide 的 book-open。 */
    book: [
      { t: "path", a: { d: "M12 7v14" } },
      { t: "path", a: { d: "M3 18a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h5a4 4 0 0 1 4 4 4 4 0 0 1 4-4h5a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1h-6a3 3 0 0 0-3 3 3 3 0 0 0-3-3z" } },
    ],
    /* 放大镜：左栏「搜索」那个按钮（2026-11-08）。白名单里没有它，
       同 x 的待遇 —— 形状照抄 Lucide 的 search（一个圆 + 一根斜柄）。 */
    search: [
      { t: "circle", a: { cx: "11", cy: "11", r: "8" } },
      { t: "path", a: { d: "m21 21-4.3-4.3" } },
    ],
  };
  const SHAPES = Object.assign({}, EXTRA, window.LUCIDE || {});

  /** 造一个 SVG 元素。size 是像素，颜色跟 currentColor（也就是父元素文字色）。 */
  function make(name, size = 16) {
    const shapes = SHAPES[name];
    const NS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(NS, "svg");

    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", size);
    svg.setAttribute("height", size);
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "2");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    svg.classList.add("ico");

    if (!shapes) {
      // 名字写错时不要抛异常把整个界面搞挂，留个空占位
      console.warn(`[图标] 没有叫 "${name}" 的图标`);
      return svg;
    }

    for (const s of shapes) {
      const node = document.createElementNS(NS, s.t);
      for (const [k, v] of Object.entries(s.a)) node.setAttribute(k, v);
      svg.appendChild(node);
    }
    return svg;
  }

  /** 把页面上所有 data-icon 的占位元素填上真图标。 */
  function fill(root = document) {
    root.querySelectorAll("[data-icon]").forEach(el => {
      const name = el.dataset.icon;
      if (!name || el.dataset.iconDone) return;
      // 尊重元素自身的字号设定：有 data-icon-size 就用，否则 16
      const size = Number(el.dataset.iconSize) || 16;
      el.appendChild(make(name, size));
      el.dataset.iconDone = "1";
    });
  }

  return { make, fill };
})();
