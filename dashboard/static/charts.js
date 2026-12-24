/* Zero-dependency Canvas charts reading live CSS palette tokens + hover tooltips */
window.VGSCharts = (() => {
  function cssVar(name, fallback) {
    return getComputedStyle(document.body).getPropertyValue(name).trim() || fallback;
  }

  function prepCanvas(canvas, customHeight) {
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    const w = Math.max(240, Math.floor(rect.width || (canvas.parentElement ? canvas.parentElement.clientWidth - 24 : 360)));
    const h = customHeight || parseInt(canvas.getAttribute("height") || "220", 10);
    canvas.width = w * dpr;
    canvas.height = h * dpr;
    canvas.style.height = `${h}px`;
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { ctx, w, h };
  }

  function ensureTooltip() {
    let tip = document.getElementById("chartTooltip");
    if (!tip) {
      tip = document.createElement("div");
      tip.id = "chartTooltip";
      tip.className = "chart-tooltip";
      tip.hidden = true;
      document.body.appendChild(tip);
    }
    return tip;
  }

  function drawDailyBattles(canvas, data) {
    if (!canvas) return;
    const { ctx, w, h } = prepCanvas(canvas);
    const inkMuted = cssVar("--ink-muted", "#6C8474");
    const hairline = cssVar("--hairline", "#24382B");
    const accent = cssVar("--accent", "#4D9D6C");
    const bright = cssVar("--accent-bright", "#75E19E");
    const ink = cssVar("--ink", "#EEF4F0");

    function render(hoverIdx = -1) {
      ctx.clearRect(0, 0, w, h);
      if (!data || !data.length) {
        ctx.fillStyle = inkMuted;
        ctx.font = "13px sans-serif";
        ctx.fillText("Нет данных по боям за последние 14 дней", 16, h / 2);
        return [];
      }

      const pad = { l: 38, r: 16, t: 18, b: 30 };
      const cw = w - pad.l - pad.r;
      const ch = h - pad.t - pad.b;
      const maxVal = Math.max(3, ...data.map((d) => d.battles || 0));

      ctx.strokeStyle = hairline;
      ctx.lineWidth = 1;
      ctx.font = "11px Consolas, monospace";
      ctx.fillStyle = inkMuted;
      for (let i = 0; i <= 3; i++) {
        const y = pad.t + (ch * i) / 3;
        ctx.beginPath();
        ctx.moveTo(pad.l, y);
        ctx.lineTo(w - pad.r, y);
        ctx.stroke();
        const val = Math.round(maxVal * (1 - i / 3));
        ctx.fillText(String(val), 4, y + 4);
      }

      const step = cw / data.length;
      const barW = Math.max(8, Math.min(24, step * 0.54));
      const winPts = [];
      const hitboxes = [];

      data.forEach((d, idx) => {
        const cx = pad.l + step * idx + step / 2;
        const bh = ((d.battles || 0) / maxVal) * ch;
        const y = pad.t + ch - bh;

        if (idx === hoverIdx) {
          ctx.fillStyle = accent;
          ctx.globalAlpha = 0.14;
          ctx.fillRect(pad.l + step * idx, pad.t, step, ch);
          ctx.globalAlpha = 1;
        }

        ctx.fillStyle = accent;
        ctx.globalAlpha = idx === hoverIdx ? 0.65 : 0.34;
        ctx.beginPath();
        ctx.roundRect ? ctx.roundRect(cx - barW / 2, y, barW, bh, [4, 4, 0, 0]) : ctx.rect(cx - barW / 2, y, barW, bh);
        ctx.fill();
        ctx.globalAlpha = 1;

        const wy = pad.t + ch - ((d.wins || 0) / maxVal) * ch;
        winPts.push({ x: cx, y: wy });
        hitboxes.push({ x1: pad.l + step * idx, x2: pad.l + step * (idx + 1), d });

        if (idx % 2 === 1) {
          ctx.fillStyle = idx === hoverIdx ? ink : inkMuted;
          ctx.textAlign = "center";
          ctx.fillText((d.date || "").slice(5), cx, h - 10);
        }
      });
      ctx.textAlign = "left";

      if (winPts.length > 1) {
        ctx.strokeStyle = bright;
        ctx.lineWidth = 2.2;
        ctx.beginPath();
        winPts.forEach((p, i) => (i === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y)));
        ctx.stroke();

        winPts.forEach((p, idx) => {
          ctx.fillStyle = bright;
          ctx.beginPath();
          ctx.arc(p.x, p.y, idx === hoverIdx ? 4.5 : 2.8, 0, Math.PI * 2);
          ctx.fill();
        });
      }
      return hitboxes;
    }

    const hitboxes = render(-1);
    const tip = ensureTooltip();

    canvas.onmousemove = (e) => {
      const rect = canvas.getBoundingClientRect();
      const x = e.clientX - rect.left;
      const idx = hitboxes.findIndex((hb) => x >= hb.x1 && x <= hb.x2);
      if (idx === -1) {
        tip.hidden = true;
        render(-1);
        return;
      }
      render(idx);
      const d = hitboxes[idx].d;
      const tr = Number(d.trophies || 0);
      const trStr = tr > 0 ? `+${tr}` : String(tr);
      tip.innerHTML = `<strong>${d.date}</strong><br/>Боёв: <span class="mono">${d.battles}</span> · Побед: <span class="mono pos">${d.wins}</span><br/>Прирост кубков: <span class="mono">${trStr}</span>`;
      tip.style.left = `${e.clientX + 14}px`;
      tip.style.top = `${e.clientY - 12}px`;
      tip.hidden = false;
    };
    canvas.onmouseleave = () => {
      tip.hidden = true;
      render(-1);
    };
  }

  function drawDonut(canvas, items, legendEl) {
    if (!canvas) return;
    const dpr = window.devicePixelRatio || 1;
    const size = 194;
    canvas.width = size * dpr;
    canvas.height = size * dpr;
    canvas.style.width = `${size}px`;
    canvas.style.height = `${size}px`;
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const colors = [
      cssVar("--accent-bright", "#75E19E"),
      cssVar("--accent", "#4D9D6C"),
      "#3B8EA5",
      cssVar("--amber", "#E09F3E"),
      cssVar("--ink-muted", "#6C8474"),
    ];

    const total = (items || []).reduce((acc, it) => acc + (it.count || 0), 0);
    const cx = size / 2;
    const cy = size / 2;
    const rOuter = 80;
    const rInner = 52;

    const slices = [];
    let start = -Math.PI / 2;
    (items || []).forEach((it, idx) => {
      const frac = total ? (it.count || 0) / total : 0;
      const end = start + frac * Math.PI * 2;
      slices.push({ start, end, color: colors[idx % colors.length], it });
      start = end;
    });

    function render(hoverIdx = -1) {
      ctx.clearRect(0, 0, size, size);
      if (!total) {
        ctx.strokeStyle = cssVar("--hairline", "#24382B");
        ctx.lineWidth = 22;
        ctx.beginPath();
        ctx.arc(cx, cy, (rOuter + rInner) / 2, 0, Math.PI * 2);
        ctx.stroke();
      } else {
        slices.forEach((s, idx) => {
          const ro = idx === hoverIdx ? rOuter + 5 : rOuter;
          ctx.beginPath();
          ctx.arc(cx, cy, ro, s.start, s.end);
          ctx.arc(cx, cy, rInner, s.end, s.start, true);
          ctx.closePath();
          ctx.fillStyle = s.color;
          ctx.fill();
        });
      }

      const activeItem = hoverIdx >= 0 ? slices[hoverIdx].it : null;
      ctx.fillStyle = cssVar("--ink", "#EEF4F0");
      ctx.font = "600 20px Consolas, monospace";
      ctx.textAlign = "center";
      ctx.fillText(String(activeItem ? activeItem.count : total), cx, cy + 4);
      ctx.fillStyle = cssVar("--ink-muted", "#6C8474");
      ctx.font = "11px sans-serif";
      ctx.fillText(activeItem ? activeItem.label.slice(0, 14) : "участников", cx, cy + 20);
    }

    render(-1);
    const tip = ensureTooltip();
    canvas.onmousemove = (e) => {
      const rect = canvas.getBoundingClientRect();
      const dx = e.clientX - rect.left - cx;
      const dy = e.clientY - rect.top - cy;
      const dist = Math.hypot(dx, dy);
      if (dist < rInner || dist > rOuter + 8 || !total) {
        tip.hidden = true;
        render(-1);
        return;
      }
      let ang = Math.atan2(dy, dx);
      if (ang < -Math.PI / 2) ang += Math.PI * 2;
      const idx = slices.findIndex((s) => ang >= s.start && ang <= s.end);
      if (idx === -1) {
        tip.hidden = true;
        render(-1);
        return;
      }
      render(idx);
      const it = slices[idx].it;
      const pct = Math.round((it.count * 100) / total);
      tip.innerHTML = `<strong>${it.label}</strong><br/>Участников: <span class="mono">${it.count}</span> (${pct}%)<br/>Кубки: <span class="mono">${Number(it.trophies || 0).toLocaleString("ru-RU")}</span>`;
      tip.style.left = `${e.clientX + 14}px`;
      tip.style.top = `${e.clientY - 12}px`;
      tip.hidden = false;
    };
    canvas.onmouseleave = () => {
      tip.hidden = true;
      render(-1);
    };

    if (legendEl) {
      legendEl.innerHTML = (items || [])
        .map((it, idx) => {
          const pct = total ? Math.round((it.count * 100) / total) : 0;
          return `
            <div class="legend-row">
              <div class="legend-left">
                <span class="legend-swatch" style="background:${colors[idx % colors.length]}"></span>
                <span>${it.label}</span>
              </div>
              <span class="mono">${it.count} <span class="muted">(${pct}%)</span></span>
            </div>`;
        })
        .join("");
    }
  }

  /** Компактный график тренда боёв и кубков для Drawer-карточки игрока */
  function drawPlayerTrend(canvas, data) {
    if (!canvas) return;
    const { ctx, w, h } = prepCanvas(canvas, 130);
    ctx.clearRect(0, 0, w, h);
    const inkMuted = cssVar("--ink-muted", "#6C8474");
    const hairline = cssVar("--hairline", "#24382B");
    const accent = cssVar("--accent", "#4D9D6C");
    const signal = cssVar("--signal", "#E05246");

    if (!data || !data.length) {
      ctx.fillStyle = inkMuted;
      ctx.font = "12px sans-serif";
      ctx.fillText("Нет боёв за последние 14 дней", 12, h / 2);
      return;
    }

    const pad = { l: 32, r: 10, t: 12, b: 22 };
    const cw = w - pad.l - pad.r;
    const ch = h - pad.t - pad.b;
    const vals = data.map((d) => Number(d.trophies || 0));
    const maxAbs = Math.max(10, ...vals.map((v) => Math.abs(v)));
    const zeroY = pad.t + ch / 2;

    ctx.strokeStyle = hairline;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(pad.l, zeroY);
    ctx.lineTo(w - pad.r, zeroY);
    ctx.stroke();

    ctx.fillStyle = inkMuted;
    ctx.font = "10px Consolas, monospace";
    ctx.fillText(`+${maxAbs}`, 2, pad.t + 8);
    ctx.fillText("0", 12, zeroY + 3);
    ctx.fillText(`-${maxAbs}`, 2, pad.t + ch);

    const step = cw / data.length;
    const bw = Math.max(6, Math.min(20, step * 0.56));
    data.forEach((d, idx) => {
      const cx = pad.l + step * idx + step / 2;
      const v = Number(d.trophies || 0);
      const bh = (Math.abs(v) / maxAbs) * (ch / 2 - 4);
      ctx.fillStyle = v >= 0 ? accent : signal;
      ctx.fillRect(cx - bw / 2, v >= 0 ? zeroY - bh : zeroY, bw, Math.max(2, bh));
      if (idx % 2 === 0 || idx === data.length - 1) {
        ctx.fillStyle = inkMuted;
        ctx.textAlign = "center";
        ctx.fillText((d.date || "").slice(5), cx, h - 6);
      }
    });
    ctx.textAlign = "left";
  }

  return { drawDailyBattles, drawDonut, drawPlayerTrend };
})();
