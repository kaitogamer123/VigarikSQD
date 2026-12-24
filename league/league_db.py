"""SQLite-слой системы составов (фасад обратной совместимости над league/db/).

Логика разнесена по модулям:
- `league/db/base.py` — подключение, константы и инициализация/миграции схемы;
- `league/db/rosters.py` — составы, замы, верификация, выходы из кланов;
- `league/db/scrims.py` — скримы, отчёты, скриншоты и MMR;
- `league/db/lft.py` — биржа поиска команды (LFT).
"""
from league.db.base import (
    DB_PATH,
    DEPUTY_PERMISSIONS,
    MMR_NORMAL,
    MMR_RANDOM,
    SCRIM_ACTIVE_STATUSES,
    VERIFICATION_MIN_MEMBERS,
    _columns,
    get_connection,
    init_league_db,
)
from league.db.lft import (
    _lft_attach_members,
    lft_count,
    lft_disable,
    lft_expire_stale,
    lft_get,
    lft_is_active,
    lft_leaders_with_free_slot,
    lft_list,
    lft_set_active,
    lft_set_comment,
    lft_touch,
)
from league.db.rosters import (
    _clear_member_row,
    cancel_pending_departure,
    choose_successor,
    count_clan_members,
    count_occupied_members,
    create_verify_request,
    decide_verify_request,
    dissolve_league,
    enforce_verification_requirement,
    finalize_pending_departure,
    get_due_departures,
    get_league,
    get_league_members,
    get_pending_verify_request,
    get_user_league,
    get_verified_leagues,
    get_verify_request,
    handle_clan_departure,
    has_management_permission,
    leave_league,
    remove_deputy,
    set_deputy,
    set_league_verified,
    toggle_deputy_permission,
    transfer_leadership,
)
from league.db.scrims import (
    _shots_list,
    add_mmr,
    add_scrim_screenshot,
    calc_mmr,
    claim_random_scrim,
    clear_score_reports,
    complete_scrim,
    create_scrim,
    get_active_scrims_for_leader,
    get_expired_scrims,
    get_league_history,
    get_recent_completed,
    get_scrim,
    get_scrim_shots_count,
    last_random_opponent,
    save_score_report,
    set_scrim_status,
)

init_league_db()
