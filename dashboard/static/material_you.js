/* ==========================================================================
   Material You (Material 3) Dynamic Seed Engine + Tactile Ripple (Mellow-style)
   Генерирует полную иерархию тональных поверхностей (surfaceContainerLowest..Highest),
   акцентов и границ из любого hex seed-цвета (tonalSpot / monochrome),
   а также добавляет InkWell-ripple и скользящий pill-индикатор навигации.
   ========================================================================== */
window.VGSMaterialYou = (() => {
  const PRESETS = [
    { id: "forest", name: "Forest (VoiceNotes)", hex: "#4D9D6C" },
    { id: "crimson", name: "ViGarik Crimson", hex: "#D93B3B" },
    { id: "teal", name: "Teal (Le31zy)", hex: "#2D9AA6" },
    { id: "classic", name: "Classic Gold", hex: "#E6B830" },
    { id: "lavender", name: "Mellow Violet", hex: "#8E7CE8" },
  ];

  function hexToHsl(hex) {
    let c = String(hex || "#4D9D6C").replace("#", "").trim();
    if (c.length === 3) c = c.split("").map((x) => x + x).join("");
    const num = parseInt(c, 16);
    if (Number.isNaN(num)) return { h: 143, s: 34, l: 46 };
    const r = ((num >> 16) & 255) / 255;
    const g = ((num >> 8) & 255) / 255;
    const b = (num & 255) / 255;
    const max = Math.max(r, g, b);
    const min = Math.min(r, g, b);
    let h = 0;
    let s = 0;
    const l = (max + min) / 2;
    if (max !== min) {
      const d = max - min;
      s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
      if (max === r) h = (g - b) / d + (g < b ? 6 : 0);
      else if (max === g) h = (b - r) / d + 2;
      else h = (r - g) / d + 4;
      h *= 60;
    }
    return { h: Math.round(h), s: Math.round(s * 100), l: Math.round(l * 100) };
  }

  function hsl(h, s, l, a = 1) {
    const H = ((h % 360) + 360) % 360;
    const S = Math.max(0, Math.min(100, s));
    const L = Math.max(0, Math.min(100, l));
    return a < 1 ? `hsla(${H}, ${S}%, ${L}%, ${a})` : `hsl(${H}, ${S}%, ${L}%)`;
  }

  /**
   * Строит Material 3 ColorScheme (tonalSpot или monochrome при низкой насыщенности,
   * ровно как в Biomistik-Official/Mellow: saturation < 8% -> monochrome).
   */
  function applySeed(hex, mode = "dark") {
    const { h, s } = hexToHsl(hex);
    const isMono = s < 8;
    const ns = isMono ? 0 : Math.min(26, Math.max(12, Math.round(s * 0.48))); // neutral-variant tint
    const as = isMono ? 0 : Math.min(72, Math.max(40, s));                   // accent saturation
    const root = document.documentElement;
    document.body.dataset.mode = mode;

    let tokens;
    if (mode === "light") {
      tokens = {
        "--chassis": hsl(h, ns, 96),
        "--chassis-deep": hsl(h, ns, 92),
        "--surface": hsl(h, ns, 98),
        "--surface-hover": hsl(h, ns, 91),
        "--surface-high": hsl(h, ns, 94),
        "--well": hsl(h, ns, 93),
        "--hairline": hsl(h, ns, 83),
        "--hairline-strong": hsl(h, ns, 74),

        "--ink": hsl(h, Math.min(ns, 14), 12),
        "--ink-secondary": hsl(h, Math.min(ns, 12), 34),
        "--ink-muted": hsl(h, Math.min(ns, 10), 48),

        "--accent": hsl(h, as, isMono ? 28 : 36),
        "--accent-bright": hsl(h, as, isMono ? 20 : 30),
        "--accent-soft": hsl(h, as, 45, 0.14),
        "--accent-ink": "#ffffff",

        "--viz-1": hsl(h, as, 46),
        "--viz-2": hsl(h + 24, as, 54),
        "--viz-3": hsl(h - 32, Math.max(10, as - 12), 48),
        "--rail-bg": hsl(h, ns, 95, 0.88),
        "--topbar-bg": hsl(h, ns, 96, 0.82),
        "--ripple-color": hsl(h, as, 35, 0.18),
      };
    } else {
      tokens = {
        "--chassis": hsl(h, ns, 8),
        "--chassis-deep": hsl(h, ns, 6),
        "--surface": hsl(h, ns, 11.5),
        "--surface-hover": hsl(h, ns, 16),
        "--surface-high": hsl(h, ns, 14.5),
        "--well": hsl(h, ns, 6.5),
        "--hairline": hsl(h, ns, 19),
        "--hairline-strong": hsl(h, ns, 26),

        "--ink": hsl(h, Math.min(ns, 16), 94),
        "--ink-secondary": hsl(h, Math.min(ns, 14), 68),
        "--ink-muted": hsl(h, Math.min(ns, 12), 48),

        "--accent": hsl(h, as, isMono ? 72 : 48),
        "--accent-bright": hsl(h, Math.min(82, as + 10), isMono ? 86 : 67),
        "--accent-soft": hsl(h, as, 55, 0.17),
        "--accent-ink": hsl(h, ns, 7),

        "--viz-1": hsl(h, as, 48),
        "--viz-2": hsl(h + 18, Math.min(84, as + 12), 64),
        "--viz-3": hsl(h - 34, Math.max(10, as - 8), 32),
        "--rail-bg": hsl(h, ns, 6.5, 0.84),
        "--topbar-bg": hsl(h, ns, 8.5, 0.78),
        "--ripple-color": hsl(h, as, 70, 0.22),
      };
    }

    Object.entries(tokens).forEach(([k, v]) => {
      root.style.setProperty(k, v);
      document.body.style.setProperty(k, v);
    });
    localStorage.setItem("vgs_seed", hex);
    localStorage.setItem("vgs_mode", mode);
    window.dispatchEvent(new CustomEvent("vgs:themechange", { detail: { hex, mode } }));
  }

  function initRipple() {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    document.addEventListener("pointerdown", (e) => {
      const target = e.target.closest(".nav-item, .btn-primary, .btn-subtle, .btn-ghost, .btn-danger, .icon-btn, .swatch-btn");
      if (!target || target.disabled) return;
      const rect = target.getBoundingClientRect();
      const size = Math.max(rect.width, rect.height) * 1.9;
      const wave = document.createElement("span");
      wave.className = "m3-ripple";
      wave.style.width = wave.style.height = `${size}px`;
      wave.style.left = `${e.clientX - rect.left - size / 2}px`;
      wave.style.top = `${e.clientY - rect.top - size / 2}px`;
      target.appendChild(wave);
      wave.addEventListener("animationend", () => wave.remove(), { once: true });
    });
  }

  function updateNavIndicator() {
    const nav = document.getElementById("mainNav");
    const pill = document.getElementById("navIndicator");
    if (!nav || !pill) return;
    const active = nav.querySelector(".nav-item.active");
    if (!active) return;
    const navRect = nav.getBoundingClientRect();
    const actRect = active.getBoundingClientRect();
    pill.style.width = `${actRect.width}px`;
    pill.style.height = `${actRect.height}px`;
    pill.style.transform = `translate3d(${actRect.left - navRect.left + nav.scrollLeft}px, ${actRect.top - navRect.top + nav.scrollTop}px, 0)`;
    pill.style.opacity = "1";
  }

  function mountThemeControls(container) {
    if (!container) return;
    const savedSeed = localStorage.getItem("vgs_seed") || PRESETS[0].hex;
    const savedMode = localStorage.getItem("vgs_mode") || "dark";

    const swatchHtml = PRESETS.map(
      (p) => `<button type="button" class="swatch-btn" data-hex="${p.hex}" title="${p.name}" style="--sw:${p.hex}"></button>`
    ).join("");

    container.innerHTML = `
      <div class="m3-theme-head">
        <span class="muted small">Material You</span>
        <button type="button" id="btnModeToggle" class="mode-chip" title="Переключить тёмную/светлую тему">
          ${savedMode === "dark" ? "☾ Тёмная" : "☀ Светлая"}
        </button>
      </div>
      <div class="swatch-row">
        ${swatchHtml}
        <label class="swatch-btn swatch-picker" title="Свой цвет (пипетка)">
          <input type="color" id="customSeedInput" value="${savedSeed}" />
          <span class="picker-ico">✎</span>
        </label>
      </div>
    `;

    const syncSelected = (hex, mode) => {
      const low = hex.toLowerCase();
      let matched = false;
      container.querySelectorAll(".swatch-btn[data-hex]").forEach((b) => {
        const eq = b.dataset.hex.toLowerCase() === low;
        if (eq) matched = true;
        b.classList.toggle("selected", eq);
      });
      const picker = container.querySelector(".swatch-picker");
      if (picker) {
        picker.classList.toggle("selected", !matched);
        picker.style.setProperty("--sw", hex);
      }
      const modeBtn = container.querySelector("#btnModeToggle");
      if (modeBtn) modeBtn.textContent = mode === "dark" ? "☾ Тёмная" : "☀ Светлая";
    };

    container.querySelectorAll(".swatch-btn[data-hex]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mode = localStorage.getItem("vgs_mode") || "dark";
        applySeed(btn.dataset.hex, mode);
        const inp = container.querySelector("#customSeedInput");
        if (inp) inp.value = btn.dataset.hex;
        syncSelected(btn.dataset.hex, mode);
      });
    });

    const colorInput = container.querySelector("#customSeedInput");
    if (colorInput) {
      colorInput.addEventListener("input", (e) => {
        const mode = localStorage.getItem("vgs_mode") || "dark";
        applySeed(e.target.value, mode);
        syncSelected(e.target.value, mode);
      });
    }

    const modeBtn = container.querySelector("#btnModeToggle");
    if (modeBtn) {
      modeBtn.addEventListener("click", () => {
        const curMode = localStorage.getItem("vgs_mode") || "dark";
        const nextMode = curMode === "dark" ? "light" : "dark";
        const curSeed = localStorage.getItem("vgs_seed") || PRESETS[0].hex;
        applySeed(curSeed, nextMode);
        syncSelected(curSeed, nextMode);
      });
    }

    applySeed(savedSeed, savedMode);
    syncSelected(savedSeed, savedMode);
  }

  return { PRESETS, applySeed, initRipple, updateNavIndicator, mountThemeControls };
})();
