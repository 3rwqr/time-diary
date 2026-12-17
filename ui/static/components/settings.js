/* ============================================================
   设置页：按 /api/config 下发的 schema 自动生成控件。

   它不知道「有哪些设置」——那全在 ui/config_schema.py 里。
   这里只认七种 type：enum / number / bool / text / secret / tags / readonly，
   加一种新设置，这个文件一行都不用改。

   三层分工：
     1. ui/config_schema.py   有哪些项、什么类型、什么范围（数据源）
     2. 这个文件              按 type 选控件、提交、显示结果（行为）
     3. styles.css 的 .set*   长什么样（样式）

   写入：POST /api/config  {键: 新值} —— 只传改动的那个键，
   服务端校验后原子写回 config\config.json。
   ============================================================ */

const SettingsPage = (() => {

  const ctx = {
    values: {},
    effective: {},      // 采集器手上正在用的值（服务端下发），用来算"哪几项还没生效"
    schema: { sections: [], groups: [], fields: [] },
    hooks: {},          // onApply(key, value) / onRestarted()
    pending: new Set(), // 改了、但还没重启、所以还没生效的键
  };
  let toastTimer = null;
  let actState = "idle";   // idle | dirty | busy | done | failed
  // 退路：服务端没给"采集器手上的值"时（多半是采集器还是旧版、没写留痕文件），
  // 就拿进页面那一刻的值当基准。宁可粗略，也不能改了却不提示。
  let localBase = null;

  /* ---------------- 小工具 ---------------- */

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  function fmtDur(sec) {
    sec = Number(sec) || 0;
    if (sec <= 0) return "已关闭";
    if (sec < 60) return `${Math.round(sec)} 秒`;
    const m = sec / 60;
    if (m < 60) return Number.isInteger(m) ? `${m} 分钟` : `${m.toFixed(1)} 分钟`;
    const h = Math.floor(m / 60), rm = Math.round(m % 60);
    return rm ? `${h} 小时 ${rm} 分钟` : `${h} 小时`;
  }

  async function req(payload) {
    const res = await fetch("/api/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      cache: "no-store",
      body: JSON.stringify(payload),
    });
    let data = null;
    try { data = await res.json(); } catch (e) { /* 下面统一报错 */ }
    if (!res.ok) throw new Error((data && data.error) || `保存失败（${res.status}）`);
    return data;
  }

  function toast(msg, isErr) {
    let t = document.getElementById("setToast");
    if (!t) {
      t = el("div", "settoast");
      t.id = "setToast";
      document.body.appendChild(t);
    }
    t.textContent = msg;
    t.classList.toggle("is-err", !!isErr);
    t.classList.add("is-on");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.remove("is-on"), isErr ? 3600 : 1500);
  }

  /* ---------------- 保存 ----------------
     ok / fail 是可选回调：控件自己负责回滚显示。 */

  // 记住每个键最近一次下发出去的值，避免同一个值让外面重复刷新两次
  const notified = new Map();
  function notify(key, value) {
    const prev = notified.get(key);
    notified.set(key, value);
    if (prev === value) return;
    if (ctx.hooks.onApply) ctx.hooks.onApply(key, value);
  }

  function save(key, value, ok, fail) {
    req({ [key]: value })
      .then(d => {
        ctx.values = d.values;
        notify(key, d.values[key]);       // 以服务端规范化后的值为准
        // 「待生效」由服务端算：它拿当前配置和采集器开工时读到的值比。
        // 所以改回原样之后这里自然就空了 —— 不能自己拿"改过没有"当判据。
        syncPending(d);
        paintAction();
        paintPending();

        const f = field(key);
        if (ctx.pending.has(key)) {
          toast("已保存，点「保存并重启」才生效");
        } else if (f && f.apply === "restart") {
          toast("已改回原来的值，不用重启了");
        } else {
          toast("已保存");
        }
        if (ok) ok(d.values[key]);
      })
      .catch(e => {
        toast(e.message, true);
        if (fail) fail(e.message);
      });
  }

  function field(key) {
    return (ctx.schema.fields || []).find(f => f.key === key);
  }

  /* ---------------- 「哪几项还没生效」 ----------------
     判据只有一个：现在这一项的值，和采集器正在用的值不一样。
     所以 300 → 315 → 300 改回原样之后，这里自然就空了 —— 不是"改过就算"。

     正常情况这个判断由服务端做（它读得到采集器开工时留下的配置快照）。
     服务端没这份快照时，退回到"进页面那一刻的值"当基准。 */

  function sameVal(a, b) {
    if (Array.isArray(a) && Array.isArray(b)) {
      const norm = x => x.map(v => String(v).trim().toLowerCase()).sort();
      return JSON.stringify(norm(a)) === JSON.stringify(norm(b));
    }
    return a === b;
  }

  function calcPending() {
    const base = (ctx.effective && Object.keys(ctx.effective).length) ? ctx.effective : localBase;
    if (!base) return new Set();
    const keys = (ctx.schema.fields || [])
      .filter(f => f.apply === "restart")
      .map(f => f.key);
    return new Set(keys.filter(k => k in base && !sameVal(ctx.values[k], base[k])));
  }

  /** 收到服务端数据后同步一次"待生效"。服务端给了 effective 就以它为准。 */
  function syncPending(d) {
    const eff = (d && d.effective) || null;
    if (eff) ctx.effective = eff;
    const authoritative = eff && Object.keys(eff).length > 0;
    ctx.pending = authoritative ? new Set((d && d.pending) || []) : calcPending();
  }

  /* ---------------- 重启按钮 ----------------
     三态：平时是描边的次要按钮；一旦改了需要重启的项，变成实心主色并挂上
     "n 项待生效"；点下去转圈，成功了打勾两秒再退回去。

     为什么要一个专门的按钮而不是"保存时就自动重启"：重启会把正在计时的
     程序切断重新计时，代价是丢一小段。什么时候付这个代价，得用户自己定。
     */

  function sectionOf(id) {
    return (ctx.schema.sections || []).find(s => s.id === id) || {};
  }

  function paintAction() {
    const sec = sectionOf("restart");
    const act = sec.action || {};
    const btn = document.getElementById("setActBtn");
    const badge = document.getElementById("setActBadge");
    const label = document.getElementById("setActLabel");
    if (!btn || !badge || !label) return;

    const n = ctx.pending.size;
    if (actState !== "busy" && actState !== "done" && actState !== "failed") {
      actState = n > 0 ? "dirty" : "idle";
    }

    btn.classList.toggle("is-dirty", actState === "dirty");
    btn.classList.toggle("is-busy", actState === "busy");
    btn.classList.toggle("is-done", actState === "done");
    btn.classList.toggle("is-failed", actState === "failed");
    btn.disabled = actState === "busy";

    if (actState === "busy") label.textContent = act.busy || "正在重启…";
    else if (actState === "done") label.textContent = act.done || "已重启";
    else if (actState === "failed") label.textContent = act.failed || "重启失败";
    else label.textContent = act.label || "保存并重启";

    badge.hidden = actState !== "dirty";
    if (actState === "dirty") badge.textContent = `${n} ${act.pending || "项改动还没生效"}`;
    btn.title = actState === "dirty" ? (act.note || "") : "";
  }

  function setActState(next) {
    actState = next;
    paintAction();
    if (next === "done" || next === "failed") {
      setTimeout(() => {
        actState = "idle";
        paintAction();
      }, 2000);
    }
  }

  /* 给"待生效"的那几行挂一个小标签：光靠按钮上的数字，用户还得自己找是哪一项 */
  function paintPending() {
    document.querySelectorAll(".setrow[data-key]").forEach(row => {
      const on = ctx.pending.has(row.dataset.key);
      row.classList.toggle("is-pending", on);
      const tag = row.querySelector(".setrow-tag");
      if (tag) tag.hidden = !on;
    });
  }

  async function doRestart() {
    if (actState === "busy") return;
    setActState("busy");
    try {
      const res = await fetch("/api/restart-collector", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        cache: "no-store",
        body: "{}",
      });
      let data = null;
      try { data = await res.json(); } catch (e) { /* 下面统一报错 */ }
      if (!res.ok || !data || !data.ok) {
        throw new Error((data && data.error) || `重启没成功（${res.status}）`);
      }
      ctx.pending.clear();
      ctx.effective = Object.assign({}, ctx.values);   // 重启后采集器手上的就是现在这份
      localBase = JSON.parse(JSON.stringify(ctx.values));
      paintPending();
      setActState("done");
      toast(`记录引擎已按新规则重新开工（${data.sec} 秒）`);
      if (ctx.hooks.onRestarted) ctx.hooks.onRestarted();
    } catch (e) {
      setActState("failed");
      toast(e.message, true);
    }
  }

  /* ---------------- 五种控件 ---------------- */

  function ctlEnum(f) {
    const wrap = el("div", "seg");
    for (const o of f.options || []) {
      const b = el("button", "seg-btn");
      b.type = "button";
      if (o.icon) {
        const i = el("span");
        i.dataset.icon = o.icon;
        i.dataset.iconSize = "14";
        b.appendChild(i);
      }
      b.appendChild(el("span", "", o.label));
      b.setAttribute("aria-pressed", String(ctx.values[f.key] === o.value));
      if (ctx.values[f.key] === o.value) b.classList.add("is-on");

      b.addEventListener("click", () => {
        if (ctx.values[f.key] === o.value) return;
        const prev = ctx.values[f.key];
        // 先切视觉：主题这种要立刻看到效果，不能等请求回来
        [...wrap.children].forEach(x => {
          x.classList.remove("is-on");
          x.setAttribute("aria-pressed", "false");
        });
        b.classList.add("is-on");
        b.setAttribute("aria-pressed", "true");
        ctx.values[f.key] = o.value;
        notify(f.key, o.value);

        save(f.key, o.value, null, () => {
          // 存失败就退回原来的
          [...wrap.children].forEach((x, i) => {
            const on = (f.options[i] || {}).value === prev;
            x.classList.toggle("is-on", on);
            x.setAttribute("aria-pressed", String(on));
          });
          ctx.values[f.key] = prev;
          notify(f.key, prev);
        });
      });
      wrap.appendChild(b);
    }
    Icon.fill(wrap);
    return wrap;
  }

  function ctlNumber(f) {
    const wrap = el("div", "ctl-num");
    const live = el("span", "num-live");
    const inp = el("input", "num-in");
    inp.type = "number";
    inp.inputMode = "numeric";
    inp.min = f.min; inp.max = f.max; inp.step = f.step || 1;
    inp.value = ctx.values[f.key];

    const paintLive = v => {
      live.textContent = (f.fmt === "duration" && Number(v) === 0 && f.zero_label)
        ? f.zero_label
        : (f.fmt === "duration" ? `= ${fmtDur(v)}` : "");
    };
    paintLive(inp.value);

    const commit = () => {
      let v = Number(inp.value);
      if (!Number.isFinite(v)) v = ctx.values[f.key];
      v = Math.round(v);
      if (v < f.min) v = f.min;
      if (v > f.max) v = f.max;
      inp.value = v;
      paintLive(v);
      if (v === ctx.values[f.key]) return;
      const prev = ctx.values[f.key];
      ctx.values[f.key] = v;
      save(f.key, v, saved => {
        ctx.values[f.key] = saved;
        inp.value = saved;
        paintLive(saved);
      }, () => {
        inp.value = prev;
        paintLive(prev);
        ctx.values[f.key] = prev;
      });
    };

    const step = dir => {
      inp.value = Number(inp.value) + dir * (f.step || 1);
      commit();
    };

    const minus = el("button", "step", "−");
    minus.type = "button";
    minus.setAttribute("aria-label", "减少");
    minus.addEventListener("click", () => step(-1));

    const plus = el("button", "step", "+");
    plus.type = "button";
    plus.setAttribute("aria-label", "增加");
    plus.addEventListener("click", () => step(1));

    inp.addEventListener("change", commit);
    inp.addEventListener("blur", commit);
    inp.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); commit(); } });

    wrap.appendChild(minus);
    wrap.appendChild(inp);
    wrap.appendChild(plus);
    if (f.unit) wrap.appendChild(el("span", "unit", f.unit));
    wrap.appendChild(live);
    return wrap;
  }

  function ctlBool(f) {
    const wrap = el("div", "ctl-num");
    const b = el("button", "switch");
    b.type = "button";
    const isOn = () => ctx.values[f.key] === true;
    const paint = () => {
      b.classList.toggle("is-on", isOn());
      b.setAttribute("aria-checked", String(isOn()));
      b.setAttribute("role", "switch");
    };
    paint();
    b.addEventListener("click", () => {
      const prev = isOn();
      ctx.values[f.key] = !prev;
      paint();
      save(f.key, !prev, null, () => { ctx.values[f.key] = prev; paint(); });
    });
    wrap.appendChild(b);
    return wrap;
  }

  function ctlText(f) {
    const inp = el("input", "ctl-text");
    inp.type = "text";
    inp.value = ctx.values[f.key] || "";
    inp.maxLength = f.max_len || 40;
    /* 地址那一类（max_len 给得宽）默认 220px 装不下，尾巴会被切掉 ——
       截断的 URL 看着像填错了，用户第一反应是去改它。
       ★ 只按 max_len 判断，不写死哪几个键：以后再加一个长字段自动就宽。 */
    if ((f.max_len || 40) > 40) inp.classList.add("is-wide");
    inp.title = inp.value;
    inp.addEventListener("change", () => {
      const v = inp.value.trim();
      if (!v || v === ctx.values[f.key]) { inp.value = ctx.values[f.key] || ""; return; }
      const prev = ctx.values[f.key];
      ctx.values[f.key] = v;
      save(f.key, v, saved => { ctx.values[f.key] = saved; inp.value = saved; },
                       () => { inp.value = prev; ctx.values[f.key] = prev; });
    });
    return inp;
  }

  /* API Key 这类东西：password 框 + 一个「显」。
     ★ 它和 text 的区别只有两点：输入时遮住；**允许留空**（留空 = 不再联网）。
       别的行为（改完自动存、存失败退回原值）一模一样，别再写一套。 */
  function ctlSecret(f) {
    const wrap = el("div", "ctl-secret");
    const inp = el("input", "ctl-text");
    inp.type = "password";
    inp.value = ctx.values[f.key] || "";
    inp.maxLength = f.max_len || 200;
    inp.spellcheck = false;
    inp.autocomplete = "off";
    inp.placeholder = "留空 = 不联网";

    const eye = el("button", "ctl-eye", "显");
    eye.type = "button";
    eye.title = "显示 / 隐藏";
    eye.addEventListener("click", () => {
      const hidden = inp.type === "password";
      inp.type = hidden ? "text" : "password";
      eye.textContent = hidden ? "隐" : "显";
    });

    inp.addEventListener("change", () => {
      const v = inp.value.trim();
      if (v === (ctx.values[f.key] || "")) return;
      const prev = ctx.values[f.key] || "";
      ctx.values[f.key] = v;
      save(f.key, v, saved => {
        ctx.values[f.key] = saved;
        inp.value = saved;
        if (!saved) toast("已清空：不填 Key 就不会联网写日记");
      }, () => { inp.value = prev; ctx.values[f.key] = prev; });
    });

    wrap.appendChild(inp);
    wrap.appendChild(eye);
    return wrap;
  }

  function ctlTags(f) {
    const box = el("div", "chips");
    const input = el("input", "chip-in");
    input.type = "text";
    // 前面那个 ＋ 是给人看的"这里可以加东西"，光靠灰字提示太弱（2026-10-29）
    input.placeholder = "＋ 打一个回车就加上";
    input.maxLength = f.max_len || 30;
    const list = () => (ctx.values[f.key] || []).slice();

    const commit = next => {
      const prev = list();
      ctx.values[f.key] = next;
      save(f.key, next, saved => {
        ctx.values[f.key] = saved;
        if (JSON.stringify(saved) !== JSON.stringify(next)) paint();
      }, () => { ctx.values[f.key] = prev; paint(); });
    };

    function paint() {
      box.innerHTML = "";
      const items = list();
      items.forEach((it, i) => {
        const chip = el("span", "chip");
        chip.appendChild(el("span", "chip-t", it));
        const x = el("button", "chip-x", "×");
        x.type = "button";
        x.setAttribute("aria-label", `删除 ${it}`);
        x.addEventListener("click", () => {
          const next = list();
          next.splice(i, 1);
          commit(next);
          paint();
        });
        chip.appendChild(x);
        box.appendChild(chip);
      });
      box.appendChild(input);
    }

    function add() {
      const v = input.value.trim();
      input.value = "";
      if (!v) return;
      const cur = list();
      if (cur.some(x => x.toLowerCase() === v.toLowerCase())) { toast("已经有了", true); return; }
      if (cur.length >= (f.max_items || 60)) { toast(`最多 ${f.max_items || 60} 项`, true); return; }
      const next = cur.concat([v]);
      commit(next);
      paint();
      input.focus();
    }

    input.addEventListener("keydown", e => {
      if (e.key === "Enter") { e.preventDefault(); add(); }
      // 退格删掉最后一个，和常见的标签输入一致
      if (e.key === "Backspace" && !input.value && list().length) {
        const next = list();
        next.pop();
        commit(next);
        paint();
        input.focus();
      }
    });
    input.addEventListener("blur", () => { if (input.value.trim()) add(); });

    // 点空白地方也能开始打字 —— 光标本来就该落到输入框里，
    // 不能让用户去瞄最后那一小截。点标签本身和 × 不算。
    box.addEventListener("mousedown", e => {
      if (e.target === box) { e.preventDefault(); input.focus(); }
    });

    paint();
    return box;
  }

  /* 钟点（2026-11-03 深夜）：23:30、08:00 这种。
     ★ 用系统的 time 控件而不是普通文本框：手机上会直接给时钟盘，
       桌面上也有上下箭头和 24 小时制，省得为"9点""9:5""0905"各写一条提示。
     ★ 空值一律退回原值 —— 清空一个钟点没有意义，只会让那一项变成 undefined，
       后端再退回默认值，用户看到的是"我明明改了它却变回去了"。 */
  function ctlTime(f) {
    const inp = el("input", "ctl-text ctl-time");
    inp.type = "time";
    inp.step = 60;
    inp.value = ctx.values[f.key] || "";
    inp.title = inp.value;
    inp.addEventListener("change", () => {
      const v = (inp.value || "").trim();
      if (!v || v === ctx.values[f.key]) { inp.value = ctx.values[f.key] || ""; return; }
      const prev = ctx.values[f.key];
      ctx.values[f.key] = v;
      save(f.key, v, saved => {
        ctx.values[f.key] = saved;
        inp.value = saved;
        inp.title = saved;
      }, () => { inp.value = prev; ctx.values[f.key] = prev; });
    });
    return inp;
  }

  function ctlReadonly(f) {
    const v = el("div", "setrow-v is-mono");
    v.textContent = String(ctx.values[f.key] ?? "—");
    v.title = String(ctx.values[f.key] ?? "");
    return v;
  }

  const CONTROL = {
    enum: ctlEnum,
    number: ctlNumber,
    bool: ctlBool,
    text: ctlText,
    time: ctlTime,
    secret: ctlSecret,
    tags: ctlTags,
    readonly: ctlReadonly,
  };

  /* ---------------- 渲染 ---------------- */

  /* 一行的长相（2026-11-05 重排）：
        ┌───────────────────────────────────┬──────────────┐
        │ 标题  ?              [待生效]      │    控件       │
        │ 一句话                             │              │
        │ 详细说明（按 ? 才出来，占满整行）                    │
        └───────────────────────────────────┴──────────────┘

     ★ 一句话和详细说明分两处，是这一版的主要改动。原来每条底下压三五行，
       一屏只看得到三四项；现在默认只露一句话，「?」后面才是后果、默认值、坑。 */
  function renderRow(f) {
    const stacked = f.type === "tags";
    const line = el("div", "setrow" + (stacked ? " is-stack" : ""));
    line.dataset.key = f.key;

    const main = el("div", "setrow-main");

    const kline = el("div", "setrow-kline");
    kline.appendChild(el("span", "setrow-k", f.label));

    const shortTxt = f.short || f.hint || "";
    const longTxt = f.hint && f.hint !== shortTxt ? f.hint : "";

    let more = null;
    if (longTxt) {
      const q = el("button", "setrow-q", "?");
      q.type = "button";
      q.setAttribute("aria-expanded", "false");
      q.title = "详细说明";
      q.setAttribute("aria-label", `${f.label}的详细说明`);
      q.addEventListener("click", () => toggleRow(line, !line.classList.contains("is-open")));
      kline.appendChild(q);

      more = el("div", "setrow-more", longTxt);
      more.hidden = true;
    }

    // 只有"要重启"的项才挂这个标签，平时隐藏
    if (f.apply === "restart") {
      const tag = el("span", "setrow-tag", "待生效");
      tag.hidden = true;
      kline.appendChild(tag);
    }

    main.appendChild(kline);
    if (shortTxt) main.appendChild(el("div", "setrow-desc", shortTxt));

    const make = CONTROL[f.type];
    const ctl = el("div", "setrow-ctl");
    ctl.appendChild(make ? make(f) : ctlReadonly(f));

    line.appendChild(main);
    line.appendChild(ctl);
    if (more) line.appendChild(more);
    return line;
  }

  /** 展开 / 收起一行的详细说明。 */
  function toggleRow(line, on) {
    const more = line.querySelector(".setrow-more");
    if (!more) return;
    line.classList.toggle("is-open", on);
    more.hidden = !on;
    const q = line.querySelector(".setrow-q");
    if (q) q.setAttribute("aria-expanded", String(on));
  }

  /** 全部展开 / 全部收起。返回展开后的状态，给顶栏那个按钮写文案。 */
  let allOpen = false;
  function expandAll(on) {
    allOpen = !!on;
    document.querySelectorAll("#settingsBody .setrow").forEach(row => toggleRow(row, allOpen));
    return allOpen;
  }

  /* 一张卡片 = 一件事（外观、归类、日记……）。
     组名和那句"这张卡管什么"排在同一行：分成两行会让每张卡白白高出一截，
     八张卡就是八行空出来的地方，整页读起来像流水账。 */
  function renderCard(g, mine) {
    const card = el("section", "setcard");
    card.dataset.group = g.id;

    const head = el("header", "setcard-head");
    const ic = el("span", "setcard-ico");
    ic.dataset.icon = g.icon || "settings";
    head.appendChild(ic);

    const titles = el("div", "setcard-titles");
    titles.appendChild(el("h2", "setcard-title", g.title));
    if (g.hint) titles.appendChild(el("span", "setcard-hint", g.hint));
    head.appendChild(titles);
    card.appendChild(head);

    const body = el("div", "setcard-body");
    mine.forEach(f => body.appendChild(renderRow(f)));
    card.appendChild(body);
    return card;
  }

  function renderSection(sec, groups, fields) {
    const cards = groups
      .filter(g => g.section === sec.id)
      .map(g => ({ g, mine: fields.filter(f => f.group === g.id) }))
      .filter(x => x.mine.length);
    if (!cards.length) return null;

    const wrap = el("div", "setsec");

    const head = el("div", "setsec-head" + (sec.action ? " is-sticky" : ""));
    const titles = el("div", "setsec-titles");
    titles.appendChild(el("h2", "setsec-title", sec.title));
    if (sec.hint) titles.appendChild(el("p", "setsec-hint", sec.hint));
    head.appendChild(titles);

    if (sec.action) {
      const act = el("div", "setsec-act");

      const btn = el("button", "btn-restart");
      btn.type = "button";
      btn.id = "setActBtn";

      const ico = el("span", "br-ico");
      ico.dataset.icon = "refresh-cw";
      ico.dataset.iconSize = "14";
      const label = el("span", "br-label");
      label.id = "setActLabel";
      const badge = el("span", "br-badge");
      badge.id = "setActBadge";
      badge.hidden = true;

      btn.appendChild(ico);
      btn.appendChild(label);
      btn.appendChild(badge);
      btn.addEventListener("click", doRestart);
      act.appendChild(btn);

      if (sec.action.note) act.appendChild(el("p", "setsec-note", sec.action.note));
      head.appendChild(act);
    }

    wrap.appendChild(head);
    cards.forEach(x => wrap.appendChild(renderCard(x.g, x.mine)));
    return wrap;
  }

  function render(root, data, hooks) {
    if (!root) return;
    ctx.values = (data && data.values) || {};
    ctx.effective = (data && data.effective) || {};
    ctx.schema = (data && data.schema)
      || { sections: [], groups: [], fields: [] };
    // 进页面那一刻的值：只在服务端没有采集器快照时当基准用
    localBase = JSON.parse(JSON.stringify(ctx.values));
    syncPending(data);
    ctx.hooks = hooks || {};
    actState = "idle";
    allOpen = false;

    root.innerHTML = "";
    const groups = ctx.schema.groups || [];
    const fields = ctx.schema.fields || [];

    for (const sec of ctx.schema.sections || []) {
      const node = renderSection(sec, groups, fields);
      if (node) root.appendChild(node);
    }

    const foot = el("p", "setfoot",
      "改哪一项都立刻存进 config\\config.json，不用再点“保存”。"
      + "每项后面那个「?」是详细说明；想一次全看完，按右上角「展开说明」。");
    root.appendChild(foot);

    Icon.fill(root);
    paintAction();
    paintPending();

    // 调试用：?pending=2 直接把按钮摆成「有 2 项待生效」的样子（截图核对用）
    const qs = new URLSearchParams(location.search);
    const qPending = Number(qs.get("pending") || 0);
    if (qPending > 0) {
      for (let i = 0; i < qPending; i++) ctx.pending.add("__debug" + i);
      paintAction();
    }
    // 调试用：?more=1 一进来就全部展开（截图核对用）
    if (qs.get("more") === "1") expandAll(true);
  }

  return { render, fmtDur, expandAll, isAllOpen: () => allOpen };
})();
