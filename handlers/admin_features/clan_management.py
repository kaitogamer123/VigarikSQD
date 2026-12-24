"""Управление списками кланов (фасад над clan_roster_edit.py и unregistered.py)."""
from aiogram import Router

from .clan_roster_edit import router as roster_edit_router
from .unregistered import router as unregistered_router

router = Router()
router.include_router(roster_edit_router)
router.include_router(unregistered_router)
