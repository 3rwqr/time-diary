/* ============================================================
   日历浮层：对 vanilla-calendar-pro 的一层薄封装。

   对外只有这几个口子（app.js 只用这些）：
     CalendarPopup.mount({ onPick })   一次性初始化
     CalendarPopup.open(dateKey, 锚点)  打开并定位到锚点下方
     CalendarPopup.close()             关闭
     CalendarPopup.setMarks([日期...])  给有记录的日期加小圆点
     CalendarPopup.setTheme('dark')    跟随界面主题

   ★ 解耦点：外部完全不知道底下是 vanilla-calendar-pro。
     换成别的日历库，只要这几个方法的行为不变，改这一个文件就够了。
   ============================================================ */

const CalendarPopup = (() => {
  let cal = null;
  let popEl = null;
  let mountEl = null;
  let onPick = () => {};
  let onMonthChange = () => {};
  let marks = new Set();
  let lastYm = null;

  /** 当前日历显示的是哪个月（'YYYY-MM'）。两个字段都是 0 起算的月份。 */
  function ymOf(self) {
    const ctx = self && self.context;
    if (!ctx || ctx.selectedYear == null || ctx.selectedMonth == null) return null;
    return `${ctx.selectedYear}-${String(ctx.selectedMonth + 1).padStart(2, "0")}`;
  }

  // 中文文案放在这里，不散在代码里
  const LOCALE = {
    months: {
      long: ["1 月", "2 月", "3 月", "4 月", "5 月", "6 月",
             "7 月", "8 月", "9 月", "10 月", "11 月", "12 月"],
      short: ["1月", "2月", "3月", "4月", "5月", "6月",
              "7月", "8月", "9月", "10月", "11月", "12月"],
    },
    weekdays: {
      long: ["星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六"],
      short: ["日", "一", "二", "三", "四", "五", "六"],
    },
  };

  const themeOf = () => document.documentElement.dataset.theme || "dark";

  /** 一次性初始化。必须在 DOM 和组件脚本都就绪后调用。 */
  function mount(opts = {}) {
    popEl = document.getElementById("calPop");
    mountEl = document.getElementById("calMount");
    if (!popEl || !mountEl) return false;

    const api = window.VanillaCalendarPro;
    if (!api || !api.Calendar) {
      console.warn("[日历] 组件没加载成功，退回到不能选日期");
      return false;
    }
    onPick = opts.onPick || (() => {});
    onMonthChange = opts.onMonthChange || (() => {});

    cal = new api.Calendar("#calMount", {
      selectedTheme: themeOf(),
      locale: LOCALE,
      firstWeekday: 0,          // 周日开头，跟原来一致
      displayDatesOutside: true, // 显示上下月的日期，方便连着翻
      enableJumpToSelectedDate: true,
      enableMonthChangeOnDayClick: false,
      animation: false,          // 动画我们自己在 CSS 里做
      selectedDates: [],

      // 点哪一天 → 通知外面，并关掉浮层
      onClickDate: (self, event) => {
        const el = event.target.closest("[data-vc-date]");
        const key = el?.dataset.vcDate || String(self.context.selectedDates[0] || "");
        if (!key) return;
        close();
        onPick(key);
      },

      // 每画一个日期格子都会被叫一次：顺手把"有记录"的点加上
      onCreateDateEls: (self, dateEl) => {
        if (marks.has(dateEl.dataset.vcDate)) dateEl.classList.add("td-has");
      },

      // 翻到别的月份了 → 让外面去取那个月的记录，再回来补点。
      // 不这么做的话，只有「打开时那一月」有圆点，翻过去全是空白，
      // 就看不出哪天有记录了 —— 而「翻着看哪天记了东西」正是日历的用处。
      onUpdate: self => {
        const ym = ymOf(self);
        if (ym && ym !== lastYm) {
          lastYm = ym;
          onMonthChange(ym);
        }
      },
    });
    cal.init();

    // 点外面就关
    document.addEventListener("click", e => {
      if (!popEl.classList.contains("open")) return;
      if (popEl.contains(e.target)) return;
      if (e.target.closest("#dateBtn")) return;   // 按钮自己处理开关
      close();
    });
    document.addEventListener("keydown", e => {
      if (e.key === "Escape") close();
    });
    window.addEventListener("resize", () => {
      if (popEl.classList.contains("open")) place(anchor);
    });

    return true;
  }

  let anchor = null;

  /** 把浮层放到锚点正下方；右边放不下就往左收，下面放不下就翻上去。 */
  function place(anchorEl) {
    if (!anchorEl || !popEl) return;
    const r = anchorEl.getBoundingClientRect();
    const w = popEl.offsetWidth;
    const h = popEl.offsetHeight;
    const gap = 8;
    const pad = 10;

    let left = r.left;
    if (left + w > window.innerWidth - pad) left = window.innerWidth - pad - w;
    if (left < pad) left = pad;

    let top = r.bottom + gap;
    if (top + h > window.innerHeight - pad) {
      top = r.top - gap - h;               // 下面不够，翻到上面
      if (top < pad) top = pad;            // 都很挤就贴顶
    }

    popEl.style.left = `${Math.round(left)}px`;
    popEl.style.top = `${Math.round(top)}px`;
  }

  function open(dateKey, anchorEl) {
    if (!cal) return;
    anchor = anchorEl;

    // 先设选中日期，再显示，避免出现"先显示旧月份再跳"的闪动
    cal.set({ selectedDates: [dateKey] }, { dates: true, month: true, year: true });

    popEl.classList.add("open");
    popEl.setAttribute("aria-hidden", "false");
    place(anchorEl);
  }

  function close() {
    if (!popEl) return;
    popEl.classList.remove("open");
    popEl.setAttribute("aria-hidden", "true");
  }

  function isOpen() {
    return !!popEl && popEl.classList.contains("open");
  }

  function toggle(dateKey, anchorEl) {
    if (isOpen()) close();
    else open(dateKey, anchorEl);
  }

  /** 有记录的日期集合。传 null 表示清空。 */
  function setMarks(list) {
    marks = new Set(list || []);
    if (cal) cal.update({ dates: true });   // 重画日期格子，标记才会更新
  }

  function setTheme(theme) {
    if (!cal) return;
    cal.set({ selectedTheme: theme });
  }

  return { mount, open, close, toggle, isOpen, setMarks, setTheme };
})();
