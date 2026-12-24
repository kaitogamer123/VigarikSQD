(() => {
  "use strict";

  const state = {
    tab: "overview",
    memPage: 1,
    batPage: 1,
    overviewCache: null,
    logEventSource: null,
    logLines: [],
    activeChatUid: null,
    activeThreadId: "all",
    chatMode: "dialogs",
    chatPollTimer: null,
    replyTo: null,
  };

  const TAB_TITLES = {
    overview: "Обзор сети",
    members: "Участники и твинки",
    battles: "Бои и мета",
    push: "Сезонный пуш",
    league: "Составы, скримы и LFT",
    tournaments: "Турниры",
    moderation: "Модерация и админ-лог",
    chats: "Чаты бота и медиа",
    logs: "Логи и состояние БД",
  };

  const STATUS_RU = {
    pending: "Ожидает",
    approved: "Одобрено",
    answered: "Отвечено",
    rejected: "Отклонено",
    resolved: "Решено",
    solved: "Решено",
    closed: "Закрыто",
    completed: "Завершён",
    searching: "Поиск соперника",
    invited: "Приглашение",
    scheduled: "Запланирован",
    awaiting_scores: "Ожидает счёт",
    cancelled: "Отменён",
    expired: "Истёк",
    registration: "Регистрация",
    running: "Идёт",
    finished: "Завершён",
    done: "Сыгран",
    bye: "Автопроход",
  };

  const RESOLUTION_RU = {
    resolved_web: "Закрыто из панели",
    ignored_web: "Проигнорировано из панели",
    ignore_admin: "Игнорировать (админ)",
    moved: "Перевод в клан",
    move: "Перевод в клан",
    move_main: "Перевод основы",
    twink: "Привязан как твинк",
    add_twink: "Привязан как твинк",
    admin: "Админ-доступ",
    grant_admin: "Админ-доступ",
    keep: "Оставлен в прежнем клане",
    kick: "Исключён",
    ignored: "Проигнорировано",
  };

  const SCRIM_TYPE_RU = {
    normal: "Обычный",
    random: "Рандом",
    friendly: "Товарищеский",
  };

  const GOAL_RU = {
    trophies: "🏆 Трофеи",
    league: "🏅 Лига",
  };

  const CLAN_RU = {
    squad: "ViGarik Squad",
    academy: "ViGarik Academy",
    events: "ViGarik Events",
  };

  const ROLE_RU = {
    president: "Президент",
    grand_vice: "Гранд Вице",
    vice: "Вице",
    veteran: "Ветеран",
    helper: "Хелпер",
    member: "Участник",
  };

  const BRACKET_RU = {
    main: "Основная",
    third: "3-е место",
  };

  const BATTLE_RES_RU = {
    victory: "Победа",
    defeat: "Поражение",
    draw: "Ничья",
  };

  function ruStatus(val) {
    const k = String(val || "").trim().toLowerCase();
    return STATUS_RU[k] || val || "—";
  }

  function ruResolution(val) {
    const k = String(val || "").trim().toLowerCase();
    return RESOLUTION_RU[k] || val || "";
  }

  function ruClan(val) {
    const k = String(val || "").trim().toLowerCase();
    return CLAN_RU[k] || val || "—";
  }

  function ruRole(val) {
    const k = String(val || "").trim().toLowerCase();
    return ROLE_RU[k] || val || "Участник";
  }

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtNum(n) {
    const num = Number(n || 0);
    return Number.isFinite(num) ? num.toLocaleString("ru-RU") : "0";
  }

  function fmtDelta(n) {
    const num = Number(n || 0);
    if (num > 0) return `<span class="pos">+${fmtNum(num)}</span>`;
    if (num < 0) return `<span class="neg">${fmtNum(num)}</span>`;
    return `<span class="muted">0</span>`;
  }

  function toast(msg, isError = false) {
    const el = $("#toast");
    el.textContent = msg;
    el.style.borderColor = isError ? "var(--signal)" : "var(--accent)";
    el.hidden = false;
    clearTimeout(toast._t);
    toast._t = setTimeout(() => { el.hidden = true; }, 3200);
  }

  async function apiGet(url) {
    const res = await fetch(url, { credentials: "same-origin" });
    if (res.status === 401) {
      location.href = "/login";
      throw new Error("unauthorized");
    }
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  }

  async function apiPost(url, body = {}) {
    const res = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-Requested-With": "fetch",
      },
      body: JSON.stringify(body),
    });
    if (res.status === 401) {
      location.href = "/login";
      throw new Error("unauthorized");
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data.ok === false) {
      throw new Error(data.error || `HTTP ${res.status}`);
    }
    return data;
  }

  // ─── ПАЛИТРА (Material You) ──────────────────────────────────────────────
  function initPalette() {
    VGSMaterialYou.initRipple();
    VGSMaterialYou.mountThemeControls($("#railThemeBox"));
    window.addEventListener("vgs:themechange", () => {
      if (state.overviewCache && state.tab === "overview") {
        requestAnimationFrame(() => renderOverviewCharts(state.overviewCache));
      }
    });
  }

  // ─── НАВИГАЦИЯ ───────────────────────────────────────────────────────────
  function switchTab(tab) {
    state.tab = tab;
    $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
    $$(".tab-view").forEach((s) => s.classList.toggle("active", s.id === `tab-${tab}`));
    $("#pageTitle").textContent = TAB_TITLES[tab] || tab;
    VGSMaterialYou.updateNavIndicator();

    if (tab !== "logs") stopLogStream();
    if (tab !== "chats") stopChatPoll();
    loadActiveTab();
  }

  async function loadActiveTab() {
    try {
      $("#pageMeta").textContent = "Обновление...";
      if (state.tab === "overview") await loadOverview();
      else if (state.tab === "members") await loadMembers();
      else if (state.tab === "battles") await loadBattles();
      else if (state.tab === "push") await loadPush();
      else if (state.tab === "league") await loadLeague();
      else if (state.tab === "tournaments") await loadTournaments();
      else if (state.tab === "moderation") await loadModeration();
      else if (state.tab === "chats") await loadChatsTab();
      else if (state.tab === "logs") await loadLogsAndSystem();
      $("#pageMeta").textContent = `Обновлено в ${new Date().toLocaleTimeString("ru-RU")}`;
    } catch (err) {
      if (err.message !== "unauthorized") {
        $("#pageMeta").textContent = `Ошибка: ${err.message}`;
        toast(`Ошибка загрузки: ${err.message}`, true);
      }
    }
  }

  // ─── 1. ОБЗОР ────────────────────────────────────────────────────────────
  async function loadOverview() {
    const data = await apiGet("/api/overview");
    state.overviewCache = data;
    const k = data.kpi;

    const pendingMod = (k.proposals_pending || 0) + (k.conflicts_pending || 0);
    const badge = $("#modBadge");
    badge.textContent = String(pendingMod);
    badge.hidden = pendingMod === 0;

    const kpis = [
      { label: "Участников", val: fmtNum(k.members_total), sub: `${k.members_registered} рег · ${k.twinks_total} твинков` },
      { label: "Кубки сети", val: fmtNum(k.total_trophies), sub: k.top_player ? `ТОП-1: ${k.top_player.nick} (${fmtNum(k.top_player.trophies)})` : "—" },
      { label: "Боёв (7д)", val: fmtNum(k.battles_7d), sub: `${fmtNum(k.battles_24h)} за 24ч · WR ${k.winrate_7d}%` },
      { label: "Дельта кубков (7д)", val: (k.trophy_delta_7d >= 0 ? "+" : "") + fmtNum(k.trophy_delta_7d), sub: "по истории боёв" },
      { label: "Составы и скримы", val: `${k.leagues_total} / ${k.scrims_active}`, sub: `${k.leagues_verified} вериф · ${k.lft_active} LFT` },
      { label: "Модерация и турниры", val: `${pendingMod} / ${k.tournaments_active}`, sub: `${k.proposals_pending} предл · ${k.conflicts_pending} конфл` },
    ];
    $("#overviewKpis").innerHTML = kpis
      .map((c) => `
        <div class="kpi-cell">
          <div class="kpi-label">${esc(c.label)}</div>
          <div class="kpi-value">${esc(c.val)}</div>
          <div class="kpi-sub">${esc(c.sub)}</div>
        </div>`)
      .join("");

    renderOverviewCharts(data);

    // Топ бравлеры
    const maxGames = Math.max(1, ...(data.top_brawlers || []).map((b) => b.games));
    $("#overviewBrawlers").innerHTML = (data.top_brawlers || []).length
      ? data.top_brawlers
          .map((b) => `
            <div class="bar-row">
              <div class="bar-meta">
                <span>${esc(b.brawler)}</span>
                <span class="mono muted">${b.games} игр · <span class="${b.winrate >= 50 ? "pos" : "neg"}">${b.winrate}%</span></span>
              </div>
              <div class="bar-track"><div class="bar-fill" style="width:${Math.round((b.games * 100) / maxGames)}%"></div></div>
            </div>`)
          .join("")
      : `<div class="muted small">Пока нет данных по бравлерам за 14 дней.</div>`;

    // Прогресс пуша
    const ps = data.push_summary || { trophies: 0, league: 0, undecided: 0, total: 0 };
    const tPct = ps.total ? Math.round((ps.trophies * 100) / ps.total) : 0;
    const lPct = ps.total ? Math.round((ps.league * 100) / ps.total) : 0;
    const uPct = Math.max(0, 100 - tPct - lPct);
    $("#overviewPush").innerHTML = `
      <div class="push-bar-multi">
        <div style="width:${tPct}%;background:var(--accent-bright)" title="Трофеи"></div>
        <div style="width:${lPct}%;background:var(--amber)" title="Лига"></div>
        <div style="width:${uPct}%;background:var(--hairline-strong)" title="Не выбрали"></div>
      </div>
      <div class="legend-row"><span>🏆 Пушат трофеи</span><span class="mono">${ps.trophies} (${tPct}%)</span></div>
      <div class="legend-row"><span>🏅 Пушат лигу</span><span class="mono">${ps.league} (${lPct}%)</span></div>
      <div class="legend-row"><span>❓ Не определились</span><span class="mono">${ps.undecided} (${uPct}%)</span></div>
      <div class="muted small">Всего участников пуш-кланов: <span class="mono">${ps.total}</span></div>
    `;

    // События
    $("#overviewEvents").innerHTML = (data.recent_events || []).length
      ? data.recent_events
          .map((e) => `
            <div class="event-item">
              <div class="bar-meta">
                <strong>${esc(e.title)}</strong>
                <span class="mono muted small">${esc((e.time || "").slice(0, 16))}</span>
              </div>
              <div class="muted small">${esc(e.subtitle)}</div>
            </div>`)
          .join("")
      : `<div class="muted small">Новых предложек и конфликтов пока нет.</div>`;
  }

  function renderOverviewCharts(data) {
    const total14 = (data.daily_battles || []).reduce((s, d) => s + (d.battles || 0), 0);
    $("#battlesChartMeta").textContent = `${fmtNum(total14)} боёв · линия = победы`;
    $("#clansChartMeta").textContent = `${(data.clans || []).length} групп`;
    VGSCharts.drawDailyBattles($("#chartDailyBattles"), data.daily_battles);
    VGSCharts.drawDonut($("#chartClans"), data.clans, $("#clansLegend"));
  }

  // ─── 2. УЧАСТНИКИ ────────────────────────────────────────────────────────
  async function loadMembers() {
    const qs = new URLSearchParams({
      q: $("#memSearch").value.trim(),
      clan: $("#memClan").value,
      role: $("#memRole").value,
      reg: $("#memReg").value,
      sort: $("#memSort").value,
      page: String(state.memPage),
      per_page: "50",
    });
    const data = await apiGet(`/api/members?${qs}`);

    $("#memPager").innerHTML = `
      <span>Всего: <strong class="mono">${data.total}</strong></span>
      <button class="btn-subtle small-ctrl" ${data.page <= 1 ? "disabled" : ""} id="memPrev">‹</button>
      <span class="mono">${data.page} / ${data.pages}</span>
      <button class="btn-subtle small-ctrl" ${data.page >= data.pages ? "disabled" : ""} id="memNext">›</button>
    `;
    $("#memPrev")?.addEventListener("click", () => { state.memPage--; loadMembers(); });
    $("#memNext")?.addEventListener("click", () => { state.memPage++; loadMembers(); });

    $("#memTbody").innerHTML = (data.items || []).length
      ? data.items
          .map((m) => `
            <tr class="clickable" data-uid="${m.user_id}">
              <td>
                <div><strong>${esc(m.game_nick || m.first_name || "Без ника")}</strong></div>
                <div class="muted mono small">${m.username ? "@" + esc(m.username) : "ID " + m.user_id}</div>
              </td>
              <td class="mono">${esc(m.player_tag || "—")}</td>
              <td>
                <div>${esc(m.clan_label)}</div>
                <div class="muted small">${esc(m.role_label)}</div>
              </td>
              <td class="num">${fmtNum(m.trophies)}</td>
              <td class="num">
                <div>${fmtNum(m.ranked_elo)}</div>
                <div class="muted small">${esc(m.ranked_season_max_rank || m.ranked_rank_name || "")}</div>
              </td>
              <td class="num">
                <div>${m.battles_7d} <span class="muted">/</span> <span class="${m.winrate_7d >= 50 ? "pos" : "neg"}">${m.winrate_7d}%</span></div>
                <div class="small">${fmtDelta(m.trophy_delta_7d)} 🏆</div>
              </td>
              <td>${m.push_goal === "trophies" ? '<span class="pill ok">🏆 Трофеи</span>' : m.push_goal === "league" ? '<span class="pill warn">🏅 Лига</span>' : '<span class="muted">—</span>'}</td>
              <td>${m.registered ? '<span class="pill ok">Рег</span>' : '<span class="pill">Без рег</span>'}</td>
            </tr>`)
          .join("")
      : `<tr><td colspan="8" class="muted">Никого не найдено по выбранным фильтрам.</td></tr>`;

    $$("#memTbody tr[data-uid]").forEach((tr) => {
      tr.addEventListener("click", () => openMemberDrawer(Number(tr.dataset.uid)));
    });

    // Твинки
    const tw = data.twinks || [];
    $("#twinksCount").textContent = `${tw.length} записей`;
    $("#twinksTbody").innerHTML = tw.length
      ? tw
          .map((t) => `
            <tr>
              <td><strong>${esc(t.game_nick)}</strong></td>
              <td class="mono">${esc(t.player_tag)}</td>
              <td>${esc(ruClan(t.clan))}</td>
              <td>${esc(ruRole(t.role || "member"))}</td>
              <td class="num">${fmtNum(t.trophies)}</td>
              <td class="mono small">${esc(t.owner_nick || t.owner_username || t.owner_user_id)}</td>
            </tr>`)
          .join("")
      : `<tr><td colspan="6" class="muted">Твинков нет.</td></tr>`;

    // Архив ушедших (old_memb.db)
    const arch = data.archived || [];
    $("#archivedCount").textContent = `${arch.length} записей`;
    $("#archivedTbody").innerHTML = arch.length
      ? arch
          .map((a) => `
            <tr>
              <td>
                <div><strong>${esc(a.game_nick || a.first_name || "Без ника")}</strong></div>
                <div class="muted mono small">${a.username ? "@" + esc(a.username) : "ID " + a.user_id}</div>
              </td>
              <td class="mono">${esc(a.player_tag || "—")}</td>
              <td><div>${esc(a.clan_label)}</div><div class="muted small">${esc(a.role_label)}</div></td>
              <td class="num">${fmtNum(a.trophies)}</td>
              <td><span class="pill">${esc(a.reason_label)}</span></td>
              <td class="mono small muted">${esc((a.left_at || "").slice(0, 16))}</td>
            </tr>`)
          .join("")
      : `<tr><td colspan="6" class="muted">Архив ушедших пуст.</td></tr>`;
  }

  function renderMemberEditBar(m, pushGoal, prefix) {
    const curRole = m.role || "member";
    const curClan = m.clan || "";
    const curGoal = (pushGoal && pushGoal.goal) ? pushGoal.goal : "";
    return `
      <div class="member-edit-bar">
        <select id="${prefix}EditRole" class="select-well" title="Роль">
          <option value="member" ${curRole === "member" ? "selected" : ""}>Участник</option>
          <option value="helper" ${curRole === "helper" ? "selected" : ""}>Хелпер</option>
          <option value="veteran" ${curRole === "veteran" ? "selected" : ""}>Ветеран</option>
          <option value="vice" ${curRole === "vice" ? "selected" : ""}>Вице</option>
          <option value="grand_vice" ${curRole === "grand_vice" ? "selected" : ""}>Гранд Вице</option>
          <option value="president" ${curRole === "president" ? "selected" : ""}>Президент</option>
        </select>
        <select id="${prefix}EditClan" class="select-well" title="Клан">
          <option value="" ${curClan === "" ? "selected" : ""}>Без клана</option>
          <option value="squad" ${curClan === "squad" ? "selected" : ""}>ViGarik Squad</option>
          <option value="academy" ${curClan === "academy" ? "selected" : ""}>ViGarik Academy</option>
          <option value="events" ${curClan === "events" ? "selected" : ""}>ViGarik Events</option>
        </select>
        <select id="${prefix}EditGoal" class="select-well" title="Цель пуша">
          <option value="" ${curGoal === "" ? "selected" : ""}>Пуш: не выбрана</option>
          <option value="trophies" ${curGoal === "trophies" ? "selected" : ""}>Пуш: 🏆 Трофеи</option>
          <option value="league" ${curGoal === "league" ? "selected" : ""}>Пуш: 🏅 Лига</option>
        </select>
        <button type="button" id="${prefix}SaveMemberBtn" class="btn-subtle small-ctrl">Сохранить</button>
        <button type="button" id="${prefix}JumpChatBtn" class="btn-subtle small-ctrl">✉ Написать в чат</button>
      </div>`;
  }

  function wireMemberEditBar(userId, prefix, onSaved) {
    $(`#${prefix}SaveMemberBtn`)?.addEventListener("click", async () => {
      const btn = $(`#${prefix}SaveMemberBtn`);
      btn.disabled = true;
      try {
        await apiPost(`/api/admin/members/${userId}/update`, {
          role: $(`#${prefix}EditRole`).value,
          clan: $(`#${prefix}EditClan`).value,
          push_goal: $(`#${prefix}EditGoal`).value,
        });
        toast("Профиль участника обновлён");
        if (onSaved) onSaved();
        if (state.tab === "members") loadMembers();
      } catch (err) {
        toast(`Ошибка сохранения: ${err.message}`, true);
      } finally {
        btn.disabled = false;
      }
    });
    $(`#${prefix}JumpChatBtn`)?.addEventListener("click", () => {
      closeDrawer();
      closeFullProfile();
      state.activeChatUid = userId;
      state.activeThreadId = "all";
      state.chatMode = "dialogs";
      switchTab("chats");
    });
  }

  function openFullProfile(d) {
    const m = d.member;
    const bs = d.bs_profile;
    const fav = d.favorite_brawler;
    const pp = d.push_progress;
    const ca = d.chat_activity || { messages_total: 0, messages_7d: 0, last_message_at: "" };
    const w24 = (d.windows || {})["24h"] || {};
    const w7 = (d.windows || {})["7d"] || {};
    const w30 = (d.windows || {})["30d"] || {};
    const wAll = (d.windows || {})["all"] || {};

    const nick = m.game_nick || m.first_name || m.username || `ID ${m.user_id}`;
    const avatarHtml = bs && bs.icon_url
      ? `<img class="profile-avatar" src="${esc(bs.icon_url)}" alt="${esc(nick)}" />`
      : `<div class="profile-avatar-fallback">${esc(nick.slice(0, 1).toUpperCase())}</div>`;

    const tile = (name, w) => `
      <div class="stat-tile">
        <div class="muted small">${name}</div>
        <div class="mono"><strong>${w.battles || 0}</strong> боёв</div>
        <div class="small mono">WR ${w.winrate || 0}% · ${fmtDelta(w.trophy_delta || 0)} 🏆</div>
      </div>`;

    const favHtml = fav
      ? `<div class="fav-brawler-card">
          ${fav.icon_url ? `<img class="fav-brawler-icon" src="${esc(fav.icon_url)}" alt="${esc(fav.name)}" />` : ""}
          <div style="display:flex;flex-direction:column;gap:4px;min-width:0">
            <div style="font-size:17px;font-weight:650">${esc(fav.name)}</div>
            <div class="mono small">
              ${fav.trophies ? `${fmtNum(fav.trophies)} 🏆` : ""}
              ${fav.highest_trophies ? ` (макс ${fmtNum(fav.highest_trophies)})` : ""}
              ${fav.power ? ` · Сила ${fav.power}` : ""}
              ${fav.rank ? ` · Ранг ${fav.rank}` : ""}
            </div>
            ${fav.games ? `<div class="small muted">В истории боёв: <strong class="mono">${fav.games}</strong> игр · WR <span class="${fav.winrate >= 50 ? "pos" : "neg"}">${fav.winrate}%</span></div>` : `<div class="small muted">Топ боец по кубкам в профиле Brawl Stars</div>`}
          </div>
        </div>`
      : `<div class="muted small">Нет данных по любимому бравлеру.</div>`;

    const victoriesHtml = bs
      ? `<div class="stat-tiles">
          <div class="stat-tile"><div class="muted small">Победы 3v3</div><div class="mono"><strong>${fmtNum(bs.trio_victories)}</strong></div></div>
          <div class="stat-tile"><div class="muted small">Solo победы</div><div class="mono"><strong>${fmtNum(bs.solo_victories)}</strong></div></div>
          <div class="stat-tile"><div class="muted small">Duo победы</div><div class="mono"><strong>${fmtNum(bs.duo_victories)}</strong></div></div>
          <div class="stat-tile"><div class="muted small">Макс. кубки</div><div class="mono pos"><strong>${fmtNum(bs.highest_trophies)}</strong></div></div>
        </div>
        <div class="muted small mono" style="margin-top:8px">
          Уровень опыта: ${bs.exp_level} · Бойцов: ${bs.brawlers_count}${bs.club_name ? ` · Клуб в игре: ${esc(bs.club_name)}` : ""}
        </div>`
      : `<div class="muted small">Live-профиль Brawl Stars недоступен (возможно, не указан тег или лимит API).</div>`;

    let pushHtml = `<div class="muted small">Игрок не состоит в пуш-клане (Squad / Academy).</div>`;
    if (pp) {
      const gLabel = pp.goal === "trophies" ? "🏆 Трофеи" : pp.goal === "league" ? "🏅 Лига" : "❓ Не выбрана";
      pushHtml = `
        <div class="bar-meta">
          <span>Цель: <strong>${gLabel}</strong></span>
          <span class="mono">${fmtNum(pp.trophies)} / ${fmtNum(pp.target)} 🏆</span>
        </div>
        <div class="bar-track" style="height:10px;margin:8px 0"><div class="bar-fill" style="width:${pp.progress}%"></div></div>
        <div class="bar-meta small">
          <span>${pp.left > 0 ? `Осталось набить: <strong class="mono warn">${fmtNum(pp.left)} 🏆</strong>` : `<strong class="pos">✓ Минималка выполнена!</strong>`}</span>
          <span class="mono">Прогресс: ${pp.progress}%${pp.delta !== null ? ` · Δ за сезон: ${fmtDelta(pp.delta)}` : ""}</span>
        </div>
        <div class="muted small" style="margin-top:6px">Макс. лига сезона: <strong>${esc(pp.ranked_max || m.ranked_season_max_rank || "—")}</strong></div>`;
    } else if (d.push_goal) {
      pushHtml = `<div>Цель: <strong>${esc(GOAL_RU[d.push_goal.goal] || d.push_goal.goal)}</strong></div>`;
    }

    const bsBrawlers = (bs && bs.top_brawlers_bs && bs.top_brawlers_bs.length) ? bs.top_brawlers_bs : [];
    const bsBrawlersHtml = bsBrawlers.length
      ? `<div class="brawlers-grid">${bsBrawlers
          .map((b) => `
            <div class="brawler-mini-card">
              ${b.icon_url ? `<img src="${esc(b.icon_url)}" alt="${esc(b.name)}" />` : ""}
              <div style="min-width:0">
                <div style="font-weight:600;font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(b.name)}</div>
                <div class="mono small pos">${fmtNum(b.trophies)} 🏆</div>
                <div class="muted small">Сила ${b.power} · Р${b.rank}</div>
              </div>
            </div>`)
          .join("")}</div>`
      : `<div class="muted small">Нет данных по бойцам из Brawl Stars API.</div>`;

    const battlesHtml = (d.recent_battles || []).length
      ? `<div class="table-wrap"><table class="data-table compact">
          <thead><tr><th>Время (UTC)</th><th>Режим / Карта</th><th>Бравлер</th><th>Исход</th><th class="num">Δ</th></tr></thead>
          <tbody>${d.recent_battles
            .map((b) => `
              <tr>
                <td class="mono small">${esc((b.battle_time || "").slice(5, 16))}</td>
                <td><div>${esc(b.mode)}</div><div class="muted small">${esc(b.map)}</div></td>
                <td>${esc(b.brawler || "—")} ${b.star_player ? "★" : ""}</td>
                <td>${esc(BATTLE_RES_RU[String(b.result || "").toLowerCase()] || (b.rank ? "#" + b.rank : "—"))}</td>
                <td class="num">${b.ranked_elo_change ? fmtDelta(b.ranked_elo_change) + " ELO" : fmtDelta(b.trophy_change)}</td>
              </tr>`)
            .join("")}</tbody></table></div>`
      : `<div class="muted small">История боёв пока пуста.</div>`;

    $("#fullProfileBody").innerHTML = `
      <div class="profile-hero">
        <div class="profile-hero-left">
          ${avatarHtml}
          <div style="min-width:0">
            <h2 class="profile-name">${esc(nick)}</h2>
            <div class="muted mono small">${esc(m.player_tag || "нет тега")} · ${m.username ? "@" + esc(m.username) : "без username"} · TG ID ${m.user_id}</div>
            <div class="profile-badges">
              <span class="pill ok">${esc(d.clan_label)}</span>
              <span class="pill">${esc(d.role_label)}</span>
              <span class="pill">${fmtNum(m.trophies)} 🏆</span>
              <span class="pill">ELO ${fmtNum(m.ranked_elo)}</span>
              ${d.league ? `<span class="pill warn">Состав: ${esc(d.league.name)} (${d.league.mmr} MMR)</span>` : ""}
              <span class="pill">${m.registered ? "Зарегистрирован" : "Без регистрации"}</span>
            </div>
          </div>
        </div>
        <div class="profile-hero-actions">
          <button type="button" id="fpCloseBtn" class="icon-btn" aria-label="Закрыть">✕</button>
        </div>
      </div>

      ${renderMemberEditBar(m, d.push_goal, "fp")}

      <div class="grid-2">
        <div class="panel">
          <div class="panel-head"><h2>⭐ Любимый бравлер</h2><span class="muted small">с иконкой бойца</span></div>
          ${favHtml}
        </div>
        <div class="panel">
          <div class="panel-head"><h2>🏆 История побед и профиль BS</h2><span class="muted small">live API</span></div>
          ${victoriesHtml}
        </div>
      </div>

      <div class="grid-2">
        <div class="panel">
          <div class="panel-head"><h2>🎯 Сезонный пуш</h2><span class="muted small">что пушит и сколько осталось</span></div>
          ${pushHtml}
        </div>
        <div class="panel">
          <div class="panel-head"><h2>💬 Актив в чате и игре</h2><span class="pill">${esc(d.inactive_label || "—")}</span></div>
          <div class="stat-tiles">
            <div class="stat-tile"><div class="muted small">Чат (7д)</div><div class="mono"><strong>${fmtNum(ca.messages_7d)}</strong></div><div class="muted small">сообщ.</div></div>
            <div class="stat-tile"><div class="muted small">Чат (всего)</div><div class="mono"><strong>${fmtNum(ca.messages_total)}</strong></div><div class="muted small">${esc((ca.last_message_at || "—").slice(5, 16))}</div></div>
            <div class="stat-tile"><div class="muted small">Боёв (7д)</div><div class="mono"><strong>${w7.battles || 0}</strong></div><div class="small mono">WR ${w7.winrate || 0}%</div></div>
            <div class="stat-tile"><div class="muted small">Последний бой</div><div class="mono small"><strong>${esc((d.last_battle_at || "—").slice(5, 16))}</strong></div><div class="muted small">${esc(d.inactive_label || "")}</div></div>
          </div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head"><h2>⚔️ Активность в игре по окнам</h2><span class="muted small">бои, винрейт и дельта кубков</span></div>
        <div class="stat-tiles">
          ${tile("24 часа", w24)}
          ${tile("7 дней", w7)}
          ${tile("30 дней", w30)}
          ${tile("Всё время", wAll)}
        </div>
      </div>

      <div class="grid-2">
        <div class="panel">
          <div class="panel-head"><h2>🔥 Топ бойцов профиля</h2><span class="muted small">по кубкам в Brawl Stars</span></div>
          ${bsBrawlersHtml}
        </div>
        <div class="panel">
          <div class="panel-head"><h2>📈 Дельта кубков за 14 дней</h2><span class="muted small">по истории боёв</span></div>
          <div class="chart-well"><canvas id="chartFullPlayerTrend" height="170"></canvas></div>
        </div>
      </div>

      ${(d.twinks || []).length ? `<div class="panel"><div class="panel-head"><h2>👥 Твинки игрока</h2></div><div style="display:flex;flex-wrap:wrap;gap:6px">${d.twinks.map((t) => `<span class="pill">${esc(t.game_nick)} (${esc(t.player_tag)}) · ${fmtNum(t.trophies)} 🏆</span>`).join("")}</div></div>` : ""}

      <div class="panel">
        <div class="panel-head"><h2>📜 Последние 25 боёв</h2><span class="muted small">история</span></div>
        ${battlesHtml}
      </div>
    `;

    const bd = $("#fullProfileBackdrop");
    const mod = $("#fullProfileModal");
    bd.hidden = false;
    mod.hidden = false;
    requestAnimationFrame(() => {
      bd.classList.add("open");
      mod.classList.add("open");
      VGSCharts.drawPlayerTrend($("#chartFullPlayerTrend"), d.daily_trend || []);
    });

    $("#fpCloseBtn")?.addEventListener("click", closeFullProfile);
    wireMemberEditBar(m.user_id, "fp", async () => {
      const fresh = await apiGet(`/api/members/${m.user_id}`);
      openFullProfile(fresh);
    });
  }

  function closeFullProfile() {
    const bd = $("#fullProfileBackdrop");
    const mod = $("#fullProfileModal");
    bd.classList.remove("open");
    mod.classList.remove("open");
    clearTimeout(closeFullProfile._t);
    closeFullProfile._t = setTimeout(() => {
      bd.hidden = true;
      mod.hidden = true;
    }, 240);
  }

  async function openMemberDrawer(userId) {
    $("#btnOpenFullProfile").hidden = true;
    openDrawer("Загрузка профиля...", `TG ID ${userId}`, `<div class="muted">Загружаю данные...</div>`);
    try {
      const d = await apiGet(`/api/members/${userId}`);
      const m = d.member;
      const w24 = (d.windows || {})["24h"] || {};
      const w7 = (d.windows || {})["7d"] || {};
      const w30 = (d.windows || {})["30d"] || {};
      const wAll = (d.windows || {})["all"] || {};
      const fav = d.favorite_brawler;
      const ca = d.chat_activity || { messages_total: 0, messages_7d: 0 };

      $("#drawerTitle").textContent = m.game_nick || m.username || `ID ${m.user_id}`;
      $("#drawerSub").textContent = `${m.player_tag || "нет тега"} · ${d.clan_label} · ${d.role_label} · TG ${m.user_id}`;
      const fullBtn = $("#btnOpenFullProfile");
      fullBtn.hidden = false;
      fullBtn.onclick = () => { closeDrawer(); openFullProfile(d); };

      const tile = (name, w) => `
        <div class="stat-tile">
          <div class="muted small">${name}</div>
          <div class="mono"><strong>${w.battles || 0}</strong> боёв</div>
          <div class="small mono">WR ${w.winrate || 0}% · ${fmtDelta(w.trophy_delta || 0)} 🏆</div>
        </div>`;

      const brawlersHtml = (d.top_brawlers || []).length
        ? d.top_brawlers
            .map((b) => `<span class="pill">${b.icon_url ? `<img src="${esc(b.icon_url)}" style="width:16px;height:16px;object-fit:contain;margin-right:4px" />` : ""}${esc(b.brawler)} · ${b.games} (${b.winrate}%)</span>`)
            .join(" ")
        : `<span class="muted small">Нет данных</span>`;

      const battlesHtml = (d.recent_battles || []).length
        ? `<div class="table-wrap"><table class="data-table compact">
            <thead><tr><th>Время</th><th>Режим / Карта</th><th>Бравлер</th><th>Исход</th><th class="num">Δ</th></tr></thead>
            <tbody>${d.recent_battles
              .map((b) => `
                <tr>
                  <td class="mono small">${esc((b.battle_time || "").slice(5, 16))}</td>
                  <td><div>${esc(b.mode)}</div><div class="muted small">${esc(b.map)}</div></td>
                  <td>${esc(b.brawler || "—")} ${b.star_player ? "★" : ""}</td>
                  <td>${esc(BATTLE_RES_RU[String(b.result || "").toLowerCase()] || (b.rank ? "#" + b.rank : "—"))}</td>
                  <td class="num">${b.ranked_elo_change ? fmtDelta(b.ranked_elo_change) + " ELO" : fmtDelta(b.trophy_change)}</td>
                </tr>`)
              .join("")}</tbody></table></div>`
        : `<div class="muted small">История боёв пока пуста.</div>`;

      $("#drawerBody").innerHTML = `
        ${renderMemberEditBar(m, d.push_goal, "dr")}

        <div class="stat-tiles">
          <div class="stat-tile"><div class="muted small">Кубки</div><div class="mono"><strong>${fmtNum(m.trophies)}</strong></div></div>
          <div class="stat-tile"><div class="muted small">Ranked ELO</div><div class="mono"><strong>${fmtNum(m.ranked_elo)}</strong></div><div class="muted small">${esc(m.ranked_season_max_rank || "")}</div></div>
          <div class="stat-tile"><div class="muted small">Чат (7д / всего)</div><div class="mono"><strong>${ca.messages_7d} / ${ca.messages_total}</strong></div><div class="muted small">${esc(d.inactive_label || "")}</div></div>
          <div class="stat-tile"><div class="muted small">Цель пуша</div><div>${d.push_goal ? esc(GOAL_RU[d.push_goal.goal] || d.push_goal.goal) : "—"}</div>${d.push_progress && d.push_progress.left > 0 ? `<div class="muted small">ост. ${fmtNum(d.push_progress.left)}</div>` : ""}</div>
        </div>

        ${fav ? `<div class="fav-brawler-card">${fav.icon_url ? `<img class="fav-brawler-icon" style="width:52px;height:52px" src="${esc(fav.icon_url)}" alt="${esc(fav.name)}" />` : ""}<div><div class="muted small">Любимый бравлер</div><strong>${esc(fav.name)}</strong> ${fav.trophies ? `<span class="mono small pos">${fmtNum(fav.trophies)} 🏆</span>` : ""} ${fav.games ? `<span class="muted small">· ${fav.games} игр (${fav.winrate}%)</span>` : ""}</div></div>` : ""}

        <div>
          <div class="muted small" style="margin-bottom:6px">Статистика по окнам</div>
          <div class="stat-tiles">
            ${tile("24 часа", w24)}
            ${tile("7 дней", w7)}
            ${tile("30 дней", w30)}
            ${tile("Всё время", wAll)}
          </div>
        </div>

        <div>
          <div class="muted small" style="margin-bottom:6px">Дельта кубков за 14 дней</div>
          <div class="chart-well"><canvas id="chartPlayerTrend" height="130"></canvas></div>
        </div>

        <div>
          <div class="muted small" style="margin-bottom:6px">Любимые бравлеры</div>
          <div style="display:flex;flex-wrap:wrap;gap:6px">${brawlersHtml}</div>
        </div>

        ${(d.twinks || []).length ? `<div><div class="muted small" style="margin-bottom:6px">Твинки игрока</div>${d.twinks.map((t) => `<span class="pill">${esc(t.game_nick)} (${esc(t.player_tag)}) · ${fmtNum(t.trophies)} 🏆</span>`).join(" ")}</div>` : ""}

        <div>
          <div class="muted small" style="margin-bottom:6px">Последние 25 боёв</div>
          ${battlesHtml}
        </div>
      `;
      wireMemberEditBar(m.user_id, "dr", () => openMemberDrawer(m.user_id));
      requestAnimationFrame(() => VGSCharts.drawPlayerTrend($("#chartPlayerTrend"), d.daily_trend || []));
    } catch (err) {
      $("#drawerBody").innerHTML = `<div class="neg">Не удалось загрузить профиль: ${esc(err.message)}</div>`;
    }
  }

  // ─── 3. БОИ И МЕТА ───────────────────────────────────────────────────────
  async function loadBattles() {
    const qs = new URLSearchParams({
      q: $("#batSearch").value.trim(),
      clan: $("#batClan").value,
      days: $("#batDays").value,
      mode: $("#batMode").value,
      result: $("#batResult").value,
      star: $("#batStar").checked ? "1" : "0",
      page: String(state.batPage),
      per_page: "50",
    });
    const data = await apiGet(`/api/battles?${qs}`);

    // Топ по активу в игре
    $("#topActiveTbody").innerHTML = (data.top_active || []).length
      ? data.top_active
          .map((r, idx) => `
            <tr class="clickable" data-uid="${r.user_id}">
              <td class="mono muted">${idx + 1}</td>
              <td><strong>${esc(r.nick)}</strong></td>
              <td class="small muted">${esc(r.clan_label)}</td>
              <td class="num"><strong>${fmtNum(r.games)}</strong></td>
              <td class="num ${r.winrate >= 50 ? "pos" : "neg"}">${r.winrate}%</td>
              <td class="num">${fmtDelta(r.trophy_delta)}</td>
            </tr>`)
          .join("")
      : `<tr><td colspan="6" class="muted">Нет активных боёв за период.</td></tr>`;

    // Топ по неактиву в игре
    $("#topInactiveTbody").innerHTML = (data.top_inactive || []).length
      ? data.top_inactive
          .map((r) => {
            const cls = r.inactive_days === null || r.inactive_days >= 7 ? "bad" : r.inactive_days >= 3 ? "warn" : "ok";
            return `
              <tr class="clickable" data-uid="${r.user_id}">
                <td><strong>${esc(r.nick)}</strong></td>
                <td class="small muted">${esc(r.clan_label)}</td>
                <td class="num"><span class="pill ${cls}">${esc(r.inactive_label)}</span></td>
                <td class="num muted">${r.games}</td>
                <td class="mono small muted">${esc((r.last_battle || "—").slice(0, 16))}</td>
              </tr>`;
          })
          .join("")
      : `<tr><td colspan="5" class="muted">Нет данных по участникам.</td></tr>`;

    $$("#topActiveTbody tr[data-uid], #topInactiveTbody tr[data-uid]").forEach((tr) =>
      tr.addEventListener("click", () => openMemberDrawer(Number(tr.dataset.uid)))
    );

    // Обновляем список режимов, сохраняя выбранный
    const modeSel = $("#batMode");
    const curMode = modeSel.value;
    if (modeSel.options.length <= 1 && (data.modes || []).length) {
      data.modes.forEach((m) => {
        const opt = document.createElement("option");
        opt.value = m;
        opt.textContent = m;
        modeSel.appendChild(opt);
      });
      modeSel.value = curMode;
    }

    $("#lbTbody").innerHTML = (data.leaderboard || []).length
      ? data.leaderboard
          .map((r) => `
            <tr class="${r.user_id ? "clickable" : ""}" ${r.user_id ? `data-uid="${r.user_id}"` : ""}>
              <td><strong>${esc(r.nick)}</strong></td>
              <td class="num">${r.games}</td>
              <td class="num ${r.winrate >= 50 ? "pos" : "neg"}">${r.winrate}%</td>
              <td class="num">${fmtDelta(r.trophy_delta)}</td>
              <td class="num">${fmtDelta(r.elo_delta)}</td>
              <td class="num">${r.stars}</td>
            </tr>`)
          .join("")
      : `<tr><td colspan="6" class="muted">Нет данных за выбранный период.</td></tr>`;

    $$("#lbTbody tr[data-uid]").forEach((tr) => tr.addEventListener("click", () => openMemberDrawer(Number(tr.dataset.uid))));

    const maxB = Math.max(1, ...(data.brawlers || []).map((b) => b.games));
    $("#metaBrawlers").innerHTML = (data.brawlers || []).length
      ? data.brawlers
          .map((b) => `
            <div class="bar-row">
              <div class="bar-meta">
                <span>${esc(b.brawler)} <span class="muted small">★${b.stars}</span></span>
                <span class="mono">${b.games} игр · <span class="${b.winrate >= 50 ? "pos" : "neg"}">${b.winrate}%</span></span>
              </div>
              <div class="bar-track"><div class="bar-fill" style="width:${Math.round((b.games * 100) / maxB)}%"></div></div>
            </div>`)
          .join("")
      : `<div class="muted small">Нет данных по бравлерам.</div>`;

    $("#batPager").innerHTML = `
      <span>Всего: <strong class="mono">${data.total}</strong></span>
      <button class="btn-subtle small-ctrl" ${data.page <= 1 ? "disabled" : ""} id="batPrev">‹</button>
      <span class="mono">${data.page} / ${data.pages}</span>
      <button class="btn-subtle small-ctrl" ${data.page >= data.pages ? "disabled" : ""} id="batNext">›</button>
    `;
    $("#batPrev")?.addEventListener("click", () => { state.batPage--; loadBattles(); });
    $("#batNext")?.addEventListener("click", () => { state.batPage++; loadBattles(); });

    $("#batTbody").innerHTML = (data.items || []).length
      ? data.items
          .map((b) => {
            const pillCls = b.outcome === "victory" ? "ok" : b.outcome === "defeat" ? "bad" : "";
            const outcomeText = b.outcome === "victory" ? "Победа" : b.outcome === "defeat" ? "Поражение" : b.outcome === "draw" ? "Ничья" : (b.rank ? `#${b.rank}` : "—");
            return `
              <tr class="${b.user_id ? "clickable" : ""}" ${b.user_id ? `data-uid="${b.user_id}"` : ""}>
                <td class="mono small">${esc((b.battle_time || "").slice(5, 19))}</td>
                <td><strong>${esc(b.nick)}</strong> <span class="muted mono small">${esc(b.player_tag)}</span></td>
                <td><div>${esc(b.mode)}</div><div class="muted small">${esc(b.map)}</div></td>
                <td>${esc(b.brawler || "—")} ${b.star_player ? '<span class="warn">★</span>' : ""}</td>
                <td><span class="pill ${pillCls}">${outcomeText}</span></td>
                <td class="num">${b.ranked_elo_change ? fmtDelta(b.ranked_elo_change) + " ELO" : fmtDelta(b.trophy_change) + " 🏆"}</td>
              </tr>`;
          })
          .join("")
      : `<tr><td colspan="6" class="muted">Боёв по выбранным фильтрам нет.</td></tr>`;

    $$("#batTbody tr[data-uid]").forEach((tr) => tr.addEventListener("click", () => openMemberDrawer(Number(tr.dataset.uid))));
  }

  // ─── 4. СЕЗОННЫЙ ПУШ (С ПРАВКОЙ МИНИМАЛОК) ──────────────────────────────
  async function loadPush() {
    const data = await apiGet("/api/push");
    const normNames = {
      trophies_main: "Трофеи + лига",
      trophies_alt: "Трофеи без лиги",
      league_main: "Лига + кубки",
      league_alt: "Лига без кубков",
    };

    const html = Object.entries(data.clans || {})
      .map(([clanKey, info]) => {
        const normsHtml = Object.entries(info.norms || {})
          .map(([k, v]) => `
            <div class="norm-card">
              <div class="bar-meta">
                <strong>${esc(normNames[k] || k)}</strong>
                <span class="mono pos">${fmtNum(v.min_trophies)} 🏆</span>
              </div>
              <div class="norm-edit-row">
                <input class="input-well norm-coef" data-clan="${clanKey}" data-key="${k}" value="${v.coef}" title="Коэффициент" />
                <input class="input-well norm-lg" data-clan="${clanKey}" data-key="${k}" value="${esc(v.league)}" title="Лига" />
                <button class="btn-subtle small-ctrl btn-save-norm" data-clan="${clanKey}" data-key="${k}">✓</button>
              </div>
            </div>`)
          .join("");

        const rowsHtml = (info.players || [])
          .map((p) => `
            <tr class="clickable" data-uid="${p.user_id}">
              <td><strong>${esc(p.nick)}</strong></td>
              <td>${p.goal === "trophies" ? '<span class="pill ok">🏆 Трофеи</span>' : p.goal === "league" ? '<span class="pill warn">🏅 Лига</span>' : '<span class="pill">Не выбрал</span>'}</td>
              <td class="num">${fmtNum(p.trophies)}</td>
              <td class="num">${p.delta !== null ? fmtDelta(p.delta) : '<span class="muted">—</span>'}</td>
              <td class="num">${fmtNum(p.target)}</td>
              <td style="min-width:140px">
                <div class="bar-track"><div class="bar-fill" style="width:${p.progress}%"></div></div>
                <div class="muted mono small">${p.progress}% ${p.left > 0 ? `(−${fmtNum(p.left)})` : "✓"}</div>
              </td>
              <td class="small">${esc(p.ranked_max || "—")}</td>
            </tr>`)
          .join("");

        return `
          <div class="panel">
            <div class="panel-head">
              <h2>${esc(info.label)} · ТОП-1: ${esc(info.top_nick)} (${fmtNum(info.top_trophies)} 🏆)</h2>
              <span class="muted mono small">Старт: ${esc(info.started_at || "не зафиксирован")}</span>
            </div>
            <div class="norm-grid">${normsHtml}</div>
            <div class="table-wrap">
              <table class="data-table compact">
                <thead>
                  <tr><th>Игрок</th><th>Цель</th><th class="num">Кубки</th><th class="num">Δ за сезон</th><th class="num">Порог</th><th>Прогресс</th><th>Макс. лига</th></tr>
                </thead>
                <tbody>${rowsHtml || '<tr><td colspan="7" class="muted">Нет игроков</td></tr>'}</tbody>
              </table>
            </div>
          </div>`;
      })
      .join("");

    $("#pushContainer").innerHTML = html || `<div class="panel muted">Нет данных по пушу.</div>`;

    $$("#pushContainer tr[data-uid]").forEach((tr) => tr.addEventListener("click", () => openMemberDrawer(Number(tr.dataset.uid))));

    $$(".btn-save-norm").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const clan = btn.dataset.clan;
        const key = btn.dataset.key;
        const coef = document.querySelector(`.norm-coef[data-clan="${clan}"][data-key="${key}"]`).value;
        const league = document.querySelector(`.norm-lg[data-clan="${clan}"][data-key="${key}"]`).value;
        try {
          await apiPost("/api/admin/push/norm", { clan, key, coef, league });
          toast(`Норма ${clan}.${key} сохранена`);
          loadPush();
        } catch (err) {
          toast(err.message, true);
        }
      });
    });
  }

  // ─── 5. ЛИГА, СОСТАВЫ, СКРИМЫ, LFT ───────────────────────────────────────
  async function loadLeague() {
    const data = await apiGet("/api/league");
    const leagues = data.leagues || [];
    $("#leaguesMeta").textContent = `${leagues.length} составов`;
    $("#leaguesGrid").innerHTML = leagues.length
      ? leagues
          .map((l) => `
            <div class="league-card">
              <div class="bar-meta">
                <strong>${esc(l.name)} <span class="muted mono">${esc(l.tag)}</span></strong>
                <span class="mono pos">${l.mmr || 0} MMR</span>
              </div>
              <div class="bar-meta small">
                <span>${l.is_verified ? '<span class="pill ok">Верифицирован</span>' : '<span class="pill">Без вериф</span>'}</span>
                <span class="muted mono">${l.occupied}/4 слотов · ${l.is_open ? "Набор открыт" : "Закрыт"}</span>
              </div>
              <div class="league-slots">
                ${(l.slots || [])
                  .map((s) => `
                    <div class="slot-row">
                      <span>${s.slot_index}. ${esc(s.game_nick || "Свободно")}</span>
                      <span class="muted small">${esc(s.role || "")}</span>
                    </div>`)
                  .join("")}
              </div>
            </div>`)
          .join("")
      : `<div class="muted small">Составов пока нет.</div>`;

    const scrims = data.scrims || [];
    $("#scrimsMeta").textContent = `${scrims.length} последних`;
    $("#scrimsTbody").innerHTML = scrims.length
      ? scrims
          .map((s) => `
            <tr>
              <td class="mono muted">#${s.id}</td>
              <td>${esc(s.challenger_name || "?")} vs ${esc(s.opponent_name || "Поиск...")}</td>
              <td class="small">${esc(SCRIM_TYPE_RU[s.scrim_type] || s.scrim_type)} · ${esc(s.format)}</td>
              <td class="mono">${s.challenger_score_a !== null ? `${s.challenger_score_a}:${s.challenger_score_b}` : "—"}</td>
              <td class="mono small">${s.mmr_challenger !== null ? `${fmtDelta(s.mmr_challenger)} / ${fmtDelta(s.mmr_opponent)}` : "—"}</td>
              <td><span class="pill ${s.status === "completed" ? "ok" : "warn"}">${esc(ruStatus(s.status))}</span></td>
            </tr>`)
          .join("")
      : `<tr><td colspan="6" class="muted">Скримов нет.</td></tr>`;

    const lft = data.lft || [];
    $("#lftMeta").textContent = `${lft.length} активных`;
    $("#lftList").innerHTML = lft.length
      ? lft
          .map((a) => `
            <div class="mod-item">
              <div class="bar-meta">
                <strong>${esc(a.game_nick)} <span class="muted mono small">${esc(a.player_tag)}</span></strong>
                <span class="mono">${fmtNum(a.trophies)} 🏆</span>
              </div>
              <div class="small">${esc(a.comment || "Без комментария")}</div>
              <div class="muted mono small">Клан: ${esc(ruClan(a.clan))} · до ${esc((a.expires_at || "").slice(0, 16))}</div>
            </div>`)
          .join("")
      : `<div class="muted small">Активных LFT-анкет сейчас нет.</div>`;
  }

  // ─── 6. ТУРНИРЫ ──────────────────────────────────────────────────────────
  async function loadTournaments() {
    const data = await apiGet("/api/tournaments");
    const list = data.tournaments || [];
    $("#tournMeta").textContent = `${list.length} турниров`;
    $("#tournTbody").innerHTML = list.length
      ? list
          .map((t) => `
            <tr class="clickable" data-tid="${t.id}">
              <td class="mono">#${t.id}</td>
              <td><strong>${esc(t.name || t.title || ("Турнир #" + t.id))}</strong> <span class="muted small">${esc(t.t_type)}</span></td>
              <td class="mono">${esc(t.t_format || "—")}</td>
              <td class="mono small">${esc(t.starts_at || "—")}</td>
              <td class="num">${t.teams_count}${t.team_limit ? " / " + t.team_limit : ""}</td>
              <td class="num">${t.matches_done} / ${t.matches_total}</td>
              <td><span class="pill ${t.status === "running" ? "warn" : t.status === "finished" ? "ok" : ""}">${esc(ruStatus(t.status))}</span></td>
            </tr>`)
          .join("")
      : `<tr><td colspan="7" class="muted">Турниров пока нет.</td></tr>`;

    $$("#tournTbody tr[data-tid]").forEach((tr) => tr.addEventListener("click", () => openTournamentDrawer(Number(tr.dataset.tid))));
  }

  async function openTournamentDrawer(tid) {
    $("#btnOpenFullProfile").hidden = true;
    openDrawer(`Турнир #${tid}`, "Загрузка...", `<div class="muted">Загружаю сетку...</div>`);
    try {
      const d = await apiGet(`/api/tournaments/${tid}`);
      const t = d.tournament;
      $("#drawerTitle").textContent = t.name || t.title || `Турнир #${t.id}`;
      $("#drawerSub").textContent = `${t.t_type} · ${t.t_format || "—"} · ${ruStatus(t.status)} · старт ${t.starts_at || "—"}`;

      const teamsHtml = (d.teams || []).length
        ? d.teams.map((tm, i) => `<span class="pill">${i + 1}. ${esc(tm.name)}</span>`).join(" ")
        : `<span class="muted small">Участников нет</span>`;

      const matchesHtml = (d.matches || []).length
        ? `<div class="table-wrap"><table class="data-table compact">
            <thead><tr><th>Раунд</th><th>Матч</th><th>Счёт</th><th>Статус</th></tr></thead>
            <tbody>${d.matches
              .map((m) => `
                <tr>
                  <td class="mono small">${esc(BRACKET_RU[m.bracket] || m.bracket)} Р${m.round_no}.${m.slot_no}</td>
                  <td>${esc(m.team_a_name)} vs ${esc(m.team_b_name)}</td>
                  <td class="mono">${esc(m.score_text || "—")}</td>
                  <td><span class="pill ${m.status === "done" ? "ok" : ""}">${esc(ruStatus(m.status))}</span></td>
                </tr>`)
              .join("")}</tbody></table></div>`
        : `<div class="muted small">Сетка ещё не сформирована.</div>`;

      $("#drawerBody").innerHTML = `
        <div><div class="muted small" style="margin-bottom:6px">Участники (${(d.teams || []).length})</div><div style="display:flex;flex-wrap:wrap;gap:6px">${teamsHtml}</div></div>
        <div><div class="muted small" style="margin-bottom:6px">Сетка матчей</div>${matchesHtml}</div>
      `;
    } catch (err) {
      $("#drawerBody").innerHTML = `<div class="neg">Ошибка: ${esc(err.message)}</div>`;
    }
  }

  // ─── 7. МОДЕРАЦИЯ (С ДЕЙСТВИЯМИ) ─────────────────────────────────────────
  async function loadModeration() {
    const st = $("#propStatusFilter").value;
    const [data, viol] = await Promise.all([
      apiGet(`/api/moderation?status=${encodeURIComponent(st)}`),
      apiGet("/api/violations?days=7"),
    ]);

    const inact = viol.inactive || [];
    const noPush = viol.no_push_goal || [];
    const unreg = viol.unregistered || [];
    const chips = (arr, subFn) => arr.length
      ? `<div class="viol-list">${arr.slice(0, 14).map((x) => `<button type="button" class="viol-chip" data-uid="${x.user_id}">${esc(x.nick)} <span class="muted">${esc(subFn(x))}</span></button>`).join("")}${arr.length > 14 ? `<span class="muted small">+ ещё ${arr.length - 14}</span>` : ""}</div>`
      : `<div class="muted small">Нарушителей нет 🎉</div>`;

    $("#violationsSummary").innerHTML = `
      <div class="viol-kpis">
        <div class="viol-kpi"><span class="muted small">Неактив 7+ дн.</span><strong class="${inact.length ? "neg" : "pos"}">${inact.length}</strong></div>
        <div class="viol-kpi"><span class="muted small">Без цели пуша</span><strong class="${noPush.length ? "warn" : "pos"}">${noPush.length}</strong></div>
        <div class="viol-kpi"><span class="muted small">Без регистрации</span><strong>${unreg.length}</strong></div>
      </div>
      <div class="muted small">Неактив ≥ 7 дней:</div>
      ${chips(inact, (x) => x.inactive_label || "")}
      <div class="muted small">Не выбрали цель пуша:</div>
      ${chips(noPush, (x) => x.clan_label || "")}
    `;
    $$("#violationsSummary .viol-chip").forEach((b) => {
      b.addEventListener("click", () => openMemberDrawer(Number(b.dataset.uid)));
    });

    const props = data.proposals || [];
    $("#proposalsList").innerHTML = props.length
      ? props
          .map((p) => `
            <div class="mod-item">
              <div class="bar-meta">
                <strong>#${p.id} · ${esc(p.game_nick || p.username || p.from_id)}</strong>
                <span class="pill ${p.status === "pending" ? "warn" : p.status === "rejected" ? "bad" : "ok"}">${esc(ruStatus(p.status))}</span>
              </div>
              <div class="small">${esc(p.text || "(без текста)")}</div>
              <div class="bar-meta">
                <span class="muted mono small">${esc((p.sent_at || "").slice(0, 16))}</span>
                <div class="mod-actions">
                  <button class="btn-subtle small-ctrl btn-prop-reply" data-id="${p.id}">Ответить</button>
                  ${p.status !== "approved" ? `<button class="btn-subtle small-ctrl btn-prop-st" data-id="${p.id}" data-st="approved">Одобрить</button>` : ""}
                  ${p.status !== "rejected" ? `<button class="btn-danger small-ctrl btn-prop-st" data-id="${p.id}" data-st="rejected">Отклонить</button>` : ""}
                </div>
              </div>
            </div>`)
          .join("")
      : `<div class="muted small">Предложений с таким статусом нет.</div>`;

    $$(".btn-prop-reply").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const replyText = prompt(`Текст ответа игроку по предложению #${btn.dataset.id}:`);
        if (!replyText || !replyText.trim()) return;
        try {
          const r = await apiPost(`/api/admin/proposals/${btn.dataset.id}/status`, {
            status: "answered",
            reply_text: replyText.trim(),
          });
          toast(r.notified ? `Ответ по #${btn.dataset.id} отправлен в ЛС` : `Статус обновлён (ЛС игроку недоступно)`);
          loadModeration();
        } catch (err) {
          toast(err.message, true);
        }
      });
    });

    $$(".btn-prop-st").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const r = await apiPost(`/api/admin/proposals/${btn.dataset.id}/status`, { status: btn.dataset.st });
          const note = r.notified ? " · игрок уведомлён в ЛС" : " · ЛС недоступно";
          toast(`Предложка #${btn.dataset.id} → ${ruStatus(btn.dataset.st)}${note}`);
          loadModeration();
        } catch (err) {
          toast(err.message, true);
        }
      });
    });

    const confs = data.conflicts || [];
    $("#conflictsMeta").textContent = `${confs.filter((c) => c.status === "pending").length} ожидают`;
    $("#conflictsList").innerHTML = confs.length
      ? confs
          .map((c) => `
            <div class="mod-item">
              <div class="bar-meta">
                <strong>#${c.id} · ${esc(c.game_nick || c.username || c.user_id)}</strong>
                <span class="pill ${c.status === "pending" ? "warn" : "ok"}">${esc(ruStatus(c.status))}</span>
              </div>
              <div class="small mono">${esc(ruClan(c.old_clan))} → ${esc(ruClan(c.new_clan))}</div>
              <div class="bar-meta">
                <span class="muted mono small">${esc((c.created_at || "").slice(0, 16))}</span>
                ${c.status === "pending" ? `<button class="btn-subtle small-ctrl btn-conf-res" data-id="${c.id}">Закрыть</button>` : `<span class="muted small">${esc(ruResolution(c.resolution))}</span>`}
              </div>
            </div>`)
          .join("")
      : `<div class="muted small">Конфликтов входа нет.</div>`;

    $$(".btn-conf-res").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await apiPost(`/api/admin/conflicts/${btn.dataset.id}/resolve`, { resolution: "resolved_web" });
          toast(`Конфликт #${btn.dataset.id} закрыт`);
          loadModeration();
        } catch (err) {
          toast(err.message, true);
        }
      });
    });

    $("#adminLogBox").textContent = (data.admin_log || []).join("\n") || "Лог админ-действий пока пуст.";
  }

  // ─── 8. ЧАТЫ БОТА И ГАЛЕРЕЯ МЕДИА ────────────────────────────────────────
  function stopChatPoll() {
    if (state.chatPollTimer) {
      clearInterval(state.chatPollTimer);
      state.chatPollTimer = null;
    }
  }

  function isGifOrVideo(url, mime, msgType) {
    const m = String(mime || "").toLowerCase();
    const u = String(url || "").toLowerCase();
    const t = String(msgType || "").toLowerCase();
    return (
      t === "animation" ||
      t === "video" ||
      t === "video_note" ||
      m.startsWith("video/") ||
      /\.(mp4|webm)$/i.test(u)
    );
  }

  function isImageMedia(url, mime) {
    const m = String(mime || "").toLowerCase();
    const u = String(url || "").toLowerCase();
    return m.startsWith("image/") || /\.(jpg|jpeg|png|webp|gif)$/i.test(u);
  }

  function openLightbox(url, caption, asVideo = false) {
    const img = $("#lightboxImg");
    const vid = $("#lightboxVideo");
    if (asVideo) {
      img.hidden = true;
      img.src = "";
      vid.src = url;
      vid.hidden = false;
    } else {
      vid.hidden = true;
      vid.pause();
      vid.src = "";
      img.src = url;
      img.hidden = false;
    }
    $("#lightboxCaption").textContent = caption || "";
    $("#lightbox").hidden = false;
  }

  function closeLightbox() {
    $("#lightbox").hidden = true;
    $("#lightboxImg").src = "";
    const vid = $("#lightboxVideo");
    vid.pause();
    vid.src = "";
  }

  async function loadChatsTab() {
    if (state.chatMode === "gallery") {
      $("#chatDialogsView").hidden = true;
      $("#chatGalleryView").hidden = false;
      stopChatPoll();
      await loadChatGallery();
      return;
    }
    $("#chatDialogsView").hidden = false;
    $("#chatGalleryView").hidden = true;
    await loadChatDialogs();
    if (state.activeChatUid) {
      await loadChatMessages(state.activeChatUid, false);
    }
    stopChatPoll();
    state.chatPollTimer = setInterval(() => {
      if (state.tab === "chats" && state.chatMode === "dialogs" && !document.hidden) {
        loadChatDialogs();
        if (state.activeChatUid) loadChatMessages(state.activeChatUid, false);
      }
    }, 5000);
  }

  function setReplyTarget(mid, author, text, threadId = 0) {
    state.replyTo = { mid, author, text, threadId: Number(threadId || 0) };
    $("#chatReplyAuthor").textContent = `↩ Ответ для ${author}`;
    $("#chatReplyText").textContent = text || "[Медиа]";
    $("#chatReplyBar").hidden = false;
    $("#chatTextInput").focus();
  }

  function clearReplyTarget() {
    state.replyTo = null;
    $("#chatReplyBar").hidden = true;
  }

  async function loadChatDialogs() {
    const qs = new URLSearchParams({
      q: $("#chatSearch").value.trim(),
      media_only: $("#chatMediaOnly").checked ? "1" : "0",
    });
    const data = await apiGet(`/api/chats?${qs}`);
    if (data.storage) {
      $("#chatStorageBadge").textContent = `☁️ Облако Telegram · ${data.storage.file_count} медиа · 0 МБ на диске`;
    }

    const groups = data.groups || [];
    const dialogs = data.dialogs || [];
    const contacts = data.contacts || [];
    const parts = [];

    if (groups.length) {
      parts.push(`<div class="chat-list-sep">Групповые чаты (${groups.length})</div>`);
      groups.forEach((g) => {
        const active = state.activeChatUid === g.user_id ? "active" : "";
        parts.push(`
          <button type="button" class="chat-peer-row ${active}" data-uid="${g.user_id}">
            <div class="bar-meta">
              <strong>${esc(g.nick)}</strong>
              <span class="muted mono small">${esc((g.last_time || "").slice(11, 16))}</span>
            </div>
            <div class="muted small" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis">
              ${g.last_direction === "admin_web" ? "Вы: " : g.last_direction === "out" ? "Бот: " : ""}${esc(g.last_text || "Написать от лица бота")}
            </div>
            <div class="bar-meta small muted mono">
              <span>Группа</span>
              <span>${g.msg_count} сообщ.${g.media_count ? ` · 🖼 ${g.media_count}` : ""}</span>
            </div>
          </button>`);
      });
    }

    if (dialogs.length) {
      parts.push(`<div class="chat-list-sep">Личные диалоги по дате (${dialogs.length})</div>`);
      dialogs.forEach((d) => {
        const active = state.activeChatUid === d.user_id ? "active" : "";
        parts.push(`
          <button type="button" class="chat-peer-row ${active}" data-uid="${d.user_id}">
            <div class="bar-meta">
              <strong>${esc(d.nick)}</strong>
              <span class="muted mono small">${esc((d.last_time || "").slice(5, 16))}</span>
            </div>
            <div class="muted small" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis">
              ${d.last_direction === "admin_web" ? "Вы: " : d.last_direction === "out" ? "Бот: " : ""}${esc(d.last_text || "—")}
            </div>
            <div class="bar-meta small muted mono">
              <span>${esc(d.clan_label)}</span>
              <span>${d.msg_count} сообщ.${d.media_count ? ` · 🖼 ${d.media_count}` : ""}</span>
            </div>
          </button>`);
      });
    } else {
      parts.push(`<div class="muted small" style="padding:10px">Личных переписок пока нет — появятся новые ЛС боту, или выбери игрока ниже.</div>`);
    }

    if (contacts.length) {
      parts.push(`<div class="chat-list-sep">Написать игроку из клана</div>`);
      contacts.forEach((c) => {
        const active = state.activeChatUid === c.user_id ? "active" : "";
        parts.push(`
          <button type="button" class="chat-peer-row ${active}" data-uid="${c.user_id}">
            <div class="bar-meta">
              <strong>${esc(c.nick)}</strong>
              <span class="mono small muted">${fmtNum(c.trophies)} 🏆</span>
            </div>
            <div class="muted mono small">${c.username ? "@" + esc(c.username) : "ID " + c.user_id} · ${esc(c.clan_label)}</div>
          </button>`);
      });
    }

    $("#chatDialogsList").innerHTML = parts.join("");
    $$("#chatDialogsList .chat-peer-row").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.activeChatUid = Number(btn.dataset.uid);
        state.activeThreadId = "all";
        clearReplyTarget();
        $$("#chatDialogsList .chat-peer-row").forEach((b) => b.classList.toggle("active", b === btn));
        loadChatMessages(state.activeChatUid, true);
      });
    });
  }

  async function loadChatMessages(uid, scrollToBottom = true) {
    const qs = new URLSearchParams({
      limit: "150",
      media_only: $("#chatMediaOnly").checked ? "1" : "0",
    });
    if (state.activeThreadId !== "all") {
      qs.set("thread_id", String(state.activeThreadId));
    }
    const data = await apiGet(`/api/chats/${uid}?${qs}`);
    const p = data.peer;
    $("#chatPeerName").textContent = p.nick;
    $("#chatPeerSub").textContent = `${p.username ? "@" + p.username + " · " : ""}ID ${p.user_id} · ${p.clan_label}${p.player_tag ? " · " + p.player_tag : ""}`;
    const profBtn = $("#btnOpenPeerProfile");
    profBtn.hidden = !!p.is_group;
    profBtn.onclick = () => openMemberDrawer(p.user_id);

    const topicSel = $("#chatTopicSelect");
    const addTopicBtn = $("#btnAddTopic");
    const topics = p.topics || [];
    if (p.is_group) {
      const opts = [`<option value="all">📂 Все топики</option>`].concat(
        topics.map((t) => `<option value="${t.id}">${esc(t.label)}</option>`)
      );
      topicSel.innerHTML = opts.join("");
      const curVal = String(state.activeThreadId);
      topicSel.value = topicSel.querySelector(`option[value="${CSS.escape(curVal)}"]`) ? curVal : "all";
      topicSel.hidden = false;
      addTopicBtn.hidden = false;
    } else {
      topicSel.innerHTML = "";
      topicSel.hidden = true;
      addTopicBtn.hidden = true;
    }

    $("#chatSendForm").hidden = false;

    const QUICK_REACTIONS = ["👍", "❤️", "🔥", "😂", "😮", "😢", "👏", "⚡", "🏆", "👀", "🤝", "🗿", "🤡", "👎"];
    const msgs = data.messages || [];
    const box = $("#chatMessagesBox");
    box.innerHTML = msgs.length
      ? msgs
          .map((m) => {
            const senderName = m.first_name || (m.username ? "@" + m.username : p.nick);
            const roleTag = m.direction === "admin_web" ? "Вы (от бота)" : m.direction === "out" ? "Бот" : senderName;
            const cap = `${roleTag} · ${m.created_at || ""}${m.text ? " — " + m.text : ""}`;
            let mediaHtml = "";
            if (m.media_url) {
              if (isGifOrVideo(m.media_url, m.media_mime, m.msg_type)) {
                const isLoopGif = m.msg_type === "animation" || m.msg_type === "sticker";
                mediaHtml = `<video class="msg-gif" src="${esc(m.media_url)}" autoplay loop muted playsinline ${isLoopGif ? "" : "controls"} data-video="1" data-cap="${esc(cap)}"></video>`;
              } else if (isImageMedia(m.media_url, m.media_mime)) {
                mediaHtml = `<img class="msg-img" src="${esc(m.media_url)}" alt="Фото" data-video="0" data-cap="${esc(cap)}" />`;
              } else {
                mediaHtml = `<a class="pill" href="${esc(m.media_url)}" target="_blank" rel="noopener">📎 Скачать вложение (${esc(m.msg_type)})</a>`;
              }
            }
            const tgMid = m.tg_message_id;
            const curReacts = Array.isArray(m.reactions) ? m.reactions : [];
            const replyQuote = m.reply_preview
              ? `<div class="msg-reply-quote"><strong>${esc(m.reply_preview.author)}:</strong> ${esc(m.reply_preview.text)}</div>`
              : "";
            const replySnippet = (m.text || (m.media_url ? `[${m.msg_type}]` : "")).slice(0, 70);
            const topicBadge = p.is_group && m.topic_label && state.activeThreadId === "all"
              ? `<span class="pill" style="padding:1px 6px;font-size:10.5px">${esc(m.topic_label)}</span>`
              : "";
            const reactBar = tgMid
              ? `<div class="msg-react-bar">
                  ${curReacts.map((em) => `<button type="button" class="react-badge" data-mid="${tgMid}" data-em="" title="Снять реакцию">${esc(em)}</button>`).join("")}
                  <button type="button" class="react-trigger btn-reply-msg" data-mid="${tgMid}" data-tid="${m.thread_id || 0}" data-author="${esc(roleTag)}" data-text="${esc(replySnippet)}" title="Ответить на это сообщение">↩</button>
                  <button type="button" class="react-trigger btn-react-toggle" data-mid="${tgMid}" title="Поставить реакцию от бота">+☺</button>
                  <div class="react-picker" id="rpick-${tgMid}" hidden>
                    ${QUICK_REACTIONS.map((em) => `<button type="button" class="react-opt" data-mid="${tgMid}" data-em="${em}">${em}</button>`).join("")}
                    <button type="button" class="react-opt muted" data-mid="${tgMid}" data-em="" title="Снять реакцию">✕</button>
                  </div>
                </div>`
              : "";
            return `
              <div class="msg-bubble ${esc(m.direction)}">
                <div class="msg-meta">
                  <span>${esc(roleTag)} ${topicBadge}</span>
                  <span class="mono">${esc((m.created_at || "").slice(5, 16))}</span>
                </div>
                ${replyQuote}
                ${mediaHtml}
                ${m.text ? `<div style="white-space:pre-wrap">${esc(m.text)}</div>` : (!mediaHtml && m.msg_type && m.msg_type !== "text" ? `<div class="muted small">[${esc(m.msg_type === "photo" ? "Фото (до перехода на облако)" : m.msg_type)}]</div>` : "")}
                ${reactBar}
              </div>`;
          })
          .join("")
      : `<div class="muted small" style="margin:auto">История сообщений пока пуста. Напиши ниже — бот отправит сообщение сразу в чат!</div>`;

    $$("#chatMessagesBox .msg-img, #chatMessagesBox .msg-gif").forEach((el) => {
      el.addEventListener("click", () => openLightbox(el.getAttribute("src"), el.dataset.cap, el.dataset.video === "1"));
    });

    $$("#chatMessagesBox .btn-reply-msg").forEach((btn) => {
      btn.addEventListener("click", () => setReplyTarget(Number(btn.dataset.mid), btn.dataset.author, btn.dataset.text, Number(btn.dataset.tid || 0)));
    });

    $$("#chatMessagesBox .btn-react-toggle").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const pk = $(`#rpick-${btn.dataset.mid}`);
        if (!pk) return;
        const wasHidden = pk.hidden;
        $$("#chatMessagesBox .react-picker").forEach((pEl) => { pEl.hidden = true; });
        pk.hidden = !wasHidden;
      });
    });

    $$("#chatMessagesBox .react-opt, #chatMessagesBox .react-badge").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const mid = Number(btn.dataset.mid);
        const em = btn.dataset.em || "";
        try {
          await apiPost(`/api/chats/${uid}/react`, { message_id: mid, emoji: em });
          toast(em ? `Реакция ${em} поставлена` : "Реакция снята");
          loadChatMessages(uid, false);
        } catch (err) {
          toast(`Реакция не поставлена: ${err.message}`, true);
        }
      });
    });

    if (scrollToBottom) box.scrollTop = box.scrollHeight;
  }

  async function loadChatGallery() {
    const data = await apiGet("/api/chats/gallery?limit=100");
    const items = data.items || [];
    $("#galleryCount").textContent = `${items.length} файлов`;
    $("#chatGalleryGrid").innerHTML = items.length
      ? items
          .map((it) => {
            const vid = isGifOrVideo(it.media_url, it.media_mime, it.msg_type);
            const cap = `${it.nick} · ${it.created_at || ""}${it.text ? " — " + it.text : ""}`;
            const thumb = vid
              ? `<video src="${esc(it.media_url)}" autoplay loop muted playsinline></video>`
              : `<img src="${esc(it.media_url)}" loading="lazy" alt="Медиа" />`;
            return `
              <div class="gallery-card" data-url="${esc(it.media_url)}" data-video="${vid ? "1" : "0"}" data-cap="${esc(cap)}">
                ${thumb}
                <div class="gallery-meta">
                  <strong class="small">${esc(it.nick)}</strong>
                  <span class="muted mono small">${esc((it.created_at || "").slice(5, 16))}</span>
                  ${it.text ? `<span class="muted small" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(it.text)}</span>` : ""}
                </div>
              </div>`;
          })
          .join("")
      : `<div class="muted small">Сохранённых картинок и гифок пока нет.</div>`;

    $$("#chatGalleryGrid .gallery-card").forEach((card) => {
      card.addEventListener("click", () => openLightbox(card.dataset.url, card.dataset.cap, card.dataset.video === "1"));
    });
  }

  // ─── 9. ЛОГИ И СИСТЕМА ───────────────────────────────────────────────────
  async function loadLogsAndSystem() {
    const [sys, srcData] = await Promise.all([apiGet("/api/system"), apiGet("/api/logs/sources")]);
    $("#sysFreshness").textContent = `Последний бой: ${sys.freshness.last_battle} · Обновление профиля: ${sys.freshness.last_member_update}`;

    $("#sysDbsGrid").innerHTML = (sys.databases || [])
      .map((db) => {
        const tbls = Object.entries(db.tables || {})
          .map(([k, v]) => `<div class="bar-meta small"><span class="muted">${esc(k)}</span><span class="mono">${fmtNum(v)}</span></div>`)
          .join("");
        return `
          <div class="db-card">
            <div class="bar-meta">
              <strong class="mono">${esc(db.name)}</strong>
              <span class="pill ${db.exists ? "ok" : "bad"}">${db.exists ? `${db.size_kb} KB` : "нет"}</span>
            </div>
            <div class="muted mono small">WAL: ${db.wal_kb} KB · ${esc(db.updated_at)}</div>
            <div class="stack-sm" style="margin-top:4px">${tbls || '<span class="muted small">Нет таблиц</span>'}</div>
          </div>`;
      })
      .join("");

    const sel = $("#logSource");
    const cur = sel.value || "bot_events";
    sel.innerHTML = (srcData.sources || [])
      .map((s) => `<option value="${esc(s.key)}">${esc(s.name)} (${Math.round(s.size_bytes / 1024)} KB)</option>`)
      .join("");
    if (sel.querySelector(`option[value="${CSS.escape(cur)}"]`)) sel.value = cur;

    await fetchLogsTail();
    if ($("#logLive").checked) startLogStream();
  }

  async function fetchLogsTail() {
    const qs = new URLSearchParams({
      source: $("#logSource").value || "bot_events",
      level: $("#logLevel").value,
      q: $("#logFilter").value.trim(),
      limit: "250",
    });
    const data = await apiGet(`/api/logs?${qs}`);
    state.logLines = data.lines || [];
    renderLogBox();
  }

  function renderLogBox() {
    const box = $("#liveLogBox");
    box.textContent = state.logLines.length ? state.logLines.join("\n") : "Нет строк по текущему фильтру.";
    box.scrollTop = box.scrollHeight;
  }

  function startLogStream() {
    stopLogStream();
    const src = $("#logSource").value || "bot_events";
    const es = new EventSource(`/api/logs/stream?source=${encodeURIComponent(src)}`);
    es.addEventListener("log", (ev) => {
      try {
        const payload = JSON.parse(ev.data);
        const lvl = $("#logLevel").value.toUpperCase();
        const q = $("#logFilter").value.trim().toLowerCase();
        (payload.lines || []).forEach((ln) => {
          if (lvl && !ln.toUpperCase().includes(lvl)) return;
          if (q && !ln.toLowerCase().includes(q)) return;
          state.logLines.push(ln);
        });
        if (state.logLines.length > 600) state.logLines = state.logLines.slice(-600);
        renderLogBox();
      } catch (_) {}
    });
    state.logEventSource = es;
  }

  function stopLogStream() {
    if (state.logEventSource) {
      state.logEventSource.close();
      state.logEventSource = null;
    }
  }

  // ─── DRAWER (плавный Material 3 Side Sheet) ───────────────────────────────
  function openDrawer(title, sub, bodyHtml) {
    $("#drawerTitle").textContent = title;
    $("#drawerSub").textContent = sub;
    $("#drawerBody").innerHTML = bodyHtml;
    const bd = $("#drawerBackdrop");
    const dr = $("#detailDrawer");
    bd.hidden = false;
    dr.hidden = false;
    requestAnimationFrame(() => {
      bd.classList.add("open");
      dr.classList.add("open");
    });
  }

  function closeDrawer() {
    const bd = $("#drawerBackdrop");
    const dr = $("#detailDrawer");
    bd.classList.remove("open");
    dr.classList.remove("open");
    clearTimeout(closeDrawer._t);
    closeDrawer._t = setTimeout(() => {
      bd.hidden = true;
      dr.hidden = true;
    }, 310);
  }

  // ─── ИНИЦИАЛИЗАЦИЯ СОБЫТИЙ ───────────────────────────────────────────────
  function debounce(fn, ms = 250) {
    let t;
    return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
  }

  document.addEventListener("DOMContentLoaded", () => {
    initPalette();

    $$(".nav-item").forEach((btn) => btn.addEventListener("click", () => switchTab(btn.dataset.tab)));
    $("#btnRefresh").addEventListener("click", loadActiveTab);
    $("#btnSyncNow").addEventListener("click", async () => {
      const btn = $("#btnSyncNow");
      btn.disabled = true;
      btn.textContent = "⏳ Синк...";
      try {
        const r = await apiPost("/api/admin/sync/trigger");
        toast(`Синк завершён: новых боёв ${r.saved_battles}`);
        loadActiveTab();
      } catch (err) {
        toast(`Синк не удался: ${err.message}`, true);
      } finally {
        btn.disabled = false;
        btn.textContent = "↻ Синк активных";
      }
    });

    $("#drawerClose").addEventListener("click", closeDrawer);
    $("#drawerBackdrop").addEventListener("click", closeDrawer);
    $("#fullProfileBackdrop").addEventListener("click", closeFullProfile);

    // ─── Рассылка и сводка нарушителей ────────────────────────────────
    $("#bcPhoto").addEventListener("change", (e) => {
      const f = e.target.files && e.target.files[0];
      const badge = $("#bcAttachName");
      if (f) { badge.textContent = `🖼 ${f.name.slice(0, 22)}`; badge.hidden = false; }
      else { badge.hidden = true; }
    });

    $("#bcForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const target = $("#bcTarget").value;
      const targetLabel = $("#bcTarget").selectedOptions[0]?.textContent || target;
      const text = $("#bcText").value.trim();
      const file = $("#bcPhoto").files && $("#bcPhoto").files[0];
      if (!text && !file) { toast("Введите текст или прикрепите картинку/GIF", true); return; }
      if (!confirm(`Отправить рассылку?\nАудитория: ${targetLabel}`)) return;

      const btn = $("#bcSendBtn");
      btn.disabled = true;
      btn.textContent = "⏳ Отправка...";
      try {
        let resp;
        if (file) {
          const fd = new FormData();
          fd.append("target", target);
          fd.append("text", text);
          fd.append("photo", file);
          resp = await fetch("/api/admin/broadcast", {
            method: "POST",
            credentials: "same-origin",
            headers: { "X-Requested-With": "fetch" },
            body: fd,
          });
        } else {
          resp = await fetch("/api/admin/broadcast", {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json", "X-Requested-With": "fetch" },
            body: JSON.stringify({ target, text }),
          });
        }
        const js = await resp.json().catch(() => ({}));
        if (!resp.ok || js.ok === false) throw new Error(js.error || `HTTP ${resp.status}`);
        $("#bcText").value = "";
        $("#bcPhoto").value = "";
        $("#bcAttachName").hidden = true;
        toast(`Рассылка завершена: доставлено ${js.sent} из ${js.total}${js.failed ? ` (ошибок ${js.failed})` : ""}`);
        loadModeration();
      } catch (err) {
        toast(`Ошибка рассылки: ${err.message}`, true);
      } finally {
        btn.disabled = false;
        btn.textContent = "Отправить рассылку";
      }
    });

    $("#btnSendViolations").addEventListener("click", async () => {
      if (!confirm("Отправить сводку по нарушителям в Базар админов?")) return;
      const btn = $("#btnSendViolations");
      btn.disabled = true;
      try {
        await apiPost("/api/admin/violations/send");
        toast("Сводка по нарушителям отправлена в Базар админов");
        loadModeration();
      } catch (err) {
        toast(`Ошибка отправки: ${err.message}`, true);
      } finally {
        btn.disabled = false;
      }
    });

    // ─── Быстрый поиск Ctrl+K ────────────────────────────────────────
    function openCmd() {
      const bd = $("#cmdBackdrop");
      const m = $("#cmdModal");
      bd.hidden = false;
      m.hidden = false;
      requestAnimationFrame(() => { bd.classList.add("open"); m.classList.add("open"); $("#cmdInput").focus(); $("#cmdInput").select(); });
    }
    function closeCmd() {
      const bd = $("#cmdBackdrop");
      const m = $("#cmdModal");
      bd.classList.remove("open");
      m.classList.remove("open");
      setTimeout(() => { bd.hidden = true; m.hidden = true; }, 220);
    }
    $("#btnQuickSearch").addEventListener("click", openCmd);
    $("#cmdBackdrop").addEventListener("click", closeCmd);
    $("#cmdInput").addEventListener("input", debounce(async (e) => {
      const q = e.target.value.trim();
      if (!q) {
        $("#cmdResults").innerHTML = `<div class="muted small" style="padding:12px">Начни вводить ник, тег или ID...</div>`;
        return;
      }
      try {
        const res = await apiGet(`/api/members?q=${encodeURIComponent(q)}&per_page=10`);
        $("#cmdResults").innerHTML = (res.items || []).length
          ? res.items.map((m) => `
              <button type="button" class="cmd-row" data-uid="${m.user_id}">
                <div>
                  <strong>${esc(m.game_nick || m.first_name || "Без ника")}</strong>
                  <span class="muted mono small"> ${esc(m.player_tag || "")} · ${esc(m.clan_label)}</span>
                </div>
                <span class="mono pos">${fmtNum(m.trophies)} 🏆</span>
              </button>`).join("")
          : `<div class="muted small" style="padding:12px">Никого не найдено.</div>`;
        $$("#cmdResults .cmd-row").forEach((btn) => {
          btn.addEventListener("click", () => { closeCmd(); openMemberDrawer(Number(btn.dataset.uid)); });
        });
      } catch (_) {}
    }, 180));

    // ─── Автообновление 30с ──────────────────────────────────────────
    let autoTimer = null;
    $("#autoRefreshToggle").addEventListener("change", (e) => {
      clearInterval(autoTimer);
      autoTimer = e.target.checked ? setInterval(() => { if (!document.hidden && state.tab !== "logs") loadActiveTab(); }, 30000) : null;
      toast(e.target.checked ? "Автообновление каждые 30с включено" : "Автообновление выключено");
    });

    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        $("#cmdModal").hidden ? openCmd() : closeCmd();
      } else if (e.key === "Escape") {
        if (!$("#cmdModal").hidden) closeCmd();
        else if (!$("#fullProfileModal").hidden) closeFullProfile();
        else closeDrawer();
      }
    });

    const reloadMem = debounce(() => { state.memPage = 1; loadMembers(); }, 250);
    $("#memSearch").addEventListener("input", reloadMem);
    ["#memClan", "#memRole", "#memReg", "#memSort"].forEach((id) =>
      $(id).addEventListener("change", () => { state.memPage = 1; loadMembers(); })
    );

    const reloadBat = debounce(() => { state.batPage = 1; loadBattles(); }, 250);
    $("#batSearch").addEventListener("input", reloadBat);
    ["#batClan", "#batDays", "#batMode", "#batResult", "#batStar"].forEach((id) =>
      $(id).addEventListener("change", () => { state.batPage = 1; loadBattles(); })
    );

    $("#propStatusFilter").addEventListener("change", loadModeration);

    // ─── Чаты бота ──────────────────────────────────────────────────
    $("#btnChatModeDialogs").addEventListener("click", () => {
      state.chatMode = "dialogs";
      $("#btnChatModeDialogs").classList.add("active");
      $("#btnChatModeGallery").classList.remove("active");
      loadChatsTab();
    });
    $("#btnChatModeGallery").addEventListener("click", () => {
      state.chatMode = "gallery";
      $("#btnChatModeGallery").classList.add("active");
      $("#btnChatModeDialogs").classList.remove("active");
      loadChatsTab();
    });
    $("#chatSearch").addEventListener("input", debounce(loadChatDialogs, 200));
    $("#chatMediaOnly").addEventListener("change", () => {
      loadChatDialogs();
      if (state.activeChatUid) loadChatMessages(state.activeChatUid, true);
    });
    $("#chatPhotoInput").addEventListener("change", (e) => {
      const f = e.target.files && e.target.files[0];
      const badge = $("#chatAttachName");
      if (f) { badge.textContent = `🖼 ${f.name.slice(0, 18)}`; badge.hidden = false; }
      else { badge.hidden = true; }
    });
    $("#chatSendForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.activeChatUid) return;
      const text = $("#chatTextInput").value.trim();
      const fileInput = $("#chatPhotoInput");
      const file = fileInput.files && fileInput.files[0];
      if (!text && !file) return;

      const btn = $("#chatSendBtn");
      btn.disabled = true;
      btn.textContent = "⏳";
      const topicSel = $("#chatTopicSelect");
      let threadId = 0;
      if (state.replyTo && state.replyTo.threadId > 0) {
        threadId = state.replyTo.threadId;
      } else if (!topicSel.hidden && topicSel.value && topicSel.value !== "all") {
        threadId = Number(topicSel.value) || 0;
      }
      const replyId = state.replyTo ? state.replyTo.mid : 0;
      try {
        let resp;
        if (file) {
          const fd = new FormData();
          fd.append("text", text);
          if (threadId > 0) fd.append("thread_id", String(threadId));
          if (replyId > 0) fd.append("reply_to_message_id", String(replyId));
          fd.append("photo", file);
          resp = await fetch(`/api/chats/${state.activeChatUid}/send`, {
            method: "POST",
            credentials: "same-origin",
            headers: { "X-Requested-With": "fetch" },
            body: fd,
          });
        } else {
          resp = await fetch(`/api/chats/${state.activeChatUid}/send`, {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json", "X-Requested-With": "fetch" },
            body: JSON.stringify({ text, thread_id: threadId, reply_to_message_id: replyId }),
          });
        }
        const js = await resp.json().catch(() => ({}));
        if (!resp.ok || js.ok === false) throw new Error(js.error || `HTTP ${resp.status}`);
        $("#chatTextInput").value = "";
        fileInput.value = "";
        $("#chatAttachName").hidden = true;
        clearReplyTarget();
        toast("Отправлено от лица бота");
        await loadChatMessages(state.activeChatUid, true);
        loadChatDialogs();
      } catch (err) {
        toast(`Ошибка отправки: ${err.message}`, true);
      } finally {
        btn.disabled = false;
        btn.textContent = "Отправить";
      }
    });
    $("#chatTopicSelect").addEventListener("change", (e) => {
      state.activeThreadId = e.target.value;
      if (state.activeChatUid) loadChatMessages(state.activeChatUid, true);
    });
    $("#btnAddTopic").addEventListener("click", async () => {
      if (!state.activeChatUid) return;
      const tidRaw = prompt("ID топика (напиши get_id в нужном топике Telegram, чтобы узнать):");
      if (!tidRaw) return;
      const tid = Number(tidRaw.trim());
      if (!Number.isInteger(tid) || tid <= 0) { toast("ID топика должен быть положительным числом", true); return; }
      const title = prompt("Название топика (например: Флуд, Скримы, Мемы):", `Топик #${tid}`) || `Топик #${tid}`;
      try {
        await apiPost(`/api/chats/${state.activeChatUid}/topic`, { thread_id: tid, title });
        state.activeThreadId = String(tid);
        toast(`Топик «${title}» добавлен`);
        loadChatMessages(state.activeChatUid, true);
      } catch (err) {
        toast(err.message, true);
      }
    });
    $("#chatReplyCancel").addEventListener("click", clearReplyTarget);
    $("#lightboxClose").addEventListener("click", closeLightbox);
    $("#lightbox").addEventListener("click", (e) => { if (e.target === $("#lightbox")) closeLightbox(); });

    $("#logSource").addEventListener("change", () => { fetchLogsTail(); if ($("#logLive").checked) startLogStream(); });
    $("#logLevel").addEventListener("change", fetchLogsTail);
    $("#logFilter").addEventListener("input", debounce(fetchLogsTail, 250));
    $("#logLive").addEventListener("change", (e) => (e.target.checked ? startLogStream() : stopLogStream()));
    $("#logClear").addEventListener("click", () => { state.logLines = []; renderLogBox(); });

    window.addEventListener("resize", debounce(() => {
      VGSMaterialYou.updateNavIndicator();
      if (state.overviewCache && state.tab === "overview") renderOverviewCharts(state.overviewCache);
    }, 150));

    requestAnimationFrame(() => VGSMaterialYou.updateNavIndicator());
    loadActiveTab();
  });
})();
